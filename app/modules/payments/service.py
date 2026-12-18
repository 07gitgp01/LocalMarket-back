from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.config import settings
from app.core.events import bus
from app.core.exceptions import BusinessRuleError, NotFoundError, UnauthorizedError
from app.core.logging import get_logger
from app.modules.orders import api as orders_api
from app.modules.payments import events
from app.modules.payments.models import Payment
from app.modules.payments.providers import ProviderResult, SupportsStatusCheck, SupportsWebhook, get_provider
from app.modules.payments.schemas import PaymentInitiate, PaymentOut, WebhookIn

FINAL_STATUSES = {"succeeded", "failed", "refunded", "cancelled"}

logger = get_logger(__name__)


def _reference() -> str:
    return f"PAY-{datetime.now(UTC):%y%m%d}-{secrets.token_hex(4).upper()}"


def verify_signature(body: bytes, signature: str | None) -> None:
    expected = hmac.new(settings.PAYMENT_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        raise UnauthorizedError("Signature de webhook invalide", code="invalid_signature")


class PaymentService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def initiate(self, data: PaymentInitiate, principal: Principal) -> PaymentOut:
        order = await orders_api.get_order_payment_info(self.session, data.order_id)
        if order is None or (order.user_id != principal.id and not principal.is_admin):
            raise NotFoundError("Commande introuvable")
        if order.payment_status == "paid":
            raise BusinessRuleError("Cette commande est déjà payée", code="already_paid")
        if order.status in ("cancelled", "refunded"):
            raise BusinessRuleError("Cette commande a été annulée")

        method = data.method or order.payment_method
        provider = get_provider(method)
        if not provider.info.enabled:
            raise BusinessRuleError(f"{provider.info.label} n'est pas encore disponible", code="payment_unavailable")
        if method != order.payment_method:
            await orders_api.set_payment_method(self.session, order.id, method)
        payment = Payment(
            reference=_reference(),
            order_id=order.id,
            user_id=order.user_id,
            method=method,
            amount=order.amount_due,
            phone_number=data.phone_number,
        )
        self.session.add(payment)
        await self.session.flush()
        result = await provider.initiate(
            reference=payment.reference, amount=payment.amount, phone_number=data.phone_number, order_id=order.id
        )
        return await self._apply_result(payment, result)

    async def confirm(self, payment_id: int, otp: str | None, principal: Principal) -> PaymentOut:
        payment = await self._get_owned(payment_id, principal)
        if payment.status != "awaiting_confirmation":
            raise BusinessRuleError("Ce paiement n'attend pas de confirmation")
        result = await get_provider(payment.method).confirm(
            reference=payment.reference,
            amount=payment.amount,
            phone_number=payment.phone_number,
            provider_reference=payment.provider_reference,
            otp=otp,
        )
        return await self._apply_result(payment, result)

    async def get(self, payment_id: int, principal: Principal) -> PaymentOut:
        return self._out(await self._get_owned(payment_id, principal))

    async def list_for_order(self, order_id: int, principal: Principal) -> list[PaymentOut]:
        order = await orders_api.get_order_payment_info(self.session, order_id)
        if order is None or (order.user_id != principal.id and not principal.is_admin):
            raise NotFoundError("Commande introuvable")
        rows = await self.session.scalars(
            select(Payment).where(Payment.order_id == order_id).order_by(Payment.id.desc())
        )
        return [self._out(p) for p in rows]

    async def get_by_reference(self, reference: str) -> Payment:
        payment = await self.session.scalar(select(Payment).where(Payment.reference == reference))
        if payment is None:
            raise NotFoundError("Paiement introuvable")
        return payment

    async def handle_webhook(
        self, reference: str, status: str, provider_reference: str | None, reason: str | None
    ) -> None:
        """Notification asynchrone de l'opérateur (idempotente)."""
        payment = await self.session.scalar(select(Payment).where(Payment.reference == reference))
        if payment is None:
            raise NotFoundError("Paiement introuvable")
        if payment.status in FINAL_STATUSES:
            return
        await self._apply_result(
            payment, ProviderResult(status, provider_reference or payment.provider_reference, failure_reason=reason)
        )

    async def handle_provider_webhook(self, provider_code: str, headers: dict[str, str], body: bytes) -> None:
        """Webhook d'un opérateur : format natif s'il en a un, sinon format LocalMarket signé HMAC."""
        provider = get_provider(provider_code)
        if isinstance(provider, SupportsWebhook):
            result = provider.parse_webhook(headers, body)
            await self.handle_webhook(result.reference, result.status, result.provider_reference, result.reason)
            return
        verify_signature(body, headers.get("x-signature"))
        data = WebhookIn.model_validate_json(body)
        await self.handle_webhook(data.reference, data.status, data.provider_reference, data.reason)

    async def reconcile_pending(self) -> dict[str, int]:
        """Interroge les opérateurs pour les paiements restés en attente ; expire les trop anciens."""
        now = datetime.now(UTC)
        stats = {"checked": 0, "settled": 0, "expired": 0}
        rows = list(
            await self.session.scalars(
                select(Payment).where(Payment.status == "awaiting_confirmation").order_by(Payment.id).limit(200)
            )
        )
        for payment in rows:
            provider = get_provider(payment.method)
            created = payment.created_at if payment.created_at.tzinfo else payment.created_at.replace(tzinfo=UTC)
            if isinstance(provider, SupportsStatusCheck) and payment.provider_reference:
                stats["checked"] += 1
                try:
                    result = await provider.check_status(
                        reference=payment.reference, provider_reference=payment.provider_reference
                    )
                except Exception:
                    logger.warning("payment.reconcile_failed", payment_id=payment.id, exc_info=True)
                    continue
                if result.status in FINAL_STATUSES:
                    await self._apply_result(payment, result)
                    stats["settled"] += 1
                    continue
            if now - created > timedelta(minutes=settings.PAYMENT_PENDING_TIMEOUT_MINUTES):
                await self._apply_result(
                    payment,
                    ProviderResult("failed", payment.provider_reference, failure_reason="Délai de paiement dépassé"),
                )
                stats["expired"] += 1
        return stats

    async def settle_cash_on_delivery(self, order_id: int) -> None:
        """La remise du colis vaut encaissement pour le paiement à la livraison."""
        order = await orders_api.get_order_payment_info(self.session, order_id)
        if order is None or order.payment_status == "paid":
            return
        payment = await self.session.scalar(
            select(Payment)
            .where(Payment.order_id == order_id, Payment.method == "cash_on_delivery")
            .order_by(Payment.id.desc())
            .limit(1)
        )
        if payment is not None:
            payment.amount = order.amount_due
        else:
            payment = Payment(
                reference=_reference(),
                order_id=order.id,
                user_id=order.user_id,
                method="cash_on_delivery",
                amount=order.amount_due,
            )
            self.session.add(payment)
            await self.session.flush()
        await self._apply_result(payment, ProviderResult("succeeded", f"COD-{order.order_number}"))

    async def mark_refunded(self, order_id: int) -> None:
        rows = await self.session.scalars(
            select(Payment).where(Payment.order_id == order_id, Payment.status == "succeeded")
        )
        for payment in rows:
            payment.status = "refunded"
        await self.session.commit()

    # --- Interne -------------------------------------------------------------
    async def _apply_result(self, payment: Payment, result: ProviderResult) -> PaymentOut:
        payment.status = result.status
        payment.provider_reference = result.provider_reference or payment.provider_reference
        payment.failure_reason = result.failure_reason
        if result.data:
            payment.provider_data = {**payment.provider_data, **result.data}
        if result.status in FINAL_STATUSES:
            payment.completed_at = datetime.now(UTC)
        await self.session.commit()

        common = dict(
            payment_id=payment.id,
            order_id=payment.order_id,
            user_id=payment.user_id,
            amount=payment.amount,
            method=payment.method,
        )
        if result.status == "succeeded":
            await bus.publish(
                events.PAYMENT_SUCCEEDED, transaction_id=payment.provider_reference or payment.reference, **common
            )
        elif result.status == "failed":
            await bus.publish(events.PAYMENT_FAILED, reason=result.failure_reason, **common)
        return self._out(payment, result)

    async def _get_owned(self, payment_id: int, principal: Principal) -> Payment:
        payment = await self.session.get(Payment, payment_id)
        if payment is None or (payment.user_id != principal.id and not principal.is_admin):
            raise NotFoundError("Paiement introuvable")
        return payment

    @staticmethod
    def _out(payment: Payment, result: ProviderResult | None = None) -> PaymentOut:
        out = PaymentOut.model_validate(payment)
        if result:
            out.requires_otp = result.requires_otp
            out.instructions = result.instructions
            out.redirect_url = result.redirect_url
        elif payment.status == "awaiting_confirmation":
            out.requires_otp = get_provider(payment.method).info.requires_otp
        return out
