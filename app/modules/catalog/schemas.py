from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from app.core.schemas import CamelModel

ProductUnit = Literal["kg", "g", "l", "ml", "pièce", "carton", "sac", "m", "botte", "tas", "litre"]
ProductSort = Literal["price_asc", "price_desc", "newest", "rating", "popularity", "name"]


# --- Catégories --------------------------------------------------------------
class CategoryIn(CamelModel):
    name: str = Field(..., min_length=2, max_length=100)
    description: str = Field("", max_length=1000)
    icon: str = Field("", max_length=60)
    image: str | None = Field(None, max_length=500)
    order: int = Field(0, ge=0)
    is_active: bool = True
    parent_id: int | None = None


class CategoryUpdate(CamelModel):
    name: str | None = Field(None, min_length=2, max_length=100)
    description: str | None = Field(None, max_length=1000)
    icon: str | None = Field(None, max_length=60)
    image: str | None = Field(None, max_length=500)
    order: int | None = Field(None, ge=0)
    is_active: bool | None = None
    parent_id: int | None = None


class CategoryOut(CamelModel):
    id: int
    name: str
    slug: str
    description: str
    icon: str
    image: str | None
    order: int
    is_active: bool
    parent_id: int | None
    product_count: int = 0


# --- Produits ----------------------------------------------------------------
class ProductIn(CamelModel):
    name: str = Field(..., min_length=2, max_length=200)
    description: str = Field("", max_length=10_000)
    category_id: int | None = None
    category: str | None = Field(None, description="Nom ou slug de catégorie (alternative à categoryId)")
    sub_category: str | None = Field(None, max_length=100)
    price: int = Field(..., ge=0, le=100_000_000)
    compare_at_price: int | None = Field(None, ge=0)
    unit: ProductUnit = "pièce"
    images: list[str] = Field(default_factory=list, max_length=10)
    stock: int = Field(0, ge=0)
    min_order: int = Field(1, ge=1)
    max_order: int | None = Field(None, ge=1)
    featured: bool = False
    tags: list[str] = Field(default_factory=list, max_length=20)
    attributes: dict[str, str] = Field(default_factory=dict)
    is_active: bool = True
    vendor_id: int | None = Field(None, description="Réservé à l'admin")

    @model_validator(mode="after")
    def _check(self) -> "ProductIn":
        if self.max_order is not None and self.max_order < self.min_order:
            raise ValueError("maxOrder doit être supérieur ou égal à minOrder")
        return self


class ProductUpdate(CamelModel):
    name: str | None = Field(None, min_length=2, max_length=200)
    description: str | None = Field(None, max_length=10_000)
    category_id: int | None = None
    category: str | None = None
    sub_category: str | None = Field(None, max_length=100)
    price: int | None = Field(None, ge=0, le=100_000_000)
    compare_at_price: int | None = Field(None, ge=0)
    unit: ProductUnit | None = None
    images: list[str] | None = Field(None, max_length=10)
    stock: int | None = Field(None, ge=0)
    min_order: int | None = Field(None, ge=1)
    max_order: int | None = Field(None, ge=1)
    featured: bool | None = None
    tags: list[str] | None = Field(None, max_length=20)
    attributes: dict[str, str] | None = None
    is_active: bool | None = None


class ProductOut(CamelModel):
    id: int
    vendor_id: int
    region_id: int | None
    name: str
    slug: str
    description: str
    category: str
    category_id: int | None
    sub_category: str | None
    price: int
    compare_at_price: int | None
    unit: str
    images: list[str]
    stock: int
    in_stock: bool
    min_order: int
    max_order: int | None
    rating: float
    review_count: int
    sold_count: int
    featured: bool
    tags: list[str]
    attributes: dict[str, Any]
    is_active: bool
    created_at: datetime
    updated_at: datetime | None
    vendor: dict | None = None
