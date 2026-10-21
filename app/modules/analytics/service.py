"""Tableaux de bord : module en lecture seule qui agrège les façades des autres modules.

Aucune table propre. À grande échelle, il pourra s'appuyer sur un entrepôt
alimenté par les événements (ou des vues matérialisées) sans changer d'API.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import cache
from app.core.exceptions import NotFoundError
from app.modules.catalog import api as catalog_api
from app.modules.geo import api as geo_api
from app.modules.orders import api as orders_api
from app.modules.users import api as users_api
from app.modules.vendors import api as vendors_api

CACHE_NS = "analytics"


def _since(months: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=31 * months)


class AnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def public(self) -> dict:
        async def load() -> dict:
            products = await catalog_api.count_products(self.session)
            vendors = await vendors_api.get_active_vendor_ids(self.session)
            regions = await geo_api.get_region_summaries(self.session)
            users = await users_api.count_users_by_role(self.session)
            return {
                "products": products["active"],
                "vendors": len(vendors),
                "regions": len(regions),
                "customers": users.get("customer", 0),
            }

        return await cache.get_or_set(CACHE_NS, "public", load, ttl=900)

    async def admin(self) -> dict:
        async def load() -> dict:
            orders = await orders_api.order_totals(self.session)
            users = await users_api.count_users_by_role(self.session)
            vendors = await vendors_api.list_vendor_summaries(self.session)
            names = {v.id: v.shop_name for v in vendors}
            top_vendors = [
                {**row, "shopName": names.get(row["vendorId"], f"#{row['vendorId']}")}
                for row in await orders_api.top_vendors(self.session, 5)
            ]
            vendor_status: dict[str, int] = {}
            for v in vendors:
                vendor_status[v.status] = vendor_status.get(v.status, 0) + 1
            revenue_orders = sum(orders["byStatus"].get(s, 0) for s in orders_api.REVENUE_STATUSES)
            return {
                "totals": {
                    "users": sum(users.values()),
                    "customers": users.get("customer", 0),
                    "vendors": len(vendors),
                    "orders": orders["count"],
                    "revenue": orders["revenue"],
                    "averageOrderValue": round(orders["revenue"] / revenue_orders) if revenue_orders else 0,
                },
                "ordersByStatus": orders["byStatus"],
                "usersByRole": users,
                "vendorsByStatus": vendor_status,
                "products": await catalog_api.count_products(self.session),
                "productsByCategory": await catalog_api.count_products_by_category(self.session),
                "paymentMethods": await orders_api.payment_method_breakdown(self.session),
                "salesByMonth": await orders_api.sales_by_month(self.session, _since(12)),
                "topProducts": await orders_api.top_products(self.session, 5),
                "topVendors": top_vendors,
            }

        return await cache.get_or_set(CACHE_NS, "admin", load, ttl=120)

    async def vendor(self, vendor_id: int) -> dict:
        vendor = await vendors_api.get_vendor(self.session, vendor_id)
        if vendor is None:
            raise NotFoundError("Vendeur introuvable")

        async def load() -> dict:
            totals = await orders_api.vendor_totals(self.session, vendor_id)
            return {
                "vendorId": vendor_id,
                "rating": vendor.rating,
                "orders": totals,
                "products": await catalog_api.count_products(self.session, vendor_id),
                "productsByCategory": await catalog_api.count_products_by_category(self.session, vendor_id),
                "salesByMonth": await orders_api.sales_by_month(self.session, _since(6), vendor_id=vendor_id),
                "topProducts": await orders_api.top_products(self.session, 5, vendor_id=vendor_id),
            }

        return await cache.get_or_set(CACHE_NS, f"vendor:{vendor_id}", load, ttl=120)

    async def regions(self) -> list[dict]:
        async def load() -> list[dict]:
            regions = await geo_api.get_region_summaries(self.session)
            vendors = await vendors_api.list_vendor_summaries(self.session)
            products = await catalog_api.count_products_by_region(self.session)
            orders = await orders_api.totals_by_region(self.session)
            result = []
            for r in regions:
                active = [v for v in vendors if v.region_id == r.id and v.is_active]
                result.append(
                    {
                        "regionId": r.id,
                        "name": r.name,
                        "vendorCount": len(active),
                        "productCount": products.get(r.id, 0),
                        "orderCount": orders.get(r.id, {}).get("orders", 0),
                        "revenue": orders.get(r.id, {}).get("revenue", 0),
                    }
                )
            return result

        return await cache.get_or_set(CACHE_NS, "regions", load, ttl=300)

    async def region(self, region_id: int) -> dict:
        stats = next((r for r in await self.regions() if r["regionId"] == region_id), None)
        if stats is None:
            raise NotFoundError("Région introuvable")
        vendors = await vendors_api.list_vendor_summaries(self.session)
        names = {v.id: v.shop_name for v in vendors}
        top = await orders_api.top_vendors(self.session, 5, region_id=region_id)
        return {**stats, "topVendors": [{**t, "shopName": names.get(t["vendorId"], "")} for t in top]}
