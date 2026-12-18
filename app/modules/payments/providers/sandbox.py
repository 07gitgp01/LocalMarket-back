"""Moyens de paiement simulés (développement, démo, tests) et paiement à la livraison.

Règles du simulateur :
- un numéro se terminant par 0000 simule un solde insuffisant ;
- l'OTP valide est `PAYMENT_SANDBOX_OTP` (123456 par défaut).
"""

import hashlib
import hmac
import secrets

from app.core.config import settings
from app.core.exceptions import BusinessRuleError, UnauthorizedError
from app.modules.payments.providers.base import MethodInfo, ProviderResult, WebhookResult
from app.modules.payments.providers.wave import parse_wave_webhook
from app.modules.payments.schemas import WebhookIn

SANDBOX_WAVE_PATH = "/payments/sandbox/wave/{reference}"


def sandbox_wave_secret() -> str:
    return settings.WAVE_WEBHOOK_SECRET or settings.PAYMENT_WEBHOOK_SECRET


class SandboxMobileMoney:
    """Simule un opérateur mobile money (flux OTP ou flux de validation dans l'application)."""

    def __init__(self, info: MethodInfo, ussd: str | None = None) -> None:
        self.info = info
        self.ussd = ussd

    async def initiate(
        self, *, reference: str, amount: int, phone_number: str | None, order_id: int | None = None
    ) -> ProviderResult:
        if not phone_number:
            raise BusinessRuleError("Numéro de téléphone requis pour ce moyen de paiement")
        provider_ref = f"SBX-{self.info.code[:3].upper()}-{secrets.token_hex(5).upper()}"
        if phone_number.replace(" ", "").endswith("0000"):
            return ProviderResult("failed", provider_ref, failure_reason="Solde insuffisant (simulation)")
        if self.info.requires_otp:
            ussd = self.ussd.format(amount=amount) if self.ussd else None
            return ProviderResult(
                "awaiting_confirmation",
                provider_ref,
                requires_otp=True,
                instructions=f"Composez {ussd} pour obtenir votre code de validation, puis saisissez-le."
                if ussd
                else "Saisissez le code reçu par SMS.",
            )
        return ProviderResult(
            "awaiting_confirmation",
            provider_ref,
            instructions="Validez le paiement dans votre application, puis confirmez ici.",
        )

    async def confirm(self, *, provider_reference: str | None, otp: str | None, **_) -> ProviderResult:
        if self.info.requires_otp and otp != settings.PAYMENT_SANDBOX_OTP:
            return ProviderResult("failed", provider_reference, failure_reason="Code de validation invalide")
        return ProviderResult("succeeded", provider_reference)


class SandboxWave(SandboxMobileMoney):
    """Wave simulé, au plus près du vrai parcours Checkout.

    - `initiate` renvoie un `redirectUrl` vers une caisse simulée servie par l'API
      (`GET /payments/sandbox/wave/{reference}`), qui joue le rôle de l'application
      Wave : « Payer » ou « Annuler », puis retour vers le front comme le ferait Wave ;
    - les webhooks au format Wave natif (`Wave-Signature`) sont acceptés, signés avec
      `WAVE_WEBHOOK_SECRET` (ou `PAYMENT_WEBHOOK_SECRET` s'il est vide) ;
    - `confirm` valide directement, pour garder le bouton « J'ai payé » utilisable en démo.
    """

    def __init__(self, info: MethodInfo) -> None:
        super().__init__(info)

    async def initiate(
        self, *, reference: str, amount: int, phone_number: str | None, order_id: int | None = None
    ) -> ProviderResult:
        if phone_number and phone_number.replace(" ", "").endswith("0000"):
            return await super().initiate(reference=reference, amount=amount, phone_number=phone_number)  # échec simulé
        provider_ref = f"SBX-WAV-{secrets.token_hex(5).upper()}"
        path = SANDBOX_WAVE_PATH.format(reference=reference)
        return ProviderResult(
            "awaiting_confirmation",
            provider_ref,
            redirect_url=f"{settings.API_PUBLIC_URL.rstrip('/')}{settings.API_V1_PREFIX}{path}",
            instructions="Ouvrez Wave pour valider le paiement, puis revenez sur cette page.",
            data={"wave_session": provider_ref},
        )

    def parse_webhook(self, headers: dict[str, str], body: bytes) -> WebhookResult:
        if "wave-signature" in headers:
            return parse_wave_webhook(sandbox_wave_secret(), headers, body)
        # Format générique LocalMarket (X-Signature), pratique pour les scripts de test.
        expected = hmac.new(settings.PAYMENT_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
        signature = headers.get("x-signature")
        if not signature or not hmac.compare_digest(expected, signature):
            raise UnauthorizedError("Signature de webhook invalide", code="invalid_signature")
        data = WebhookIn.model_validate_json(body)
        return WebhookResult(data.reference, data.status, data.provider_reference, data.reason)


class CashOnDelivery:
    info = MethodInfo(
        "cash_on_delivery",
        "Paiement à la livraison",
        "cash",
        False,
        False,
        True,
        "Payez en espèces ou par mobile money au livreur.",
    )

    async def initiate(
        self, *, reference: str, amount: int, phone_number: str | None, order_id: int | None = None
    ) -> ProviderResult:
        return ProviderResult("pending", instructions="Préparez le montant exact pour le livreur.")

    async def confirm(self, **_) -> ProviderResult:
        raise BusinessRuleError("Le paiement à la livraison est confirmé à la remise du colis")


class NotConfiguredProvider:
    """Mode live sans identifiants opérateur : refuse proprement plutôt que simuler."""

    def __init__(self, info: MethodInfo) -> None:
        self.info = MethodInfo(**{**info.__dict__, "enabled": False})

    async def initiate(self, **_) -> ProviderResult:
        raise BusinessRuleError(f"{self.info.label} n'est pas encore disponible", code="payment_unavailable")

    async def confirm(self, **_) -> ProviderResult:
        raise BusinessRuleError(f"{self.info.label} n'est pas encore disponible", code="payment_unavailable")
