"""Registre des moyens de paiement.

- `PAYMENT_MODE=sandbox` (défaut) : opérateurs simulés.
- `PAYMENT_MODE=live` : adaptateurs réels pour chaque opérateur dont les
  identifiants sont configurés ; les autres sont affichés comme indisponibles.
"""

from app.core.config import settings
from app.core.exceptions import BusinessRuleError
from app.modules.payments.providers.base import (
    MethodInfo,
    PaymentProvider,
    ProviderError,
    ProviderResult,
    SupportsStatusCheck,
    SupportsWebhook,
    WebhookResult,
)
from app.modules.payments.providers.moov import MoovMoneyProvider
from app.modules.payments.providers.orange import OrangeMoneyBFProvider
from app.modules.payments.providers.sandbox import (
    CashOnDelivery,
    NotConfiguredProvider,
    SandboxMobileMoney,
    SandboxWave,
)
from app.modules.payments.providers.wave import WaveCheckoutProvider

__all__ = [
    "PROVIDERS",
    "MethodInfo",
    "PaymentProvider",
    "ProviderError",
    "ProviderResult",
    "SupportsStatusCheck",
    "SupportsWebhook",
    "WebhookResult",
    "build_registry",
    "get_provider",
]

ORANGE = MethodInfo(
    "orange_money", "Orange Money", "mobile_money", True, True, True, "Paiement par code OTP généré via *144*4*6#."
)
MOOV = MethodInfo(
    "moov_money", "Moov Money", "mobile_money", True, False, True, "Validez la demande reçue sur votre téléphone."
)
WAVE = MethodInfo(
    "wave", "Wave", "mobile_money", False, False, True, "Validez la demande de paiement dans l'application Wave."
)
CARD = MethodInfo("card", "Carte bancaire", "card", False, False, False, "Bientôt disponible.")


def _live_orange() -> PaymentProvider:
    if not (settings.ORANGE_MONEY_API_URL and settings.ORANGE_MONEY_MERCHANT_ID and settings.ORANGE_MONEY_API_KEY):
        return NotConfiguredProvider(ORANGE)
    return OrangeMoneyBFProvider(
        ORANGE,
        api_url=settings.ORANGE_MONEY_API_URL,
        merchant_msisdn=settings.ORANGE_MONEY_MERCHANT_ID,
        api_username=settings.ORANGE_MONEY_API_USERNAME,
        api_password=settings.ORANGE_MONEY_API_KEY,
    )


def _live_moov() -> PaymentProvider:
    if not (settings.MOOV_MONEY_API_URL and settings.MOOV_MONEY_MERCHANT_ID and settings.MOOV_MONEY_API_KEY):
        return NotConfiguredProvider(MOOV)
    return MoovMoneyProvider(
        MOOV,
        api_url=settings.MOOV_MONEY_API_URL,
        merchant_id=settings.MOOV_MONEY_MERCHANT_ID,
        api_key=settings.MOOV_MONEY_API_KEY,
    )


def _live_wave() -> PaymentProvider:
    if not (settings.WAVE_API_KEY and settings.WAVE_WEBHOOK_SECRET):
        return NotConfiguredProvider(WAVE)
    return WaveCheckoutProvider(
        WAVE,
        api_key=settings.WAVE_API_KEY,
        webhook_secret=settings.WAVE_WEBHOOK_SECRET,
        base_url=settings.WAVE_API_URL or "https://api.wave.com",
        success_url=f"{settings.FRONTEND_URL}/orders/{{order_id}}?payment=success",
        error_url=f"{settings.FRONTEND_URL}/orders/{{order_id}}?payment=error",
    )


def build_registry() -> dict[str, PaymentProvider]:
    if settings.PAYMENT_MODE == "sandbox":
        mobile: dict[str, PaymentProvider] = {
            "orange_money": SandboxMobileMoney(ORANGE, "*144*4*6*{amount}#"),
            # Moov : flux « validez sur votre téléphone puis confirmez »
            "moov_money": SandboxMobileMoney(MOOV),
            # Wave : redirection vers une caisse simulée, comme le vrai Checkout
            "wave": SandboxWave(WAVE),
        }
    else:
        mobile = {"orange_money": _live_orange(), "moov_money": _live_moov(), "wave": _live_wave()}
    return {**mobile, "cash_on_delivery": CashOnDelivery(), "card": NotConfiguredProvider(CARD)}


PROVIDERS: dict[str, PaymentProvider] = build_registry()


def get_provider(method: str) -> PaymentProvider:
    provider = PROVIDERS.get(method)
    if provider is None:
        raise BusinessRuleError("Moyen de paiement inconnu")
    return provider
