from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.cache import cache
from app.core.events import bus
from app.core.exceptions import BusinessRuleError, ConflictError, ForbiddenError, NotFoundError
from app.core.schemas import Page, PageParams
from app.core.text import slugify, unique_suffix
from app.modules.catalog import events
from app.modules.catalog.models import Category, Product
from app.modules.catalog.schemas import (
    CategoryIn,
    CategoryOut,
    CategoryUpdate,
    ProductIn,
    ProductOut,
    ProductSort,
    ProductUpdate,
)
from app.modules.vendors import api as vendors_api

PRODUCTS_NS = "products"
CATEGORIES_NS = "categories"

SORTS = {
    "price_asc": (Product.price.asc(),),
    "price_desc": (Product.price.desc(),),
    "newest": (Product.created_at.desc(),),
    "rating": (Product.rating.desc(), Product.review_count.desc()),
    "popularity": (Product.sold_count.desc(), Product.review_count.desc()),
    "name": (Product.name.asc(),),
}


@dataclass
class ProductFilters:
    q: str | None = None
    category: str | None = None
    category_id: int | None = None
    sub_category: str | None = None
    min_price: int | None = None
    max_price: int | None = None
    vendor_id: int | None = None
    region_id: int | None = None
    featured: bool | None = None
    in_stock: bool | None = None
    min_rating: float | None = None
    ids: list[int] | None = None
    sort: ProductSort | None = None
    include_inactive: bool = False

    def cache_key(self, params: PageParams) -> str:
        raw = json.dumps({**self.__dict__, "page": params.page, "size": params.size}, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()


class CategoryService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self) -> list[dict]:
        async def load() -> list[dict]:
            counts = dict(
                (
                    await self.session.execute(
                        select(Product.category_id, func.count())
                        .where(Product.is_active.is_(True), Product.vendor_active.is_(True))
                        .group_by(Product.category_id)
                    )
                ).all()
            )
            rows = await self.session.scalars(select(Category).order_by(Category.position, Category.name))
            return [
                CategoryOut.model_validate(c)
                .model_copy(update={"product_count": counts.get(c.id, 0)})
                .model_dump(mode="json", by_alias=True)
                for c in rows
            ]

        return await cache.get_or_set(CATEGORIES_NS, "all", load, ttl=600)

    async def get(self, category_id: int) -> Category:
        category = await self.session.get(Category, category_id)
        if category is None:
            raise NotFoundError("Catégorie introuvable")
        return category

    async def resolve(self, ref: str) -> Category | None:
        return await self.session.scalar(
            select(Category).where(or_(Category.slug == ref, func.lower(Category.name) == ref.lower()))
        )

    async def create(self, data: CategoryIn) -> Category:
        slug = slugify(data.name)
        if await self.session.scalar(select(Category.id).where(Category.slug == slug)):
            raise ConflictError("Cette catégorie existe déjà")
        values = data.model_dump()
        category = Category(slug=slug, position=values.pop("order"), **values)
        self.session.add(category)
        await self.session.commit()
        await cache.invalidate(CATEGORIES_NS)
        return category

    async def update(self, category_id: int, data: CategoryUpdate) -> Category:
        category = await self.get(category_id)
        values = data.model_dump(exclude_unset=True)
        if "order" in values:
            category.position = values.pop("order")
        if "name" in values:
            category.slug = slugify(values["name"])
        for field, value in values.items():
            setattr(category, field, value)
        await self.session.commit()
        await cache.invalidate(CATEGORIES_NS, PRODUCTS_NS)
        return category

    async def delete(self, category_id: int) -> None:
        category = await self.get(category_id)
        await self.session.delete(category)
        await self.session.commit()
        await cache.invalidate(CATEGORIES_NS, PRODUCTS_NS)


class ProductService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Lecture -------------------------------------------------------------
    async def search(self, filters: ProductFilters, params: PageParams, cacheable: bool) -> dict:
        async def load() -> dict:
            items, total = await self._query(filters, params)
            page = Page.build(await self.to_out(items), total, params)
            return page.model_dump(mode="json", by_alias=True)

        if not cacheable:
            return await load()
        return await cache.get_or_set(PRODUCTS_NS, f"search:{filters.cache_key(params)}", load, ttl=60)

    async def _query(self, f: ProductFilters, params: PageParams) -> tuple[list[Product], int]:
        stmt = select(Product)
        if not f.include_inactive:
            stmt = stmt.where(Product.is_active.is_(True), Product.vendor_active.is_(True))
        if f.q:
            like = f"%{f.q.lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(Product.name).like(like),
                    func.lower(Product.description).like(like),
                    func.lower(Product.sub_category).like(like),
                )
            )
        if f.category_id:
            stmt = stmt.where(Product.category_id == f.category_id)
        elif f.category:
            category = await CategoryService(self.session).resolve(f.category)
            stmt = stmt.where(Product.category_id == (category.id if category else -1))
        if f.sub_category:
            stmt = stmt.where(Product.sub_category == f.sub_category)
        if f.min_price is not None:
            stmt = stmt.where(Product.price >= f.min_price)
        if f.max_price is not None:
            stmt = stmt.where(Product.price <= f.max_price)
        if f.vendor_id:
            stmt = stmt.where(Product.vendor_id == f.vendor_id)
        if f.region_id:
            stmt = stmt.where(Product.region_id == f.region_id)
        if f.featured is not None:
            stmt = stmt.where(Product.featured.is_(f.featured))
        if f.in_stock:
            stmt = stmt.where(Product.stock > 0)
        if f.min_rating:
            stmt = stmt.where(Product.rating >= f.min_rating)
        if f.ids:
            stmt = stmt.where(Product.id.in_(f.ids))
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        order = SORTS.get(f.sort or "", (Product.featured.desc(), Product.rating.desc()))
        rows = await self.session.scalars(stmt.order_by(*order, Product.id).offset(params.offset).limit(params.size))
        return list(rows.unique()), total or 0

    async def get(self, product_id: int) -> Product:
        product = await self.session.get(Product, product_id)
        if product is None:
            raise NotFoundError("Produit introuvable")
        return product

    async def get_visible(self, product_id: int, principal: Principal | None) -> dict:
        product = await self.get(product_id)
        if not (product.is_active and product.vendor_active) and not await self._can_manage(product, principal):
            raise NotFoundError("Produit introuvable")
        return (await self.to_out([product]))[0]

    async def get_by_slug(self, slug: str) -> dict:
        product = await self.session.scalar(select(Product).where(Product.slug == slug))
        if product is None or not product.is_active:
            raise NotFoundError("Produit introuvable")
        return (await self.to_out([product]))[0]

    async def to_out(self, products: list[Product]) -> list[dict]:
        vendors = await vendors_api.get_vendor_summaries(self.session, {p.vendor_id for p in products})
        result = []
        for p in products:
            out = ProductOut.model_validate(p)
            vendor = vendors.get(p.vendor_id)
            out.vendor = vendor.as_public_dict() if vendor else None
            result.append(out.model_dump(mode="json", by_alias=True))
        return result

    # --- Écriture ------------------------------------------------------------
    async def create(self, data: ProductIn, principal: Principal) -> dict:
        vendor = await self._resolve_vendor(data.vendor_id, principal)
        values = data.model_dump(exclude={"vendor_id", "category"})
        values["category_id"] = await self._resolve_category(data.category_id, data.category)
        product = Product(
            **values,
            vendor_id=vendor.id,
            region_id=vendor.region_id,
            vendor_active=vendor.is_active,
            slug=await self._unique_slug(data.name),
        )
        self.session.add(product)
        await self.session.commit()
        await self._after_write(product.vendor_id, count_changed=True)
        return (await self.to_out([await self._reload(product)]))[0]

    async def update(self, product_id: int, data: ProductUpdate, principal: Principal) -> dict:
        product = await self.get(product_id)
        if not await self._can_manage(product, principal):
            raise ForbiddenError("Vous ne pouvez modifier que vos produits")
        values = data.model_dump(exclude_unset=True)
        if "category" in values or "category_id" in values:
            product.category_id = await self._resolve_category(
                values.pop("category_id", None), values.pop("category", None)
            )
        if values.get("featured") and not principal.is_admin:
            values.pop("featured")  # la mise en avant est une décision éditoriale
        for field, value in values.items():
            setattr(product, field, value)
        if product.max_order is not None and product.max_order < product.min_order:
            raise BusinessRuleError("maxOrder doit être supérieur ou égal à minOrder")
        await self.session.commit()
        await self._after_write(product.vendor_id, count_changed="is_active" in values)
        return (await self.to_out([await self._reload(product)]))[0]

    async def delete(self, product_id: int, principal: Principal) -> None:
        product = await self.get(product_id)
        if not await self._can_manage(product, principal):
            raise ForbiddenError("Vous ne pouvez supprimer que vos produits")
        vendor_id = product.vendor_id
        await self.session.delete(product)
        await self.session.commit()
        await self._after_write(vendor_id, count_changed=True)

    # --- Interne -------------------------------------------------------------
    async def _reload(self, product: Product) -> Product:
        await self.session.refresh(product)
        await self.session.refresh(product, ["category_ref"])
        return product

    async def _after_write(self, vendor_id: int, count_changed: bool) -> None:
        await cache.invalidate(PRODUCTS_NS, CATEGORIES_NS)
        if count_changed:
            count = await self.session.scalar(
                select(func.count()).where(Product.vendor_id == vendor_id, Product.is_active.is_(True))
            )
            await bus.publish(events.VENDOR_PRODUCT_COUNT_CHANGED, vendor_id=vendor_id, count=count or 0)

    async def _resolve_vendor(self, vendor_id: int | None, principal: Principal) -> vendors_api.VendorSummary:
        if principal.is_admin and vendor_id:
            vendor = await vendors_api.get_vendor(self.session, vendor_id)
        else:
            vendor = await vendors_api.get_vendor_for_user(self.session, principal.id)
        if vendor is None:
            raise BusinessRuleError("Aucune boutique associée : créez d'abord votre boutique", code="vendor_not_found")
        if vendor.status in ("rejected", "suspended"):
            raise ForbiddenError("Votre boutique ne peut pas publier de produits actuellement")
        return vendor

    async def _resolve_category(self, category_id: int | None, category: str | None) -> int | None:
        if category_id:
            return (await CategoryService(self.session).get(category_id)).id
        if category:
            found = await CategoryService(self.session).resolve(category)
            if found is None:
                raise BusinessRuleError(f"Catégorie inconnue : {category}")
            return found.id
        return None

    async def _can_manage(self, product: Product, principal: Principal | None) -> bool:
        if principal is None:
            return False
        if principal.is_admin:
            return True
        vendor = await vendors_api.get_vendor_for_user(self.session, principal.id)
        return vendor is not None and vendor.id == product.vendor_id

    async def _unique_slug(self, name: str) -> str:
        slug = slugify(name, 200)
        if await self.session.scalar(select(Product.id).where(Product.slug == slug)):
            slug = f"{slug}-{unique_suffix()}"
        return slug
