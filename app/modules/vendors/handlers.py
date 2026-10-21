"""Réactions du module vendors aux événements des autres modules."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import DomainEvent, bus
from app.modules.catalog import events as catalog_events
from app.modules.reviews import events as review_events
from app.modules.users import events as user_events
from app.modules.vendors.models import Vendor
from app.modules.vendors.schemas import Contact, VendorIn
from app.modules.vendors.service import VendorService


async def on_user_registered(event: DomainEvent, session: AsyncSession) -> None:
    """Une inscription « vendeur » vaut candidature : boutique créée en attente."""
    p = event.payload
    if p.get("role") != "vendor" or not p.get("shop_name"):
        return
    await VendorService(session).apply(
        p["user_id"],
        VendorIn(
            shop_name=p["shop_name"],
            tax_id=p.get("tax_id"),
            contact=Contact(phone=p.get("phone", ""), email=p.get("email", "")),
        ),
    )


async def on_product_count_changed(event: DomainEvent, session: AsyncSession) -> None:
    vendor = await session.get(Vendor, event.payload["vendor_id"])
    if vendor:
        vendor.product_count = event.payload["count"]


async def on_rating_changed(event: DomainEvent, session: AsyncSession) -> None:
    p = event.payload
    vendor = await session.scalar(select(Vendor).where(Vendor.id == p["vendor_id"]))
    if vendor:
        vendor.rating = p["vendor_rating"]
        vendor.review_count = p["vendor_review_count"]


def register() -> None:
    bus.subscribe(user_events.USER_REGISTERED)(on_user_registered)
    bus.subscribe(catalog_events.VENDOR_PRODUCT_COUNT_CHANGED)(on_product_count_changed)
    bus.subscribe(review_events.RATING_CHANGED)(on_rating_changed)
