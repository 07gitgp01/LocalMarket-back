from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.config import settings
from app.core.events import bus
from app.core.exceptions import BusinessRuleError, ForbiddenError, NotFoundError
from app.core.schemas import PageParams
from app.modules.catalog import api as catalog_api
from app.modules.geo import api as geo_api
from app.modules.orders import events
from app.modules.orders.models import Order, OrderItem, OrderStatusHistory
from app.modules.orders.schemas import OrderCreate, OrderOut
from app.modules.users import api as users_api
from app.modules.vendors import api as vendors_api

# Machine à états : statut courant -> statuts atteignables
TRANSITIONS: dict[str, set[str]] = {
    "pending": {"confirmed", "processing", "cancelled"},
    "confirmed": {"processing", "shipped", "cancelled"},
    "processing": {"shipped", "cancelled"},
    "shipped": {"delivered"},
    "delivered": {"refunded"},
    "cancelled": set(),
    "refunded": set(),
}
VENDOR_ALLOWED = {"confirmed", "processing", "shipped", "delivered"}
CUSTOMER_CANCELLABLE = {"pending", "confirmed"}
DELIVERY_DAYS = {"standard": 3, "express": 1, "pickup": 1}


async def compute_shipping(session: AsyncSession, subtotal: int, region: str | None, method: str) -> int:
    if method == "pickup":
        return 0
    found = await geo_api.find_region(session, name=region) if region else None
    base = found.delivery_fee if found else settings.DEFAULT_SHIPPING_FEE
    if method == "express":
        return base + settings.EXPRESS_SHIPPING_SURCHARGE
    return 0 if subtotal >= settings.FREE_SHIPPING_THRESHOLD else base


def _order_number() -> str:
    return f"LM-{datetime.now(UTC):%y%m%d}-{secrets.token_hex(3).upper()}"


class OrderService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Création ------------------------------------------------------------
    async def place(self, data: OrderCreate, principal: Principal) -> dict:
        quantities: dict[int, int] = {}
        for item in data.items:
            quantities[item.product_id] = quantities.get(item.product_id, 0) + item.quantity

        snapshots = await catalog_api.reserve_stock(self.session, quantities)
        subtotal = sum(snapshots[pid].price * qty for pid, qty in quantities.items())
        address = data.shipping_address.model_dump(by_alias=True)
        region = await geo_api.find_region(self.session, name=data.shipping_address.region)
        shipping = await compute_shipping(self.session, subtotal, data.shipping_address.region, data.delivery_method)

        order = Order(
            order_number=_order_number(),
            user_id=principal.id,
            region_id=region.id if region else None,
            status="pending",
            payment_method=data.payment_method,
            payment_status="pending",
            delivery_method=data.delivery_method,
            subtotal=subtotal,
            shipping_cost=shipping,
            total=subtotal + shipping,
            shipping_address=address,
            notes=data.notes,
            estimated_delivery_date=datetime.now(UTC) + timedelta(days=DELIVERY_DAYS[data.delivery_method]),
            items=[
                OrderItem(
                    product_id=pid,
                    vendor_id=snapshots[pid].vendor_id,
                    name=snapshots[pid].name,
                    unit=snapshots[pid].unit,
                    image=snapshots[pid].image,
                    price=snapshots[pid].price,
                    quantity=qty,
                    total=snapshots[pid].price * qty,
                )
                for pid, qty in quantities.items()
            ],
            history=[OrderStatusHistory(status="pending", note="Commande passée", actor_id=principal.id)],
        )
        self.session.add(order)
        await self.session.commit()

        await catalog_api.after_stock_change(self.session, set(quantities))
        await bus.publish(
            events.ORDER_PLACED,
            order_id=order.id,
            order_number=order.order_number,
            user_id=order.user_id,
            total=order.total,
            payment_method=order.payment_method,
            vendor_ids=order.vendor_ids,
            product_ids=list(quantities),
        )
        return await self.to_out(order)

    # --- Lecture -------------------------------------------------------------
    async def get(self, order_id: int) -> Order:
        order = await self.session.get(Order, order_id)
        if order is None:
            raise NotFoundError("Commande introuvable")
        return order

    async def get_for(self, order_id: int, principal: Principal) -> dict:
        order = await self.get(order_id)
        if principal.is_admin or order.user_id == principal.id:
            return await self.to_out(order, with_customer=principal.is_admin)
        vendor = await vendors_api.get_vendor_for_user(self.session, principal.id)
        if vendor and vendor.id in order.vendor_ids:
            return await self.to_out(order, vendor_id=vendor.id, with_customer=True)
        raise NotFoundError("Commande introuvable")

    async def list(
        self,
        params: PageParams,
        *,
        user_id: int | None = None,
        vendor_id: int | None = None,
        status: str | None = None,
        q: str | None = None,
        with_customer: bool = False,
    ) -> tuple[list[dict], int]:
        stmt = select(Order)
        if user_id is not None:
            stmt = stmt.where(Order.user_id == user_id)
        if vendor_id is not None:
            stmt = stmt.where(Order.id.in_(select(OrderItem.order_id).where(OrderItem.vendor_id == vendor_id)))
        if status:
            stmt = stmt.where(Order.status.in_(status.split(",")))
        if q:
            stmt = stmt.where(func.lower(Order.order_number).like(f"%{q.lower()}%"))
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = list(
            await self.session.scalars(
                stmt.order_by(Order.created_at.desc(), Order.id.desc()).offset(params.offset).limit(params.size)
            )
        )
        customers = await users_api.get_user_summaries(self.session, {o.user_id for o in rows}) if with_customer else {}
        return [await self.to_out(o, vendor_id=vendor_id, customers=customers) for o in rows], total or 0

    async def to_out(
        self, order: Order, *, vendor_id: int | None = None, with_customer: bool = False, customers: dict | None = None
    ) -> dict:
        out = OrderOut.model_validate(order)
        if vendor_id is not None:
            # Un vendeur ne voit que ses lignes de la commande.
            out.items = [i for i in out.items if i.vendor_id == vendor_id]
            out.vendor_subtotal = sum(i.total for i in out.items)
        if customers is None and with_customer:
            customers = await users_api.get_user_summaries(self.session, {order.user_id})
        if customers:
            c = customers.get(order.user_id)
            if c:
                out.customer = {
                    "id": c.id,
                    "firstName": c.first_name,
                    "lastName": c.last_name,
                    "email": c.email,
                    "phone": c.phone,
                }
        return out.model_dump(mode="json", by_alias=True)

    # --- Cycle de vie --------------------------------------------------------
    async def change_status(
        self, order_id: int, new_status: str, principal: Principal, note: str | None = None
    ) -> dict:
        order = await self.get(order_id)
        vendor_id: int | None = None
        if not principal.is_admin:
            vendor = await vendors_api.get_vendor_for_user(self.session, principal.id)
            if vendor is None or vendor.id not in order.vendor_ids:
                raise ForbiddenError("Vous ne pouvez pas modifier cette commande")
            if new_status not in VENDOR_ALLOWED:
                raise ForbiddenError("Statut réservé à l'administration")
            vendor_id = vendor.id
        await self._transition(order, new_status, principal.id, note)
        # Un vendeur ne reçoit que ses propres lignes, comme dans /orders/vendor.
        return await self.to_out(order, vendor_id=vendor_id, with_customer=True)

    async def cancel(self, order_id: int, principal: Principal, reason: str | None) -> dict:
        order = await self.get(order_id)
        if order.user_id != principal.id and not principal.is_admin:
            raise NotFoundError("Commande introuvable")
        if not principal.is_admin and order.status not in CUSTOMER_CANCELLABLE:
            raise BusinessRuleError("Cette commande ne peut plus être annulée")
        order.cancel_reason = reason
        await self._transition(order, "cancelled", principal.id, reason)
        return await self.to_out(order)

    async def _transition(self, order: Order, new_status: str, actor_id: int | None, note: str | None) -> None:
        previous = order.status
        if new_status not in TRANSITIONS.get(previous, set()):
            raise BusinessRuleError(f"Transition impossible : {previous} → {new_status}", code="invalid_transition")
        order.status = new_status
        now = datetime.now(UTC)
        if new_status == "delivered":
            order.delivery_date = now
        if new_status == "cancelled":
            order.cancelled_at = now
            await catalog_api.release_stock(self.session, {i.product_id: i.quantity for i in order.items})
        if new_status == "refunded":
            order.payment_status = "refunded"
        order.history.append(OrderStatusHistory(status=new_status, note=note, actor_id=actor_id))
        await self.session.commit()
        if new_status == "cancelled":
            await catalog_api.after_stock_change(self.session, {i.product_id for i in order.items})
        await bus.publish(
            events.ORDER_STATUS_CHANGED,
            order_id=order.id,
            order_number=order.order_number,
            user_id=order.user_id,
            previous_status=previous,
            status=new_status,
            payment_method=order.payment_method,
            vendor_ids=order.vendor_ids,
            note=note,
        )

    # --- Paiement (appelé par handlers) --------------------------------------
    async def mark_paid(self, order_id: int, transaction_id: str | None) -> None:
        order = await self.session.get(Order, order_id)
        if order is None or order.payment_status == "paid":
            return
        order.payment_status = "paid"
        order.transaction_id = transaction_id
        if order.status == "pending":
            await self._transition(order, "confirmed", None, "Paiement reçu")
        else:
            await self.session.commit()

    async def mark_payment_failed(self, order_id: int) -> None:
        order = await self.session.get(Order, order_id)
        if order and order.payment_status == "pending":
            order.payment_status = "failed"
            await self.session.commit()
