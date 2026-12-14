
from decimal import Decimal, ROUND_HALF_UP
import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select
from pydantic import BaseModel, Field

from app.core.database import get_db
from app.api.deps import get_current_user
from app.models.user import User
from app.models.property import Property
from app.models.guide import LocalGuide
from app.models.booking import GuideBookingItem, Reservation, BookingStatus, PaymentStatus
from app.models.review import Review, ReviewTargetType
from app.schemas.common import APIResponse

router = APIRouter()

class ReviewCreate(BaseModel):
    reservation_id: uuid.UUID
    target_type: ReviewTargetType | None = None
    property_id: uuid.UUID | None = None
    guide_id: uuid.UUID | None = None
    rating: int = Field(..., ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)

@router.post("", response_model=APIResponse[dict])
async def create_review(
    review_in: ReviewCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Verify reservation belongs to user
    stmt = select(Reservation).where(Reservation.id == review_in.reservation_id, Reservation.user_id == current_user.id)
    res = await db.execute(stmt)
    reservation = res.scalar_one_or_none()
    
    if not reservation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reservation not found.")

    if reservation.status not in (BookingStatus.CONFIRMED, BookingStatus.COMPLETED) or (
        reservation.payment_status != PaymentStatus.PAID
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only confirmed/completed and paid bookings can be reviewed.",
        )
        
    # Determine target_type and enforce DB constraint: (PROPERTY AND guide_id IS NULL) OR (GUIDE AND property_id IS NULL)
    if review_in.target_type == ReviewTargetType.GUIDE or (review_in.guide_id and not review_in.property_id):
        if not review_in.guide_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="guide_id is required for guide reviews.")
        booked_guide = (
            await db.execute(
                select(GuideBookingItem.id).where(
                    GuideBookingItem.reservation_id == reservation.id,
                    GuideBookingItem.guide_id == review_in.guide_id,
                )
            )
        ).scalar_one_or_none()
        if not booked_guide:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot review a guide that was not booked in this reservation.",
            )
        target_type = ReviewTargetType.GUIDE
        prop_id = None
        guide_id = review_in.guide_id
    else:
        target_type = ReviewTargetType.PROPERTY
        prop_id = reservation.property_id
        guide_id = None

    dup_stmt = select(Review).where(
        Review.reservation_id == reservation.id,
        Review.user_id == current_user.id,
        Review.target_type == target_type,
    )
    existing_review = (await db.execute(dup_stmt)).scalar_one_or_none()
    if existing_review:
        existing_review.rating = review_in.rating
        existing_review.comment = review_in.comment
        review = existing_review
    else:
        review = Review(
            reservation_id=review_in.reservation_id,
            user_id=current_user.id,
            target_type=target_type,
            property_id=prop_id,
            guide_id=guide_id,
            rating=review_in.rating,
            comment=review_in.comment,
        )
        db.add(review)
    await db.flush()

    if target_type == ReviewTargetType.PROPERTY and prop_id:
        prop_obj = (
            await db.execute(select(Property).where(Property.id == prop_id).with_for_update())
        ).scalar_one_or_none()
        avg_res = (
            await db.execute(
                select(func.count(Review.id), func.avg(Review.rating)).where(Review.property_id == prop_id)
            )
        ).one()
        if prop_obj:
            prop_obj.review_count = int(avg_res[0] or 0)
            prop_obj.review_score = Decimal(str(avg_res[1] or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    elif target_type == ReviewTargetType.GUIDE and guide_id:
        guide_obj = (
            await db.execute(select(LocalGuide).where(LocalGuide.id == guide_id).with_for_update())
        ).scalar_one_or_none()
        avg_res = (
            await db.execute(
                select(func.count(Review.id), func.avg(Review.rating)).where(Review.guide_id == guide_id)
            )
        ).one()
        if guide_obj:
            guide_obj.review_count = int(avg_res[0] or 0)
            guide_obj.rating = Decimal(str(avg_res[1] or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    await db.commit()
    await db.refresh(review)
    return APIResponse(message="Review submitted successfully.", data={"id": review.id})
