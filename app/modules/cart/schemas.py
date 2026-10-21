from datetime import datetime

from pydantic import Field

from app.core.schemas import CamelModel


class CartItemIn(CamelModel):
    product_id: int
    quantity: int = Field(1, ge=1, le=10_000)


class CartItemUpdate(CamelModel):
    quantity: int = Field(..., ge=1, le=10_000)


class CartMergeIn(CamelModel):
    items: list[CartItemIn] = Field(default_factory=list, max_length=200)


class CartItemOut(CamelModel):
    id: int
    product_id: int
    quantity: int
    added_at: datetime
    product: dict | None = None


class CartOut(CamelModel):
    items: list[CartItemOut]
    total_items: int
    total_amount: int


class WishlistIn(CamelModel):
    product_id: int


class WishlistMergeIn(CamelModel):
    product_ids: list[int] = Field(default_factory=list, max_length=500)


class WishlistItemOut(CamelModel):
    id: int
    product_id: int
    added_at: datetime
    product: dict | None = None
