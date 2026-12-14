from datetime import date, timedelta
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete as sql_delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.guide import LocalGuideSummary, LocalGuideDetail
from app.schemas.common import APIResponse
from app.api.deps import get_current_active_vendor, get_optional_current_user
from app.models.booking import GuideBookingItem
from app.models.guide import LocalGuide, GuideAvailability, ResortGuideAssociation
from app.models.property import Property
from app.models.user import User, UserRole, VendorProfile
from app.services.guide_service import GuideService

router = APIRouter()


@router.get("", response_model=APIResponse[List[LocalGuideSummary]])
async def list_guides(
    specialty: Optional[str] = Query(None, max_length=100, description="Filter by tour specialty (e.g., Snorkeling, Hiking)"),
    language: Optional[str] = Query(None, max_length=100, description="Filter by spoken language (e.g., Spanish, Japanese)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    """
    Explore certified Local Tour Guides across destinations.
    """
    guides = await GuideService.list_guides(
        db, specialty, language, caller=current_user, page=page, page_size=page_size
    )
    return APIResponse(data=guides)


@router.get("/{guide_id}", response_model=APIResponse[LocalGuideDetail])
async def get_guide_detail(
    guide_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    """
    Retrieve profile details and credentials for a Local Guide.
    """
    guide = await GuideService.get_guide_by_id(db, guide_id, caller=current_user)
    return APIResponse(data=guide)


def _validate_http_url(value: Optional[str]) -> Optional[str]:
    if value is None:
        return value
    cleaned = value.strip()
    if cleaned and not cleaned.lower().startswith(("http://", "https://")):
        raise ValueError("URL must use http:// or https:// scheme.")
    return cleaned


class GuideCreate(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=255)
    headline: str = Field(..., min_length=1, max_length=255)
    bio: str = Field(..., min_length=1)
    profile_photo_url: str = Field(..., min_length=1, max_length=500)
    languages: list[str] = ["English"]
    years_of_experience: int = Field(default=2, ge=0, le=80)
    hourly_rate: float = Field(default=35.0, ge=0)
    daily_rate: float = Field(default=200.0, ge=0)
    specialties: list[str] = ["Cultural Tours"]
    resort_id: uuid.UUID | None = None
    is_verified: bool = True

    @field_validator("profile_photo_url")
    @classmethod
    def _check_photo_url(cls, v: str) -> str:
        return _validate_http_url(v) or ""


class GuideUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=255)
    headline: str | None = Field(default=None, min_length=1, max_length=255)
    bio: str | None = None
    profile_photo_url: str | None = Field(default=None, max_length=500)
    languages: list[str] | None = None
    years_of_experience: int | None = Field(default=None, ge=0, le=80)
    hourly_rate: float | None = Field(default=None, ge=0)
    daily_rate: float | None = Field(default=None, ge=0)
    specialties: list[str] | None = None
    is_active: bool | None = None
    resort_id: uuid.UUID | None = None

    @field_validator("profile_photo_url")
    @classmethod
    def _check_photo_url(cls, v: str | None) -> str | None:
        return _validate_http_url(v)

class GuideAvailabilityCreate(BaseModel):
    availability_date: date
    is_available: bool = True


async def _get_vendor_profile_for_user(db: AsyncSession, user: User) -> Optional[VendorProfile]:
    if user.role == UserRole.ADMIN:
        res = await db.execute(select(VendorProfile).where(VendorProfile.user_id == user.id))
        return res.scalar_one_or_none()
    res = await db.execute(select(VendorProfile).where(VendorProfile.user_id == user.id))
    profile = res.scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Vendor profile required.")
    return profile


def _assert_guide_ownership(guide: LocalGuide, current_user: User, vendor_profile: Optional[VendorProfile]) -> None:
    if current_user.role == UserRole.ADMIN:
        return
    if not vendor_profile or guide.vendor_id != vendor_profile.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to modify this guide.",
        )


@router.post("", response_model=APIResponse[dict])
async def create_guide(
    guide_in: GuideCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_vendor),
):
    vendor_profile = await _get_vendor_profile_for_user(db, current_user)

    if guide_in.resort_id and current_user.role != UserRole.ADMIN:
        resort_res = await db.execute(
            select(Property).where(Property.id == guide_in.resort_id, Property.vendor_id == vendor_profile.id)
        )
        if not resort_res.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot associate guide with a resort you do not own.",
            )

    verified_flag = guide_in.is_verified if current_user.role == UserRole.ADMIN else False

    guide = LocalGuide(
        vendor_id=vendor_profile.id if vendor_profile else None,
        full_name=guide_in.full_name,
        headline=guide_in.headline,
        bio=guide_in.bio,
        profile_photo_url=guide_in.profile_photo_url,
        languages=guide_in.languages,
        years_of_experience=guide_in.years_of_experience,
        hourly_rate=guide_in.hourly_rate,
        daily_rate=guide_in.daily_rate,
        specialties=guide_in.specialties,
        is_verified=verified_flag,
        is_active=True,
    )
    db.add(guide)
    await db.commit()
    await db.refresh(guide)

    # Seed 90 days of open availability calendar so guide can be immediately bundled
    today = date.today()
    for d in range(90):
        avail = GuideAvailability(
            guide_id=guide.id,
            availability_date=today + timedelta(days=d),
            is_available=True,
            is_booked=False,
        )
        db.add(avail)

    # Automatically link to resort if specified
    if guide_in.resort_id:
        assoc = ResortGuideAssociation(
            resort_id=guide_in.resort_id,
            guide_id=guide.id,
            is_primary=True,
        )
        db.add(assoc)

    await db.commit()
    return APIResponse(
        message="Guide registered and activated with 90-day calendar.",
        data={"id": str(guide.id), "full_name": guide.full_name, "is_verified": guide.is_verified},
    )


@router.patch("/{guide_id}", response_model=APIResponse[dict])
async def update_guide(
    guide_id: uuid.UUID,
    guide_in: GuideUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_vendor),
):
    vendor_profile = await _get_vendor_profile_for_user(db, current_user)
    stmt = select(LocalGuide).where(LocalGuide.id == guide_id)
    res = await db.execute(stmt)
    guide = res.scalar_one_or_none()
    if not guide:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Guide not found.")

    _assert_guide_ownership(guide, current_user, vendor_profile)

    update_data = guide_in.model_dump(exclude_unset=True)
    if "resort_id" in update_data:
        resort_id = update_data.pop("resort_id")
        if resort_id and current_user.role != UserRole.ADMIN:
            resort_res = await db.execute(
                select(Property).where(Property.id == resort_id, Property.vendor_id == vendor_profile.id)
            )
            if not resort_res.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Cannot associate guide with a resort you do not own.",
                )
        await db.execute(sql_delete(ResortGuideAssociation).where(ResortGuideAssociation.guide_id == guide_id))
        if resort_id:
            assoc = ResortGuideAssociation(
                resort_id=resort_id,
                guide_id=guide_id,
                is_primary=True,
            )
            db.add(assoc)

    for field, value in update_data.items():
        setattr(guide, field, value)

    await db.commit()
    return APIResponse(message="Guide updated successfully.", data={"id": str(guide.id)})


@router.delete("/{guide_id}", response_model=APIResponse[dict])
async def delete_guide(
    guide_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_vendor),
):
    vendor_profile = await _get_vendor_profile_for_user(db, current_user)
    stmt = select(LocalGuide).where(LocalGuide.id == guide_id)
    res = await db.execute(stmt)
    guide = res.scalar_one_or_none()
    if not guide:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Guide not found.")

    _assert_guide_ownership(guide, current_user, vendor_profile)

    booked_item = (
        await db.execute(select(GuideBookingItem.id).where(GuideBookingItem.guide_id == guide_id).limit(1))
    ).scalar_one_or_none()
    if booked_item:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete guide with existing bookings.",
        )

    await db.execute(sql_delete(GuideAvailability).where(GuideAvailability.guide_id == guide_id))
    await db.execute(sql_delete(ResortGuideAssociation).where(ResortGuideAssociation.guide_id == guide_id))
    await db.delete(guide)
    await db.commit()
    return APIResponse(message="Guide deleted successfully.", data={"id": str(guide_id)})


@router.post("/{guide_id}/availabilities", response_model=APIResponse[dict])
async def set_guide_availability(
    guide_id: uuid.UUID,
    avail_in: GuideAvailabilityCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_vendor),
):
    if avail_in.availability_date < date.today():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot set guide availability for a past date.",
        )

    vendor_profile = await _get_vendor_profile_for_user(db, current_user)
    guide = (await db.execute(select(LocalGuide).where(LocalGuide.id == guide_id))).scalar_one_or_none()
    if not guide:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Guide not found.")

    _assert_guide_ownership(guide, current_user, vendor_profile)

    stmt = select(GuideAvailability).where(
        GuideAvailability.guide_id == guide_id,
        GuideAvailability.availability_date == avail_in.availability_date,
    ).with_for_update()
    res = await db.execute(stmt)
    existing = res.scalar_one_or_none()

    if existing:
        if existing.is_booked and not avail_in.is_available:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot disable availability for a date with an active booking.",
            )
        existing.is_available = avail_in.is_available
    else:
        new_avail = GuideAvailability(
            guide_id=guide_id,
            availability_date=avail_in.availability_date,
            is_available=avail_in.is_available,
            is_booked=False,
        )
        db.add(new_avail)

    await db.commit()
    return APIResponse(message="Availability updated.", data={"guide_id": guide_id, "date": str(avail_in.availability_date)})
