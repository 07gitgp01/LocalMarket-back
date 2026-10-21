"""Interface publique du module geo."""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.geo.models import Region


@dataclass(frozen=True, slots=True)
class RegionSummary:
    id: int
    name: str
    code: str
    delivery_fee: int


async def get_region_summaries(session: AsyncSession) -> list[RegionSummary]:
    rows = await session.scalars(select(Region).order_by(Region.name))
    return [RegionSummary(r.id, r.name, r.code, r.delivery_fee) for r in rows]


async def find_region(
    session: AsyncSession, *, region_id: int | None = None, name: str | None = None
) -> RegionSummary | None:
    region: Region | None = None
    if region_id is not None:
        region = await session.get(Region, region_id)
    elif name:
        region = await session.scalar(select(Region).where(func.lower(Region.name) == name.strip().lower()))
    return RegionSummary(region.id, region.name, region.code, region.delivery_fee) if region else None
