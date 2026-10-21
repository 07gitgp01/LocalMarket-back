from tests.conftest import login


async def test_product_listing_pagination_filters_and_vendor_embed(client, world):
    r = await client.get("/products?size=2&sort=price_asc")
    assert r.status_code == 200
    page = r.json()
    assert page["total"] == 3 and page["pages"] == 2 and len(page["items"]) == 2
    assert [p["price"] for p in page["items"]] == [1000, 3000]
    assert page["items"][0]["vendor"]["shopName"] == "Coop Wend Panga"

    assert (await client.get("/products?q=karit")).json()["total"] == 1
    assert (await client.get("/products?minPrice=2000&maxPrice=5000")).json()["total"] == 1
    assert (await client.get("/products?featured=true")).json()["items"][0]["name"] == "Riz local"
    assert (await client.get("/products?category=cereales")).json()["total"] == 3
    assert (await client.get("/products?category=inconnue")).json()["total"] == 0
    assert (await client.get(f"/products?vendorId={world['vendor2'].id}")).json()["total"] == 1
    assert (await client.get("/products?size=500")).status_code == 422


async def test_categories_have_live_product_counts(client, world):
    categories = (await client.get("/categories")).json()
    assert categories[0]["productCount"] == 3 and categories[0]["order"] == 1


async def test_vendor_manages_own_products_only(client, world):
    seller = await login(client, "vendeur@lm.bf")
    created = await client.post(
        "/products",
        headers=seller,
        json={
            "name": "Sésame blanc",
            "price": 1500,
            "stock": 20,
            "unit": "kg",
            "category": "Céréales",
            "featured": True,
        },
    )
    assert created.status_code == 201, created.text
    product = created.json()
    assert product["vendorId"] == world["vendor"].id and product["slug"] == "sesame-blanc"
    assert product["category"] == "Céréales"

    # Le vendeur ne peut pas se mettre en avant tout seul
    upd = await client.patch(f"/products/{product['id']}", headers=seller, json={"price": 1800, "featured": True})
    assert upd.json()["price"] == 1800

    other = await login(client, "vendeur2@lm.bf")
    assert (await client.patch(f"/products/{product['id']}", headers=other, json={"price": 1})).status_code == 403
    assert (await client.delete(f"/products/{product['id']}", headers=other)).status_code == 403

    customer = await login(client, "client@lm.bf")
    assert (await client.post("/products", headers=customer, json={"name": "X", "price": 1})).status_code == 403

    mine = (await client.get("/products/mine", headers=seller)).json()
    assert mine["total"] == 3
    assert (await client.delete(f"/products/{product['id']}", headers=seller)).status_code == 204


async def test_product_validation(client, world):
    seller = await login(client, "vendeur@lm.bf")
    r = await client.post(
        "/products", headers=seller, json={"name": "X", "price": -5, "minOrder": 5, "maxOrder": 2, "unit": "tonne"}
    )
    assert r.status_code == 422
    fields = {d["field"] for d in r.json()["details"]}
    assert {"name", "price", "unit"} <= fields


async def test_vendor_signup_creates_pending_shop_until_approved(client, world):
    r = await client.post(
        "/auth/register",
        json={
            "email": "boutique@lm.bf",
            "password": "MotDePasse1!",
            "firstName": "Rasmané",
            "lastName": "Sawadogo",
            "phone": "+226 70 55 55 55",
            "role": "vendor",
            "shopName": "Miel du Nahouri",
            "taxId": "IFU-00012",
        },
    )
    assert r.status_code == 201
    headers = {"Authorization": f"Bearer {r.json()['accessToken']}"}
    shop = (await client.get("/vendors/me", headers=headers)).json()
    assert shop["status"] == "pending" and shop["taxId"] == "IFU-00012"

    # Invisible publiquement tant qu'elle n'est pas validée
    public = (await client.get("/vendors?q=nahouri")).json()
    assert public["total"] == 0
    assert (await client.get(f"/vendors/{shop['id']}")).status_code == 404

    admin = await login(client, "admin@lm.bf")
    pending = (await client.get("/vendors?status=pending", headers=admin)).json()
    assert [v["shopName"] for v in pending["items"]] == ["Miel du Nahouri"]
    notifications = (await client.get("/notifications", headers=admin)).json()
    assert notifications["items"][0]["type"] == "vendor_application"

    approved = await client.post(f"/vendors/{shop['id']}/approve", headers=admin)
    assert approved.json()["status"] == "active" and approved.json()["verified"] is True
    assert (await client.get("/vendors?q=nahouri")).json()["total"] == 1
    vendor_notifs = (await client.get("/notifications", headers=headers)).json()
    assert any(n["type"] == "vendor_approved" for n in vendor_notifs["items"])


async def test_suspending_vendor_hides_its_products(client, world):
    admin = await login(client, "admin@lm.bf")
    r = await client.post(f"/vendors/{world['vendor'].id}/suspend", headers=admin, json={"reason": "Contrôle qualité"})
    assert r.status_code == 200 and r.json()["status"] == "suspended"
    assert (await client.get("/products")).json()["total"] == 1
    assert (await client.get(f"/products/{world['mil'].id}")).status_code == 404

    await client.post(f"/vendors/{world['vendor'].id}/reactivate", headers=admin)
    assert (await client.get("/products")).json()["total"] == 3


async def test_vendor_transitions_are_guarded(client, world):
    admin = await login(client, "admin@lm.bf")
    r = await client.post(f"/vendors/{world['vendor'].id}/reject", headers=admin, json={"reason": "Doublon"})
    assert r.status_code == 422 and r.json()["code"] == "business_rule"
    seller = await login(client, "vendeur@lm.bf")
    assert (await client.post(f"/vendors/{world['vendor'].id}/approve", headers=seller)).status_code == 403
    assert (
        await client.patch(f"/vendors/{world['vendor2'].id}", headers=seller, json={"description": "pirate"})
    ).status_code == 403
    ok = await client.patch(
        f"/vendors/{world['vendor'].id}",
        headers=seller,
        json={
            "description": "Céréales bio",
            "regionId": world["region"].id,
            "location": {"street": "Secteur 10", "city": "Ouagadougou", "region": "x"},
        },
    )
    assert ok.status_code == 200 and ok.json()["location"]["region"] == "Centre"


async def test_regions_are_public_and_admin_managed(client, world):
    regions = (await client.get("/regions")).json()
    assert regions[0]["coordinates"] == {"lat": 12.37, "lng": -1.52}
    seller = await login(client, "vendeur@lm.bf")
    payload = {"name": "Sahel", "code": "SAH", "capital": "Dori", "deliveryFee": 2500}
    assert (await client.post("/regions", headers=seller, json=payload)).status_code == 403
    admin = await login(client, "admin@lm.bf")
    assert (await client.post("/regions", headers=admin, json=payload)).status_code == 201
    assert len((await client.get("/regions")).json()) == 2  # le cache a bien été invalidé
