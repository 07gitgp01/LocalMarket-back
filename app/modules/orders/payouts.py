"""Soldes et reversements aux boutiques.

La plateforme encaisse tous les paiements (Wave, Orange Money, espèces remises
au livreur LocalMarket) et reverse ensuite à chaque boutique sa part, commission
déduite. Une sous-commande devient reversable quand elle est livrée ET que son
argent est encaissé : commande payée, ou espèces de CE colis remises au livreur
(sans attendre les autres colis de la commande). Un reversement
regroupe toutes les sous-commandes reversables d'une boutique et fige leur
`payout_id` : impossible de reverser deux fois la même vente.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.events import bus
from app.core.exceptions import BusinessRuleError
from app.core.schemas import PageParams
from app.modules.orders import events
from app.modules.orders.models import Order, VendorOrder, VendorPayout
from app.modules.vendors import api as vendors_api

CASHED_IN = or_(Order.payment_status == "paid", VendorOrder.cash_collected_at.is_not(None))


def _eligible(vendor_id: int | None = None):
    stmt = (
        select(VendorOrder)
        .join(Order, Order.id == VendorOrder.order_id)
        .where(VendorOrder.status == "delivered", VendorOrder.payout_id.is_(None), CASHED_IN)
    )
    if vendor_id is not None:
        stmt = stmt.where(VendorOrder.vendor_id == vendor_id)
    return stmt


class PayoutService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def earnings(self, vendor_id: int) -> dict:
        eligible = list(await self.session.scalars(_eligible(vendor_id)))
        pending = await self.session.scalar(
            select(func.coalesce(func.sum(VendorOrder.payout_amount), 0))
            .join(Order, Order.id == VendorOrder.order_id)
            .where(
                VendorOrder.vendor_id == vendor_id,
                VendorOrder.payout_id.is_(None),
                VendorOrder.status.in_(("pending", "confirmed", "processing", "shipped", "delivered")),
                ~VendorOrder.id.in_([vo.id for vo in eligible] or [-1]),
            )
        )
        paid_out = await self.session.scalar(
            select(func.coalesce(func.sum(VendorPayout.amount), 0)).where(VendorPayout.vendor_id == vendor_id)
        )
        commission = await self.session.scalar(
            select(func.coalesce(func.sum(VendorOrder.commission_amount), 0)).where(
                VendorOrder.vendor_id == vendor_id, VendorOrder.status == "delivered"
            )
        )
        return {
            "vendor_id": vendor_id,
            "commission_rate": settings.MARKETPLACE_COMMISSION_RATE,
            "pending": int(pending or 0),
            "available": sum(vo.payout_amount for vo in eligible),
            "paid_out": int(paid_out or 0),
            "total_commission": int(commission or 0),
            "available_orders": len(eligible),
        }

    async def due(self) -> list[dict]:
        """Boutiques ayant un solde disponible (vue admin)."""
        rows = (
            await self.session.execute(
                select(VendorOrder.vendor_id, func.sum(VendorOrder.payout_amount), func.count())
                .join(Order, Order.id == VendorOrder.order_id)
                .where(VendorOrder.status == "delivered", VendorOrder.payout_id.is_(None), CASHED_IN)
                .group_by(VendorOrder.vendor_id)
                .order_by(func.sum(VendorOrder.payout_amount).desc())
            )
        ).all()
        shops = await vendors_api.get_vendor_summaries(self.session, {r[0] for r in rows})
        return [
            {
                "vendorId": vid,
                "shopName": shops[vid].shop_name if vid in shops else None,
                "amount": int(amount),
                "ordersCount": count,
            }
            for vid, amount, count in rows
        ]

    async def create(self, vendor_id: int, method: str, note: str | None, actor_id: int) -> VendorPayout:
        subs = list(await self.session.scalars(_eligible(vendor_id).with_for_update(of=VendorOrder)))
        if not subs:
            raise BusinessRuleError("Aucun montant disponible pour cette boutique", code="nothing_to_pay")
        payout = VendorPayout(
            reference=f"PO-{datetime.now(UTC):%y%m%d}-{secrets.token_hex(3).upper()}",
            vendor_id=vendor_id,
            amount=sum(vo.payout_amount for vo in subs),
            orders_count=len(subs),
            method=method,
            note=note,
            created_by=actor_id,
        )
        self.session.add(payout)
        await self.session.flush()
        for vo in subs:
            vo.payout_id = payout.id
        await self.session.commit()
        await bus.publish(
            events.PAYOUT_CREATED,
            payout_id=payout.id,
            reference=payout.reference,
            vendor_id=vendor_id,
            amount=payout.amount,
            orders_count=payout.orders_count,
        )
        return payout

    async def list(self, params: PageParams, vendor_id: int | None = None) -> tuple[list[VendorPayout], int]:
        stmt = select(VendorPayout)
        if vendor_id is not None:
            stmt = stmt.where(VendorPayout.vendor_id == vendor_id)
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = await self.session.scalars(
            stmt.order_by(VendorPayout.created_at.desc(), VendorPayout.id.desc())
            .offset(params.offset)
            .limit(params.size)
        )
        return list(rows), total or 0
