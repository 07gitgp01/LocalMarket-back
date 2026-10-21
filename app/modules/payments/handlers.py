from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import DomainEvent, bus
from app.modules.orders import events as order_events
from app.modules.payments.service import PaymentService


async def on_order_status_changed(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    if p["status"] == "delivered" and p["payment_method"] == "cash_on_delivery":
        await PaymentService(session).settle_cash_on_delivery(p["order_id"])
    elif p["status"] == "refunded":
        await PaymentService(session).mark_refunded(p["order_id"])


def register() -> None:
    bus.subscribe(order_events.ORDER_STATUS_CHANGED)(on_order_status_changed)
