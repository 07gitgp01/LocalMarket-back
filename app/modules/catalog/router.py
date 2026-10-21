from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_optional_principal, require_admin, require_vendor
from app.core.database import get_session
from app.core.schemas import Page, PageParams
from app.modules.catalog.schemas import (
    CategoryIn,
    CategoryOut,
    CategoryUpdate,
    ProductIn,
    ProductOut,
    ProductSort,
    ProductUpdate,
)
from app.modules.catalog.service import CategoryService, ProductFilters, ProductService
from app.modules.vendors import api as vendors_api

Session = Annotated[AsyncSession, Depends(get_session)]
OptionalPrincipal = Annotated[Principal | None, Depends(get_optional_principal)]
VendorPrincipal = Annotated[Principal, Depends(require_vendor)]

categories_router = APIRouter(prefix="/categories", tags=["catalog"])
products_router = APIRouter(prefix="/products", tags=["catalog"])


# --- Catégories --------------------------------------------------------------
@categories_router.get("", response_model=list[CategoryOut])
async def list_categories(session: Session):
    return await CategoryService(session).list()


@categories_router.post(
    "", response_model=CategoryOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin)]
)
async def create_category(data: CategoryIn, session: Session):
    return await CategoryService(session).create(data)


@categories_router.patch("/{category_id}", response_model=CategoryOut, dependencies=[Depends(require_admin)])
async def update_category(category_id: int, data: CategoryUpdate, session: Session):
    return await CategoryService(session).update(category_id, data)


@categories_router.delete(
    "/{category_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_admin)]
)
async def delete_category(category_id: int, session: Session):
    await CategoryService(session).delete(category_id)


# --- Produits ----------------------------------------------------------------
@products_router.get("", response_model=Page[ProductOut])
async def search_products(
    session: Session,
    params: Annotated[PageParams, Depends()],
    principal: OptionalPrincipal,
    q: Annotated[str | None, Query(max_length=100)] = None,
    category: str | None = None,
    category_id: Annotated[int | None, Query(alias="categoryId")] = None,
    sub_category: Annotated[str | None, Query(alias="subCategory")] = None,
    min_price: Annotated[int | None, Query(alias="minPrice", ge=0)] = None,
    max_price: Annotated[int | None, Query(alias="maxPrice", ge=0)] = None,
    vendor_id: Annotated[int | None, Query(alias="vendorId")] = None,
    region_id: Annotated[int | None, Query(alias="regionId")] = None,
    featured: bool | None = None,
    in_stock: Annotated[bool | None, Query(alias="inStock")] = None,
    min_rating: Annotated[float | None, Query(alias="minRating", ge=0, le=5)] = None,
    ids: Annotated[str | None, Query(description="Liste d'ids séparés par des virgules")] = None,
    sort: ProductSort | None = None,
):
    filters = ProductFilters(
        q=q,
        category=category,
        category_id=category_id,
        sub_category=sub_category,
        min_price=min_price,
        max_price=max_price,
        vendor_id=vendor_id,
        region_id=region_id,
        featured=featured,
        in_stock=in_stock,
        min_rating=min_rating,
        sort=sort,
        ids=[int(i) for i in ids.split(",") if i.strip().isdigit()] if ids else None,
    )
    return await ProductService(session).search(filters, params, cacheable=principal is None)


@products_router.get("/mine", response_model=Page[ProductOut])
async def my_products(
    session: Session,
    params: Annotated[PageParams, Depends()],
    principal: VendorPrincipal,
    q: str | None = None,
    sort: ProductSort | None = None,
):
    """Catalogue du vendeur connecté, y compris produits désactivés."""
    vendor = await vendors_api.get_vendor_for_user(session, principal.id)
    filters = ProductFilters(q=q, sort=sort or "newest", vendor_id=vendor.id if vendor else -1, include_inactive=True)
    return await ProductService(session).search(filters, params, cacheable=False)


@products_router.get("/admin", response_model=Page[ProductOut], dependencies=[Depends(require_admin)])
async def admin_products(
    session: Session,
    params: Annotated[PageParams, Depends()],
    q: str | None = None,
    category: str | None = None,
    vendor_id: Annotated[int | None, Query(alias="vendorId")] = None,
    sort: ProductSort | None = None,
):
    filters = ProductFilters(q=q, category=category, vendor_id=vendor_id, sort=sort or "newest", include_inactive=True)
    return await ProductService(session).search(filters, params, cacheable=False)


@products_router.get("/slug/{slug}", response_model=ProductOut)
async def get_product_by_slug(slug: str, session: Session):
    return await ProductService(session).get_by_slug(slug)


@products_router.get("/{product_id}", response_model=ProductOut)
async def get_product(product_id: int, session: Session, principal: OptionalPrincipal):
    return await ProductService(session).get_visible(product_id, principal)


@products_router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
async def create_product(data: ProductIn, principal: VendorPrincipal, session: Session):
    return await ProductService(session).create(data, principal)


@products_router.patch("/{product_id}", response_model=ProductOut)
async def update_product(product_id: int, data: ProductUpdate, principal: VendorPrincipal, session: Session):
    return await ProductService(session).update(product_id, data, principal)


@products_router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product(product_id: int, principal: VendorPrincipal, session: Session):
    await ProductService(session).delete(product_id, principal)
