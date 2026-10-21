from datetime import datetime
from typing import Literal

from pydantic import EmailStr, Field, field_validator

from app.core.auth import Role
from app.core.schemas import CamelModel

UserStatus = Literal["active", "inactive", "suspended", "pending"]

PHONE_PATTERN = r"^\+?[0-9 ]{8,20}$"


class AddressIn(CamelModel):
    label: str = Field("Adresse", max_length=60)
    full_name: str | None = Field(None, max_length=200)
    phone: str | None = Field(None, max_length=30)
    street: str = Field(..., min_length=1, max_length=255)
    city: str = Field(..., min_length=1, max_length=100)
    region: str = Field(..., min_length=1, max_length=100)
    postal_code: str = Field("", max_length=30)
    country: str = Field("Burkina Faso", max_length=60)
    is_default: bool = False


class AddressUpdate(CamelModel):
    label: str | None = Field(None, max_length=60)
    full_name: str | None = Field(None, max_length=200)
    phone: str | None = Field(None, max_length=30)
    street: str | None = Field(None, min_length=1, max_length=255)
    city: str | None = Field(None, min_length=1, max_length=100)
    region: str | None = Field(None, min_length=1, max_length=100)
    postal_code: str | None = Field(None, max_length=30)
    country: str | None = Field(None, max_length=60)
    is_default: bool | None = None


class AddressOut(CamelModel):
    id: int
    label: str
    full_name: str | None
    phone: str | None
    street: str
    city: str
    region: str
    postal_code: str
    country: str
    is_default: bool


class UserOut(CamelModel):
    id: int
    email: str
    first_name: str
    last_name: str
    phone: str
    role: Role
    status: UserStatus
    avatar: str | None
    address: AddressOut | None = None
    created_at: datetime
    updated_at: datetime | None
    last_login: datetime | None


class RegisterIn(CamelModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field(..., min_length=1, max_length=100)
    phone: str = Field(..., pattern=PHONE_PATTERN)
    role: Literal["customer", "vendor"] = "customer"
    # Candidature vendeur soumise à l'inscription (traitée par le module vendors).
    shop_name: str | None = Field(None, max_length=150)
    tax_id: str | None = Field(None, max_length=50)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.lower()

    @field_validator("shop_name")
    @classmethod
    def _shop_required(cls, v: str | None, info) -> str | None:
        if info.data.get("role") == "vendor" and not v:
            raise ValueError("Le nom de la boutique est requis pour un compte vendeur")
        return v


class LoginIn(CamelModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.lower()


class RefreshIn(CamelModel):
    refresh_token: str


class ForgotPasswordIn(CamelModel):
    email: EmailStr


class ResetPasswordIn(CamelModel):
    token: str = Field(..., min_length=20)
    new_password: str = Field(..., min_length=8, max_length=128)


class ChangePasswordIn(CamelModel):
    current_password: str
    new_password: str = Field(..., min_length=8, max_length=128)


class AuthOut(CamelModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class ProfileUpdate(CamelModel):
    """Champs modifiables par l'utilisateur lui-même."""

    first_name: str | None = Field(None, min_length=1, max_length=100)
    last_name: str | None = Field(None, min_length=1, max_length=100)
    phone: str | None = Field(None, pattern=PHONE_PATTERN)
    avatar: str | None = Field(None, max_length=500)


class AdminUserUpdate(ProfileUpdate):
    role: Role | None = None
    status: UserStatus | None = None
