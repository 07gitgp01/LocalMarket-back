"""Moov Money (Moov Africa Burkina) — paiement par demande « push ».

Flux : nous envoyons une demande de paiement au numéro du client → il reçoit
une invite USSD sur son téléphone et valide avec son code secret → nous
interrogeons le statut (ou recevons un callback).

Moov fournit l'API (et son format exact) au contrat marchand. Cet adaptateur
implémente un contrat REST/JSON générique — `push` puis `status` — dont les
chemins et noms de champs sont regroupés dans les constantes ci-dessous :
**à aligner sur la documentation Moov** sans toucher au reste du module.
"""

import httpx

from app.modules.payments.providers.base import MethodInfo, ProviderError, ProviderResult, local_msisdn

PUSH_PATH = "/api/v1/payments/push"
STATUS_PATH = "/api/v1/payments/{transaction_id}"
SUCCESS_STATUSES = {"SUCCESS", "SUCCESSFUL", "COMPLETED"}
FAILURE_STATUSES = {"FAILED", "REJECTED", "CANCELLED", "EXPIRED"}


class MoovMoneyProvider:
    def __init__(
        self,
        info: MethodInfo,
        *,
        api_url: str,
        merchant_id: str,
        api_key: str,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.info = info
        self.api_url = api_url.rstrip("/")
        self.merchant_id = merchant_id
        self.api_key = api_key
        self._http = http

    async def _call(self, method: str, path: str, **kwargs) -> dict:
        client = self._http or httpx.AsyncClient(timeout=20)
        try:
            response = await client.request(
                method,
                f"{self.api_url}{path}",
                headers={"Authorization": f"Bearer {self.api_key}", "X-Merchant-Id": self.merchant_id},
                **kwargs,
            )
        except httpx.HTTPError as exc:
            raise ProviderError("Moov Money est momentanément injoignable, réessayez") from exc
        finally:
            if self._http is None:
                await client.aclose()
        if response.status_code >= 400:
            raise ProviderError(f"Moov Money a refusé la demande ({response.status_code})")
        return response.json()

    async def initiate(
        self, *, reference: str, amount: int, phone_number: str | None, order_id: int | None = None
    ) -> ProviderResult:
        if not phone_number:
            raise ProviderError("Numéro Moov Money requis")
        data = await self._call(
            "POST",
            PUSH_PATH,
            json={"msisdn": local_msisdn(phone_number), "amount": amount, "currency": "XOF", "reference": reference},
        )
        return ProviderResult(
            "awaiting_confirmation",
            data.get("transactionId"),
            instructions="Une demande de paiement a été envoyée sur votre téléphone : validez-la avec votre code "
            "Moov Money, puis confirmez ici.",
        )

    async def confirm(self, *, reference: str, provider_reference: str | None, **_) -> ProviderResult:
        if not provider_reference:
            raise ProviderError("Transaction Moov inconnue")
        return await self.check_status(reference=reference, provider_reference=provider_reference)

    async def check_status(self, *, reference: str, provider_reference: str) -> ProviderResult:
        data = await self._call("GET", STATUS_PATH.format(transaction_id=provider_reference))
        status = str(data.get("status", "")).upper()
        if status in SUCCESS_STATUSES:
            return ProviderResult("succeeded", provider_reference)
        if status in FAILURE_STATUSES:
            return ProviderResult("failed", provider_reference, failure_reason=data.get("message") or "Paiement refusé")
        return ProviderResult(
            "awaiting_confirmation", provider_reference, instructions="Paiement pas encore validé sur le téléphone."
        )
