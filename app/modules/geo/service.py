from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import cache
from app.core.exceptions import ConflictError, NotFoundError
from app.modules.geo.models import Region
from app.modules.geo.schemas import RegionCreate, RegionOut, RegionUpdate

CACHE_NS = "regions"


def _apply(region: Region, data: dict) -> None:
    coords = data.pop("coordinates", None)
    if coords is not None:
        region.latitude, region.longitude = coords["lat"], coords["lng"]
    for field, value in data.items():
        setattr(region, field, value)


class RegionService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self, active_only: bool = False) -> list[dict]:
        async def load() -> list[dict]:
            stmt = select(Region).order_by(Region.name)
            if active_only:
                stmt = stmt.where(Region.is_active.is_(True))
            rows = await self.session.scalars(stmt)
            return [RegionOut.model_validate(r).model_dump(mode="json", by_alias=True) for r in rows]

        return await cache.get_or_set(CACHE_NS, f"list:{active_only}", load, ttl=3600)

    async def get(self, region_id: int) -> Region:
        region = await self.session.get(Region, region_id)
        if region is None:
            raise NotFoundError("Région introuvable")
        return region

    async def create(self, data: RegionCreate) -> Region:
        if await self.session.scalar(select(Region.id).where(Region.code == data.code)):
            raise ConflictError("Ce code région existe déjà")
        region = Region()
        _apply(region, data.model_dump())
        self.session.add(region)
        await self.session.commit()
        await cache.invalidate(CACHE_NS)
        return region

    async def update(self, region_id: int, data: RegionUpdate) -> Region:
        region = await self.get(region_id)
        _apply(region, data.model_dump(exclude_unset=True))
        await self.session.commit()
        await cache.invalidate(CACHE_NS)
        return region

    async def delete(self, region_id: int) -> None:
        region = await self.get(region_id)
        await self.session.delete(region)
        await self.session.commit()
        await cache.invalidate(CACHE_NS)
