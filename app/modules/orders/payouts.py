"""Soldes et reversements aux boutiques.

La plateforme encaisse tous les paiements (Wave, Orange Money, espèces remises
au livreur LocalMarket) et reverse ensuite à chaque boutique sa part, commission
déduite. Elle ne reverse que l'argent qu'elle a réellement reçu : une
sous-commande devient reversable quand elle est livrée ET que son argent est
chez LocalMarket (paiement électronique réussi, ou espèces de CE colis rendues
par le livreur lors d'une remise de caisse, sans attendre les autres colis). Un reversement
regroupe toutes les sous-commandes reversables d'une boutique et fige leur
`payout_id` : impossible de reverser deux fois la même vente.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.events import bus
from app.core.exceptions import BusinessRuleError
from app.core.schemas import PageParams
from app.modules.orders import events
from app.modules.orders.models import Order, VendorOrder, VendorPayout
from app.modules.vendors import api as vendors_api

CASH = "cash_on_delivery"
CASHED_IN = or_(
    and_(Order.payment_method != CASH, Order.payment_status == "paid"),
    VendorOrder.cash_remitted_at.is_not(None),
)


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

    # --- Remise de caisse des livreurs --------------------------------------
    async def cash_to_remit(self) -> list[dict]:
        """Colis livrés dont les espèces sont encore chez le livreur."""
        rows = (
            await self.session.execute(
                select(VendorOrder, Order.order_number)
                .join(Order, Order.id == VendorOrder.order_id)
                .where(VendorOrder.cash_collected_at.is_not(None), VendorOrder.cash_remitted_at.is_(None))
                .order_by(VendorOrder.cash_collected_at, VendorOrder.id)
            )
        ).all()
        shops = await vendors_api.get_vendor_summaries(self.session, {vo.vendor_id for vo, _ in rows})
        return [
            {
                "vendor_order_id": vo.id,
                "number": vo.number,
                "order_id": vo.order_id,
                "order_number": order_number,
                "vendor_id": vo.vendor_id,
                "shop_name": shops[vo.vendor_id].shop_name if vo.vendor_id in shops else None,
                "amount": vo.cash_collected_amount or 0,
                "collected_at": vo.cash_collected_at,
            }
            for vo, order_number in rows
        ]

    async def remit_cash(self, vendor_order_ids: list[int], actor_id: int) -> dict:
        """Enregistre que le livreur a rendu les espèces de ces colis (idempotent)."""
        ids = set(vendor_order_ids)
        rows = list(
            await self.session.scalars(
                select(VendorOrder).where(VendorOrder.id.in_(ids)).with_for_update(of=VendorOrder)
            )
        )
        not_collected = sorted(ids - {vo.id for vo in rows if vo.cash_collected_at is not None})
        if not_collected:
            raise BusinessRuleError(
                f"Aucune somme encaissée pour les colis {', '.join(map(str, not_collected))}", code="not_collected"
            )
        now = datetime.now(UTC)
        fresh = [vo for vo in rows if vo.cash_remitted_at is None]
        for vo in fresh:
            vo.cash_remitted_at, vo.cash_remitted_by = now, actor_id
        await self.session.commit()
        return {"remitted": len(fresh), "amount": sum(vo.cash_collected_amount or 0 for vo in fresh)}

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
