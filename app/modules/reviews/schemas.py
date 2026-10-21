from datetime import datetime

from pydantic import Field

from app.core.schemas import CamelModel


class ReviewIn(CamelModel):
    rating: int = Field(..., ge=1, le=5)
    title: str = Field("", max_length=150)
    comment: str = Field(..., min_length=3, max_length=2000)


class ReviewAuthor(CamelModel):
    first_name: str
    last_name: str
    avatar: str | None = None


class ReviewOut(CamelModel):
    id: int
    product_id: int
    vendor_id: int
    user_id: int
    rating: int
    title: str
    comment: str
    helpful: int
    verified: bool
    created_at: datetime
    updated_at: datetime | None
    user: ReviewAuthor | None = None
    product_name: str | None = None
    product_image: str | None = None
