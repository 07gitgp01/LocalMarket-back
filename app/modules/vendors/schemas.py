from datetime import datetime
from typing import Literal

from pydantic import Field

from app.core.schemas import CamelModel

VendorStatus = Literal["pending", "active", "suspended", "rejected"]


class Coordinates(CamelModel):
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)


class Location(CamelModel):
    street: str = ""
    city: str = ""
    region: str = ""
    coordinates: Coordinates | None = None


class Contact(CamelModel):
    phone: str = ""
    email: str = ""
    whatsapp: str | None = None


class VendorIn(CamelModel):
    shop_name: str = Field(..., min_length=2, max_length=150)
    description: str = Field("", max_length=5000)
    logo: str | None = Field(None, max_length=500)
    banner: str | None = Field(None, max_length=500)
    category: str = Field("", max_length=100)
    tax_id: str | None = Field(None, max_length=50)
    region_id: int | None = None
    location: Location = Field(default_factory=Location)
    contact: Contact = Field(default_factory=Contact)
    business_hours: dict[str, str] = Field(default_factory=dict)


class VendorUpdate(CamelModel):
    shop_name: str | None = Field(None, min_length=2, max_length=150)
    description: str | None = Field(None, max_length=5000)
    logo: str | None = Field(None, max_length=500)
    banner: str | None = Field(None, max_length=500)
    category: str | None = Field(None, max_length=100)
    tax_id: str | None = Field(None, max_length=50)
    region_id: int | None = None
    location: Location | None = None
    contact: Contact | None = None
    business_hours: dict[str, str] | None = None


class ReasonIn(CamelModel):
    reason: str | None = Field(None, max_length=500)


class RejectIn(CamelModel):
    reason: str = Field(..., min_length=3, max_length=500)


class VendorOut(CamelModel):
    id: int
    user_id: int
    shop_name: str
    slug: str
    description: str
    logo: str | None
    banner: str | None
    category: str
    rating: float
    review_count: int
    product_count: int
    verified: bool
    status: VendorStatus
    region_id: int | None
    location: Location
    contact: Contact
    business_hours: dict[str, str]
    created_at: datetime
    updated_at: datetime | None


class VendorAdminOut(VendorOut):
    """Vue propriétaire/admin. Champs à None quand la vue publique est servie."""

    tax_id: str | None = None
    rejection_reason: str | None = None
    suspension_reason: str | None = None
    approved_at: datetime | None = None
    rejected_at: datetime | None = None
    suspended_at: datetime | None = None
