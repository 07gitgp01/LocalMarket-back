from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, require_admin, require_vendor
from app.core.database import get_session
from app.core.exceptions import NotFoundError
from app.modules.analytics.service import AnalyticsService
from app.modules.vendors import api as vendors_api

Session = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(prefix="/stats", tags=["analytics"])


@router.get("/public")
async def public_stats(session: Session):
    """Chiffres clés de la vitrine (accueil)."""
    return await AnalyticsService(session).public()


@router.get("/admin", dependencies=[Depends(require_admin)])
async def admin_stats(session: Session):
    return await AnalyticsService(session).admin()


@router.get("/vendor")
async def my_vendor_stats(principal: Annotated[Principal, Depends(require_vendor)], session: Session):
    vendor = await vendors_api.get_vendor_for_user(session, principal.id)
    if vendor is None:
        raise NotFoundError("Aucune boutique associée à ce compte", code="vendor_not_found")
    return await AnalyticsService(session).vendor(vendor.id)


@router.get("/vendors/{vendor_id}", dependencies=[Depends(require_admin)])
async def vendor_stats(vendor_id: int, session: Session):
    return await AnalyticsService(session).vendor(vendor_id)


@router.get("/regions")
async def regions_stats(session: Session):
    return await AnalyticsService(session).regions()


@router.get("/regions/{region_id}")
async def region_stats(region_id: int, session: Session):
    return await AnalyticsService(session).region(region_id)
