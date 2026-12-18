"""Contrat commun des moyens de paiement.

Le service de paiement ne connaît que `PaymentProvider`. Brancher un opérateur
= écrire un adaptateur qui respecte ce contrat et l'enregistrer dans le registre
(`providers/__init__.py`).

Cycle de vie : initiate() → [awaiting_confirmation] → confirm() / webhook /
check_status() → succeeded | failed.
"""

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from app.core.exceptions import BusinessRuleError


@dataclass
class ProviderResult:
    status: str  # pending | awaiting_confirmation | succeeded | failed
    provider_reference: str | None = None
    instructions: str | None = None
    redirect_url: str | None = None
    requires_otp: bool = False
    failure_reason: str | None = None
    data: dict = field(default_factory=dict)


@dataclass(frozen=True)
class WebhookResult:
    """Notification d'opérateur normalisée. `reference` = notre référence de paiement."""

    reference: str
    status: str  # succeeded | failed
    provider_reference: str | None = None
    reason: str | None = None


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

    async def initiate(
        self, *, reference: str, amount: int, phone_number: str | None, order_id: int | None = None
    ) -> ProviderResult: ...

    async def confirm(
        self, *, reference: str, amount: int, phone_number: str | None, provider_reference: str | None, otp: str | None
    ) -> ProviderResult: ...


@runtime_checkable
class SupportsStatusCheck(Protocol):
    """Opérateurs interrogeables (réconciliation des paiements restés en attente)."""

    async def check_status(self, *, reference: str, provider_reference: str) -> ProviderResult: ...


@runtime_checkable
class SupportsWebhook(Protocol):
    """Opérateurs qui notifient avec leur propre format/signature."""

    def parse_webhook(self, headers: dict[str, str], body: bytes) -> WebhookResult: ...


class ProviderError(BusinessRuleError):
    """Erreur de communication avec l'opérateur (réseau, réponse inattendue)."""

    code = "provider_error"


def frontend_return_url(template: str, order_id: int | None) -> str:
    """`{FRONTEND_URL}/orders/{order_id}?payment=…` ; sans commande connue, retour à la liste."""
    if order_id is None:
        return template.replace("/{order_id}", "")
    return template.replace("{order_id}", str(order_id))


def normalize_msisdn(phone: str, country_code: str = "226") -> str:
    """'+226 70 12 34 56' → '22670123456' (format international sans +)."""
    digits = "".join(ch for ch in phone if ch.isdigit())
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 8:  # numéro local burkinabè
        digits = country_code + digits
    return digits


def local_msisdn(phone: str, country_code: str = "226") -> str:
    """'+226 70 12 34 56' → '70123456' (format local à 8 chiffres)."""
    digits = normalize_msisdn(phone, country_code)
    return digits[len(country_code) :] if digits.startswith(country_code) else digits
