"""Interface publique du module catalog (utilisée par cart, orders, reviews, analytics)."""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import cache
from app.core.events import bus
from app.core.exceptions import BusinessRuleError
from app.modules.catalog import events
from app.modules.catalog.models import Category, Product
from app.modules.catalog.service import PRODUCTS_NS, ProductService

LOW_STOCK_THRESHOLD = 5


@dataclass(frozen=True, slots=True)
class ProductSnapshot:
    """Instantané figé d'un produit au moment d'une commande."""

    id: int
    vendor_id: int
    name: str
    price: int
    unit: str
    image: str | None
    stock: int
    min_order: int
    max_order: int | None
    available: bool


def _snapshot(p: Product) -> ProductSnapshot:
    return ProductSnapshot(
        id=p.id,
        vendor_id=p.vendor_id,
        name=p.name,
        price=p.price,
        unit=p.unit,
        image=p.images[0] if p.images else None,
        stock=p.stock,
        min_order=p.min_order,
        max_order=p.max_order,
        available=p.is_active and p.vendor_active,
    )


async def get_snapshots(session: AsyncSession, product_ids: set[int]) -> dict[int, ProductSnapshot]:
    if not product_ids:
        return {}
    rows = await session.scalars(select(Product).where(Product.id.in_(product_ids)))
    return {p.id: _snapshot(p) for p in rows.unique()}


async def get_public_products(session: AsyncSession, product_ids: set[int]) -> dict[int, dict]:
    """Produits sérialisés (format API) pour hydrater panier et favoris."""
    if not product_ids:
        return {}
    rows = list((await session.scalars(select(Product).where(Product.id.in_(product_ids)))).unique())
    return {item["id"]: item for item in await ProductService(session).to_out(rows)}


async def reserve_stock(session: AsyncSession, quantities: dict[int, int]) -> dict[int, ProductSnapshot]:
    """Vérifie et décrémente le stock dans la transaction *de l'appelant*.

    Verrouille les lignes (SELECT … FOR UPDATE) pour éviter la survente quand
    deux clients achètent le dernier article en même temps. Ne commit pas.
    """
    rows = await session.scalars(
        select(Product).where(Product.id.in_(quantities)).order_by(Product.id).with_for_update(of=Product)
    )
    products = {p.id: p for p in rows.unique()}
    errors = []
    for product_id, qty in quantities.items():
        product = products.get(product_id)
        if product is None or not (product.is_active and product.vendor_active):
            errors.append({"productId": product_id, "message": "Produit indisponible"})
        elif qty < product.min_order or (product.max_order and qty > product.max_order):
            errors.append({"productId": product_id, "message": "Quantité hors des limites autorisées"})
        elif product.stock < qty:
            errors.append({"productId": product_id, "message": f"Stock insuffisant ({product.stock} restant)"})
    if errors:
        raise BusinessRuleError("Certains articles ne peuvent pas être commandés", details=errors, code="stock_error")
    for product_id, qty in quantities.items():
        products[product_id].stock -= qty
        products[product_id].sold_count += qty
    return {pid: _snapshot(p) for pid, p in products.items()}


async def after_stock_change(session: AsyncSession, product_ids: set[int]) -> None:
    """À appeler après commit : invalide le cache et signale les stocks bas."""
    await cache.invalidate(PRODUCTS_NS)
    rows = await session.scalars(
        select(Product).where(Product.id.in_(product_ids), Product.stock <= LOW_STOCK_THRESHOLD)
    )
    for p in rows.unique():
        await bus.publish(events.LOW_STOCK, product_id=p.id, vendor_id=p.vendor_id, name=p.name, stock=p.stock)


async def release_stock(session: AsyncSession, quantities: dict[int, int]) -> None:
    """Restitue le stock (annulation). Ne commit pas."""
    rows = await session.scalars(select(Product).where(Product.id.in_(quantities)).with_for_update(of=Product))
    for product in rows.unique():
        qty = quantities[product.id]
        product.stock += qty
        product.sold_count = max(product.sold_count - qty, 0)


async def get_vendor_of_product(session: AsyncSession, product_id: int) -> int | None:
    return await session.scalar(select(Product.vendor_id).where(Product.id == product_id))


async def count_products(session: AsyncSession, vendor_id: int | None = None) -> dict[str, int]:
    base = select(func.count()).select_from(Product)
    if vendor_id is not None:
        base = base.where(Product.vendor_id == vendor_id)
    total = await session.scalar(base) or 0
    active = await session.scalar(base.where(Product.is_active.is_(True))) or 0
    featured = await session.scalar(base.where(Product.featured.is_(True))) or 0
    out_of_stock = await session.scalar(base.where(Product.stock == 0)) or 0
    low_stock = await session.scalar(base.where(Product.stock > 0, Product.stock <= LOW_STOCK_THRESHOLD)) or 0
    return {"total": total, "active": active, "featured": featured, "outOfStock": out_of_stock, "lowStock": low_stock}


async def count_products_by_region(session: AsyncSession) -> dict[int, int]:
    rows = await session.execute(
        select(Product.region_id, func.count()).where(Product.is_active.is_(True)).group_by(Product.region_id)
    )
    return {rid: n for rid, n in rows.all() if rid is not None}


async def count_products_by_category(session: AsyncSession, vendor_id: int | None = None) -> dict[str, int]:
    stmt = (
        select(Category.name, func.count(Product.id))
        .join(Product, Product.category_id == Category.id)
        .where(Product.is_active.is_(True))
        .group_by(Category.name)
    )
    if vendor_id is not None:
        stmt = stmt.where(Product.vendor_id == vendor_id)
    return dict((await session.execute(stmt)).all())
