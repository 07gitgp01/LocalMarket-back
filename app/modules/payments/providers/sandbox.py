"""Moyens de paiement simulés (développement, démo, tests) et paiement à la livraison.

Règles du simulateur :
- un numéro se terminant par 0000 simule un solde insuffisant ;
- l'OTP valide est `PAYMENT_SANDBOX_OTP` (123456 par défaut).
"""

import secrets

from app.core.config import settings
from app.core.exceptions import BusinessRuleError
from app.modules.payments.providers.base import MethodInfo, ProviderResult


class SandboxMobileMoney:
    """Simule un opérateur mobile money (flux OTP ou flux de validation dans l'application)."""

    def __init__(self, info: MethodInfo, ussd: str | None = None) -> None:
        self.info = info
        self.ussd = ussd

    async def initiate(self, *, reference: str, amount: int, phone_number: str | None) -> ProviderResult:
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

    async def initiate(self, *, reference: str, amount: int, phone_number: str | None) -> ProviderResult:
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
