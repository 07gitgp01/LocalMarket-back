from datetime import datetime
from typing import Literal

from pydantic import Field

from app.core.schemas import CamelModel

OrderStatus = Literal["pending", "confirmed", "processing", "shipped", "delivered", "cancelled", "refunded"]
PaymentMethod = Literal["orange_money", "moov_money", "wave", "cash_on_delivery", "card"]
DeliveryMethod = Literal["standard", "express", "pickup"]


class ShippingAddress(CamelModel):
    full_name: str = Field(..., min_length=2, max_length=200)
    phone: str = Field(..., pattern=r"^\+?[0-9 ]{8,20}$")
    street: str = Field(..., min_length=2, max_length=255)
    city: str = Field(..., min_length=2, max_length=100)
    region: str = Field(..., min_length=2, max_length=100)
    postal_code: str = Field("", max_length=30)
    country: str = Field("Burkina Faso", max_length=60)
    instructions: str | None = Field(None, max_length=500)


class OrderItemIn(CamelModel):
    product_id: int
    quantity: int = Field(..., ge=1, le=10_000)


class OrderCreate(CamelModel):
    items: list[OrderItemIn] = Field(..., min_length=1, max_length=100)
    shipping_address: ShippingAddress
    payment_method: PaymentMethod
    delivery_method: DeliveryMethod = "standard"
    notes: str | None = Field(None, max_length=1000)


class StatusUpdate(CamelModel):
    status: OrderStatus
    note: str | None = Field(None, max_length=500)


class CancelIn(CamelModel):
    reason: str | None = Field(None, max_length=500)


class OrderItemOut(CamelModel):
    id: int
    vendor_order_id: int | None = None
    product_id: int
    vendor_id: int
    name: str
    product_name: str
    unit: str
    image: str | None
    price: int
    quantity: int
    total: int


class StatusHistoryOut(CamelModel):
    status: str
    note: str | None
    created_at: datetime


class VendorOrderOut(CamelModel):
    """Sous-commande d'une boutique."""

    id: int
    vendor_id: int
    shop_name: str | None = None
    number: str
    status: OrderStatus
    subtotal: int
    commission_rate: float
    commission_amount: int
    payout_amount: int
    payout_id: int | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    # Paiement à la livraison : montant à remettre au livreur pour ce colis (null sinon)
    cash_due: int | None = None
    cash_collected_by: str | None = None
    cash_collected_amount: int | None = None
    cash_collected_at: datetime | None = None
    cash_remitted_at: datetime | None = None
    history: list[StatusHistoryOut]


class OrderOut(CamelModel):
    id: int
    order_number: str
    user_id: int
    status: OrderStatus
    payment_method: str
    payment_status: str
    transaction_id: str | None
    delivery_method: str
    subtotal: int
    shipping_cost: int
    tax: int
    discount: int
    total: int
    shipping_address: dict
    notes: str | None
    estimated_delivery_date: datetime | None
    delivery_date: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    items: list[OrderItemOut]
    history: list[StatusHistoryOut]
    created_at: datetime
    updated_at: datetime | None
    refund_due: int = 0
    vendor_orders: list[VendorOrderOut] = []
    customer: dict | None = None
    vendor_subtotal: int | None = None


class ShippingQuoteIn(CamelModel):
    subtotal: int = Field(..., ge=0)
    region: str | None = None
    delivery_method: DeliveryMethod = "standard"


class ShippingQuoteOut(CamelModel):
    shipping_cost: int
    free_shipping_threshold: int
    estimated_days: int


# --- Reversements -------------------------------------------------------------
class EarningsOut(CamelModel):
    """Solde d'une boutique. Disponible = livré, payé par le client, pas encore reversé.

    La plateforme encaisse tout (Wave, Orange Money, espèces) et reverse la part du
    vendeur, commission déduite.
    """

    vendor_id: int
    commission_rate: float
    pending: int
    available: int
    paid_out: int
    total_commission: int
    available_orders: int


class PayoutIn(CamelModel):
    vendor_id: int
    method: str = Field("mobile_money", max_length=30)
    note: str | None = Field(None, max_length=500)


class CashRemittanceIn(CamelModel):
    """Remise de caisse : colis dont le livreur a rendu les espèces à LocalMarket."""

    vendor_order_ids: list[int] = Field(..., min_length=1, max_length=500)


class CashRemittanceOut(CamelModel):
    remitted: int
    amount: int


class CashToRemitOut(CamelModel):
    vendor_order_id: int
    number: str
    order_id: int
    order_number: str
    vendor_id: int
    shop_name: str | None = None
    amount: int
    collected_at: datetime


class PayoutOut(CamelModel):
    id: int
    reference: str
    vendor_id: int
    shop_name: str | None = None
    amount: int
    orders_count: int
    method: str
    note: str | None
    created_at: datetime
