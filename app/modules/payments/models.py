from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, IdType, JSONType, TimestampMixin


class Payment(TimestampMixin, Base):
    """Une tentative de paiement pour une commande (plusieurs possibles si échec)."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    reference: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    order_id: Mapped[int] = mapped_column(BigInteger, index=True)  # réf. module orders
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)  # réf. module users
    method: Mapped[str] = mapped_column(String(30))
    amount: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="XOF")
    # pending -> awaiting_confirmation -> succeeded | failed ; succeeded -> refunded
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    phone_number: Mapped[str | None] = mapped_column(String(30))
    provider_reference: Mapped[str | None] = mapped_column(String(100), index=True)
    failure_reason: Mapped[str | None] = mapped_column(String(300))
    provider_data: Mapped[dict] = mapped_column(JSONType, default=dict)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
