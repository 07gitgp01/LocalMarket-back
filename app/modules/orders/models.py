from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, IdType, JSONType, TimestampMixin, utcnow


class Order(TimestampMixin, Base):
    __tablename__ = "orders"
    __table_args__ = (Index("ix_orders_user_created", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    order_number: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger)  # réf. module users
    region_id: Mapped[int | None] = mapped_column(BigInteger, index=True)  # réf. module geo

    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    payment_method: Mapped[str] = mapped_column(String(30))
    payment_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    transaction_id: Mapped[str | None] = mapped_column(String(100))
    delivery_method: Mapped[str] = mapped_column(String(20), default="standard")

    subtotal: Mapped[int] = mapped_column(Integer)
    shipping_cost: Mapped[int] = mapped_column(Integer, default=0)
    tax: Mapped[int] = mapped_column(Integer, default=0)
    discount: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer)

    shipping_address: Mapped[dict] = mapped_column(JSONType, default=dict)
    notes: Mapped[str | None] = mapped_column(Text)
    estimated_delivery_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(500))
    # Montant à rembourser au client (sous-commandes annulées après paiement)
    refund_due: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin", order_by="OrderItem.id"
    )
    history: Mapped[list["OrderStatusHistory"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="OrderStatusHistory.id"
    )
    vendor_orders: Mapped[list["VendorOrder"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin", order_by="VendorOrder.id"
    )

    @property
    def vendor_ids(self) -> list[int]:
        return sorted({i.vendor_id for i in self.items})


class OrderItem(Base):
    """Ligne de commande : instantané du produit au moment de l'achat."""

    __tablename__ = "order_items"
    __table_args__ = (Index("ix_order_items_vendor_id", "vendor_id"), Index("ix_order_items_product_id", "product_id"))

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    vendor_order_id: Mapped[int | None] = mapped_column(ForeignKey("vendor_orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(BigInteger)
    vendor_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(200))
    unit: Mapped[str] = mapped_column(String(20), default="pièce")
    image: Mapped[str | None] = mapped_column(String(500))
    price: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)
    total: Mapped[int] = mapped_column(Integer)

    order: Mapped[Order] = relationship(back_populates="items")
    vendor_order: Mapped["VendorOrder | None"] = relationship(back_populates="items")

    @property
    def product_name(self) -> str:
        return self.name


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(String(500))
    actor_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, server_default=func.now())


class VendorOrder(TimestampMixin, Base):
    """Sous-commande : la part d'une commande qui revient à une boutique.

    Chaque vendeur prépare, expédie et livre sa sous-commande à son rythme ;
    le statut de la commande client est dérivé de celui de ses sous-commandes.
    La commission de la plateforme et le montant à reverser y sont figés.
    """

    __tablename__ = "vendor_orders"
    __table_args__ = (Index("ix_vendor_orders_vendor_status", "vendor_id", "status"),)

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    vendor_id: Mapped[int] = mapped_column(BigInteger)  # réf. module vendors
    number: Mapped[str] = mapped_column(String(40), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    subtotal: Mapped[int] = mapped_column(Integer)
    commission_rate: Mapped[float] = mapped_column(Float, default=0)
    commission_amount: Mapped[int] = mapped_column(Integer, default=0)
    payout_amount: Mapped[int] = mapped_column(Integer, default=0)
    payout_id: Mapped[int | None] = mapped_column(ForeignKey("vendor_payouts.id", ondelete="SET NULL"), index=True)
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(500))
    # Paiement à la livraison : espèces remises par le client pour CE colis
    cash_collected_by: Mapped[str | None] = mapped_column(String(20))  # platform (livreur LocalMarket)
    cash_collected_amount: Mapped[int | None] = mapped_column(Integer)
    cash_collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Remise de caisse : le livreur a rendu ces espèces à LocalMarket (condition du reversement)
    cash_remitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cash_remitted_by: Mapped[int | None] = mapped_column(BigInteger)

    order: Mapped[Order] = relationship(back_populates="vendor_orders")
    items: Mapped[list[OrderItem]] = relationship(
        back_populates="vendor_order", lazy="selectin", order_by="OrderItem.id"
    )
    history: Mapped[list["VendorOrderHistory"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="VendorOrderHistory.id"
    )


class VendorOrderHistory(Base):
    __tablename__ = "vendor_order_history"

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    vendor_order_id: Mapped[int] = mapped_column(ForeignKey("vendor_orders.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(String(500))
    actor_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, server_default=func.now())


class VendorPayout(Base):
    """Reversement à une boutique : regroupe les sous-commandes livrées et payées."""

    __tablename__ = "vendor_payouts"

    id: Mapped[int] = mapped_column(IdType, primary_key=True)
    reference: Mapped[str] = mapped_column(String(40), unique=True)
    vendor_id: Mapped[int] = mapped_column(BigInteger, index=True)
    amount: Mapped[int] = mapped_column(Integer)
    orders_count: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(30), default="mobile_money")
    note: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, server_default=func.now())
