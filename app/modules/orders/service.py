from __future__ import annotations

import secrets
from collections import defaultdict
from dataclasses import dataclass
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
from app.modules.orders.models import (
    Order,
    OrderItem,
    OrderStatusHistory,
    VendorOrder,
    VendorOrderHistory,
)
from app.modules.orders.schemas import OrderCreate, OrderOut, VendorOrderOut
from app.modules.users import api as users_api
from app.modules.vendors import api as vendors_api

# Machine à états d'une sous-commande. Le statut de la commande client en est dérivé.
TRANSITIONS: dict[str, set[str]] = {
    "pending": {"confirmed", "processing", "cancelled"},
    "confirmed": {"processing", "shipped", "cancelled"},
    "processing": {"shipped", "cancelled"},
    "shipped": {"delivered"},
    "delivered": {"refunded"},
    "cancelled": set(),
    "refunded": set(),
}
# Un vendeur peut annuler SA sous-commande (rupture de stock…) tant qu'elle n'est pas expédiée.
VENDOR_ALLOWED = {"confirmed", "processing", "shipped", "delivered", "cancelled"}
CUSTOMER_CANCELLABLE = {"pending", "confirmed"}
DELIVERY_DAYS = {"standard": 3, "express": 1, "pickup": 1}
PROGRESS = ["pending", "confirmed", "processing", "shipped", "delivered"]
CLOSED = {"cancelled", "refunded"}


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


def split_into_vendor_orders(order: Order, commission_rate: float, status: str = "pending") -> None:
    """Répartit les lignes d'une commande en une sous-commande par boutique (numérotation stable)."""
    by_vendor: dict[int, list[OrderItem]] = defaultdict(list)
    for item in order.items:
        by_vendor[item.vendor_id].append(item)
    for index, (vendor_id, items) in enumerate(sorted(by_vendor.items()), start=1):
        subtotal = sum(i.total for i in items)
        commission = round(subtotal * commission_rate)
        sub = VendorOrder(
            vendor_id=vendor_id,
            number=f"{order.order_number}-{index}",
            status=status,
            subtotal=subtotal,
            commission_rate=commission_rate,
            commission_amount=commission,
            payout_amount=subtotal - commission,
            history=[VendorOrderHistory(status=status, note="Commande reçue")],
        )
        for item in items:
            item.vendor_order = sub
        order.vendor_orders.append(sub)


def cash_due(order: Order, vo: VendorOrder) -> int | None:
    """Espèces à remettre au livreur pour un colis, None si rien à encaisser.

    Sous-total du colis, plus les frais de livraison sur UN seul colis : le premier
    remis (à la livraison) ; avant toute remise, celui qui est le plus avancé.
    Ainsi les frais sont toujours encaissés, même si un autre colis est annulé ensuite.
    """
    if order.payment_method != "cash_on_delivery" or order.payment_status == "paid" or vo.status in CLOSED:
        return None
    if vo.cash_collected_at is not None:
        return None
    if any(s.cash_collected_at is not None for s in order.vendor_orders):
        return vo.subtotal  # frais déjà encaissés avec un autre colis
    active = [s for s in order.vendor_orders if s.status not in CLOSED]
    carrier = max(active, key=lambda s: (PROGRESS.index(s.status), -s.id))
    return vo.subtotal + (order.shipping_cost if carrier is vo else 0)


def _cash_due_on_delivery(order: Order, vo: VendorOrder) -> int | None:
    """Au moment de la remise : le premier colis livré emporte les frais de livraison."""
    due = cash_due(order, vo)
    if due is None or any(s.cash_collected_at is not None for s in order.vendor_orders):
        return due
    return vo.subtotal + order.shipping_cost


def derive_status(statuses: list[str]) -> str:
    """Statut client = avancement de la sous-commande active la plus en retard."""
    if statuses and all(s == "refunded" for s in statuses):
        return "refunded"
    active = [s for s in statuses if s not in CLOSED]
    if not active:
        return "refunded" if "refunded" in statuses else "cancelled"
    return PROGRESS[min(PROGRESS.index(s) for s in active)]


@dataclass
class _SubChange:
    vendor_order: VendorOrder
    previous: str
    status: str
    note: str | None
    by_customer: bool


class OrderService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self._changes: list[_SubChange] = []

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
        split_into_vendor_orders(order, settings.MARKETPLACE_COMMISSION_RATE)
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
            # Vue vendeur : le filtre porte sur le statut de SA sous-commande.
            mine = select(VendorOrder.order_id).where(VendorOrder.vendor_id == vendor_id)
            if status:
                mine = mine.where(VendorOrder.status.in_(status.split(",")))
            stmt = stmt.where(Order.id.in_(mine))
        elif status:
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
        shops = await self._shop_names(rows)
        items = [await self.to_out(o, vendor_id=vendor_id, customers=customers, shops=shops) for o in rows]
        return items, total or 0

    async def _shop_names(self, orders: list[Order]) -> dict[int, str]:
        ids = {vo.vendor_id for o in orders for vo in o.vendor_orders}
        summaries = await vendors_api.get_vendor_summaries(self.session, ids)
        return {vid: s.shop_name for vid, s in summaries.items()}

    async def to_out(
        self,
        order: Order,
        *,
        vendor_id: int | None = None,
        with_customer: bool = False,
        customers: dict | None = None,
        shops: dict[int, str] | None = None,
    ) -> dict:
        out = OrderOut.model_validate(order)
        if shops is None:
            shops = await self._shop_names([order])
        subs = [
            VendorOrderOut.model_validate(vo).model_copy(
                update={"shop_name": shops.get(vo.vendor_id), "cash_due": cash_due(order, vo)}
            )
            for vo in order.vendor_orders
        ]
        if vendor_id is not None:
            # Un vendeur ne voit que sa sous-commande : ses lignes, son statut, son historique.
            out.items = [i for i in out.items if i.vendor_id == vendor_id]
            out.vendor_subtotal = sum(i.total for i in out.items)
            subs = [s for s in subs if s.vendor_id == vendor_id]
            if subs:
                out.status = subs[0].status
                out.history = subs[0].history
        out.vendor_orders = subs
        if customers is None and with_customer:
            customers = await users_api.get_user_summaries(self.session, {order.user_id})
        if customers and (c := customers.get(order.user_id)):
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
        """Vendeur : fait avancer SA sous-commande. Admin : toutes les sous-commandes qui le permettent."""
        order = await self.get(order_id)
        if principal.is_admin:
            if new_status == "refunded":
                if order.status != "delivered":
                    raise BusinessRuleError("Seule une commande livrée peut être remboursée", code="invalid_transition")
                targets = [vo for vo in order.vendor_orders if vo.status == "delivered"]
            else:
                targets = [vo for vo in order.vendor_orders if new_status in TRANSITIONS.get(vo.status, set())]
            if not targets:
                raise BusinessRuleError(
                    f"Transition impossible : {order.status} → {new_status}", code="invalid_transition"
                )
            for vo in targets:
                await self._transition_sub(order, vo, new_status, principal.id, note)
            await self._commit_and_publish(order, principal.id, note)
            return await self.to_out(order, with_customer=True)

        vendor = await vendors_api.get_vendor_for_user(self.session, principal.id)
        mine = next((vo for vo in order.vendor_orders if vendor and vo.vendor_id == vendor.id), None)
        if mine is None:
            raise ForbiddenError("Vous ne pouvez pas modifier cette commande")
        if new_status not in VENDOR_ALLOWED:
            raise ForbiddenError("Statut réservé à l'administration")
        await self._transition_sub(order, mine, new_status, principal.id, note)
        await self._commit_and_publish(order, principal.id, note)
        return await self.to_out(order, vendor_id=mine.vendor_id, with_customer=True)

    async def cancel(self, order_id: int, principal: Principal, reason: str | None) -> dict:
        """Annulation par le client (ou l'admin) de toutes les sous-commandes encore annulables."""
        order = await self.get(order_id)
        if order.user_id != principal.id and not principal.is_admin:
            raise NotFoundError("Commande introuvable")
        if not principal.is_admin and order.status not in CUSTOMER_CANCELLABLE:
            raise BusinessRuleError("Cette commande ne peut plus être annulée")
        targets = [vo for vo in order.vendor_orders if "cancelled" in TRANSITIONS.get(vo.status, set())]
        if not targets:
            raise BusinessRuleError("Cette commande ne peut plus être annulée", code="invalid_transition")
        order.cancel_reason = reason
        for vo in targets:
            await self._transition_sub(order, vo, "cancelled", principal.id, reason, by_customer=True)
        await self._commit_and_publish(order, principal.id, reason)
        return await self.to_out(order)

    async def _transition_sub(
        self,
        order: Order,
        vo: VendorOrder,
        new_status: str,
        actor_id: int | None,
        note: str | None,
        *,
        by_customer: bool = False,
    ) -> None:
        """Applique une transition à une sous-commande (sans commit)."""
        previous = vo.status
        if new_status not in TRANSITIONS.get(previous, set()):
            raise BusinessRuleError(f"Transition impossible : {previous} → {new_status}", code="invalid_transition")
        now = datetime.now(UTC)
        vo.status = new_status
        if new_status == "shipped":
            vo.shipped_at = now
        elif new_status == "delivered":
            if (amount := _cash_due_on_delivery(order, vo)) is not None:
                # Remise du colis contre espèces, au livreur LocalMarket : la plateforme
                # garde l'argent puis reverse au vendeur sa part, commission déduite.
                vo.cash_collected_by = "platform"
                vo.cash_collected_amount = amount
                vo.cash_collected_at = now
            vo.delivered_at = now
        elif new_status == "cancelled":
            vo.cancelled_at, vo.cancel_reason = now, note
            await catalog_api.release_stock(self.session, {i.product_id: i.quantity for i in vo.items})
            if order.payment_status == "paid":
                # Annulation après paiement : la part de cette boutique est à rembourser au client.
                order.refund_due += vo.subtotal
        vo.history.append(VendorOrderHistory(status=new_status, note=note, actor_id=actor_id))
        self._changes.append(_SubChange(vo, previous, new_status, note, by_customer))

    async def _commit_and_publish(self, order: Order, actor_id: int | None, note: str | None) -> None:
        """Recalcule le statut client, commit, puis publie (sous-commandes, puis commande)."""
        previous = order.status
        new_status = derive_status([vo.status for vo in order.vendor_orders])
        if new_status != previous:
            now = datetime.now(UTC)
            order.status = new_status
            if new_status == "delivered":
                order.delivery_date = now
            elif new_status == "cancelled":
                order.cancelled_at = now
            elif new_status == "refunded":
                order.payment_status = "refunded"
            order.history.append(OrderStatusHistory(status=new_status, note=note, actor_id=actor_id))
        await self.session.commit()

        changes, self._changes = self._changes, []
        released = {i.product_id for c in changes if c.status == "cancelled" for i in c.vendor_order.items}
        if released:
            await catalog_api.after_stock_change(self.session, released)
        for c in changes:
            await bus.publish(
                events.VENDOR_ORDER_STATUS_CHANGED,
                vendor_order_id=c.vendor_order.id,
                number=c.vendor_order.number,
                order_id=order.id,
                order_number=order.order_number,
                user_id=order.user_id,
                vendor_id=c.vendor_order.vendor_id,
                previous_status=c.previous,
                status=c.status,
                note=c.note,
                is_partial=len(order.vendor_orders) > 1,
                by_customer=c.by_customer,
                amount=c.vendor_order.subtotal,
                refund_due=order.refund_due,
            )
        if new_status != previous:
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
        for vo in order.vendor_orders:
            if vo.status == "pending":
                await self._transition_sub(order, vo, "confirmed", None, "Paiement reçu")
        await self._commit_and_publish(order, None, "Paiement reçu")

    async def mark_payment_failed(self, order_id: int) -> None:
        order = await self.session.get(Order, order_id)
        if order and order.payment_status == "pending":
            order.payment_status = "failed"
            await self.session.commit()
