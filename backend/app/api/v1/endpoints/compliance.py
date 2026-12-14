"""
Plan-E: Global Compliance & Regional Policy REST Endpoints.

Provides:
- Policy inspection (active region, currency, tax mode, statutory disclosures)
- GDPR / CCPA Right to Data Portability (export-my-data)
- GDPR Right to Erasure / Anonymization (anonymize-my-account)
"""

import uuid
from typing import Dict, Any, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete as sql_delete, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.regional_policy import RegionalPolicyManager, RegionalPolicy
from app.core.security import verify_password
from app.api.deps import get_current_active_admin, get_current_user
from app.models.user import OTPVerification, User, VendorProfile
from app.models.property import Property
from app.models.guide import LocalGuide
from app.models.booking import Reservation, RoomBookingItem, GuideBookingItem
from app.models.review import Review
from app.schemas.common import APIResponse
from app.services.auth_service import AuthService

router = APIRouter()


class AnonymizeAccountRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class UpdateRegionalPolicyRequest(BaseModel):
    region_code: str = Field(..., min_length=2, max_length=16)


@router.get("/policy", response_model=APIResponse[RegionalPolicy])
async def get_active_policy(request: Request, db: AsyncSession = Depends(get_db)):
    """
    Retrieve active regional compliance policy, legal disclosures, and pricing rules.
    Detects region via 'X-Region-Code' header if provided, otherwise uses persisted override.
    """
    region_header = request.headers.get("x-region-code") or request.headers.get("cf-ipcountry")
    if not region_header:
        try:
            await RegionalPolicyManager.load_persisted_region(db=db)
        except SQLAlchemyError:
            pass
    policy = RegionalPolicyManager.get_policy(region_header)
    return APIResponse(data=policy)


@router.put("/policy", response_model=APIResponse[RegionalPolicy])
async def update_active_policy(
    payload: UpdateRegionalPolicyRequest,
    db: AsyncSession = Depends(get_db),
    current_admin: User = Depends(get_current_active_admin),
):
    """Persist platform-wide active regional compliance policy across workers (Admin only)."""
    try:
        policy = await RegionalPolicyManager.persist_active_region(payload.region_code, db=db)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return APIResponse(message="Regional compliance policy updated.", data=policy)


@router.post("/export-my-data", response_model=APIResponse[Dict[str, Any]])
async def export_user_data(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    GDPR Article 20 / CCPA Data Portability Compliance:
    Exports all personal records, booking history, and reviews in machine-readable JSON.
    """
    stmt_res = (
        select(Reservation)
        .where(Reservation.user_id == current_user.id)
        .options(
            selectinload(Reservation.room_items),
            selectinload(Reservation.guide_items),
        )
    )
    reservations = (await db.execute(stmt_res)).scalars().all()

    reviews = (await db.execute(select(Review).where(Review.user_id == current_user.id))).scalars().all()
    vendor_profile = (
        await db.execute(select(VendorProfile).where(VendorProfile.user_id == current_user.id))
    ).scalar_one_or_none()
    guide_profile = (
        await db.execute(select(LocalGuide).where(LocalGuide.user_id == current_user.id))
    ).scalar_one_or_none()

    export_payload = {
        "profile": {
            "id": str(current_user.id),
            "email": current_user.email,
            "full_name": current_user.full_name,
            "phone_number": current_user.phone_number,
            "role": current_user.role.value,
            "created_at": current_user.created_at.isoformat() if current_user.created_at else None,
        },
        "vendor_profile": (
            {
                "id": str(vendor_profile.id),
                "business_name": vendor_profile.business_name,
                "tax_id": vendor_profile.tax_id,
                "contact_email": vendor_profile.contact_email,
                "contact_phone": vendor_profile.contact_phone,
                "is_verified": vendor_profile.is_verified,
            }
            if vendor_profile
            else None
        ),
        "guide_profile": (
            {
                "id": str(guide_profile.id),
                "full_name": guide_profile.full_name,
                "headline": guide_profile.headline,
                "license_number": guide_profile.license_number,
                "is_verified": guide_profile.is_verified,
            }
            if guide_profile
            else None
        ),
        "reservations": [
            {
                "id": str(r.id),
                "reservation_code": r.reservation_code,
                "property_id": str(r.property_id),
                "status": r.status.value,
                "check_in_date": r.check_in_date.isoformat(),
                "check_out_date": r.check_out_date.isoformat(),
                "total_amount": float(r.total_amount),
                "currency": r.currency,
                "special_requests": r.special_requests,
                "room_items": [
                    {
                        "room_type_id": str(ri.room_type_id),
                        "rooms_count": ri.rooms_count,
                        "total_price": float(ri.total_price),
                    }
                    for ri in r.room_items
                ],
                "guide_items": [
                    {
                        "guide_id": str(gi.guide_id),
                        "service_date": gi.service_date.isoformat(),
                        "duration_days": gi.duration_days,
                        "total_guide_fee": float(gi.total_guide_fee),
                        "special_requirements": gi.special_requirements,
                    }
                    for gi in r.guide_items
                ],
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in reservations
        ],
        "reviews": [
            {
                "id": str(rev.id),
                "target_type": rev.target_type.value,
                "property_id": str(rev.property_id) if rev.property_id else None,
                "guide_id": str(rev.guide_id) if rev.guide_id else None,
                "rating": rev.rating,
                "comment": rev.comment,
                "created_at": rev.created_at.isoformat() if rev.created_at else None,
            }
            for rev in reviews
        ],
        "data_processing_notice": "Data exported per statutory data subject rights request.",
    }

    return APIResponse(
        message="Personal data export generated successfully.",
        data=export_payload,
    )


@router.post("/anonymize-my-account", response_model=APIResponse[Dict[str, str]])
async def anonymize_account(
    payload: AnonymizeAccountRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    GDPR Article 17 Right to Erasure / Anonymization:
    Requires password step-up authentication, anonymizes PII, unpublishes vendor properties,
    and revokes active tokens while preserving financial audit totals.
    """
    if not current_user.password_hash.startswith("$2") or not verify_password(
        payload.password, current_user.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Current password confirmation failed.",
        )

    old_email = current_user.email
    old_phone = current_user.phone_number
    norm_old_phone = AuthService.normalize_phone(old_phone)
    anon_id = uuid.uuid4().hex[:8]
    anon_email = f"anonymized_{anon_id}@deleted.invalid"

    current_user.email = anon_email
    current_user.full_name = "Anonymized Traveler"
    current_user.phone_number = None
    current_user.password_hash = "ANONYMIZED"
    current_user.is_active = False
    current_user.token_version = getattr(current_user, "token_version", 0) + 1

    # Unpublish any properties owned by this vendor profile
    vendor_ids = select(VendorProfile.id).where(VendorProfile.user_id == current_user.id)
    await db.execute(
        update(Property)
        .where(Property.vendor_id.in_(vendor_ids))
        .values(is_published=False)
    )

    # Scrub VendorProfile & LocalGuide PII if present
    await db.execute(
        update(VendorProfile)
        .where(VendorProfile.user_id == current_user.id)
        .values(
            business_name="Anonymized Vendor",
            tax_id=None,
            contact_email=anon_email,
            contact_phone="REDACTED",
            is_verified=False,
        )
    )
    await db.execute(
        update(LocalGuide)
        .where(LocalGuide.user_id == current_user.id)
        .values(
            full_name="Anonymized Guide",
            headline="Account Removed",
            bio="Removed per privacy request.",
            profile_photo_url="",
            license_number=None,
            is_verified=False,
            is_active=False,
        )
    )

    # Scrub free-text PII in reservations, guide bookings, and reviews
    user_res_ids = select(Reservation.id).where(Reservation.user_id == current_user.id)
    await db.execute(
        update(Reservation)
        .where(Reservation.user_id == current_user.id)
        .values(special_requests=None)
    )
    await db.execute(
        update(GuideBookingItem)
        .where(GuideBookingItem.reservation_id.in_(user_res_ids))
        .values(special_requirements=None)
    )
    await db.execute(
        update(Review)
        .where(Review.user_id == current_user.id)
        .values(comment=None)
    )

    # Delete OTP verification records associated with user's email/normalized phone
    otp_filters = [OTPVerification.target == old_email.lower()]
    if old_phone:
        otp_filters.append(OTPVerification.target == old_phone)
    if norm_old_phone and norm_old_phone != old_phone:
        otp_filters.append(OTPVerification.target == norm_old_phone)
    await db.execute(sql_delete(OTPVerification).where(or_(*otp_filters)))

    await db.commit()
    return APIResponse(
        message="Account successfully anonymized and scrubbed per data privacy regulations.",
        data={"status": "anonymized", "user_id": str(current_user.id)},
    )
