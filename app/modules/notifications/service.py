from __future__ import annotations

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.core.schemas import PageParams
from app.modules.notifications.models import Notification


class NotificationService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def push(
        self, user_id: int, type_: str, title: str, message: str, link: str | None = None, data: dict | None = None
    ) -> Notification:
        """Ajoute une notification in-app (commit à la charge de l'appelant)."""
        notification = Notification(
            user_id=user_id, type=type_, title=title, message=message, link=link, data=data or {}
        )
        self.session.add(notification)
        return notification

    async def list(self, user_id: int, params: PageParams, unread_only: bool = False) -> tuple[list, int]:
        stmt = select(Notification).where(Notification.user_id == user_id)
        if unread_only:
            stmt = stmt.where(Notification.read.is_(False))
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = await self.session.scalars(
            stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset(params.offset)
            .limit(params.size)
        )
        return list(rows), total or 0

    async def unread_count(self, user_id: int) -> int:
        return (
            await self.session.scalar(
                select(func.count()).where(Notification.user_id == user_id, Notification.read.is_(False))
            )
            or 0
        )

    async def mark_read(self, user_id: int, notification_id: int) -> Notification:
        notification = await self.session.get(Notification, notification_id)
        if notification is None or notification.user_id != user_id:
            raise NotFoundError("Notification introuvable")
        notification.read = True
        await self.session.commit()
        return notification

    async def mark_all_read(self, user_id: int) -> None:
        await self.session.execute(
            update(Notification).where(Notification.user_id == user_id, Notification.read.is_(False)).values(read=True)
        )
        await self.session.commit()

    async def delete(self, user_id: int, notification_id: int) -> None:
        await self.session.execute(
            delete(Notification).where(Notification.id == notification_id, Notification.user_id == user_id)
        )
        await self.session.commit()
