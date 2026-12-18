from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal, require_admin, require_vendor
from app.core.config import settings
from app.core.database import get_session
from app.core.exceptions import NotFoundError
from app.core.schemas import Page, PageParams
from app.modules.orders.payouts import PayoutService
from app.modules.orders.schemas import (
    CancelIn,
    CashRemittanceIn,
    CashRemittanceOut,
    CashToRemitOut,
    EarningsOut,
    OrderCreate,
    OrderOut,
    PayoutIn,
    PayoutOut,
    ShippingQuoteIn,
    ShippingQuoteOut,
    StatusUpdate,
)
from app.modules.orders.service import DELIVERY_DAYS, OrderService, compute_shipping
from app.modules.vendors import api as vendors_api

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[Principal, Depends(get_principal)]

router = APIRouter(prefix="/orders", tags=["orders"])


@router.post("/shipping-quote", response_model=ShippingQuoteOut)
async def shipping_quote(data: ShippingQuoteIn, session: Session):
    cost = await compute_shipping(session, data.subtotal, data.region, data.delivery_method)
    return ShippingQuoteOut(
        shipping_cost=cost,
        free_shipping_threshold=settings.FREE_SHIPPING_THRESHOLD,
        estimated_days=DELIVERY_DAYS[data.delivery_method],
    )


@router.post("", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
async def place_order(data: OrderCreate, principal: CurrentUser, session: Session):
    return await OrderService(session).place(data, principal)


@router.get("", response_model=Page[OrderOut])
async def list_orders(
    principal: CurrentUser,
    session: Session,
    params: Annotated[PageParams, Depends()],
    status_: Annotated[str | None, Query(alias="status")] = None,
    q: str | None = None,
    user_id: Annotated[int | None, Query(alias="userId")] = None,
):
    """Client : ses commandes. Admin : toutes (filtrables par userId)."""
    scope_user = user_id if principal.is_admin else principal.id
    items, total = await OrderService(session).list(
        params, user_id=scope_user, status=status_, q=q, with_customer=principal.is_admin
    )
    return Page.build(items, total, params)


@router.get("/vendor", response_model=Page[OrderOut])
async def vendor_orders(
    principal: Annotated[Principal, Depends(require_vendor)],
    session: Session,
    params: Annotated[PageParams, Depends()],
    status_: Annotated[str | None, Query(alias="status")] = None,
    q: str | None = None,
):
    """Commandes contenant au moins un article de la boutique du vendeur connecté."""
    vendor = await vendors_api.get_vendor_for_user(session, principal.id)
    if vendor is None:
        raise NotFoundError("Aucune boutique associée à ce compte", code="vendor_not_found")
    items, total = await OrderService(session).list(
        params, vendor_id=vendor.id, status=status_, q=q, with_customer=True
    )
    return Page.build(items, total, params)


async def _my_vendor_id(session: AsyncSession, principal: Principal) -> int:
    vendor = await vendors_api.get_vendor_for_user(session, principal.id)
    if vendor is None:
        raise NotFoundError("Aucune boutique associée à ce compte", code="vendor_not_found")
    return vendor.id


# --- Soldes et reversements (déclarés avant /{order_id}) ----------------------
@router.get("/vendor/earnings", response_model=EarningsOut)
async def my_earnings(principal: Annotated[Principal, Depends(require_vendor)], session: Session):
    """Solde de la boutique : en cours, disponible au reversement, déjà reversé."""
    return await PayoutService(session).earnings(await _my_vendor_id(session, principal))


@router.get("/payouts", response_model=Page[PayoutOut])
async def list_payouts(
    principal: Annotated[Principal, Depends(require_vendor)],
    session: Session,
    params: Annotated[PageParams, Depends()],
    vendor_id: Annotated[int | None, Query(alias="vendorId")] = None,
):
    """Admin : tous les reversements (filtrables). Vendeur : les siens."""
    scope = vendor_id if principal.is_admin else await _my_vendor_id(session, principal)
    rows, total = await PayoutService(session).list(params, scope)
    shops = await vendors_api.get_vendor_summaries(session, {p.vendor_id for p in rows})
    items = [
        PayoutOut.model_validate(p).model_copy(
            update={"shop_name": shops[p.vendor_id].shop_name if p.vendor_id in shops else None}
        )
        for p in rows
    ]
    return Page.build(items, total, params)


@router.get("/payouts/due", dependencies=[Depends(require_admin)])
async def payouts_due(session: Session):
    """Boutiques ayant un solde disponible au reversement."""
    return await PayoutService(session).due()


@router.post("/payouts", response_model=PayoutOut, status_code=status.HTTP_201_CREATED)
async def create_payout(data: PayoutIn, principal: Annotated[Principal, Depends(require_admin)], session: Session):
    """Enregistre un reversement (le virement mobile money est effectué par la finance)."""
    return await PayoutService(session).create(data.vendor_id, data.method, data.note, principal.id)


@router.get("/cash-remittances/pending", response_model=list[CashToRemitOut], dependencies=[Depends(require_admin)])
async def cash_to_remit(session: Session):
    """Espèces encaissées par les livreurs, pas encore rendues à LocalMarket."""
    return await PayoutService(session).cash_to_remit()


@router.post("/cash-remittances", response_model=CashRemittanceOut)
async def remit_cash(data: CashRemittanceIn, principal: Annotated[Principal, Depends(require_admin)], session: Session):
    """Remise de caisse : ces colis deviennent reversables aux boutiques."""
    return await PayoutService(session).remit_cash(data.vendor_order_ids, principal.id)


@router.get("/{order_id}", response_model=OrderOut)
async def get_order(order_id: int, principal: CurrentUser, session: Session):
    return await OrderService(session).get_for(order_id, principal)


@router.patch("/{order_id}/status", response_model=OrderOut)
async def update_order_status(
    order_id: int, data: StatusUpdate, principal: Annotated[Principal, Depends(require_vendor)], session: Session
):
    return await OrderService(session).change_status(order_id, data.status, principal, data.note)


@router.post("/{order_id}/cancel", response_model=OrderOut)
async def cancel_order(order_id: int, data: CancelIn, principal: CurrentUser, session: Session):
    return await OrderService(session).cancel(order_id, principal, data.reason)
