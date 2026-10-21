from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.database import get_session
from app.core.schemas import Message, Page, PageParams
from app.modules.notifications.schemas import NotificationOut, UnreadCount
from app.modules.notifications.service import NotificationService

Session = Annotated[AsyncSession, Depends(get_session)]
CurrentUser = Annotated[Principal, Depends(get_principal)]

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=Page[NotificationOut])
async def list_notifications(
    principal: CurrentUser,
    session: Session,
    params: Annotated[PageParams, Depends()],
    unread_only: Annotated[bool, Query(alias="unreadOnly")] = False,
):
    items, total = await NotificationService(session).list(principal.id, params, unread_only)
    return Page.build(items, total, params)


@router.get("/unread-count", response_model=UnreadCount)
async def unread_count(principal: CurrentUser, session: Session):
    return UnreadCount(count=await NotificationService(session).unread_count(principal.id))


@router.post("/read-all", response_model=Message)
async def mark_all_read(principal: CurrentUser, session: Session):
    await NotificationService(session).mark_all_read(principal.id)
    return Message(message="Toutes les notifications sont lues")


@router.post("/{notification_id}/read", response_model=NotificationOut)
async def mark_read(notification_id: int, principal: CurrentUser, session: Session):
    return await NotificationService(session).mark_read(principal.id, notification_id)


@router.delete("/{notification_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notification(notification_id: int, principal: CurrentUser, session: Session):
    await NotificationService(session).delete(principal.id, notification_id)
