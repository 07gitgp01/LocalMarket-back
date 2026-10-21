"""Interface publique du module vendors."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vendors.models import Vendor


@dataclass(frozen=True, slots=True)
class VendorSummary:
    id: int
    user_id: int
    shop_name: str
    slug: str
    logo: str | None
    rating: float
    verified: bool
    status: str
    region_id: int | None
    region_name: str
    city: str

    @property
    def is_active(self) -> bool:
        return self.status == "active"

    def as_public_dict(self) -> dict:
        """Vue compacte embarquée dans les produits (`product.vendor`)."""
        return {
            "id": self.id,
            "shopName": self.shop_name,
            "slug": self.slug,
            "logo": self.logo,
            "rating": self.rating,
            "verified": self.verified,
            "regionId": self.region_id,
            "location": {"city": self.city, "region": self.region_name},
        }


def _to_summary(v: Vendor) -> VendorSummary:
    return VendorSummary(
        id=v.id,
        user_id=v.user_id,
        shop_name=v.shop_name,
        slug=v.slug,
        logo=v.logo,
        rating=v.rating,
        verified=v.verified,
        status=v.status,
        region_id=v.region_id,
        region_name=v.region_name,
        city=v.city,
    )


async def get_vendor(session: AsyncSession, vendor_id: int) -> VendorSummary | None:
    vendor = await session.get(Vendor, vendor_id)
    return _to_summary(vendor) if vendor else None


async def get_vendor_for_user(session: AsyncSession, user_id: int) -> VendorSummary | None:
    vendor = await session.scalar(select(Vendor).where(Vendor.user_id == user_id))
    return _to_summary(vendor) if vendor else None


async def get_vendor_summaries(session: AsyncSession, vendor_ids: set[int]) -> dict[int, VendorSummary]:
    if not vendor_ids:
        return {}
    rows = await session.scalars(select(Vendor).where(Vendor.id.in_(vendor_ids)))
    return {v.id: _to_summary(v) for v in rows}


async def get_active_vendor_ids(session: AsyncSession, region_id: int | None = None) -> list[int]:
    stmt = select(Vendor.id).where(Vendor.status == "active")
    if region_id is not None:
        stmt = stmt.where(Vendor.region_id == region_id)
    return list(await session.scalars(stmt))


async def list_vendor_summaries(session: AsyncSession) -> list[VendorSummary]:
    return [_to_summary(v) for v in await session.scalars(select(Vendor))]
