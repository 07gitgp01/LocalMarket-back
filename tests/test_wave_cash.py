"""Pilote : Wave (caisse simulée, webhook natif) et paiement en espèces à la livraison."""

import json
from urllib.parse import urlparse

from app.core.config import settings
from app.modules.payments.providers.wave import sign_wave_webhook
from tests.conftest import ADDRESS, login


async def _order(client, headers, items, method):
    r = await client.post(
        "/orders", headers=headers, json={"items": items, "shippingAddress": ADDRESS, "paymentMethod": method}
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _advance(client, headers, order_id, *statuses):
    for status in statuses:
        r = await client.patch(f"/orders/{order_id}/status", headers=headers, json={"status": status})
        assert r.status_code == 200, r.text
    return r.json()


def _path(url: str) -> str:
    """URL absolue de l'API → chemin relatif au client de test (base /api/v1)."""
    return urlparse(url).path.removeprefix(settings.API_V1_PREFIX)


# --- Wave -------------------------------------------------------------------------
async def test_methods_list_wave_without_phone_and_cash(client):
    methods = {m["code"]: m for m in (await client.get("/payments/methods")).json()}
    assert methods["wave"]["enabled"] and methods["wave"]["requiresPhone"] is False
    assert methods["cash_on_delivery"]["kind"] == "cash" and methods["cash_on_delivery"]["enabled"]
    assert methods["card"]["enabled"] is False


async def test_wave_sandbox_checkout_success(client, world):
    customer = await login(client, "client@lm.bf")
    order = await _order(client, customer, [{"productId": world["mil"].id, "quantity": 1}], "wave")

    started = await client.post("/payments", headers=customer, json={"orderId": order["id"]})
    assert started.status_code == 201, started.text
    payment = started.json()
    assert payment["status"] == "awaiting_confirmation" and payment["amount"] == order["total"]
    assert payment["providerReference"].startswith("SBX-WAV-")
    assert payment["redirectUrl"].startswith(settings.API_PUBLIC_URL)
    assert payment["redirectUrl"].endswith(f"/payments/sandbox/wave/{payment['reference']}")

    page = await client.get(_path(payment["redirectUrl"]))
    assert page.status_code == 200 and "Payer" in page.text and "Annuler" in page.text

    done = await client.post(_path(payment["redirectUrl"]) + "?outcome=succeeded")
    assert done.status_code == 303
    assert done.headers["location"] == f"{settings.FRONTEND_URL}/orders/{order['id']}?payment=success"

    paid = (await client.get(f"/payments/{payment['id']}", headers=customer)).json()
    assert paid["status"] == "succeeded" and paid["completedAt"]
    final = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert final["paymentStatus"] == "paid" and final["status"] == "confirmed"
    # Vieil onglet rouvert : plus de boutons ; « Annuler » ne change rien et ne fait pas croire à un échec
    assert "Payer" not in (await client.get(_path(payment["redirectUrl"]))).text
    stale = await client.post(_path(payment["redirectUrl"]) + "?outcome=cancelled")
    assert stale.status_code == 303 and stale.headers["location"].endswith(f"/orders/{order['id']}?payment=success")
    assert (await client.get(f"/payments/{payment['id']}", headers=customer)).json()["status"] == "succeeded"


async def test_wave_sandbox_checkout_cancel_then_retry(client, world):
    customer = await login(client, "client@lm.bf")
    order = await _order(client, customer, [{"productId": world["mil"].id, "quantity": 1}], "wave")
    first = (await client.post("/payments", headers=customer, json={"orderId": order["id"]})).json()
    cancelled = await client.post(_path(first["redirectUrl"]) + "?outcome=cancelled")
    assert cancelled.headers["location"].endswith(f"/orders/{order['id']}?payment=error")
    failed = (await client.get(f"/payments/{first['id']}", headers=customer)).json()
    assert failed["status"] == "failed" and "annulé" in failed["failureReason"]
    assert (await client.get(f"/orders/{order['id']}", headers=customer)).json()["paymentStatus"] == "failed"

    # Le client peut relancer un paiement Wave
    second = (await client.post("/payments", headers=customer, json={"orderId": order["id"]})).json()
    assert second["status"] == "awaiting_confirmation" and second["id"] != first["id"]


async def test_wave_sandbox_accepts_native_webhook(client, world):
    customer = await login(client, "client@lm.bf")
    order = await _order(client, customer, [{"productId": world["mil"].id, "quantity": 1}], "wave")
    payment = (await client.post("/payments", headers=customer, json={"orderId": order["id"]})).json()
    body = json.dumps(
        {
            "type": "checkout.session.completed",
            "data": {
                "id": payment["providerReference"],
                "client_reference": payment["reference"],
                "payment_status": "succeeded",
                "transaction_id": "TWAVE-1",
            },
        }
    ).encode()
    secret = settings.WAVE_WEBHOOK_SECRET or settings.PAYMENT_WEBHOOK_SECRET
    forged = await client.post("/payments/webhooks/wave", content=body, headers={"Wave-Signature": "t=1,v1=x"})
    assert forged.status_code == 401
    ok = await client.post(
        "/payments/webhooks/wave", content=body, headers={"Wave-Signature": sign_wave_webhook(secret, body)}
    )
    assert ok.status_code == 200
    paid = (await client.get(f"/payments/{payment['id']}", headers=customer)).json()
    assert paid["status"] == "succeeded" and paid["providerReference"] == "TWAVE-1"


async def test_sandbox_checkout_hidden_in_live_mode(client, world, monkeypatch):
    monkeypatch.setattr(settings, "PAYMENT_MODE", "live")
    assert (await client.get("/payments/sandbox/wave/PAY-X")).status_code == 404
    assert (await client.post("/payments/sandbox/wave/PAY-X")).status_code == 404


async def test_unavailable_method_is_refused_before_creating_a_payment(client, world):
    customer = await login(client, "client@lm.bf")
    order = await _order(client, customer, [{"productId": world["mil"].id, "quantity": 1}], "wave")
    r = await client.post("/payments", headers=customer, json={"orderId": order["id"], "method": "card"})
    assert r.status_code == 422 and r.json()["code"] == "payment_unavailable"
    assert (await client.get(f"/payments/order/{order['id']}", headers=customer)).json() == []


# --- Espèces à la livraison --------------------------------------------------------
async def test_switch_from_wave_to_cash_settles_at_delivery(client, world):
    customer = await login(client, "client@lm.bf")
    seller = await login(client, "vendeur@lm.bf")
    order = await _order(client, customer, [{"productId": world["mil"].id, "quantity": 1}], "wave")

    cod = await client.post("/payments", headers=customer, json={"orderId": order["id"], "method": "cash_on_delivery"})
    assert cod.status_code == 201 and cod.json()["status"] == "pending" and cod.json()["instructions"]
    after = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert after["paymentMethod"] == "cash_on_delivery"
    assert after["vendorOrders"][0]["cashDue"] == order["total"]

    await _advance(client, seller, order["id"], "confirmed", "shipped", "delivered")
    final = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert final["paymentStatus"] == "paid" and final["vendorOrders"][0]["cashDue"] is None
    payments = (await client.get(f"/payments/order/{order['id']}", headers=customer)).json()
    assert [(p["method"], p["status"]) for p in payments] == [("cash_on_delivery", "succeeded")]


async def test_cash_per_parcel_with_partial_cancellation(client, world):
    customer = await login(client, "client@lm.bf")
    seller, seller2 = await login(client, "vendeur@lm.bf"), await login(client, "vendeur2@lm.bf")
    admin = await login(client, "admin@lm.bf")
    order = await _order(
        client,
        customer,
        [{"productId": world["mil"].id, "quantity": 2}, {"productId": world["beurre"].id, "quantity": 1}],
        "cash_on_delivery",
    )
    subs = {s["vendorId"]: s for s in order["vendorOrders"]}
    first, second = subs[world["vendor"].id], subs[world["vendor2"].id]
    # Les frais de livraison sont à encaisser avec le premier colis
    assert first["cashDue"] == first["subtotal"] + order["shippingCost"]
    assert second["cashDue"] == second["subtotal"]

    mine = await _advance(client, seller, order["id"], "confirmed", "shipped", "delivered")
    collected = mine["vendorOrders"][0]
    assert collected["cashCollectedBy"] == "platform" and collected["cashCollectedAmount"] == first["cashDue"]
    assert collected["cashCollectedAt"] and collected["cashDue"] is None
    # Espèces chez le livreur : à remettre, pas encore reversables
    assert (await client.get("/orders/payouts/due", headers=admin)).json() == []
    pending = (await client.get("/orders/cash-remittances/pending", headers=admin)).json()
    assert [(c["vendorOrderId"], c["amount"]) for c in pending] == [(first["id"], first["cashDue"])]
    assert (await client.get("/orders/cash-remittances/pending", headers=seller)).status_code == 403
    refused = await client.post("/orders/cash-remittances", headers=admin, json={"vendorOrderIds": [second["id"]]})
    assert refused.status_code == 422 and refused.json()["code"] == "not_collected"

    remit = await client.post("/orders/cash-remittances", headers=admin, json={"vendorOrderIds": [first["id"]]})
    assert remit.json() == {"remitted": 1, "amount": first["cashDue"]}
    again = await client.post("/orders/cash-remittances", headers=admin, json={"vendorOrderIds": [first["id"]]})
    assert again.json() == {"remitted": 0, "amount": 0}
    assert (await client.get("/orders/cash-remittances/pending", headers=admin)).json() == []
    # Remise faite : ce colis est reversable ; l'autre boutique attend
    due = {d["vendorId"]: d["amount"] for d in (await client.get("/orders/payouts/due", headers=admin)).json()}
    assert due == {world["vendor"].id: first["payoutAmount"]}

    await client.patch(f"/orders/{order['id']}/status", headers=seller2, json={"status": "cancelled"})
    final = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert final["status"] == "delivered" and final["paymentStatus"] == "paid"
    payment = (await client.get(f"/payments/order/{order['id']}", headers=customer)).json()[0]
    # Montant encaissé = total moins le colis annulé
    assert payment["amount"] == order["total"] - second["subtotal"] == first["cashDue"]


async def test_shipping_fee_goes_with_first_parcel_delivered(client, world):
    """Colis B livré en premier, puis colis A (porteur prévu des frais) annulé : frais encaissés quand même."""
    customer = await login(client, "client@lm.bf")
    seller, seller2 = await login(client, "vendeur@lm.bf"), await login(client, "vendeur2@lm.bf")
    order = await _order(
        client,
        customer,
        [{"productId": world["mil"].id, "quantity": 2}, {"productId": world["beurre"].id, "quantity": 1}],
        "cash_on_delivery",
    )
    subs = {s["vendorId"]: s for s in order["vendorOrders"]}
    a, b = subs[world["vendor"].id], subs[world["vendor2"].id]
    assert order["shippingCost"] > 0

    # B avance : c'est lui qui affiche les frais, comme colis le plus avancé
    view = await _advance(client, seller2, order["id"], "confirmed", "shipped")
    assert view["vendorOrders"][0]["cashDue"] == b["subtotal"] + order["shippingCost"]
    delivered = await _advance(client, seller2, order["id"], "delivered")
    assert delivered["vendorOrders"][0]["cashCollectedAmount"] == b["subtotal"] + order["shippingCost"]
    after = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert {s["vendorId"]: s["cashDue"] for s in after["vendorOrders"]}[world["vendor"].id] == a["subtotal"]

    await client.patch(f"/orders/{order['id']}/status", headers=seller, json={"status": "cancelled"})
    payment = (await client.get(f"/payments/order/{order['id']}", headers=customer)).json()[0]
    assert payment["status"] == "succeeded" and payment["amount"] == b["subtotal"] + order["shippingCost"]
