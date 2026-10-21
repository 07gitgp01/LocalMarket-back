"""Réactions du module catalog aux événements des autres modules."""

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import cache
from app.core.events import DomainEvent, bus
from app.modules.catalog.models import Product
from app.modules.catalog.service import CATEGORIES_NS, PRODUCTS_NS
from app.modules.reviews import events as review_events
from app.modules.vendors import events as vendor_events


async def _set_vendor_visibility(vendor_id: int, active: bool, session: AsyncSession) -> None:
    await session.execute(update(Product).where(Product.vendor_id == vendor_id).values(vendor_active=active))
    await cache.invalidate(PRODUCTS_NS, CATEGORIES_NS)


async def on_vendor_enabled(event: DomainEvent, session: AsyncSession) -> None:
    await _set_vendor_visibility(event.payload["vendor_id"], True, session)


async def on_vendor_disabled(event: DomainEvent, session: AsyncSession) -> None:
    await _set_vendor_visibility(event.payload["vendor_id"], False, session)


async def on_rating_changed(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    await session.execute(
        update(Product)
        .where(Product.id == p["product_id"])
        .values(rating=p["product_rating"], review_count=p["product_review_count"])
    )
    await cache.invalidate(PRODUCTS_NS)


def register() -> None:
    bus.subscribe(vendor_events.VENDOR_APPROVED)(on_vendor_enabled)
    bus.subscribe(vendor_events.VENDOR_REACTIVATED)(on_vendor_enabled)
    bus.subscribe(vendor_events.VENDOR_SUSPENDED)(on_vendor_disabled)
    bus.subscribe(vendor_events.VENDOR_REJECTED)(on_vendor_disabled)
    bus.subscribe(review_events.RATING_CHANGED)(on_rating_changed)
