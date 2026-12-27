from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_admin
from app.core.database import get_session
from app.modules.geo.schemas import RegionCreate, RegionOut, RegionUpdate
from app.modules.geo.service import RegionService

Session = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(prefix="/regions", tags=["regions"])


@router.get("", response_model=list[RegionOut])
async def list_regions(session: Session, is_active: bool | None = None):
    # Liste courte (17 régions au Burkina Faso) : pas de pagination, mise en cache 1 h.
    return await RegionService(session).list(active_only=bool(is_active))


@router.get("/{region_id}", response_model=RegionOut)
async def get_region(region_id: int, session: Session):
    return await RegionService(session).get(region_id)


@router.post("", response_model=RegionOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin)])
async def create_region(data: RegionCreate, session: Session):
    return await RegionService(session).create(data)


@router.patch("/{region_id}", response_model=RegionOut, dependencies=[Depends(require_admin)])
async def update_region(region_id: int, data: RegionUpdate, session: Session):
    return await RegionService(session).update(region_id, data)


@router.delete("/{region_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_admin)])
async def delete_region(region_id: int, session: Session):
    await RegionService(session).delete(region_id)
