"""Adaptateurs de moyens de paiement.

Chaque opérateur (Orange Money, Moov Money, Wave…) implémente la même interface
`PaymentProvider`. Le service ne connaît que cette interface : brancher un
nouvel opérateur = écrire un adaptateur et l'enregistrer dans `PROVIDERS`.

En mode `sandbox` (défaut), les opérateurs mobile money sont simulés :
- un numéro se terminant par 0000 simule un solde insuffisant ;
- l'OTP valide est `PAYMENT_SANDBOX_OTP` (123456 par défaut).
"""

import secrets
from dataclasses import dataclass, field
from typing import Protocol

from app.core.config import settings
from app.core.exceptions import BusinessRuleError


@dataclass
class ProviderResult:
    status: str  # awaiting_confirmation | succeeded | failed | pending
    provider_reference: str | None = None
    instructions: str | None = None
    redirect_url: str | None = None
    requires_otp: bool = False
    failure_reason: str | None = None
    data: dict = field(default_factory=dict)


@dataclass(frozen=True)
class MethodInfo:
    code: str
    label: str
    kind: str  # mobile_money | cash | card
    requires_phone: bool
    requires_otp: bool
    enabled: bool
    description: str


class PaymentProvider(Protocol):
    info: MethodInfo

    async def initiate(self, *, reference: str, amount: int, phone_number: str | None) -> ProviderResult: ...

    async def confirm(self, *, reference: str, provider_reference: str | None, otp: str | None) -> ProviderResult: ...


class SandboxMobileMoney:
    """Simule un opérateur mobile money (flux OTP ou flux push/validation)."""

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

    async def confirm(self, *, reference: str, provider_reference: str | None, otp: str | None) -> ProviderResult:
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

    async def confirm(self, *, reference: str, provider_reference: str | None, otp: str | None) -> ProviderResult:
        raise BusinessRuleError("Le paiement à la livraison est confirmé à la remise du colis")


class NotConfiguredProvider:
    """Mode live sans intégration opérateur : refuse proprement plutôt que simuler."""

    def __init__(self, info: MethodInfo) -> None:
        self.info = MethodInfo(**{**info.__dict__, "enabled": False})

    async def initiate(self, **_) -> ProviderResult:
        raise BusinessRuleError(f"{self.info.label} n'est pas encore disponible", code="payment_unavailable")

    async def confirm(self, **_) -> ProviderResult:
        raise BusinessRuleError(f"{self.info.label} n'est pas encore disponible", code="payment_unavailable")


ORANGE = MethodInfo(
    "orange_money", "Orange Money", "mobile_money", True, True, True, "Paiement par code OTP généré via *144*4*6#."
)
MOOV = MethodInfo("moov_money", "Moov Money", "mobile_money", True, True, True, "Paiement par code OTP Moov Africa.")
WAVE = MethodInfo(
    "wave", "Wave", "mobile_money", True, False, True, "Validez la demande de paiement dans l'application Wave."
)
CARD = MethodInfo("card", "Carte bancaire", "card", False, False, False, "Bientôt disponible.")


def _build_registry() -> dict[str, PaymentProvider]:
    if settings.PAYMENT_MODE == "sandbox":
        mobile = {
            "orange_money": SandboxMobileMoney(ORANGE, "*144*4*6*{amount}#"),
            "moov_money": SandboxMobileMoney(MOOV, "*555*6*{amount}#"),
            "wave": SandboxMobileMoney(WAVE),
        }
    else:
        # Brancher ici les adaptateurs HTTP réels (httpx) des opérateurs.
        mobile = {
            code: NotConfiguredProvider(info)
            for code, info in (("orange_money", ORANGE), ("moov_money", MOOV), ("wave", WAVE))
        }
    return {**mobile, "cash_on_delivery": CashOnDelivery(), "card": NotConfiguredProvider(CARD)}


PROVIDERS: dict[str, PaymentProvider] = _build_registry()


def get_provider(method: str) -> PaymentProvider:
    provider = PROVIDERS.get(method)
    if provider is None:
        raise BusinessRuleError("Moyen de paiement inconnu")
    return provider
