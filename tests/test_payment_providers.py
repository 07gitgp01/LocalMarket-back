"""Adaptateurs opérateurs testés contre des API simulées (httpx.MockTransport)."""

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.modules.payments import providers as registry
from app.modules.payments.models import Payment
from app.modules.payments.providers import MOOV, ORANGE, WAVE, ProviderError
from app.modules.payments.providers.base import local_msisdn, normalize_msisdn
from app.modules.payments.providers.moov import MoovMoneyProvider
from app.modules.payments.providers.orange import OrangeMoneyBFProvider
from app.modules.payments.providers.wave import WaveCheckoutProvider
from app.modules.payments.service import PaymentService
from tests.conftest import ADDRESS, login

WAVE_SECRET = "wave-webhook-secret"


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def wave_provider(handler) -> WaveCheckoutProvider:
    return WaveCheckoutProvider(
        WAVE,
        api_key="wave_sn_test",
        webhook_secret=WAVE_SECRET,
        success_url="https://lm/ok",
        error_url="https://lm/ko",
        http=mock_client(handler),
    )


def sign_wave(body: bytes, timestamp: int | None = None) -> str:
    ts = str(timestamp or int(time.time()))
    return f"t={ts},v1={hmac.new(WAVE_SECRET.encode(), ts.encode() + body, hashlib.sha256).hexdigest()}"


def test_msisdn_normalization():
    assert normalize_msisdn("+226 70 12 34 56") == "22670123456"
    assert normalize_msisdn("70123456") == "22670123456"
    assert normalize_msisdn("0022670123456") == "22670123456"
    assert local_msisdn("+226 70 12 34 56") == "70123456"


# --- Wave ----------------------------------------------------------------------
async def test_wave_checkout_session_and_status():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["Authorization"] == "Bearer wave_sn_test"
        if request.method == "POST":
            body = json.loads(request.content)
            assert body == {
                "amount": "1500",
                "currency": "XOF",
                "client_reference": "PAY-1",
                "success_url": "https://lm/ok",
                "error_url": "https://lm/ko",
            }
            return httpx.Response(200, json={"id": "cos-123", "wave_launch_url": "https://pay.wave.com/c/cos-123"})
        return httpx.Response(200, json={"id": "cos-123", "payment_status": "succeeded", "transaction_id": "T-9"})

    provider = wave_provider(handler)
    started = await provider.initiate(reference="PAY-1", amount=1500, phone_number="+22670123456")
    assert started.status == "awaiting_confirmation"
    assert started.redirect_url == "https://pay.wave.com/c/cos-123" and started.provider_reference == "cos-123"
    done = await provider.confirm(reference="PAY-1", provider_reference="cos-123")
    assert done.status == "succeeded" and done.provider_reference == "T-9"
    assert calls[1].url.path == "/v1/checkout/sessions/cos-123"


async def test_wave_errors_are_reported_cleanly():
    provider = wave_provider(lambda r: httpx.Response(401, json={"code": "unauthorized"}))
    with pytest.raises(ProviderError):
        await provider.initiate(reference="PAY-1", amount=1500, phone_number="+22670123456")

    def boom(request):
        raise httpx.ConnectError("réseau coupé")

    with pytest.raises(ProviderError):
        await wave_provider(boom).initiate(reference="PAY-1", amount=1500, phone_number="+22670123456")


def test_wave_webhook_signature():
    provider = wave_provider(lambda r: httpx.Response(500))
    body = json.dumps(
        {
            "type": "checkout.session.completed",
            "data": {
                "id": "cos-1",
                "client_reference": "PAY-1",
                "payment_status": "succeeded",
                "transaction_id": "T-1",
            },
        }
    ).encode()
    result = provider.parse_webhook({"wave-signature": sign_wave(body)}, body)
    assert (result.reference, result.status, result.provider_reference) == ("PAY-1", "succeeded", "T-1")

    from app.core.exceptions import UnauthorizedError

    with pytest.raises(UnauthorizedError):
        provider.parse_webhook({"wave-signature": "t=1,v1=faux"}, body)
    with pytest.raises(UnauthorizedError):  # rejeu d'une vieille notification
        provider.parse_webhook({"wave-signature": sign_wave(body, int(time.time()) - 3600)}, body)


# --- Orange Money ----------------------------------------------------------------
async def test_orange_money_otp_payment():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["xml"] = request.content.decode()
        return httpx.Response(
            200, text="<?xml version='1.0'?><status>200</status><message>OK</message>" "<transID>OM-777</transID>"
        )

    provider = OrangeMoneyBFProvider(
        ORANGE,
        api_url="https://om.test/api",
        merchant_msisdn="70000000",
        api_username="lm",
        api_password="secret&<",
        http=mock_client(handler),
    )
    started = await provider.initiate(reference="PAY-2", amount=2500, phone_number="+226 76 11 22 33")
    assert started.requires_otp and "*144*4*6*2500#" in started.instructions
    done = await provider.confirm(reference="PAY-2", amount=2500, phone_number="+226 76 11 22 33", otp="482913")
    assert done.status == "succeeded" and done.provider_reference == "OM-777"
    assert "<customer_msisdn>76112233</customer_msisdn>" in seen["xml"]
    assert "<otp>482913</otp>" in seen["xml"] and "<amount>2500</amount>" in seen["xml"]
    assert "secret&amp;&lt;" in seen["xml"]  # valeurs échappées


async def test_orange_money_refusal():
    provider = OrangeMoneyBFProvider(
        ORANGE,
        api_url="https://om.test/api",
        merchant_msisdn="70000000",
        api_username="lm",
        api_password="x",
        http=mock_client(lambda r: httpx.Response(200, text="<status>01</status><message>OTP invalide</message>")),
    )
    result = await provider.confirm(reference="PAY-3", amount=100, phone_number="70112233", otp="000000")
    assert result.status == "failed" and result.failure_reason == "OTP invalide"


# --- Moov Money -------------------------------------------------------------------
async def test_moov_push_then_status():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            assert json.loads(request.content)["msisdn"] == "60112233"
            return httpx.Response(200, json={"transactionId": "MV-1"})
        return httpx.Response(200, json={"status": "SUCCESSFUL"})

    provider = MoovMoneyProvider(
        MOOV, api_url="https://moov.test", merchant_id="M1", api_key="k", http=mock_client(handler)
    )
    started = await provider.initiate(reference="PAY-4", amount=900, phone_number="+226 60 11 22 33")
    assert started.status == "awaiting_confirmation" and started.provider_reference == "MV-1"
    assert (await provider.check_status(reference="PAY-4", provider_reference="MV-1")).status == "succeeded"


# --- Intégration service / API ------------------------------------------------------
async def test_wave_end_to_end_with_native_webhook(client, world, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "cos-42", "wave_launch_url": "https://pay.wave.com/c/cos-42"})

    monkeypatch.setitem(registry.PROVIDERS, "wave", wave_provider(handler))
    customer = await login(client, "client@lm.bf")
    order = (
        await client.post(
            "/orders",
            headers=customer,
            json={
                "items": [{"productId": world["mil"].id, "quantity": 1}],
                "shippingAddress": ADDRESS,
                "paymentMethod": "wave",
            },
        )
    ).json()
    payment = (
        await client.post(
            "/payments", headers=customer, json={"orderId": order["id"], "phoneNumber": "+226 70 12 34 56"}
        )
    ).json()
    assert payment["redirectUrl"] == "https://pay.wave.com/c/cos-42"

    body = json.dumps(
        {
            "type": "checkout.session.completed",
            "data": {
                "id": "cos-42",
                "client_reference": payment["reference"],
                "payment_status": "succeeded",
                "transaction_id": "WAVE-TX",
            },
        }
    ).encode()
    forged = await client.post("/payments/webhooks/wave", content=body, headers={"Wave-Signature": "t=1,v1=x"})
    assert forged.status_code == 401
    r = await client.post("/payments/webhooks/wave", content=body, headers={"Wave-Signature": sign_wave(body)})
    assert r.status_code == 200
    paid = (await client.get(f"/orders/{order['id']}", headers=customer)).json()
    assert paid["paymentStatus"] == "paid" and paid["transactionId"] == "WAVE-TX"


async def test_reconciliation_settles_and_expires(client, world, session, monkeypatch):
    statuses = {"cos-ok": "succeeded", "cos-wait": "processing"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            ref = json.loads(request.content)["client_reference"]
            return httpx.Response(200, json={"id": "cos-ok" if ref.endswith("1") else "cos-wait"})
        sid = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json={"id": sid, "payment_status": statuses[sid]})

    monkeypatch.setitem(registry.PROVIDERS, "wave", wave_provider(handler))
    customer = await login(client, "client@lm.bf")
    orders = []
    for _ in range(2):
        orders.append(
            (
                await client.post(
                    "/orders",
                    headers=customer,
                    json={
                        "items": [{"productId": world["mil"].id, "quantity": 1}],
                        "shippingAddress": ADDRESS,
                        "paymentMethod": "wave",
                    },
                )
            ).json()
        )
    session.add_all(
        [
            Payment(
                reference="PAY-RECO-1",
                order_id=orders[0]["id"],
                user_id=world["customer"].id,
                method="wave",
                amount=1500,
                status="awaiting_confirmation",
                provider_reference="cos-ok",
            ),
            Payment(
                reference="PAY-RECO-2",
                order_id=orders[1]["id"],
                user_id=world["customer"].id,
                method="wave",
                amount=1500,
                status="awaiting_confirmation",
                provider_reference="cos-wait",
                created_at=datetime.now(UTC) - timedelta(hours=2),
            ),
        ]
    )
    await session.commit()

    stats = await PaymentService(session).reconcile_pending()
    assert stats == {"checked": 2, "settled": 1, "expired": 1}
    first = (await client.get(f"/orders/{orders[0]['id']}", headers=customer)).json()
    assert first["paymentStatus"] == "paid"
    second = (await client.get(f"/orders/{orders[1]['id']}", headers=customer)).json()
    assert second["paymentStatus"] == "failed"


def test_live_registry_without_credentials_disables_operators(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "PAYMENT_MODE", "live")
    live = registry.build_registry()
    assert all(not live[code].info.enabled for code in ("orange_money", "moov_money", "wave"))
    assert live["cash_on_delivery"].info.enabled

    monkeypatch.setattr(settings, "WAVE_API_KEY", "k")
    monkeypatch.setattr(settings, "WAVE_WEBHOOK_SECRET", "s")
    assert isinstance(registry.build_registry()["wave"], WaveCheckoutProvider)
