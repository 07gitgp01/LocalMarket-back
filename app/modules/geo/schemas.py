from datetime import datetime

from pydantic import Field

from app.core.schemas import CamelModel


class Coordinates(CamelModel):
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)


class RegionBase(CamelModel):
    name: str = Field(..., min_length=2, max_length=100)
    code: str = Field(..., min_length=2, max_length=10)
    capital: str = Field(..., min_length=2, max_length=100)
    country: str = Field("BF", min_length=2, max_length=2)
    population: int | None = Field(None, ge=0)
    area: float | None = Field(None, ge=0)
    provinces: list[str] = Field(default_factory=list)
    coordinates: Coordinates | None = None
    delivery_fee: int = Field(1000, ge=0)
    is_active: bool = True


class RegionCreate(RegionBase):
    pass


class RegionUpdate(CamelModel):
    name: str | None = Field(None, min_length=2, max_length=100)
    code: str | None = Field(None, min_length=2, max_length=10)
    capital: str | None = Field(None, min_length=2, max_length=100)
    population: int | None = Field(None, ge=0)
    area: float | None = Field(None, ge=0)
    provinces: list[str] | None = None
    coordinates: Coordinates | None = None
    delivery_fee: int | None = Field(None, ge=0)
    is_active: bool | None = None


class RegionOut(RegionBase):
    id: int
    created_at: datetime
    updated_at: datetime | None
