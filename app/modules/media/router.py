from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.config import settings
from app.core.database import get_session
from app.core.exceptions import BusinessRuleError
from app.core.rate_limit import rate_limit
from app.core.schemas import CamelModel
from app.modules.media.service import MediaService

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[Principal, Depends(get_principal)]

router = APIRouter(prefix="/media", tags=["media"])


class MediaOut(CamelModel):
    id: int
    url: str
    thumb_url: str
    width: int
    height: int
    size: int
    purpose: str
    created_at: datetime


@router.post(
    "/images",
    response_model=MediaOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("media-upload", 60, 3600))],
)
async def upload_image(
    principal: CurrentUser,
    session: Session,
    file: Annotated[UploadFile, File(description="JPEG, PNG ou WebP")],
    purpose: Annotated[str, Form()] = "product",
):
    """Téléverse une image : optimisée en WebP (≤ 1600 px) + miniature 400 px, EXIF supprimés."""
    limit = settings.MEDIA_MAX_UPLOAD_MB * 1024 * 1024
    raw = await file.read(limit + 1)
    if len(raw) > limit:
        raise BusinessRuleError(f"Image trop lourde (max {settings.MEDIA_MAX_UPLOAD_MB} Mo)", code="file_too_large")
    return await MediaService(session).upload_image(raw, purpose, principal)


@router.delete("/{media_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_image(media_id: int, principal: CurrentUser, session: Session):
    await MediaService(session).delete(media_id, principal)
