from datetime import datetime

from pydantic import Field

from app.core.schemas import CamelModel


class PaymentMethodOut(CamelModel):
    code: str
    label: str
    kind: str
    requires_phone: bool
    requires_otp: bool
    enabled: bool
    description: str


class PaymentInitiate(CamelModel):
    order_id: int
    method: str | None = Field(None, description="Par défaut : le moyen choisi à la commande")
    phone_number: str | None = Field(None, pattern=r"^\+?[0-9 ]{8,20}$")


class PaymentConfirm(CamelModel):
    otp: str | None = Field(None, min_length=4, max_length=8)


class PaymentOut(CamelModel):
    id: int
    reference: str
    order_id: int
    method: str
    amount: int
    currency: str
    status: str
    phone_number: str | None
    provider_reference: str | None
    failure_reason: str | None
    completed_at: datetime | None
    created_at: datetime
    requires_otp: bool = False
    instructions: str | None = None
    redirect_url: str | None = None


class WebhookIn(CamelModel):
    reference: str
    status: str = Field(..., pattern="^(succeeded|failed)$")
    provider_reference: str | None = None
    reason: str | None = None
