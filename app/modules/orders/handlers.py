from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import DomainEvent, bus
from app.modules.orders.service import OrderService
from app.modules.payments import events as payment_events


async def on_payment_succeeded(event: DomainEvent, session: AsyncSession) -> None:
    await OrderService(session).mark_paid(event.payload["order_id"], event.payload.get("transaction_id"))


async def on_payment_failed(event: DomainEvent, session: AsyncSession) -> None:
    await OrderService(session).mark_payment_failed(event.payload["order_id"])


def register() -> None:
    bus.subscribe(payment_events.PAYMENT_SUCCEEDED)(on_payment_succeeded)
    bus.subscribe(payment_events.PAYMENT_FAILED)(on_payment_failed)
