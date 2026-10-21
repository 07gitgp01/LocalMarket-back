import re

from app.core.config import settings
from app.modules.notifications import channels
from tests.conftest import PASSWORD, login


async def _tokens(client, email="client@lm.bf", password=PASSWORD):
    r = await client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


async def test_refresh_rotation_and_reuse_detection(client, world):
    first = await _tokens(client)
    rotated = await client.post("/auth/refresh", json={"refreshToken": first["refreshToken"]})
    assert rotated.status_code == 200
    second = rotated.json()
    assert second["refreshToken"] != first["refreshToken"]

    # Rejeu de l'ancien jeton (vol présumé) : refusé ET toute la famille est révoquée
    replay = await client.post("/auth/refresh", json={"refreshToken": first["refreshToken"]})
    assert replay.status_code == 401 and replay.json()["code"] == "token_reused"
    assert (await client.post("/auth/refresh", json={"refreshToken": second["refreshToken"]})).status_code == 401


async def test_logout_revokes_only_current_session(client, world):
    phone = await _tokens(client)
    laptop = await _tokens(client)
    assert (await client.post("/auth/logout", json={"refreshToken": phone["refreshToken"]})).status_code == 200
    assert (await client.post("/auth/refresh", json={"refreshToken": phone["refreshToken"]})).status_code == 401
    assert (await client.post("/auth/refresh", json={"refreshToken": laptop["refreshToken"]})).status_code == 200
    # Idempotent et muet sur un jeton invalide
    assert (await client.post("/auth/logout", json={"refreshToken": "n'importe quoi"})).status_code == 200


async def test_logout_all_and_password_change_close_other_sessions(client, world):
    other_device = await _tokens(client)
    current = await _tokens(client)
    headers = {"Authorization": f"Bearer {current['accessToken']}"}
    r = await client.post(
        "/auth/change-password", headers=headers, json={"currentPassword": PASSWORD, "newPassword": "Nouveau-Mdp-2026"}
    )
    assert r.status_code == 200 and r.json()["refreshToken"]  # nouvelle session pour l'appareil courant
    assert (await client.post("/auth/refresh", json={"refreshToken": other_device["refreshToken"]})).status_code == 401
    assert (await client.post("/auth/refresh", json={"refreshToken": r.json()["refreshToken"]})).status_code == 200

    fresh = await _tokens(client, password="Nouveau-Mdp-2026")
    await client.post("/auth/logout-all", headers={"Authorization": f"Bearer {fresh['accessToken']}"})
    assert (await client.post("/auth/refresh", json={"refreshToken": fresh["refreshToken"]})).status_code == 401


async def test_password_reset_flow(client, world, monkeypatch):
    sent = []

    async def capture(to, subject, body):
        sent.append((to, body))

    monkeypatch.setattr(channels.email_channel, "send", capture)
    await client.post("/auth/forgot-password", json={"email": "client@lm.bf"})
    to, body = next(m for m in sent if "mot de passe" in m[1])
    assert to == "client@lm.bf"
    token = re.search(r"token=([\w.-]+)", body).group(1)

    # Le jeton de reset n'ouvre pas l'API
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})).status_code == 401

    ok = await client.post("/auth/reset-password", json={"token": token, "newPassword": "Reinit-2026!"})
    assert ok.status_code == 200
    await login(client, "client@lm.bf", "Reinit-2026!")
    # Lien à usage unique : invalide une fois le mot de passe changé
    again = await client.post("/auth/reset-password", json={"token": token, "newPassword": "Autre-2026!"})
    assert again.status_code == 401


async def test_login_is_rate_limited(client, world, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    codes = [
        (await client.post("/auth/login", json={"email": "client@lm.bf", "password": "mauvais"})).status_code
        for _ in range(11)
    ]
    assert codes[:10] == [401] * 10
    assert codes[10] == 429
    blocked = await client.post("/auth/login", json={"email": "client@lm.bf", "password": PASSWORD})
    assert blocked.status_code == 429 and blocked.json()["code"] == "rate_limited"
    assert blocked.headers["Retry-After"] == "300"
