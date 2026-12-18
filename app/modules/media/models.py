from sqlalchemy import BigInteger, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, IdType, TimestampMixin


class MediaFile(TimestampMixin, Base):
    """Image téléversée (déjà optimisée). `owner_id` référence le module users."""

    __tablename__ = "media_files"

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, index=True)
    purpose: Mapped[str] = mapped_column(String(30), default="product")
    key: Mapped[str] = mapped_column(String(300), unique=True)
    url: Mapped[str] = mapped_column(String(600))
    thumb_key: Mapped[str] = mapped_column(String(300))
    thumb_url: Mapped[str] = mapped_column(String(600))
    content_type: Mapped[str] = mapped_column(String(50), default="image/webp")
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    size: Mapped[int] = mapped_column(Integer)
