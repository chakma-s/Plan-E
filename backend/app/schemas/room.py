import uuid
from datetime import date, datetime
from typing import List, Optional
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _validate_http_urls(items: Optional[List[str]]) -> Optional[List[str]]:
    if items is None:
        return None
    cleaned = []
    for u in items:
        s = u.strip()
        if not s.lower().startswith(("http://", "https://")):
            raise ValueError("Image URL must use http:// or https:// scheme.")
        cleaned.append(s)
    return cleaned


class RoomTypeBase(BaseModel):
    name: str
    description: Optional[str] = None
    max_occupancy: int = Field(default=2, ge=1, le=50)
    bed_configuration: str = "1 King Bed"
    base_price_per_night: Decimal = Field(..., gt=Decimal("0"))
    amenities: List[str] = Field(default_factory=list)
    images: List[str] = Field(default_factory=list)
    is_active: bool = True

    @field_validator("images")
    @classmethod
    def _check_images(cls, v: List[str]) -> List[str]:
        return _validate_http_urls(v) or []


class RoomTypeUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    max_occupancy: Optional[int] = Field(default=None, ge=1, le=50)
    bed_configuration: Optional[str] = None
    base_price_per_night: Optional[Decimal] = Field(default=None, gt=Decimal("0"))
    amenities: Optional[List[str]] = None
    images: Optional[List[str]] = None
    is_active: Optional[bool] = None

    @field_validator("images")
    @classmethod
    def _check_images(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        return _validate_http_urls(v)

class RoomTypeCreate(RoomTypeBase):
    property_id: uuid.UUID


class RoomAllocationCreate(BaseModel):
    room_type_id: uuid.UUID
    allocation_date: date
    total_allocated: int = Field(..., ge=0)
    rate_multiplier: Decimal = Field(default=Decimal("1.00"), gt=0)
    is_closed: bool = False


class RoomAllocationBatchCreate(BaseModel):
    room_type_id: uuid.UUID
    start_date: date
    end_date: date
    total_allocated: int = Field(..., ge=0)
    rate_multiplier: Decimal = Field(default=Decimal("1.00"), gt=0)
    is_closed: bool = False

    @model_validator(mode="after")
    def _validate_range(self):
        days = (self.end_date - self.start_date).days
        if days < 0:
            raise ValueError("end_date must be on or after start_date.")
        if days > 366:
            raise ValueError("Allocation batch range cannot exceed 366 days.")
        return self


class RoomAllocationResponse(BaseModel):
    id: uuid.UUID
    room_type_id: uuid.UUID
    allocation_date: date
    total_allocated: int
    booked_count: int
    available_count: int
    rate_multiplier: Decimal
    effective_price: Decimal
    is_closed: bool

    model_config = ConfigDict(from_attributes=True)


class RoomTypeResponse(RoomTypeBase):
    id: uuid.UUID
    property_id: uuid.UUID
    available_rooms: Optional[int] = None
    current_price_per_night: Optional[Decimal] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
