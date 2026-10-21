from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.cache import cache
from app.core.events import bus
from app.core.exceptions import BusinessRuleError, ConflictError, ForbiddenError, NotFoundError
from app.core.schemas import PageParams
from app.core.text import slugify, unique_suffix
from app.modules.geo import api as geo_api
from app.modules.vendors import events
from app.modules.vendors.models import Vendor
from app.modules.vendors.schemas import VendorIn, VendorUpdate

CACHE_NS = "vendors"

SORTS = {
    "name": Vendor.shop_name.asc(),
    "date": Vendor.created_at.desc(),
    "rating": Vendor.rating.desc(),
    "products": Vendor.product_count.desc(),
}


class VendorService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, vendor_id: int) -> Vendor:
        vendor = await self.session.get(Vendor, vendor_id)
        if vendor is None:
            raise NotFoundError("Vendeur introuvable")
        return vendor

    async def get_public(self, vendor_id: int, principal: Principal | None) -> Vendor:
        vendor = await self.get(vendor_id)
        if vendor.status != "active" and not self._can_manage(vendor, principal):
            raise NotFoundError("Vendeur introuvable")
        return vendor

    async def get_by_user(self, user_id: int) -> Vendor:
        vendor = await self.session.scalar(select(Vendor).where(Vendor.user_id == user_id))
        if vendor is None:
            raise NotFoundError("Aucune boutique associée à ce compte", code="vendor_not_found")
        return vendor

    async def list(
        self,
        params: PageParams,
        *,
        status: str | None = "active",
        region_id: int | None = None,
        region: str | None = None,
        category: str | None = None,
        q: str | None = None,
        sort: str | None = None,
    ) -> tuple[list[Vendor], int]:
        stmt = select(Vendor)
        if status:
            stmt = stmt.where(Vendor.status == status)
        if region_id:
            stmt = stmt.where(Vendor.region_id == region_id)
        if region:
            stmt = stmt.where(func.lower(Vendor.region_name) == region.lower())
        if category:
            stmt = stmt.where(Vendor.category == category)
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(Vendor.shop_name).like(like),
                    func.lower(Vendor.description).like(like),
                    func.lower(Vendor.city).like(like),
                )
            )
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        order = SORTS.get(sort or "", Vendor.rating.desc())
        rows = await self.session.scalars(stmt.order_by(order, Vendor.id).offset(params.offset).limit(params.size))
        return list(rows), total or 0

    async def count_by_status(self) -> dict[str, int]:
        rows = await self.session.execute(select(Vendor.status, func.count()).group_by(Vendor.status))
        return {status: count for status, count in rows.all()}

    # --- Écriture ------------------------------------------------------------
    async def apply(self, user_id: int, data: VendorIn) -> Vendor:
        """Crée une boutique en attente de validation pour l'utilisateur."""
        if await self.session.scalar(select(Vendor.id).where(Vendor.user_id == user_id)):
            raise ConflictError("Ce compte possède déjà une boutique")
        vendor = Vendor(user_id=user_id, status="pending", slug=await self._unique_slug(data.shop_name))
        await self._apply_changes(vendor, data.model_dump())
        self.session.add(vendor)
        await self.session.commit()
        await bus.publish(events.VENDOR_APPLIED, vendor_id=vendor.id, user_id=user_id, shop_name=vendor.shop_name)
        return vendor

    async def update(self, vendor_id: int, data: VendorUpdate, principal: Principal) -> Vendor:
        vendor = await self.get(vendor_id)
        if not self._can_manage(vendor, principal):
            raise ForbiddenError("Vous ne pouvez modifier que votre boutique")
        await self._apply_changes(vendor, data.model_dump(exclude_unset=True))
        await self.session.commit()
        await cache.invalidate(CACHE_NS)
        return vendor

    async def approve(self, vendor_id: int) -> Vendor:
        vendor = await self.get(vendor_id)
        if vendor.status == "active":
            raise BusinessRuleError("Ce vendeur est déjà actif")
        vendor.status, vendor.verified, vendor.approved_at = "active", True, datetime.now(UTC)
        vendor.rejection_reason = vendor.suspension_reason = None
        return await self._commit_transition(vendor, events.VENDOR_APPROVED)

    async def reject(self, vendor_id: int, reason: str) -> Vendor:
        vendor = await self.get(vendor_id)
        if vendor.status != "pending":
            raise BusinessRuleError("Seule une candidature en attente peut être rejetée")
        vendor.status, vendor.rejection_reason, vendor.rejected_at = "rejected", reason, datetime.now(UTC)
        return await self._commit_transition(vendor, events.VENDOR_REJECTED, reason=reason)

    async def suspend(self, vendor_id: int, reason: str | None) -> Vendor:
        vendor = await self.get(vendor_id)
        if vendor.status != "active":
            raise BusinessRuleError("Seul un vendeur actif peut être suspendu")
        vendor.status, vendor.suspension_reason, vendor.suspended_at = "suspended", reason, datetime.now(UTC)
        return await self._commit_transition(vendor, events.VENDOR_SUSPENDED, reason=reason)

    async def reactivate(self, vendor_id: int) -> Vendor:
        vendor = await self.get(vendor_id)
        if vendor.status != "suspended":
            raise BusinessRuleError("Seul un vendeur suspendu peut être réactivé")
        vendor.status, vendor.suspension_reason = "active", None
        return await self._commit_transition(vendor, events.VENDOR_REACTIVATED)

    async def delete(self, vendor_id: int) -> None:
        vendor = await self.get(vendor_id)
        await self.session.delete(vendor)
        await self.session.commit()
        await cache.invalidate(CACHE_NS)

    # --- Interne -------------------------------------------------------------
    async def _commit_transition(self, vendor: Vendor, event: str, **extra) -> Vendor:
        await self.session.commit()
        await cache.invalidate(CACHE_NS, "products")
        await bus.publish(event, vendor_id=vendor.id, user_id=vendor.user_id, shop_name=vendor.shop_name, **extra)
        return vendor

    @staticmethod
    def _can_manage(vendor: Vendor, principal: Principal | None) -> bool:
        return principal is not None and (principal.is_admin or principal.id == vendor.user_id)

    async def _unique_slug(self, name: str) -> str:
        slug = slugify(name)
        if await self.session.scalar(select(Vendor.id).where(Vendor.slug == slug)):
            slug = f"{slug}-{unique_suffix()}"
        return slug

    async def _apply_changes(self, vendor: Vendor, data: dict) -> None:
        location = data.pop("location", None)
        contact = data.pop("contact", None)
        if location is not None:
            vendor.street = location.get("street", "")
            vendor.city = location.get("city", "")
            vendor.region_name = location.get("region", "") or vendor.region_name
            coords = location.get("coordinates")
            vendor.latitude, vendor.longitude = (coords["lat"], coords["lng"]) if coords else (None, None)
        if contact is not None:
            vendor.contact_phone = contact.get("phone", "")
            vendor.contact_email = contact.get("email", "")
            vendor.whatsapp = contact.get("whatsapp")
        for field, value in data.items():
            setattr(vendor, field, value)
        # Le nom de région fait foi depuis le module geo lorsqu'un id est fourni.
        if "region_id" in data and data["region_id"] is not None:
            region = await geo_api.find_region(self.session, region_id=data["region_id"])
            if region is None:
                raise BusinessRuleError("Région inconnue")
            vendor.region_name = region.name
