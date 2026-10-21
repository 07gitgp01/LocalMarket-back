from datetime import datetime

from app.core.schemas import CamelModel


class NotificationOut(CamelModel):
    id: int
    type: str
    title: str
    message: str
    link: str | None
    data: dict
    read: bool
    created_at: datetime


class UnreadCount(CamelModel):
    count: int
