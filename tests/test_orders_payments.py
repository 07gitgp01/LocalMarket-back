from tests.conftest import ADDRESS, login


async def _place(client, headers, items, method="orange_money", delivery="standard"):
    return await client.post(
        "/orders",
        headers=headers,
        json={
            "items": items,
            "shippingAddress": ADDRESS,
            "paymentMethod": method,
            "deliveryMethod": delivery,
        },
    )


async def test_order_is_priced_server_side_and_reserves_stock(client, world):
    customer = await login(client, "client@lm.bf")
    await client.post("/cart/items", headers=customer, json={"productId": world["mil"].id, "quantity": 2})
    await client.post("/cart/items", headers=customer, json={"productId": world["beurre"].id, "quantity": 1})

    r = await _place(
        client,
        customer,
        [
            {"productId": world["mil"].id, "quantity": 3, "price": 1},  # le prix client est ignoré
            {"productId": world["beurre"].id, "quantity": 1},
        ],
    )
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["subtotal"] == 3 * 1000 + 3000
    assert order["shippingCost"] == 500  # frais de la région Centre
    assert order["total"] == 6500
    assert order["status"] == "pending" and order["paymentStatus"] == "pending"
    assert order["orderNumber"].startswith("LM-")
    assert order["history"][0]["status"] == "pending"

    product = (await client.get(f"/products/{world['mil'].id}")).json()
    assert product["stock"] == 7 and product["soldCount"] == 3
    cart = (await client.get("/cart", headers=customer)).json()
    assert cart["items"] == []  # le panier est vidé des articles commandés


async def test_free_shipping_and_express(client, world):
    customer = await login(client, "client@lm.bf")
    big = (await _place(client, customer, [{"productId": world["riz"].id, "quantity": 2}])).json()
    assert big["shippingCost"] == 0  # au-delà du seuil de livraison offerte
    express = (
        await _place(client, customer, [{"productId": world["mil"].id, "quantity": 1}], delivery="express")
    ).json()
    assert express["shippingCost"] == 500 + 1500


async def test_insufficient_stock_is_rejected_atomically(client, world):
    customer = await login(client, "client@lm.bf")
    r = await _place(
        client,
        customer,
        [
            {"productId": world["mil"].id, "quantity": 2},
            {"productId": world["riz"].id, "quantity": 99},
        ],
    )
    assert r.status_code == 422 and r.json()["code"] == "stock_error"
    assert r.json()["details"][0]["productId"] == world["riz"].id
    # Rien n'a été décrémenté
    assert (await client.get(f"/products/{world['mil'].id}")).json()["stock"] == 10


async def test_order_access_control(client, world):
    customer = await login(client, "client@lm.bf")
    order = (
        await _place(
            client,
            customer,
            [
                {"productId": world["mil"].id, "quantity": 1},
                {"productId": world["beurre"].id, "quantity": 2},
            ],
        )
    ).json()

    intruder = await login(client, "autre@lm.bf")
    assert (await client.get(f"/orders/{order['id']}", headers=intruder)).status_code == 404
    assert (await client.get("/orders", headers=intruder)).json()["total"] == 0

    # Chaque vendeur ne voit que ses lignes
    seller2 = await login(client, "vendeur2@lm.bf")
    vendor_view = (await client.get("/orders/vendor", headers=seller2)).json()["items"][0]
    assert [i["name"] for i in vendor_view["items"]] == ["Beurre de karité"]
    assert vendor_view["vendorSubtotal"] == 6000
    assert vendor_view["customer"]["firstName"] == "Issa"

    admin = await login(client, "admin@lm.bf")
    assert (await client.get("/orders", headers=admin)).json()["total"] == 1


async def test_status_machine_and_permissions(client, world):
    customer = await login(client, "client@lm.bf")
    order = (
        await _place(client, customer, [{"productId": world["mil"].id, "quantity": 2}], method="cash_on_delivery")
    ).json()
    oid = order["id"]
    seller = await login(client, "vendeur@lm.bf")
    seller2 = await login(client, "vendeur2@lm.bf")

    assert (
        await client.patch(f"/orders/{oid}/status", headers=customer, json={"status": "shipped"})
    ).status_code == 403
    assert (
        await client.patch(f"/orders/{oid}/status", headers=seller2, json={"status": "confirmed"})
    ).status_code == 403
    bad = await client.patch(f"/orders/{oid}/status", headers=seller, json={"status": "delivered"})
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_transition"
    refund = await client.patch(f"/orders/{oid}/status", headers=seller, json={"status": "refunded"})
    assert refund.status_code == 403

    for status in ("confirmed", "processing", "shipped", "delivered"):
        r = await client.patch(f"/orders/{oid}/status", headers=seller, json={"status": status})
        assert r.status_code == 200, r.text
        assert r.json()["vendorSubtotal"] == 2000
    final = (await client.get(f"/orders/{oid}", headers=customer)).json()
    assert final["status"] == "delivered" and final["deliveryDate"]
    # Paiement à la livraison : encaissé à la remise du colis
    assert final["paymentStatus"] == "paid"
    assert [h["status"] for h in final["history"]] == ["pending", "confirmed", "processing", "shipped", "delivered"]
    types = {n["type"] for n in (await client.get("/notifications", headers=customer)).json()["items"]}
    assert {"order_placed", "order_shipped", "order_delivered", "payment_succeeded"} <= types


async def test_customer_cancel_restores_stock(client, world):
    customer = await login(client, "client@lm.bf")
    order = (await _place(client, customer, [{"productId": world["mil"].id, "quantity": 4}])).json()
    r = await client.post(f"/orders/{order['id']}/cancel", headers=customer, json={"reason": "Erreur"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert (await client.get(f"/products/{world['mil'].id}")).json()["stock"] == 10
    again = await client.post(f"/orders/{order['id']}/cancel", headers=customer, json={})
    assert again.status_code == 422


async def test_orange_money_otp_flow(client, world):
    customer = await login(client, "client@lm.bf")
    order = (await _place(client, customer, [{"productId": world["mil"].id, "quantity": 1}])).json()

    methods = {m["code"]: m for m in (await client.get("/payments/methods")).json()}
    assert methods["orange_money"]["requiresOtp"] and not methods["card"]["enabled"]

    p = await client.post(
        "/payments", headers=customer, json={"orderId": order["id"], "phoneNumber": "+226 70 12 34 56"}
    )
    assert p.status_code == 201, p.text
    payment = p.json()
    assert payment["status"] == "awaiting_confirmation" and payment["requiresOtp"]
    assert "*144*4*6*1500#" in payment["instructions"]
    assert payment["amount"] == order["total"]

    wrong = await client.post(f"/payments/{payment['id']}/confirm", headers=customer, json={"otp": "000000"})
    assert wrong.json()["status"] == "failed"
    assert (await client.get(f"/orders/{order['id']}", headers=customer)).json()["paymentStatus"] == "failed"

    retry = (
        await client.post(
            "/payments", headers=customer, json={"orderId": order["id"], "phoneNumber": "+226 70 12 34 56"}
        )
    ).json()
    ok = await client.post(f"/payments/{retry['id']}/confirm", headers=customer, json={"otp": "123456"})
    assert ok.json()["status"] == "succeeded"

    paid = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert paid["paymentStatus"] == "paid" and paid["status"] == "confirmed" and paid["transactionId"]
    dup = await client.post("/payments", headers=customer, json={"orderId": order["id"], "phoneNumber": "+22670123456"})
    assert dup.status_code == 422 and dup.json()["code"] == "already_paid"
    assert len((await client.get(f"/payments/order/{order['id']}", headers=customer)).json()) == 2


async def test_payment_failure_and_ownership(client, world):
    customer = await login(client, "client@lm.bf")
    order = (await _place(client, customer, [{"productId": world["mil"].id, "quantity": 1}], method="wave")).json()
    intruder = await login(client, "autre@lm.bf")
    assert (
        await client.post(
            "/payments", headers=intruder, json={"orderId": order["id"], "phoneNumber": "+226 70 00 11 22"}
        )
    ).status_code == 404
    poor = await client.post(
        "/payments", headers=customer, json={"orderId": order["id"], "phoneNumber": "+226 70 00 0000"}
    )
    assert poor.json()["status"] == "failed" and "insuffisant" in poor.json()["failureReason"]
    missing_phone = await client.post(
        "/payments", headers=customer, json={"orderId": order["id"], "method": "moov_money"}
    )
    assert missing_phone.status_code == 422


async def test_webhook_requires_valid_signature(client, world):
    import hashlib
    import hmac
    import json

    customer = await login(client, "client@lm.bf")
    order = (await _place(client, customer, [{"productId": world["mil"].id, "quantity": 1}], method="wave")).json()
    payment = (
        await client.post(
            "/payments", headers=customer, json={"orderId": order["id"], "phoneNumber": "+226 70 12 34 56"}
        )
    ).json()
    body = json.dumps({"reference": payment["reference"], "status": "succeeded", "providerReference": "WAVE-42"})

    forged = await client.post("/payments/webhooks/wave", content=body, headers={"X-Signature": "abc"})
    assert forged.status_code == 401
    signature = hmac.new(b"dev-webhook-secret", body.encode(), hashlib.sha256).hexdigest()
    r = await client.post("/payments/webhooks/wave", content=body, headers={"X-Signature": signature})
    assert r.status_code == 200
    assert (await client.get(f"/orders/{order['id']}", headers=customer)).json()["transactionId"] == "WAVE-42"
    # Idempotent
    assert (
        await client.post("/payments/webhooks/wave", content=body, headers={"X-Signature": signature})
    ).status_code == 200


async def test_reviews_verified_purchase_and_rating(client, world):
    customer = await login(client, "client@lm.bf")
    other = await login(client, "autre@lm.bf")
    order = (
        await _place(client, customer, [{"productId": world["mil"].id, "quantity": 1}], method="cash_on_delivery")
    ).json()
    admin = await login(client, "admin@lm.bf")
    for status in ("confirmed", "shipped", "delivered"):
        await client.patch(f"/orders/{order['id']}/status", headers=admin, json={"status": status})

    r1 = await client.post(
        f"/products/{world['mil'].id}/reviews",
        headers=customer,
        json={"rating": 5, "title": "Top", "comment": "Très bon mil"},
    )
    assert r1.status_code == 201 and r1.json()["verified"] is True
    assert r1.json()["user"]["lastName"] == "K."
    assert r1.json()["productName"] == "Mil rouge"
    r2 = await client.post(
        f"/products/{world['mil'].id}/reviews", headers=other, json={"rating": 2, "comment": "Bof bof"}
    )
    assert r2.json()["verified"] is False
    dup = await client.post(
        f"/products/{world['mil'].id}/reviews", headers=customer, json={"rating": 1, "comment": "xxx"}
    )
    assert dup.status_code == 409

    product = (await client.get(f"/products/{world['mil'].id}")).json()
    assert product["rating"] == 3.5 and product["reviewCount"] == 2
    vendor = (await client.get(f"/vendors/{world['vendor'].id}")).json()
    assert vendor["rating"] == 3.5
    page = (await client.get(f"/products/{world['mil'].id}/reviews?sort=rating_desc")).json()
    assert [r["rating"] for r in page["items"]] == [5, 2]


async def test_cart_and_wishlist(client, world):
    customer = await login(client, "client@lm.bf")
    cart = (
        await client.post("/cart/items", headers=customer, json={"productId": world["mil"].id, "quantity": 2})
    ).json()
    cart = (
        await client.post("/cart/items", headers=customer, json={"productId": world["mil"].id, "quantity": 1})
    ).json()
    assert cart["totalItems"] == 3 and cart["totalAmount"] == 3000
    item_id = cart["items"][0]["id"]
    assert cart["items"][0]["product"]["name"] == "Mil rouge"

    too_much = await client.patch(f"/cart/items/{item_id}", headers=customer, json={"quantity": 50})
    assert too_much.status_code == 422 and too_much.json()["code"] == "stock_error"

    other = await login(client, "autre@lm.bf")
    assert (await client.delete(f"/cart/items/{item_id}", headers=other)).status_code == 404
    assert (await client.get("/cart", headers=other)).json()["items"] == []

    merged = (
        await client.post(
            "/cart/merge",
            headers=customer,
            json={
                "items": [
                    {"productId": world["beurre"].id, "quantity": 2},
                    {"productId": 99999, "quantity": 1},
                ]
            },
        )
    ).json()
    assert merged["totalItems"] == 5

    await client.post("/wishlist", headers=customer, json={"productId": world["riz"].id})
    await client.post("/wishlist", headers=customer, json={"productId": world["riz"].id})  # idempotent
    wishlist = (await client.get("/wishlist", headers=customer)).json()
    assert len(wishlist) == 1 and wishlist[0]["product"]["name"] == "Riz local"
    await client.delete(f"/wishlist/{world['riz'].id}", headers=customer)
    assert (await client.get("/wishlist", headers=customer)).json() == []


async def test_dashboards(client, world):
    customer = await login(client, "client@lm.bf")
    order = (
        await _place(
            client,
            customer,
            [
                {"productId": world["mil"].id, "quantity": 2},
                {"productId": world["beurre"].id, "quantity": 1},
            ],
            method="cash_on_delivery",
        )
    ).json()
    admin = await login(client, "admin@lm.bf")
    await client.patch(f"/orders/{order['id']}/status", headers=admin, json={"status": "confirmed"})

    stats = (await client.get("/stats/admin", headers=admin)).json()
    assert stats["totals"]["orders"] == 1 and stats["totals"]["revenue"] == order["total"]
    assert stats["topVendors"][0]["shopName"] in {"Coop Wend Panga", "Karité d'Or"}

    seller = await login(client, "vendeur@lm.bf")
    mine = (await client.get("/stats/vendor", headers=seller)).json()
    assert mine["orders"]["revenue"] == 2000 and mine["orders"]["unitsSold"] == 2  # pas les lignes du voisin
    assert (await client.get("/stats/admin", headers=seller)).status_code == 403

    public = (await client.get("/stats/public")).json()
    assert public == {"products": 3, "vendors": 2, "regions": 1, "customers": 2}
    regions = (await client.get("/stats/regions")).json()
    assert regions[0]["vendorCount"] == 2 and regions[0]["orderCount"] == 1
