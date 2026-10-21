from tests.conftest import PASSWORD, login

NEW_USER = {
    "email": "Nouveau@Exemple.bf",
    "password": "MotDePasse1!",
    "firstName": "Aminata",
    "lastName": "Ouédraogo",
    "phone": "+226 76 00 00 01",
}


async def test_register_login_me_refresh(client):
    r = await client.post("/auth/register", json=NEW_USER)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["user"]["email"] == "nouveau@exemple.bf"
    assert body["user"]["role"] == "customer"
    assert "passwordHash" not in body["user"]
    assert body["tokenType"] == "bearer" and body["expiresIn"] > 0

    headers = await login(client, "nouveau@exemple.bf", "MotDePasse1!")
    me = await client.get("/auth/me", headers=headers)
    assert me.status_code == 200 and me.json()["firstName"] == "Aminata"

    refreshed = await client.post("/auth/refresh", json={"refreshToken": body["refreshToken"]})
    assert refreshed.status_code == 200 and refreshed.json()["accessToken"]


async def test_register_rejects_duplicates_and_admin_role(client):
    assert (await client.post("/auth/register", json=NEW_USER)).status_code == 201
    dup = await client.post("/auth/register", json=NEW_USER)
    assert dup.status_code == 409 and dup.json()["code"] == "email_taken"

    escalation = await client.post("/auth/register", json={**NEW_USER, "email": "x@y.bf", "role": "admin"})
    assert escalation.status_code == 422
    assert escalation.json()["code"] == "validation_error"


async def test_register_validation(client):
    r = await client.post("/auth/register", json={**NEW_USER, "password": "court", "phone": "abc"})
    assert r.status_code == 422
    fields = {d["field"] for d in r.json()["details"]}
    assert {"password", "phone"} <= fields


async def test_wrong_password_and_refresh_token_misuse(client, world):
    r = await client.post("/auth/login", json={"email": "client@lm.bf", "password": "mauvais"})
    assert r.status_code == 401 and r.json()["code"] == "invalid_credentials"

    tokens = (await client.post("/auth/login", json={"email": "client@lm.bf", "password": PASSWORD})).json()
    # Un refresh token ne doit pas ouvrir l'API, et l'inverse.
    assert (
        await client.get("/auth/me", headers={"Authorization": f"Bearer {tokens['refreshToken']}"})
    ).status_code == 401
    assert (await client.post("/auth/refresh", json={"refreshToken": tokens["accessToken"]})).status_code == 401


async def test_suspended_account_cannot_login(client, world, session):
    world["customer"].status = "suspended"
    session.add(world["customer"])
    await session.commit()
    r = await client.post("/auth/login", json={"email": "client@lm.bf", "password": PASSWORD})
    assert r.status_code == 403 and r.json()["code"] == "account_disabled"


async def test_protected_routes_require_auth_and_roles(client, world):
    assert (await client.get("/auth/me")).status_code == 401
    assert (await client.get("/auth/me", headers={"Authorization": "Bearer forged"})).status_code == 401
    customer = await login(client, "client@lm.bf")
    assert (await client.get("/users", headers=customer)).status_code == 403
    admin = await login(client, "admin@lm.bf")
    users = await client.get("/users?role=customer", headers=admin)
    assert users.status_code == 200 and users.json()["total"] == 2


async def test_profile_and_addresses(client, world):
    headers = await login(client, "client@lm.bf")
    r = await client.patch("/users/me", json={"firstName": "Ibrahim", "role": "admin"}, headers=headers)
    assert r.status_code == 200
    assert r.json()["firstName"] == "Ibrahim" and r.json()["role"] == "customer"  # role ignoré

    a1 = await client.post(
        "/users/me/addresses",
        headers=headers,
        json={"label": "Maison", "street": "Secteur 4", "city": "Ouaga", "region": "Centre"},
    )
    a2 = await client.post(
        "/users/me/addresses",
        headers=headers,
        json={"label": "Bureau", "street": "Koulouba", "city": "Ouaga", "region": "Centre", "isDefault": True},
    )
    assert a1.json()["isDefault"] is True and a2.json()["isDefault"] is True
    addresses = (await client.get("/users/me/addresses", headers=headers)).json()
    assert [a["isDefault"] for a in addresses] == [False, True]
    assert (await client.get("/auth/me", headers=headers)).json()["address"]["label"] == "Bureau"

    await client.delete(f"/users/me/addresses/{a2.json()['id']}", headers=headers)
    addresses = (await client.get("/users/me/addresses", headers=headers)).json()
    assert len(addresses) == 1 and addresses[0]["isDefault"] is True


async def test_change_password(client, world):
    headers = await login(client, "client@lm.bf")
    bad = await client.post(
        "/auth/change-password", headers=headers, json={"currentPassword": "faux", "newPassword": "NouveauMdp1!"}
    )
    assert bad.status_code == 401
    ok = await client.post(
        "/auth/change-password", headers=headers, json={"currentPassword": PASSWORD, "newPassword": "NouveauMdp1!"}
    )
    assert ok.status_code == 200
    await login(client, "client@lm.bf", "NouveauMdp1!")


async def test_forgot_password_does_not_leak_accounts(client, world):
    known = await client.post("/auth/forgot-password", json={"email": "client@lm.bf"})
    unknown = await client.post("/auth/forgot-password", json={"email": "inconnu@lm.bf"})
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
