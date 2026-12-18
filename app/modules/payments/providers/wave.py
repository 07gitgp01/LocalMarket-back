"""Wave — API Checkout (https://docs.wave.com/checkout).

Flux : création d'une session de paiement → le client est redirigé vers
`wave_launch_url` (application Wave) → Wave notifie par webhook signé
(`checkout.session.completed`) ; la session peut aussi être interrogée.

Signature des webhooks : en-tête `Wave-Signature: t=<timestamp>,v1=<hmac>` où
hmac = HMAC-SHA256(secret, f"{timestamp}{corps brut}").
"""

import hashlib
import hmac
import json
import time

import httpx

from app.core.exceptions import UnauthorizedError
from app.modules.payments.providers.base import (
    MethodInfo,
    ProviderError,
    ProviderResult,
    WebhookResult,
    frontend_return_url,
)

WEBHOOK_TOLERANCE_SECONDS = 300


class WaveCheckoutProvider:
    def __init__(
        self,
        info: MethodInfo,
        *,
        api_key: str,
        webhook_secret: str,
        success_url: str,  # peut contenir {order_id}
        error_url: str,
        base_url: str = "https://api.wave.com",
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.info = info
        self.api_key = api_key
        self.webhook_secret = webhook_secret
        self.success_url = success_url
        self.error_url = error_url
        self.base_url = base_url.rstrip("/")
        self._http = http

    def _client(self) -> httpx.AsyncClient:
        return self._http or httpx.AsyncClient(timeout=15)

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        client = self._client()
        try:
            response = await client.request(
                method, f"{self.base_url}{path}", headers={"Authorization": f"Bearer {self.api_key}"}, **kwargs
            )
        except httpx.HTTPError as exc:
            raise ProviderError("Wave est momentanément injoignable, réessayez") from exc
        finally:
            if self._http is None:
                await client.aclose()
        if response.status_code >= 400:
            raise ProviderError(f"Wave a refusé la demande ({response.status_code})")
        return response.json()

    async def initiate(
        self, *, reference: str, amount: int, phone_number: str | None, order_id: int | None = None
    ) -> ProviderResult:
        session = await self._request(
            "POST",
            "/v1/checkout/sessions",
            json={
                "amount": str(amount),
                "currency": "XOF",
                "client_reference": reference,
                # Retour sur LA commande payée (gabarits `{order_id}`, URL fixée par session)
                "success_url": frontend_return_url(self.success_url, order_id),
                "error_url": frontend_return_url(self.error_url, order_id),
            },
        )
        return ProviderResult(
            "awaiting_confirmation",
            session["id"],
            redirect_url=session.get("wave_launch_url"),
            instructions="Ouvrez Wave pour valider le paiement, puis revenez sur cette page.",
            data={"wave_session": session["id"]},
        )

    async def confirm(self, *, reference: str, provider_reference: str | None, **_) -> ProviderResult:
        if not provider_reference:
            raise ProviderError("Session Wave inconnue")
        return await self.check_status(reference=reference, provider_reference=provider_reference)

    async def check_status(self, *, reference: str, provider_reference: str) -> ProviderResult:
        session = await self._request("GET", f"/v1/checkout/sessions/{provider_reference}")
        payment_status = session.get("payment_status")
        checkout_status = session.get("checkout_status")
        if payment_status == "succeeded":
            return ProviderResult("succeeded", session.get("transaction_id") or provider_reference)
        if checkout_status == "expired" or payment_status == "cancelled":
            return ProviderResult("failed", provider_reference, failure_reason="Paiement Wave annulé ou expiré")
        return ProviderResult(
            "awaiting_confirmation",
            provider_reference,
            redirect_url=session.get("wave_launch_url"),
            instructions="Le paiement n'est pas encore validé dans Wave.",
        )

    def parse_webhook(self, headers: dict[str, str], body: bytes) -> WebhookResult:
        return parse_wave_webhook(self.webhook_secret, headers, body)


def sign_wave_webhook(secret: str, body: bytes, timestamp: int | None = None) -> str:
    """Construit l'en-tête `Wave-Signature` (utilisé par la caisse simulée et les tests)."""
    ts = str(timestamp if timestamp is not None else int(time.time()))
    digest = hmac.new(secret.encode(), ts.encode() + body, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


def parse_wave_webhook(secret: str, headers: dict[str, str], body: bytes) -> WebhookResult:
    header = headers.get("wave-signature", "")
    parts = dict(item.split("=", 1) for item in header.split(",") if "=" in item)
    timestamp, signatures = parts.get("t", ""), [v for k, v in parts.items() if k.startswith("v1")]
    expected = hmac.new(secret.encode(), timestamp.encode() + body, hashlib.sha256).hexdigest()
    if not timestamp or not any(hmac.compare_digest(expected, s) for s in signatures):
        raise UnauthorizedError("Signature Wave invalide", code="invalid_signature")
    if abs(time.time() - int(timestamp)) > WEBHOOK_TOLERANCE_SECONDS:
        raise UnauthorizedError("Notification Wave trop ancienne", code="invalid_signature")
    event = json.loads(body)
    data = event.get("data", {})
    succeeded = event.get("type") == "checkout.session.completed" and data.get("payment_status") == "succeeded"
    return WebhookResult(
        reference=data.get("client_reference", ""),
        status="succeeded" if succeeded else "failed",
        provider_reference=data.get("transaction_id") or data.get("id"),
        reason=None if succeeded else f"Wave : {event.get('type')}",
    )
