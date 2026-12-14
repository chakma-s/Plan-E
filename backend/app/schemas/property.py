import uuid
from datetime import date, time, datetime
from typing import List, Optional, Union
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.property import PropertyType
from app.schemas.room import RoomTypeResponse
from app.schemas.guide import LocalGuideSummary


def _validate_http_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned.lower().startswith(("http://", "https://")):
        raise ValueError("Image URL must use http:// or https:// scheme.")
    return cleaned


class PropertyBase(BaseModel):
    name: str
    description: str
    tagline: Optional[str] = None
    address: str
    city: str
    state: Optional[str] = None
    country: str
    postal_code: Optional[str] = None
    latitude: Decimal = Field(..., ge=Decimal("-90.0"), le=Decimal("90.0"))
    longitude: Decimal = Field(..., ge=Decimal("-180.0"), le=Decimal("180.0"))
    star_rating: Decimal = Field(default=Decimal("4.0"), ge=Decimal("0.0"), le=Decimal("5.0"))
    cover_image_url: str
    gallery_images: List[str] = Field(default_factory=list)
    amenities: List[str] = Field(default_factory=list)
    check_in_time: time = time(15, 0, 0)
    check_out_time: time = time(11, 0, 0)
    cancellation_policy: str = "Free cancellation up to 48 hours before check-in."
    is_published: bool = True

    @field_validator("cover_image_url")
    @classmethod
    def _check_cover_url(cls, v: str) -> str:
        return _validate_http_url(v)

    @field_validator("gallery_images")
    @classmethod
    def _check_gallery_urls(cls, items: List[str]) -> List[str]:
        return [_validate_http_url(u) for u in items]



class PropertyUpdate(BaseModel):
    property_type: Optional[PropertyType] = None
    name: Optional[str] = None
    description: Optional[str] = None
    tagline: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    postal_code: Optional[str] = None
    latitude: Optional[Decimal] = Field(default=None, ge=Decimal("-90.0"), le=Decimal("90.0"))
    longitude: Optional[Decimal] = Field(default=None, ge=Decimal("-180.0"), le=Decimal("180.0"))
    star_rating: Optional[Decimal] = Field(default=None, ge=Decimal("0.0"), le=Decimal("5.0"))
    cover_image_url: Optional[str] = None
    gallery_images: Optional[List[str]] = None
    amenities: Optional[List[str]] = None
    check_in_time: Optional[time] = None
    check_out_time: Optional[time] = None
    cancellation_policy: Optional[str] = None
    is_published: Optional[bool] = None

    @field_validator("cover_image_url")
    @classmethod
    def _check_cover_url(cls, v: Optional[str]) -> Optional[str]:
        return _validate_http_url(v) if v is not None else None

    @field_validator("gallery_images")
    @classmethod
    def _check_gallery_urls(cls, items: Optional[List[str]]) -> Optional[List[str]]:
        return [_validate_http_url(u) for u in items] if items is not None else None

class PropertyCreate(PropertyBase):
    property_type: PropertyType
    vendor_id: Optional[uuid.UUID] = None


# -----------------------------------------------------------------------------
# 1. HOTEL-SPECIFIC SCHEMAS (Transactional & Velocity Focused)
# -----------------------------------------------------------------------------
class HotelSearchParams(BaseModel):
    city: Optional[str] = Field(default=None, max_length=120)
    check_in: Optional[date] = None
    check_out: Optional[date] = None
    guests: int = Field(default=1, ge=1, le=50)
    min_lat: Optional[Decimal] = Field(default=None, ge=Decimal("-90.0"), le=Decimal("90.0"))
    max_lat: Optional[Decimal] = Field(default=None, ge=Decimal("-90.0"), le=Decimal("90.0"))
    min_lon: Optional[Decimal] = Field(default=None, ge=Decimal("-180.0"), le=Decimal("180.0"))
    max_lon: Optional[Decimal] = Field(default=None, ge=Decimal("-180.0"), le=Decimal("180.0"))
    min_price: Optional[Decimal] = Field(default=None, ge=Decimal("0"))
    max_price: Optional[Decimal] = Field(default=None, ge=Decimal("0"))
    min_rating: Optional[Decimal] = Field(default=None, ge=Decimal("0"), le=Decimal("5.0"))
    sort_by: str = "recommended"  # price_asc, price_desc, rating_desc, distance
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class HotelCardResponse(BaseModel):
    """Lean response tailored for rapid hotel search results & map markers."""
    id: uuid.UUID
    property_type: PropertyType = PropertyType.HOTEL
    name: str
    slug: str
    city: str
    address: str
    latitude: Decimal = Field(..., ge=Decimal("-90.0"), le=Decimal("90.0"))
    longitude: Decimal = Field(..., ge=Decimal("-180.0"), le=Decimal("180.0"))
    star_rating: Decimal
    review_score: Decimal
    review_count: int
    cover_image_url: str
    gallery_images: List[str] = Field(default_factory=list)
    amenities: List[str]
    min_price_per_night: Decimal
    is_available: bool = True

    model_config = ConfigDict(from_attributes=True)


# -----------------------------------------------------------------------------
# 2. RESORT-SPECIFIC SCHEMAS (Immersive Vacation + Local Guide Bundles)
# -----------------------------------------------------------------------------
class ResortSearchParams(BaseModel):
    destination: Optional[str] = Field(default=None, max_length=120)
    check_in: Optional[date] = None
    check_out: Optional[date] = None
    guests: int = Field(default=1, ge=1, le=50)
    amenities: Optional[List[str]] = None
    min_lat: Optional[Decimal] = Field(default=None, ge=Decimal("-90.0"), le=Decimal("90.0"))
    max_lat: Optional[Decimal] = Field(default=None, ge=Decimal("-90.0"), le=Decimal("90.0"))
    min_lon: Optional[Decimal] = Field(default=None, ge=Decimal("-180.0"), le=Decimal("180.0"))
    max_lon: Optional[Decimal] = Field(default=None, ge=Decimal("-180.0"), le=Decimal("180.0"))
    with_guides_only: bool = False
    sort_by: str = "featured"  # featured, price_asc, rating_desc
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)



class ResortCardResponse(BaseModel):
    """Immersive response featuring luxury imagery, amenities, and available guide roster."""
    id: uuid.UUID
    property_type: PropertyType = PropertyType.RESORT
    name: str
    slug: str
    tagline: Optional[str] = None
    city: str
    country: str
    latitude: Decimal = Field(..., ge=Decimal("-90.0"), le=Decimal("90.0"))
    longitude: Decimal = Field(..., ge=Decimal("-180.0"), le=Decimal("180.0"))
    star_rating: Decimal
    review_score: Decimal
    review_count: int
    cover_image_url: str
    gallery_images: List[str]
    amenities: List[str]
    starting_price_per_night: Decimal
    # Local Guide Bundling feature preview
    available_guides_count: int = 0
    featured_guides: List[LocalGuideSummary] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


# -----------------------------------------------------------------------------
# 3. DETAILED PROPERTY SCHEMA
# -----------------------------------------------------------------------------
class PropertyDetailResponse(BaseModel):
    id: uuid.UUID
    vendor_id: uuid.UUID
    property_type: PropertyType
    name: str
    slug: str
    description: str
    tagline: Optional[str] = None
    address: str
    city: str
    state: Optional[str] = None
    country: str
    postal_code: Optional[str] = None
    latitude: Decimal = Field(..., ge=Decimal("-90.0"), le=Decimal("90.0"))
    longitude: Decimal = Field(..., ge=Decimal("-180.0"), le=Decimal("180.0"))
    star_rating: Decimal
    review_score: Decimal
    review_count: int
    cover_image_url: str
    gallery_images: List[str]
    amenities: List[str]
    check_in_time: time
    check_out_time: time
    cancellation_policy: str
    is_published: bool
    room_types: List[RoomTypeResponse] = Field(default_factory=list)
    # Populated only for Resorts
    associated_guides: List[LocalGuideSummary] = Field(default_factory=list)
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
