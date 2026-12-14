import uuid
from datetime import date, datetime
from typing import List, Optional
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.booking import BookingType, BookingStatus, PaymentStatus
from app.schemas.guide import LocalGuideSummary


class RoomBookingItemRequest(BaseModel):
    room_type_id: uuid.UUID
    rooms_count: int = Field(default=1, ge=1, le=20)


class GuideBookingItemRequest(BaseModel):
    """Local Guide bundling item request."""
    guide_id: uuid.UUID
    service_date: date
    duration_days: int = Field(default=1, ge=1, le=90)
    special_requirements: Optional[str] = Field(default=None, max_length=1000)


class ReservationCreateRequest(BaseModel):
    """
    Composite reservation request supporting:
    - Pure Hotel bookings
    - Pure Resort bookings
    - Bundled Resort + Local Guide bookings
    """
    property_id: uuid.UUID
    check_in_date: date
    check_out_date: date
    guest_count: int = Field(default=1, ge=1, le=50)
    room_items: List[RoomBookingItemRequest] = Field(..., min_length=1, max_length=20)
    guide_bundle: Optional[GuideBookingItemRequest] = None
    special_requests: Optional[str] = Field(default=None, max_length=2000)
    idempotency_key: Optional[str] = Field(default=None, max_length=100)
    region_code: Optional[str] = Field(default=None, max_length=16)

    @model_validator(mode="after")
    def _validate_stay_bounds(self):
        days = (self.check_out_date - self.check_in_date).days
        if days <= 0:
            raise ValueError("check_out_date must be after check_in_date.")
        if days > 90:
            raise ValueError("Stay duration cannot exceed 90 nights.")
        return self


class PriceQuoteRequest(BaseModel):
    property_id: uuid.UUID
    check_in_date: date
    check_out_date: date
    room_items: List[RoomBookingItemRequest] = Field(..., min_length=1, max_length=20)
    guide_bundle: Optional[GuideBookingItemRequest] = None
    region_code: Optional[str] = Field(default=None, max_length=16)

    @model_validator(mode="after")
    def _validate_quote_bounds(self):
        days = (self.check_out_date - self.check_in_date).days
        if days <= 0:
            raise ValueError("check_out_date must be after check_in_date.")
        if days > 90:
            raise ValueError("Quote duration cannot exceed 90 nights.")
        return self


class PriceQuoteResponse(BaseModel):
    total_nights: int
    room_subtotal: Decimal
    guide_subtotal: Decimal
    platform_fee: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    currency: str = "BDT"
    platform_fee_percentage: float = 5.0
    tax_rate_percentage: float = 8.5
    is_available: bool = True
    unavailability_reason: Optional[str] = None


class PaymentConfirmRequest(BaseModel):
    transaction_id: Optional[str] = None


class RoomBookingItemResponse(BaseModel):
    id: uuid.UUID
    room_type_id: uuid.UUID
    room_name: str
    rooms_count: int
    price_per_night: Decimal
    total_price: Decimal

    model_config = ConfigDict(from_attributes=True)


class GuideBookingItemResponse(BaseModel):
    id: uuid.UUID
    guide_id: uuid.UUID
    guide_name: str
    guide_photo_url: str
    service_date: date
    duration_days: int
    daily_rate: Decimal
    total_guide_fee: Decimal
    guide_status: str = "ASSIGNED"
    substitution_deadline_at: Optional[datetime] = None
    special_requirements: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class AdminBookingOverrideRequest(BaseModel):
    status: Optional[BookingStatus] = None
    payment_status: Optional[PaymentStatus] = None
    issue_refund: bool = False
    reason: str = Field(..., min_length=3, max_length=500)


class GuideDeclineRequest(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)
    grace_period_hours: int = Field(default=24, ge=1, le=72)


class GuideSubstituteRequest(BaseModel):
    replacement_guide_id: uuid.UUID
    reason: Optional[str] = Field(None, max_length=500)


class ReservationResponse(BaseModel):
    id: uuid.UUID
    reservation_code: str
    user_id: uuid.UUID
    property_id: uuid.UUID
    property_name: str
    property_type: str
    booking_type: BookingType
    status: BookingStatus
    payment_status: PaymentStatus
    payment_provider: Optional[str] = None
    payment_transaction_id: Optional[str] = None
    expires_at: Optional[datetime] = None
    payment_redirect_url: Optional[str] = None
    payment_client_secret: Optional[str] = None
    check_in_date: date
    check_out_date: date
    total_nights: int
    guest_count: int
    room_subtotal: Decimal
    guide_subtotal: Decimal
    platform_fee: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    currency: str
    special_requests: Optional[str] = None
    room_items: List[RoomBookingItemResponse] = Field(default_factory=list)
    guide_item: Optional[GuideBookingItemResponse] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
