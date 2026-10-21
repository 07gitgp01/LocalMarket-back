from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import DomainEvent, bus
from app.modules.cart.models import CartItem
from app.modules.orders import events as order_events


async def on_order_placed(event: DomainEvent, session: AsyncSession) -> None:
    """Retire du panier les articles qui viennent d'être commandés."""
    p = event.payload
    await session.execute(
        delete(CartItem).where(CartItem.user_id == p["user_id"], CartItem.product_id.in_(p["product_ids"]))
    )


def register() -> None:
    bus.subscribe(order_events.ORDER_PLACED)(on_order_placed)
