from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_optional_principal, get_principal, require_admin
from app.core.database import get_session
from app.core.schemas import Page, PageParams
from app.modules.vendors.schemas import ReasonIn, RejectIn, VendorAdminOut, VendorIn, VendorOut, VendorUpdate
from app.modules.vendors.service import VendorService

Session = Annotated[AsyncSession, Depends(get_session)]

router = APIRouter(prefix="/vendors", tags=["vendors"])


@router.get("", response_model=Page[VendorAdminOut])
async def list_vendors(
    session: Session,
    params: Annotated[PageParams, Depends()],
    principal: Annotated[Principal | None, Depends(get_optional_principal)],
    status_: Annotated[str | None, Query(alias="status")] = None,
    region_id: Annotated[int | None, Query(alias="regionId")] = None,
    region: str | None = None,
    category: str | None = None,
    q: str | None = None,
    sort: Annotated[str | None, Query(pattern="^(name|date|rating|products)$")] = None,
):
    # Le public ne voit que les boutiques actives ; l'admin peut filtrer librement.
    is_admin = principal is not None and principal.is_admin
    effective_status = (status_ or None) if is_admin else "active"
    items, total = await VendorService(session).list(
        params, status=effective_status, region_id=region_id, region=region, category=category, q=q, sort=sort
    )
    if is_admin:
        return Page.build([VendorAdminOut.model_validate(v) for v in items], total, params)
    public = [VendorAdminOut(**VendorOut.model_validate(v).model_dump()) for v in items]
    return Page.build(public, total, params)


@router.get("/me", response_model=VendorAdminOut)
async def my_vendor(principal: Annotated[Principal, Depends(get_principal)], session: Session):
    return await VendorService(session).get_by_user(principal.id)


@router.post("", response_model=VendorAdminOut, status_code=status.HTTP_201_CREATED)
async def apply_as_vendor(data: VendorIn, principal: Annotated[Principal, Depends(get_principal)], session: Session):
    return await VendorService(session).apply(principal.id, data)


@router.get("/{vendor_id}", response_model=VendorOut)
async def get_vendor(
    vendor_id: int,
    session: Session,
    principal: Annotated[Principal | None, Depends(get_optional_principal)],
):
    return await VendorService(session).get_public(vendor_id, principal)


@router.patch("/{vendor_id}", response_model=VendorAdminOut)
async def update_vendor(
    vendor_id: int, data: VendorUpdate, principal: Annotated[Principal, Depends(get_principal)], session: Session
):
    return await VendorService(session).update(vendor_id, data, principal)


@router.post("/{vendor_id}/approve", response_model=VendorAdminOut, dependencies=[Depends(require_admin)])
async def approve_vendor(vendor_id: int, session: Session):
    return await VendorService(session).approve(vendor_id)


@router.post("/{vendor_id}/reject", response_model=VendorAdminOut, dependencies=[Depends(require_admin)])
async def reject_vendor(vendor_id: int, data: RejectIn, session: Session):
    return await VendorService(session).reject(vendor_id, data.reason)


@router.post("/{vendor_id}/suspend", response_model=VendorAdminOut, dependencies=[Depends(require_admin)])
async def suspend_vendor(vendor_id: int, data: ReasonIn, session: Session):
    return await VendorService(session).suspend(vendor_id, data.reason)


@router.post("/{vendor_id}/reactivate", response_model=VendorAdminOut, dependencies=[Depends(require_admin)])
async def reactivate_vendor(vendor_id: int, session: Session):
    return await VendorService(session).reactivate(vendor_id)


@router.delete("/{vendor_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_admin)])
async def delete_vendor(vendor_id: int, session: Session):
    await VendorService(session).delete(vendor_id)
