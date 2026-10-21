from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.database import get_session
from app.modules.cart.schemas import (
    CartItemIn,
    CartItemUpdate,
    CartMergeIn,
    CartOut,
    WishlistIn,
    WishlistItemOut,
    WishlistMergeIn,
)
from app.modules.cart.service import CartService, WishlistService

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[Principal, Depends(get_principal)]

cart_router = APIRouter(prefix="/cart", tags=["cart"])
wishlist_router = APIRouter(prefix="/wishlist", tags=["wishlist"])


@cart_router.get("", response_model=CartOut)
async def get_cart(principal: CurrentUser, session: Session):
    return await CartService(session, principal.id).get()


@cart_router.post("/items", response_model=CartOut, status_code=status.HTTP_201_CREATED)
async def add_to_cart(data: CartItemIn, principal: CurrentUser, session: Session):
    return await CartService(session, principal.id).add(data)


@cart_router.post("/merge", response_model=CartOut)
async def merge_cart(data: CartMergeIn, principal: CurrentUser, session: Session):
    return await CartService(session, principal.id).merge(data.items)


@cart_router.patch("/items/{item_id}", response_model=CartOut)
async def update_cart_item(item_id: int, data: CartItemUpdate, principal: CurrentUser, session: Session):
    return await CartService(session, principal.id).update(item_id, data.quantity)


@cart_router.delete("/items/{item_id}", response_model=CartOut)
async def remove_cart_item(item_id: int, principal: CurrentUser, session: Session):
    return await CartService(session, principal.id).remove(item_id)


@cart_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_cart(principal: CurrentUser, session: Session):
    await CartService(session, principal.id).clear()


@wishlist_router.get("", response_model=list[WishlistItemOut])
async def get_wishlist(principal: CurrentUser, session: Session):
    return await WishlistService(session, principal.id).list()


@wishlist_router.post("", response_model=WishlistItemOut, status_code=status.HTTP_201_CREATED)
async def add_to_wishlist(data: WishlistIn, principal: CurrentUser, session: Session):
    return await WishlistService(session, principal.id).add(data.product_id)


@wishlist_router.post("/merge", response_model=list[WishlistItemOut])
async def merge_wishlist(data: WishlistMergeIn, principal: CurrentUser, session: Session):
    return await WishlistService(session, principal.id).merge(data.product_ids)


@wishlist_router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_from_wishlist(product_id: int, principal: CurrentUser, session: Session):
    await WishlistService(session, principal.id).remove(product_id)


@wishlist_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_wishlist(principal: CurrentUser, session: Session):
    await WishlistService(session, principal.id).clear()
