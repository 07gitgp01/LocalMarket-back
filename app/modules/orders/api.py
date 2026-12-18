"""Interface publique du module orders (utilisée par payments, reviews, analytics)."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.orders.models import Order, OrderItem, VendorOrder

REVENUE_STATUSES = ("confirmed", "processing", "shipped", "delivered")


@dataclass(frozen=True, slots=True)
class OrderPaymentInfo:
    id: int
    order_number: str
    user_id: int
    total: int
    payment_method: str
    payment_status: str
    status: str
    # Montant réellement dû : total moins les sous-commandes annulées
    amount_due: int = 0


async def get_order_payment_info(session: AsyncSession, order_id: int) -> OrderPaymentInfo | None:
    order = await session.get(Order, order_id)
    if order is None:
        return None
    return OrderPaymentInfo(
        order.id,
        order.order_number,
        order.user_id,
        order.total,
        order.payment_method,
        order.payment_status,
        order.status,
        order.total - sum(vo.subtotal for vo in order.vendor_orders if vo.status == "cancelled"),
    )


async def set_payment_method(session: AsyncSession, order_id: int, method: str) -> None:
    """Le client change de moyen de paiement avant de payer (ex. Wave → espèces)."""
    order = await session.get(Order, order_id)
    if order is not None and order.payment_status != "paid" and order.payment_method != method:
        order.payment_method = method
        if order.payment_status == "failed":
            order.payment_status = "pending"


async def has_purchased(session: AsyncSession, user_id: int, product_id: int) -> bool:
    found = await session.scalar(
        select(OrderItem.id)
        .join(Order, Order.id == OrderItem.order_id)
        .join(VendorOrder, VendorOrder.id == OrderItem.vendor_order_id)
        .where(Order.user_id == user_id, OrderItem.product_id == product_id, VendorOrder.status == "delivered")
        .limit(1)
    )
    return found is not None


# --- Agrégats pour analytics -------------------------------------------------
async def order_totals(session: AsyncSession, *, region_id: int | None = None) -> dict:
    base = select(Order)
    if region_id is not None:
        base = base.where(Order.region_id == region_id)
    sub = base.subquery()
    by_status = dict((await session.execute(select(sub.c.status, func.count()).group_by(sub.c.status))).all())
    revenue = await session.scalar(
        select(func.coalesce(func.sum(sub.c.total), 0)).where(sub.c.status.in_(REVENUE_STATUSES))
    )
    count = sum(by_status.values())
    return {"count": count, "byStatus": by_status, "revenue": int(revenue or 0)}


async def vendor_totals(session: AsyncSession, vendor_id: int) -> dict:
    lines = (
        select(OrderItem.order_id, OrderItem.total, OrderItem.quantity, VendorOrder.status, Order.user_id)
        .join(Order, Order.id == OrderItem.order_id)
        .join(VendorOrder, VendorOrder.id == OrderItem.vendor_order_id)
        .where(OrderItem.vendor_id == vendor_id)
        .subquery()
    )
    by_status = dict(
        (
            await session.execute(
                select(lines.c.status, func.count(func.distinct(lines.c.order_id))).group_by(lines.c.status)
            )
        ).all()
    )
    revenue, units = (
        await session.execute(
            select(func.coalesce(func.sum(lines.c.total), 0), func.coalesce(func.sum(lines.c.quantity), 0)).where(
                lines.c.status.in_(REVENUE_STATUSES)
            )
        )
    ).one()
    customers = await session.scalar(select(func.count(func.distinct(lines.c.user_id))))
    return {
        "count": sum(by_status.values()),
        "byStatus": by_status,
        "revenue": int(revenue),
        "unitsSold": int(units),
        "customers": customers or 0,
    }


async def sales_by_month(session: AsyncSession, since: datetime, *, vendor_id: int | None = None) -> list[dict]:
    """Chiffre d'affaires et nombre de commandes par mois (YYYY-MM)."""
    if vendor_id is None:
        rows = await session.execute(
            select(Order.created_at, Order.total).where(Order.created_at >= since, Order.status.in_(REVENUE_STATUSES))
        )
    else:
        rows = await session.execute(
            select(Order.created_at, VendorOrder.subtotal)
            .join(VendorOrder, VendorOrder.order_id == Order.id)
            .where(
                Order.created_at >= since,
                VendorOrder.status.in_(REVENUE_STATUSES),
                VendorOrder.vendor_id == vendor_id,
            )
        )
    buckets: dict[str, dict] = {}
    for created_at, amount in rows.all():
        key = created_at.strftime("%Y-%m")
        bucket = buckets.setdefault(key, {"month": key, "revenue": 0, "orders": 0})
        bucket["revenue"] += int(amount)
        bucket["orders"] += 1
    return [buckets[k] for k in sorted(buckets)]


async def top_products(session: AsyncSession, limit: int = 5, *, vendor_id: int | None = None) -> list[dict]:
    stmt = (
        select(OrderItem.product_id, OrderItem.name, func.sum(OrderItem.quantity), func.sum(OrderItem.total))
        .join(VendorOrder, VendorOrder.id == OrderItem.vendor_order_id)
        .where(VendorOrder.status.in_(REVENUE_STATUSES))
        .group_by(OrderItem.product_id, OrderItem.name)
        .order_by(func.sum(OrderItem.total).desc())
        .limit(limit)
    )
    if vendor_id is not None:
        stmt = stmt.where(OrderItem.vendor_id == vendor_id)
    return [
        {"productId": pid, "name": name, "quantity": int(qty), "revenue": int(rev)}
        for pid, name, qty, rev in (await session.execute(stmt)).all()
    ]


async def top_vendors(session: AsyncSession, limit: int = 5, *, region_id: int | None = None) -> list[dict]:
    stmt = (
        select(VendorOrder.vendor_id, func.sum(VendorOrder.subtotal), func.count(VendorOrder.id))
        .join(Order, Order.id == VendorOrder.order_id)
        .where(VendorOrder.status.in_(REVENUE_STATUSES))
        .group_by(VendorOrder.vendor_id)
        .order_by(func.sum(VendorOrder.subtotal).desc())
        .limit(limit)
    )
    if region_id is not None:
        stmt = stmt.where(Order.region_id == region_id)
    return [{"vendorId": vid, "revenue": int(rev), "orders": n} for vid, rev, n in (await session.execute(stmt)).all()]


async def payment_method_breakdown(session: AsyncSession) -> dict[str, int]:
    rows = await session.execute(select(Order.payment_method, func.count()).group_by(Order.payment_method))
    return dict(rows.all())


async def totals_by_region(session: AsyncSession) -> dict[int, dict]:
    rows = await session.execute(
        select(Order.region_id, func.count(), func.coalesce(func.sum(Order.total), 0))
        .where(Order.status.in_(REVENUE_STATUSES), Order.region_id.is_not(None))
        .group_by(Order.region_id)
    )
    return {rid: {"orders": n, "revenue": int(rev)} for rid, n, rev in rows.all()}
