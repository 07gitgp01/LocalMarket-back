from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, IdType, JSONType, TimestampMixin


class Vendor(TimestampMixin, Base):
    """Boutique d'un vendeur.

    `user_id` et `region_id` référencent d'autres modules : volontairement sans
    clé étrangère SQL, pour que le module puisse vivre dans sa propre base.
    """

    __tablename__ = "vendors"

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    shop_name: Mapped[str] = mapped_column(String(150))
    slug: Mapped[str] = mapped_column(String(170), unique=True, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    logo: Mapped[str | None] = mapped_column(String(500))
    banner: Mapped[str | None] = mapped_column(String(500))
    category: Mapped[str] = mapped_column(String(100), default="")
    tax_id: Mapped[str | None] = mapped_column(String(50))

    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    rejection_reason: Mapped[str | None] = mapped_column(String(500))
    suspension_reason: Mapped[str | None] = mapped_column(String(500))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Localisation
    region_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    region_name: Mapped[str] = mapped_column(String(100), default="")
    street: Mapped[str] = mapped_column(String(255), default="")
    city: Mapped[str] = mapped_column(String(100), default="", index=True)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)

    # Contact
    contact_phone: Mapped[str] = mapped_column(String(30), default="")
    contact_email: Mapped[str] = mapped_column(String(255), default="")
    whatsapp: Mapped[str | None] = mapped_column(String(30))
    business_hours: Mapped[dict] = mapped_column(JSONType, default=dict)

    # Agrégats dénormalisés, mis à jour par événements (catalog, reviews)
    rating: Mapped[float] = mapped_column(Float, default=0)
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    product_count: Mapped[int] = mapped_column(Integer, default=0)

    # --- Vues pour le contrat JSON du front --------------------------------
    @property
    def location(self) -> dict:
        coords = (
            {"lat": self.latitude, "lng": self.longitude}
            if self.latitude is not None and self.longitude is not None
            else None
        )
        return {"street": self.street, "city": self.city, "region": self.region_name, "coordinates": coords}

    @property
    def contact(self) -> dict:
        return {"phone": self.contact_phone, "email": self.contact_email, "whatsapp": self.whatsapp}
