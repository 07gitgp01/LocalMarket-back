from sqlalchemy import BigInteger, Boolean, CheckConstraint, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, IdType, JSONType, TimestampMixin


class Category(TimestampMixin, Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    icon: Mapped[str] = mapped_column(String(60), default="")
    image: Mapped[str | None] = mapped_column(String(500))
    position: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))

    @property
    def order(self) -> int:
        return self.position


class Product(TimestampMixin, Base):
    """Produit mis en vente.

    `vendor_id` / `region_id` sont des références inter-modules (sans FK SQL).
    `vendor_active` est une copie locale du statut de la boutique, tenue à jour
    par les événements du module vendors : le catalogue filtre ainsi les
    produits visibles sans jointure vers une table qui ne lui appartient pas.
    """

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("price >= 0", name="price_positive"),
        CheckConstraint("stock >= 0", name="stock_positive"),
        Index("ix_products_listing", "is_active", "vendor_active", "category_id"),
    )

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    vendor_id: Mapped[int] = mapped_column(BigInteger, index=True)
    region_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    vendor_active: Mapped[bool] = mapped_column(Boolean, default=True)

    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(230), unique=True, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    sub_category: Mapped[str | None] = mapped_column(String(100))
    price: Mapped[int] = mapped_column(Integer)  # FCFA : pas de décimales
    compare_at_price: Mapped[int | None] = mapped_column(Integer)
    unit: Mapped[str] = mapped_column(String(20), default="pièce")
    images: Mapped[list[str]] = mapped_column(JSONType, default=list)
    stock: Mapped[int] = mapped_column(Integer, default=0)
    min_order: Mapped[int] = mapped_column(Integer, default=1)
    max_order: Mapped[int | None] = mapped_column(Integer)
    rating: Mapped[float] = mapped_column(Float, default=0)
    review_count: Mapped[int] = mapped_column(Integer, default=0)
    sold_count: Mapped[int] = mapped_column(Integer, default=0)
    featured: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    tags: Mapped[list[str]] = mapped_column(JSONType, default=list)
    attributes: Mapped[dict[str, str]] = mapped_column(JSONType, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    category_ref: Mapped[Category | None] = relationship(lazy="joined")

    @property
    def category(self) -> str:
        return self.category_ref.name if self.category_ref else ""

    @property
    def in_stock(self) -> bool:
        return self.stock > 0
