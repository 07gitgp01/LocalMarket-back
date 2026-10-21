from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.events import bus
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.schemas import PageParams
from app.modules.catalog import api as catalog_api
from app.modules.orders import api as orders_api
from app.modules.reviews import events
from app.modules.reviews.models import Review
from app.modules.reviews.schemas import ReviewAuthor, ReviewIn, ReviewOut
from app.modules.users import api as users_api

SORTS = {
    "date_desc": Review.created_at.desc(),
    "rating_desc": Review.rating.desc(),
    "rating_asc": Review.rating.asc(),
    "helpful_desc": Review.helpful.desc(),
}


class ReviewService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(
        self,
        params: PageParams,
        *,
        product_id: int | None = None,
        user_id: int | None = None,
        rating: int | None = None,
        sort: str | None = None,
    ) -> tuple[list[dict], int]:
        stmt = select(Review)
        if product_id is not None:
            stmt = stmt.where(Review.product_id == product_id)
        if user_id is not None:
            stmt = stmt.where(Review.user_id == user_id)
        if rating:
            stmt = stmt.where(Review.rating == rating)
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = list(
            await self.session.scalars(
                stmt.order_by(SORTS.get(sort or "", Review.created_at.desc()), Review.id.desc())
                .offset(params.offset)
                .limit(params.size)
            )
        )
        return await self._to_out(rows), total or 0

    async def create(self, product_id: int, data: ReviewIn, principal: Principal) -> dict:
        vendor_id = await catalog_api.get_vendor_of_product(self.session, product_id)
        if vendor_id is None:
            raise NotFoundError("Produit introuvable")
        exists = await self.session.scalar(
            select(Review.id).where(Review.product_id == product_id, Review.user_id == principal.id)
        )
        if exists:
            raise ConflictError("Vous avez déjà donné votre avis sur ce produit")
        review = Review(
            product_id=product_id,
            vendor_id=vendor_id,
            user_id=principal.id,
            verified=await orders_api.has_purchased(self.session, principal.id, product_id),
            **data.model_dump(),
        )
        self.session.add(review)
        await self.session.commit()
        await self._publish_aggregates(product_id, vendor_id)
        await bus.publish(
            events.REVIEW_CREATED,
            review_id=review.id,
            product_id=product_id,
            vendor_id=vendor_id,
            user_id=principal.id,
            rating=review.rating,
        )
        return (await self._to_out([review]))[0]

    async def mark_helpful(self, review_id: int) -> dict:
        review = await self._get(review_id)
        review.helpful += 1
        await self.session.commit()
        return (await self._to_out([review]))[0]

    async def delete(self, review_id: int, principal: Principal) -> None:
        review = await self._get(review_id)
        if review.user_id != principal.id and not principal.is_admin:
            raise ForbiddenError("Vous ne pouvez supprimer que vos avis")
        product_id, vendor_id = review.product_id, review.vendor_id
        await self.session.delete(review)
        await self.session.commit()
        await self._publish_aggregates(product_id, vendor_id)

    async def _get(self, review_id: int) -> Review:
        review = await self.session.get(Review, review_id)
        if review is None:
            raise NotFoundError("Avis introuvable")
        return review

    async def _publish_aggregates(self, product_id: int, vendor_id: int) -> None:
        p_avg, p_count = (
            await self.session.execute(
                select(func.avg(Review.rating), func.count()).where(Review.product_id == product_id)
            )
        ).one()
        v_avg, v_count = (
            await self.session.execute(
                select(func.avg(Review.rating), func.count()).where(Review.vendor_id == vendor_id)
            )
        ).one()
        await bus.publish(
            events.RATING_CHANGED,
            product_id=product_id,
            vendor_id=vendor_id,
            product_rating=round(float(p_avg or 0), 1),
            product_review_count=p_count,
            vendor_rating=round(float(v_avg or 0), 1),
            vendor_review_count=v_count,
        )

    async def _to_out(self, reviews: list[Review]) -> list[dict]:
        authors = await users_api.get_user_summaries(self.session, {r.user_id for r in reviews})
        products = await catalog_api.get_snapshots(self.session, {r.product_id for r in reviews})
        out = []
        for r in reviews:
            item = ReviewOut.model_validate(r)
            product = products.get(r.product_id)
            if product:
                item.product_name, item.product_image = product.name, product.image
            author = authors.get(r.user_id)
            if author:
                # Confidentialité : initiale du nom uniquement.
                item.user = ReviewAuthor(
                    first_name=author.first_name,
                    last_name=f"{author.last_name[:1]}." if author.last_name else "",
                    avatar=author.avatar,
                )
            out.append(item.model_dump(mode="json", by_alias=True))
        return out
