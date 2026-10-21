from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.database import get_session
from app.core.schemas import Page, PageParams
from app.modules.reviews.schemas import ReviewIn, ReviewOut
from app.modules.reviews.service import ReviewService

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[Principal, Depends(get_principal)]

router = APIRouter(tags=["reviews"])


@router.get("/products/{product_id}/reviews", response_model=Page[ReviewOut])
async def list_product_reviews(
    product_id: int,
    session: Session,
    params: Annotated[PageParams, Depends()],
    rating: Annotated[int | None, Query(ge=1, le=5)] = None,
    sort: Annotated[str | None, Query(pattern="^(date_desc|rating_desc|rating_asc|helpful_desc)$")] = None,
):
    items, total = await ReviewService(session).list(params, product_id=product_id, rating=rating, sort=sort)
    return Page.build(items, total, params)


@router.post("/products/{product_id}/reviews", response_model=ReviewOut, status_code=status.HTTP_201_CREATED)
async def create_review(product_id: int, data: ReviewIn, principal: CurrentUser, session: Session):
    return await ReviewService(session).create(product_id, data, principal)


@router.get("/reviews/me", response_model=Page[ReviewOut])
async def my_reviews(principal: CurrentUser, session: Session, params: Annotated[PageParams, Depends()]):
    items, total = await ReviewService(session).list(params, user_id=principal.id)
    return Page.build(items, total, params)


@router.post("/reviews/{review_id}/helpful", response_model=ReviewOut)
async def mark_helpful(review_id: int, _: CurrentUser, session: Session):
    return await ReviewService(session).mark_helpful(review_id)


@router.delete("/reviews/{review_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_review(review_id: int, principal: CurrentUser, session: Session):
    await ReviewService(session).delete(review_id, principal)
