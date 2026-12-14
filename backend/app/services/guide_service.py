import uuid
from datetime import date
from typing import List, Optional
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException, status

from app.models.guide import LocalGuide, GuideAvailability
from app.models.user import User, UserRole, VendorProfile
from app.schemas.guide import LocalGuideDetail, LocalGuideSummary, GuideAvailabilityResponse


class GuideService:
    @staticmethod
    async def get_guide_by_id(
        db: AsyncSession,
        guide_id: uuid.UUID,
        caller: Optional[User] = None,
    ) -> LocalGuideDetail:
        stmt = (
            select(LocalGuide)
            .where(LocalGuide.id == guide_id)
            .options(selectinload(LocalGuide.availabilities))
        )
        result = await db.execute(stmt)
        guide = result.scalar_one_or_none()
        if not guide:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Local Guide not found.")

        is_admin = bool(caller and caller.role == UserRole.ADMIN)
        is_owner = False
        if caller and caller.role == UserRole.VENDOR and guide.vendor_id:
            vp = (
                await db.execute(select(VendorProfile.id).where(VendorProfile.user_id == caller.id))
            ).scalar_one_or_none()
            is_owner = bool(vp and vp == guide.vendor_id)
        is_privileged = is_admin or is_owner

        if not is_privileged and (not guide.is_active or not guide.is_verified):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Local Guide not found.")

        avail_resp = (
            [
                GuideAvailabilityResponse(
                    id=av.id,
                    guide_id=av.guide_id,
                    availability_date=av.availability_date,
                    is_available=av.is_available,
                    is_booked=av.is_booked,
                )
                for av in guide.availabilities
            ]
            if is_privileged
            else []
        )

        return LocalGuideDetail(
            id=guide.id,
            full_name=guide.full_name,
            headline=guide.headline,
            bio=guide.bio,
            profile_photo_url=guide.profile_photo_url,
            languages=guide.languages,
            years_of_experience=guide.years_of_experience,
            license_number=guide.license_number if is_privileged else None,
            hourly_rate=guide.hourly_rate,
            daily_rate=guide.daily_rate,
            specialties=guide.specialties,
            rating=guide.rating,
            review_count=guide.review_count,
            is_verified=guide.is_verified,
            is_active=guide.is_active,
            availabilities=avail_resp,
            created_at=guide.created_at,
        )

    @staticmethod
    async def list_guides(
        db: AsyncSession,
        specialty: Optional[str] = None,
        language: Optional[str] = None,
        caller: Optional[User] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> List[LocalGuideSummary]:
        stmt = select(LocalGuide).where(LocalGuide.is_active == True)
        is_admin = bool(caller and caller.role == UserRole.ADMIN)
        if not is_admin:
            if caller and caller.role == UserRole.VENDOR:
                vp_id = (
                    await db.execute(select(VendorProfile.id).where(VendorProfile.user_id == caller.id))
                ).scalar_one_or_none()
                if vp_id:
                    from sqlalchemy import or_, and_
                    stmt = stmt.where(
                        or_(LocalGuide.is_verified == True, LocalGuide.vendor_id == vp_id)
                    )
                else:
                    stmt = stmt.where(LocalGuide.is_verified == True)
            else:
                stmt = stmt.where(LocalGuide.is_verified == True)

        result = await db.execute(stmt.order_by(LocalGuide.rating.desc()))
        guides = result.scalars().all()

        output: List[LocalGuideSummary] = []
        for g in guides:
            if specialty and specialty.lower() not in [s.lower() for s in g.specialties]:
                continue
            if language and language.lower() not in [l.lower() for l in g.languages]:
                continue
            output.append(
                LocalGuideSummary(
                    id=g.id,
                    full_name=g.full_name,
                    headline=g.headline,
                    profile_photo_url=g.profile_photo_url,
                    languages=g.languages,
                    daily_rate=g.daily_rate,
                    rating=g.rating,
                    review_count=g.review_count,
                    specialties=g.specialties,
                    is_verified=g.is_verified,
                )
            )
        offset = max(0, (max(1, page) - 1) * page_size)
        return output[offset : offset + page_size]
