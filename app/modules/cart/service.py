from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleError, NotFoundError
from app.modules.cart.models import CartItem, WishlistItem
from app.modules.cart.schemas import CartItemIn, CartItemOut, CartOut, WishlistItemOut
from app.modules.catalog import api as catalog_api


class CartService:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self.session = session
        self.user_id = user_id

    async def get(self) -> CartOut:
        rows = list(
            await self.session.scalars(
                select(CartItem).where(CartItem.user_id == self.user_id).order_by(CartItem.added_at, CartItem.id)
            )
        )
        products = await catalog_api.get_public_products(self.session, {r.product_id for r in rows})
        items = []
        for row in rows:
            item = CartItemOut.model_validate(row)
            item.product = products.get(row.product_id)
            items.append(item)
        return CartOut(
            items=items,
            total_items=sum(i.quantity for i in items),
            total_amount=sum(i.quantity * i.product["price"] for i in items if i.product),
        )

    async def add(self, data: CartItemIn) -> CartOut:
        await self._upsert(data.product_id, data.quantity, increment=True)
        await self.session.commit()
        return await self.get()

    async def merge(self, items: list[CartItemIn]) -> CartOut:
        """Fusionne le panier invité (localStorage) après connexion."""
        for item in items:
            try:
                await self._upsert(item.product_id, item.quantity, increment=False)
            except BusinessRuleError:
                continue  # un article devenu indisponible ne bloque pas la fusion
        await self.session.commit()
        return await self.get()

    async def update(self, item_id: int, quantity: int) -> CartOut:
        item = await self._item(item_id)
        await self._check_product(item.product_id, quantity)
        item.quantity = quantity
        await self.session.commit()
        return await self.get()

    async def remove(self, item_id: int) -> CartOut:
        await self.session.delete(await self._item(item_id))
        await self.session.commit()
        return await self.get()

    async def clear(self) -> None:
        await self.session.execute(delete(CartItem).where(CartItem.user_id == self.user_id))
        await self.session.commit()

    async def _upsert(self, product_id: int, quantity: int, increment: bool) -> None:
        existing = await self.session.scalar(
            select(CartItem).where(CartItem.user_id == self.user_id, CartItem.product_id == product_id)
        )
        target = (
            (existing.quantity + quantity)
            if (existing and increment)
            else max(quantity, existing.quantity if existing else 0)
        )
        await self._check_product(product_id, target)
        if existing:
            existing.quantity = target
        else:
            self.session.add(CartItem(user_id=self.user_id, product_id=product_id, quantity=target))

    async def _check_product(self, product_id: int, quantity: int) -> None:
        snapshot = (await catalog_api.get_snapshots(self.session, {product_id})).get(product_id)
        if snapshot is None or not snapshot.available:
            raise BusinessRuleError("Produit indisponible")
        if quantity > snapshot.stock:
            raise BusinessRuleError(f"Stock insuffisant ({snapshot.stock} disponible(s))", code="stock_error")
        if snapshot.max_order and quantity > snapshot.max_order:
            raise BusinessRuleError(f"Maximum {snapshot.max_order} par commande")

    async def _item(self, item_id: int) -> CartItem:
        item = await self.session.get(CartItem, item_id)
        if item is None or item.user_id != self.user_id:
            raise NotFoundError("Article introuvable dans le panier")
        return item


class WishlistService:
    def __init__(self, session: AsyncSession, user_id: int) -> None:
        self.session = session
        self.user_id = user_id

    async def list(self) -> list[WishlistItemOut]:
        rows = list(
            await self.session.scalars(
                select(WishlistItem).where(WishlistItem.user_id == self.user_id).order_by(WishlistItem.added_at.desc())
            )
        )
        products = await catalog_api.get_public_products(self.session, {r.product_id for r in rows})
        out = []
        for row in rows:
            item = WishlistItemOut.model_validate(row)
            item.product = products.get(row.product_id)
            out.append(item)
        return out

    async def add(self, product_id: int) -> WishlistItemOut:
        if not await catalog_api.get_snapshots(self.session, {product_id}):
            raise NotFoundError("Produit introuvable")
        item = await self._find(product_id)
        if item is None:
            item = WishlistItem(user_id=self.user_id, product_id=product_id)
            self.session.add(item)
            await self.session.commit()
        products = await catalog_api.get_public_products(self.session, {product_id})
        out = WishlistItemOut.model_validate(item)
        out.product = products.get(product_id)
        return out

    async def merge(self, product_ids: list[int]) -> list[WishlistItemOut]:
        known = await catalog_api.get_snapshots(self.session, set(product_ids))
        for product_id in known:
            if await self._find(product_id) is None:
                self.session.add(WishlistItem(user_id=self.user_id, product_id=product_id))
        await self.session.commit()
        return await self.list()

    async def remove(self, product_id: int) -> None:
        await self.session.execute(
            delete(WishlistItem).where(WishlistItem.user_id == self.user_id, WishlistItem.product_id == product_id)
        )
        await self.session.commit()

    async def clear(self) -> None:
        await self.session.execute(delete(WishlistItem).where(WishlistItem.user_id == self.user_id))
        await self.session.commit()

    async def _find(self, product_id: int) -> WishlistItem | None:
        return await self.session.scalar(
            select(WishlistItem).where(WishlistItem.user_id == self.user_id, WishlistItem.product_id == product_id)
        )
