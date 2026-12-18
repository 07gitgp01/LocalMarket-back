"""Sous-commandes par boutique et reversements."""

from tests.conftest import ADDRESS, login


async def _multi_vendor_order(client, world, headers, method="cash_on_delivery"):
    r = await client.post(
        "/orders",
        headers=headers,
        json={
            "items": [{"productId": world["mil"].id, "quantity": 2}, {"productId": world["beurre"].id, "quantity": 1}],
            "shippingAddress": ADDRESS,
            "paymentMethod": method,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _advance(client, headers, order_id, *statuses):
    for status in statuses:
        r = await client.patch(f"/orders/{order_id}/status", headers=headers, json={"status": status})
        assert r.status_code == 200, r.text
    return r.json()


async def test_order_is_split_per_vendor_with_commission(client, world):
    customer = await login(client, "client@lm.bf")
    order = await _multi_vendor_order(client, world, customer)
    subs = {s["vendorId"]: s for s in order["vendorOrders"]}
    assert set(subs) == {world["vendor"].id, world["vendor2"].id}
    mil = subs[world["vendor"].id]
    assert mil["subtotal"] == 2000 and mil["commissionAmount"] == 160 and mil["payoutAmount"] == 1840
    assert mil["shopName"] == "Coop Wend Panga" and mil["number"].startswith(order["orderNumber"])
    assert all(i["vendorOrderId"] for i in order["items"])


async def test_each_vendor_progresses_independently(client, world):
    customer = await login(client, "client@lm.bf")
    order = await _multi_vendor_order(client, world, customer)
    seller, seller2 = await login(client, "vendeur@lm.bf"), await login(client, "vendeur2@lm.bf")

    mine = await _advance(client, seller, order["id"], "confirmed", "processing", "shipped")
    assert mine["status"] == "shipped"  # vue vendeur = statut de SA sous-commande
    assert [v["vendorId"] for v in mine["vendorOrders"]] == [world["vendor"].id]

    parent = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert parent["status"] == "pending"  # l'autre boutique n'a pas encore confirmé
    by_vendor = {s["vendorId"]: s["status"] for s in parent["vendorOrders"]}
    assert by_vendor == {world["vendor"].id: "shipped", world["vendor2"].id: "pending"}
    notifs = (await client.get("/notifications", headers=customer)).json()["items"]
    assert any(n["type"] == "parcel_shipped" and "Coop Wend Panga" in n["message"] for n in notifs)

    # Filtre vendeur sur le statut de sa sous-commande
    assert (await client.get("/orders/vendor?status=shipped", headers=seller)).json()["total"] == 1
    assert (await client.get("/orders/vendor?status=shipped", headers=seller2)).json()["total"] == 0

    await _advance(client, seller2, order["id"], "confirmed", "shipped")
    await _advance(client, seller, order["id"], "delivered")
    assert (await client.get(f"/orders/{order['id']}", headers=customer)).json()["status"] == "shipped"
    await _advance(client, seller2, order["id"], "delivered")
    final = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert final["status"] == "delivered" and final["paymentStatus"] == "paid"  # paiement à la livraison encaissé


async def test_vendor_cancels_its_part_after_payment(client, world):
    customer = await login(client, "client@lm.bf")
    order = await _multi_vendor_order(client, world, customer, method="orange_money")
    payment = (
        await client.post(
            "/payments", headers=customer, json={"orderId": order["id"], "phoneNumber": "+226 70 12 34 56"}
        )
    ).json()
    await client.post(f"/payments/{payment['id']}/confirm", headers=customer, json={"otp": "123456"})

    seller2 = await login(client, "vendeur2@lm.bf")
    r = await client.patch(
        f"/orders/{order['id']}/status", headers=seller2, json={"status": "cancelled", "note": "Rupture de stock"}
    )
    assert r.status_code == 200 and r.json()["status"] == "cancelled"

    parent = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert parent["status"] == "confirmed"  # la part de l'autre boutique continue
    assert parent["refundDue"] == 3000
    assert (await client.get(f"/products/{world['beurre'].id}")).json()["stock"] == 50  # stock restitué
    assert (await client.get(f"/products/{world['mil'].id}")).json()["stock"] == 8  # l'autre part reste réservée

    admin = await login(client, "admin@lm.bf")
    assert any(n["type"] == "refund_due" for n in (await client.get("/notifications", headers=admin)).json()["items"])
    customer_notifs = (await client.get("/notifications", headers=customer)).json()["items"]
    assert any(n["type"] == "parcel_cancelled" for n in customer_notifs)

    # Un vendeur ne peut pas annuler une sous-commande expédiée, ni toucher celle d'un autre
    seller = await login(client, "vendeur@lm.bf")
    await _advance(client, seller, order["id"], "shipped")
    late = await client.patch(f"/orders/{order['id']}/status", headers=seller, json={"status": "cancelled"})
    assert late.status_code == 422 and late.json()["code"] == "invalid_transition"


async def test_all_parts_cancelled_cancels_the_order(client, world):
    customer = await login(client, "client@lm.bf")
    order = await _multi_vendor_order(client, world, customer)
    for email in ("vendeur@lm.bf", "vendeur2@lm.bf"):
        await _advance(client, await login(client, email), order["id"], "cancelled")
    assert (await client.get(f"/orders/{order['id']}", headers=customer)).json()["status"] == "cancelled"


async def test_admin_moves_every_part_and_customer_cancel_covers_all(client, world):
    customer = await login(client, "client@lm.bf")
    admin = await login(client, "admin@lm.bf")
    order = await _multi_vendor_order(client, world, customer)
    out = await _advance(client, admin, order["id"], "confirmed")
    assert {s["status"] for s in out["vendorOrders"]} == {"confirmed"} and out["status"] == "confirmed"

    other = await _multi_vendor_order(client, world, customer)
    cancelled = await client.post(f"/orders/{other['id']}/cancel", headers=customer, json={"reason": "Doublon"})
    assert cancelled.json()["status"] == "cancelled"
    assert {s["status"] for s in cancelled.json()["vendorOrders"]} == {"cancelled"}


async def test_review_is_verified_when_own_parcel_is_delivered(client, world):
    customer = await login(client, "client@lm.bf")
    order = await _multi_vendor_order(client, world, customer)
    await _advance(client, await login(client, "vendeur@lm.bf"), order["id"], "confirmed", "shipped", "delivered")
    review = await client.post(
        f"/products/{world['mil'].id}/reviews",
        headers=customer,
        json={"rating": 5, "comment": "Reçu en premier, parfait"},
    )
    assert review.json()["verified"] is True


async def test_earnings_and_payouts(client, world):
    customer = await login(client, "client@lm.bf")
    admin = await login(client, "admin@lm.bf")
    seller, seller2 = await login(client, "vendeur@lm.bf"), await login(client, "vendeur2@lm.bf")
    order = await _multi_vendor_order(client, world, customer)

    earnings = (await client.get("/orders/vendor/earnings", headers=seller)).json()
    assert earnings["pending"] == 1840 and earnings["available"] == 0 and earnings["commissionRate"] == 0.08

    mine = await _advance(client, seller, order["id"], "confirmed", "shipped", "delivered")
    # Espèces encore chez le livreur : rien n'est reversable tant qu'elles ne sont pas rendues
    assert (await client.get("/orders/vendor/earnings", headers=seller)).json()["available"] == 0
    await client.post(
        "/orders/cash-remittances", headers=admin, json={"vendorOrderIds": [mine["vendorOrders"][0]["id"]]}
    )
    # Remise de caisse faite pour CE colis : reversable sans attendre les autres colis de la commande
    assert (await client.get("/orders/vendor/earnings", headers=seller)).json()["available"] == 1840
    assert (await client.get(f"/orders/{order['id']}", headers=customer)).json()["paymentStatus"] == "pending"
    theirs = await _advance(client, seller2, order["id"], "confirmed", "shipped", "delivered")
    await client.post(
        "/orders/cash-remittances", headers=admin, json={"vendorOrderIds": [theirs["vendorOrders"][0]["id"]]}
    )

    earnings = (await client.get("/orders/vendor/earnings", headers=seller)).json()
    assert earnings["available"] == 1840 and earnings["availableOrders"] == 1 and earnings["pending"] == 0
    due = (await client.get("/orders/payouts/due", headers=admin)).json()
    assert {d["vendorId"]: d["amount"] for d in due} == {world["vendor"].id: 1840, world["vendor2"].id: 2760}
    assert (await client.get("/orders/payouts/due", headers=seller)).status_code == 403

    payout = await client.post(
        "/orders/payouts", headers=admin, json={"vendorId": world["vendor"].id, "note": "Orange Money 70 00 00 00"}
    )
    assert payout.status_code == 201 and payout.json()["amount"] == 1840
    again = await client.post("/orders/payouts", headers=admin, json={"vendorId": world["vendor"].id})
    assert again.status_code == 422 and again.json()["code"] == "nothing_to_pay"
    assert (
        await client.post("/orders/payouts", headers=seller, json={"vendorId": world["vendor"].id})
    ).status_code == 403

    after = (await client.get("/orders/vendor/earnings", headers=seller)).json()
    assert after["available"] == 0 and after["paidOut"] == 1840
    mine = (await client.get("/orders/payouts", headers=seller)).json()
    assert mine["total"] == 1 and mine["items"][0]["shopName"] == "Coop Wend Panga"
    # Un vendeur ne voit pas les reversements des autres, même en filtrant
    assert (await client.get(f"/orders/payouts?vendorId={world['vendor'].id}", headers=seller2)).json()["total"] == 0
    notifs = (await client.get("/notifications", headers=seller)).json()["items"]
    assert any(n["type"] == "payout" for n in notifs)

    stats = (await client.get("/stats/vendor", headers=seller)).json()
    assert stats["orders"]["revenue"] == 2000 and stats["orders"]["byStatus"] == {"delivered": 1}
