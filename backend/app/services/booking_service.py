import asyncio
import json
import logging
import secrets
import string
import uuid
from datetime import date, timedelta, datetime, timezone
from typing import Dict, List, Optional
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from sqlalchemy import select, update, and_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException, status

from app.core.config import settings
from app.models.booking import (
    Reservation,
    RoomBookingItem,
    GuideBookingItem,
    BookingType,
    BookingStatus,
    PaymentStatus,
)
from app.models.property import Property, PropertyType
from app.models.room import RoomType, RoomAllocation
from app.models.audit import AuditLog
from app.models.guide import LocalGuide, GuideAvailability, ResortGuideAssociation
from app.models.user import User, UserRole, VendorProfile
from app.schemas.booking import (
    AdminBookingOverrideRequest,
    GuideDeclineRequest,
    GuideSubstituteRequest,
    ReservationCreateRequest,
    PriceQuoteRequest,
    PriceQuoteResponse,
    ReservationResponse,
    RoomBookingItemResponse,
    GuideBookingItemResponse,
)
from app.core.regional_policy import RegionalPolicyManager
from app.services.notification_service import NotificationService
from app.services.payment_gateway import (
    PaymentGatewayFactory,
    SSLCommerzPaymentGateway,
    StripePaymentGateway,
)



def generate_reservation_code() -> str:
    """Generate a CSPRNG booking reference code: e.g. OTA-2026-X8B2K9M4."""
    alphabet = string.ascii_uppercase + string.digits
    chars = "".join(secrets.choice(alphabet) for _ in range(8))
    year = datetime.now(timezone.utc).year
    return f"OTA-{year}-{chars}"


_COUNTRY_REGION_MAP: Dict[str, str] = {
    "bangladesh": "BD",
    "bd": "BD",
    "united states": "US",
    "usa": "US",
    "us": "US",
    "united kingdom": "GB",
    "uk": "GB",
    "gb": "GB",
    "india": "IN",
    "in": "IN",
    "united arab emirates": "AE",
    "uae": "AE",
    "ae": "AE",
}


class BookingService:
    """
    Core Transactional Booking Engine.
    Enforces atomic room inventory allocation and exclusive guide calendar locks.
    """

    _cancel_locks: Dict[uuid.UUID, asyncio.Lock] = {}

    @staticmethod
    def _resolve_billing_policy(property_country: Optional[str] = None):
        """
        Derive billing jurisdiction strictly from server-side property jurisdiction,
        never from client request headers or payloads, and lock currency to settings.DEFAULT_CURRENCY (BDT).
        """
        region_code: Optional[str] = None
        if property_country:
            normalized = property_country.strip().lower()
            region_code = _COUNTRY_REGION_MAP.get(normalized)
            if not region_code and len(normalized) == 2:
                region_code = normalized.upper()

        policy = RegionalPolicyManager.get_policy(region_code or settings.DEFAULT_REGION_CODE)
        if policy.currency != settings.DEFAULT_CURRENCY:
            policy = RegionalPolicyManager.get_policy(settings.DEFAULT_REGION_CODE)
        if policy.currency != settings.DEFAULT_CURRENCY:
            policy = RegionalPolicyManager.get_policy("GLOBAL")
        return policy

    @classmethod
    async def calculate_price_quote(
        cls, db: AsyncSession, quote_req: PriceQuoteRequest, region_code: Optional[str] = None
    ) -> PriceQuoteResponse:
        stay_nights = (quote_req.check_out_date - quote_req.check_in_date).days
        if stay_nights <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Check-out date must be after check-in date."
            )
        if stay_nights > 90:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Maximum single quote duration is 90 nights."
            )

        prop_res = await db.execute(
            select(Property).where(Property.id == quote_req.property_id, Property.is_published == True)
        )
        property_obj = prop_res.scalar_one_or_none()
        if not property_obj:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Property not found.")

        policy = cls._resolve_billing_policy(property_obj.country)
        room_subtotal = Decimal("0.00")
        guide_subtotal = Decimal("0.00")
        is_available = True
        unavailability_reason = None

        # 1. Calculate Room Charges & Verify Allocation Availability
        for room_item in quote_req.room_items:
            stmt = (
                select(RoomType)
                .where(RoomType.id == room_item.room_type_id, RoomType.is_active == True)
                .options(selectinload(RoomType.allocations))
            )
            result = await db.execute(stmt)
            room_type = result.scalar_one_or_none()

            if not room_type:
                return PriceQuoteResponse(
                    total_nights=stay_nights,
                    room_subtotal=Decimal("0.00"),
                    guide_subtotal=Decimal("0.00"),
                    platform_fee=Decimal("0.00"),
                    tax_amount=Decimal("0.00"),
                    total_amount=Decimal("0.00"),
                    currency=policy.currency,
                    platform_fee_percentage=policy.platform_fee_percentage,
                    tax_rate_percentage=policy.tax_rate_percentage,
                    is_available=False,
                    unavailability_reason=f"Room type {room_item.room_type_id} does not exist or is inactive.",
                )

            alloc_map = {
                alloc.allocation_date: alloc for alloc in room_type.allocations if not alloc.is_closed
            }

            item_room_cost = Decimal("0.00")
            for day_idx in range(stay_nights):
                target_d = quote_req.check_in_date + timedelta(days=day_idx)
                alloc = alloc_map.get(target_d)

                if not alloc:
                    is_available = False
                    unavailability_reason = (
                        f"No vendor room allocation exists for {room_type.name} on {target_d}."
                    )
                    break

                free_rooms = alloc.total_allocated - alloc.booked_count
                if free_rooms < room_item.rooms_count:
                    is_available = False
                    unavailability_reason = (
                        f"Only {free_rooms} rooms available for {room_type.name} on {target_d}, "
                        f"requested {room_item.rooms_count}."
                    )
                    break
                rate_mult = alloc.rate_multiplier

                daily_cost = (
                    room_type.base_price_per_night
                    * rate_mult
                    * Decimal(room_item.rooms_count)
                )
                item_room_cost += daily_cost

            room_subtotal += item_room_cost

        # 2. Calculate Guide Charges & Verify Guide Availability (if bundled)
        if quote_req.guide_bundle and is_available:
            guide_req = quote_req.guide_bundle
            if property_obj.property_type == PropertyType.HOTEL:
                is_available = False
                unavailability_reason = "Local guide bundling is exclusively available for Resort reservations."
            elif guide_req.service_date < quote_req.check_in_date or (
                guide_req.service_date + timedelta(days=guide_req.duration_days)
            ) > quote_req.check_out_date:
                is_available = False
                unavailability_reason = "Guide service dates must fall within the reservation check-in and check-out dates."
            else:
                stmt = (
                    select(LocalGuide)
                    .where(
                        LocalGuide.id == guide_req.guide_id,
                        LocalGuide.is_active == True,
                        LocalGuide.is_verified == True,
                    )
                    .options(selectinload(LocalGuide.availabilities))
                )
                result = await db.execute(stmt)
                guide = result.scalar_one_or_none()

                if not guide:
                    is_available = False
                    unavailability_reason = "Selected local guide not found, inactive, or unverified."
                else:
                    assoc_res = await db.execute(
                        select(ResortGuideAssociation).where(
                            ResortGuideAssociation.resort_id == property_obj.id,
                            ResortGuideAssociation.guide_id == guide.id,
                        )
                    )
                    if not assoc_res.scalar_one_or_none():
                        is_available = False
                        unavailability_reason = "Selected Local Guide is not associated with this resort."
                    else:
                        guide_avail_map = {av.availability_date: av for av in guide.availabilities}
                        for day_idx in range(guide_req.duration_days):
                            target_d = guide_req.service_date + timedelta(days=day_idx)
                            av = guide_avail_map.get(target_d)
                            if av and (not av.is_available or av.is_booked):
                                is_available = False
                                unavailability_reason = f"Local guide {guide.full_name} is unavailable on {target_d}."
                                break

                        guide_subtotal = guide.daily_rate * Decimal(guide_req.duration_days)

        # 3. Calculate Platform Fees and Taxes per Regional Policy
        totals = RegionalPolicyManager.calculate_totals(
            room_subtotal, guide_subtotal, region_code=policy.region_code
        )
        platform_fee = totals["platform_fee"]
        tax_amount = totals["tax_amount"]
        total_amount = totals["total_amount"]

        return PriceQuoteResponse(
            total_nights=stay_nights,
            room_subtotal=room_subtotal.quantize(Decimal(".01"), rounding=ROUND_HALF_UP),
            guide_subtotal=guide_subtotal.quantize(Decimal(".01"), rounding=ROUND_HALF_UP),
            platform_fee=platform_fee,
            tax_amount=tax_amount,
            total_amount=total_amount.quantize(Decimal(".01"), rounding=ROUND_HALF_UP),
            currency=policy.currency,
            platform_fee_percentage=policy.platform_fee_percentage,
            tax_rate_percentage=policy.tax_rate_percentage,
            is_available=is_available,
            unavailability_reason=unavailability_reason,
        )

    @classmethod
    async def create_reservation(
        cls,
        db: AsyncSession,
        user_id: uuid.UUID,
        req: ReservationCreateRequest,
        region_code: Optional[str] = None,
    ) -> ReservationResponse:
        # Check Idempotency Key scoped to current user (prevents cross-user IDOR)
        if req.idempotency_key:
            stmt = select(Reservation).where(
                Reservation.idempotency_key == req.idempotency_key,
                Reservation.user_id == user_id,
            )
            result = await db.execute(stmt)
            existing_res = result.scalar_one_or_none()
            if existing_res:
                return await cls.get_reservation_by_id(db, existing_res.id)

        stay_nights = (req.check_out_date - req.check_in_date).days
        if stay_nights <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Check-out date must be strictly after check-in date."
            )
        if req.check_in_date < date.today():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Check-in date cannot be in the past."
            )
        if stay_nights > 90:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Maximum single reservation duration is 90 nights."
            )

        # Retrieve Property
        stmt = select(Property).where(Property.id == req.property_id, Property.is_published == True)
        result = await db.execute(stmt)
        property_obj = result.scalar_one_or_none()
        if not property_obj:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Property not found.")

        # Determine Booking Type
        if property_obj.property_type == PropertyType.HOTEL:
            booking_type = BookingType.HOTEL_ONLY
            if req.guide_bundle:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Local guide bundling is exclusively available for Resort reservations."
                )
        else:
            booking_type = BookingType.RESORT_WITH_GUIDE if req.guide_bundle else BookingType.RESORT_ONLY

        room_items_to_create: List[RoomBookingItem] = []
        room_subtotal = Decimal("0.00")
        total_room_capacity = 0

        # ---------------------------------------------------------------------
        # 1. Atomic Conditional Inventory Deduction (Deterministic Lock Order)
        # ---------------------------------------------------------------------
        for room_item in sorted(req.room_items, key=lambda item: str(item.room_type_id)):
            stmt = select(RoomType).where(
                RoomType.id == room_item.room_type_id, RoomType.is_active == True
            )
            result = await db.execute(stmt)
            room_type = result.scalar_one_or_none()
            if not room_type or room_type.property_id != req.property_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid room type {room_item.room_type_id} for this property."
                )
            total_room_capacity += room_type.max_occupancy * room_item.rooms_count

            item_total = Decimal("0.00")

            for day_idx in range(stay_nights):
                target_d = req.check_in_date + timedelta(days=day_idx)

                # Lock or locate allocation row
                alloc_stmt = (
                    select(RoomAllocation)
                    .where(
                        RoomAllocation.room_type_id == room_type.id,
                        RoomAllocation.allocation_date == target_d,
                    )
                    .with_for_update()
                )
                alloc_result = await db.execute(alloc_stmt)
                alloc = alloc_result.scalar_one_or_none()

                if not alloc:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Overbooking prevented: No vendor room allocation exists for {room_type.name} on {target_d}.",
                    )

                if alloc.is_closed:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Overbooking prevented: {room_type.name} is closed on {target_d}.",
                    )

                rate_mult = alloc.rate_multiplier

                # Atomic conditional UPDATE guarantees zero overbooking on both PostgreSQL & SQLite
                upd_stmt = (
                    update(RoomAllocation)
                    .where(
                        RoomAllocation.id == alloc.id,
                        RoomAllocation.is_closed == False,
                        (RoomAllocation.total_allocated - RoomAllocation.booked_count) >= room_item.rooms_count,
                    )
                    .values(booked_count=RoomAllocation.booked_count + room_item.rooms_count)
                )
                upd_res = await db.execute(upd_stmt)
                if upd_res.rowcount != 1:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Overbooking prevented: Not enough {room_type.name} rooms available on {target_d}."
                    )

                daily_rate = room_type.base_price_per_night * rate_mult
                item_total += daily_rate * Decimal(room_item.rooms_count)

            price_per_night_avg = item_total / Decimal(stay_nights * room_item.rooms_count)
            room_subtotal += item_total

            room_items_to_create.append(
                RoomBookingItem(
                    room_type_id=room_type.id,
                    rooms_count=room_item.rooms_count,
                    price_per_night=price_per_night_avg.quantize(Decimal(".01"), rounding=ROUND_HALF_UP),
                    total_price=item_total.quantize(Decimal(".01"), rounding=ROUND_HALF_UP),
                )
            )

        if req.guest_count > total_room_capacity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Guest count ({req.guest_count}) exceeds selected room occupancy capacity ({total_room_capacity}).",
            )

        # ---------------------------------------------------------------------
        # 2. Guide Bundling: Lock Guide Calendar & Assign Item
        # ---------------------------------------------------------------------
        guide_item_to_create: Optional[GuideBookingItem] = None
        guide_subtotal = Decimal("0.00")

        if req.guide_bundle:
            guide_req = req.guide_bundle
            if guide_req.service_date < req.check_in_date or (
                guide_req.service_date + timedelta(days=guide_req.duration_days)
            ) > req.check_out_date:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Guide service dates must fall within the reservation check-in and check-out dates.",
                )

            stmt = select(LocalGuide).where(LocalGuide.id == guide_req.guide_id, LocalGuide.is_active == True)
            result = await db.execute(stmt)
            guide = result.scalar_one_or_none()

            if not guide:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Local Guide not found.")
            if not guide.is_verified:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected Local Guide has not been verified for bookings.",
                )

            assoc_res = await db.execute(
                select(ResortGuideAssociation).where(
                    ResortGuideAssociation.resort_id == property_obj.id,
                    ResortGuideAssociation.guide_id == guide.id,
                )
            )
            if not assoc_res.scalar_one_or_none():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected Local Guide is not associated with this resort.",
                )

            for day_idx in range(guide_req.duration_days):
                target_d = guide_req.service_date + timedelta(days=day_idx)

                g_stmt = (
                    select(GuideAvailability)
                    .where(
                        GuideAvailability.guide_id == guide.id,
                        GuideAvailability.availability_date == target_d,
                    )
                    .with_for_update()
                )
                g_res = await db.execute(g_stmt)
                guide_avail = g_res.scalar_one_or_none()

                if not guide_avail:
                    try:
                        async with db.begin_nested():
                            guide_avail = GuideAvailability(
                                guide_id=guide.id,
                                availability_date=target_d,
                                is_available=True,
                                is_booked=False,
                            )
                            db.add(guide_avail)
                            await db.flush()
                    except IntegrityError:
                        g_res = await db.execute(g_stmt)
                        guide_avail = g_res.scalar_one_or_none()

                if not guide_avail:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Guide {guide.full_name} is unavailable on {target_d}.",
                    )

                g_upd = (
                    update(GuideAvailability)
                    .where(
                        GuideAvailability.id == guide_avail.id,
                        GuideAvailability.is_available == True,
                        GuideAvailability.is_booked == False,
                    )
                    .values(is_booked=True)
                )
                g_upd_res = await db.execute(g_upd)
                if g_upd_res.rowcount != 1:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Guide {guide.full_name} is already booked or unavailable on {target_d}."
                    )

            guide_fee = guide.daily_rate * Decimal(guide_req.duration_days)
            guide_subtotal = guide_fee

            guide_item_to_create = GuideBookingItem(
                guide_id=guide.id,
                service_date=guide_req.service_date,
                duration_days=guide_req.duration_days,
                daily_rate=guide.daily_rate,
                total_guide_fee=guide_fee.quantize(Decimal(".01"), rounding=ROUND_HALF_UP),
                special_requirements=guide_req.special_requirements,
            )

        # ---------------------------------------------------------------------
        # 3. Financial Calculation & Payment Gateway Lifecycle
        # ---------------------------------------------------------------------
        policy = cls._resolve_billing_policy(property_obj.country)
        totals = RegionalPolicyManager.calculate_totals(
            room_subtotal, guide_subtotal, region_code=policy.region_code
        )
        platform_fee = totals["platform_fee"]
        tax_amount = totals["tax_amount"]
        total_amount = totals["total_amount"].quantize(Decimal(".01"), rounding=ROUND_HALF_UP)

        user_stmt = select(User).where(User.id == user_id)
        user_res = await db.execute(user_stmt)
        buyer = user_res.scalar_one_or_none()
        buyer_email = buyer.email if buyer else "traveler@example.com"
        buyer_name = buyer.full_name if buyer else "Traveler"
        buyer_phone = buyer.phone_number if (buyer and buyer.phone_number) else "+8801700000000"

        gateway = PaymentGatewayFactory.get_active_gateway()
        hold_expires_at = datetime.now(timezone.utc) + timedelta(
            minutes=settings.PENDING_RESERVATION_TTL_MINUTES
        )

        # Persist PENDING/UNPAID reservation & release row locks BEFORE external gateway HTTP calls
        reservation: Optional[Reservation] = None
        for attempt in range(3):
            reservation_code = generate_reservation_code()
            candidate = Reservation(
                reservation_code=reservation_code,
                user_id=user_id,
                property_id=property_obj.id,
                booking_type=booking_type,
                status=BookingStatus.PENDING,
                payment_status=PaymentStatus.UNPAID,
                payment_provider=getattr(gateway, "provider_name", None),
                payment_transaction_id=None,
                idempotency_key=req.idempotency_key,
                expires_at=hold_expires_at,
                check_in_date=req.check_in_date,
                check_out_date=req.check_out_date,
                total_nights=stay_nights,
                guest_count=req.guest_count,
                room_subtotal=room_subtotal.quantize(Decimal(".01"), rounding=ROUND_HALF_UP),
                guide_subtotal=guide_subtotal.quantize(Decimal(".01"), rounding=ROUND_HALF_UP),
                platform_fee=platform_fee,
                tax_amount=tax_amount,
                total_amount=total_amount,
                currency=policy.currency,
                special_requests=req.special_requests,
            )
            db.add(candidate)
            try:
                async with db.begin_nested():
                    await db.flush()
                reservation = candidate
                break
            except IntegrityError:
                db.expunge(candidate)
                if req.idempotency_key:
                    existing_res = (
                        await db.execute(
                            select(Reservation).where(
                                Reservation.idempotency_key == req.idempotency_key,
                                Reservation.user_id == user_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if existing_res:
                        await db.rollback()
                        return await cls.get_reservation_by_id(db, existing_res.id)
                if attempt == 2:
                    raise

        for r_item in room_items_to_create:
            r_item.reservation_id = reservation.id
            db.add(r_item)

        if guide_item_to_create:
            guide_item_to_create.reservation_id = reservation.id
            db.add(guide_item_to_create)

        await db.commit()

        # Execute external payment gateway HTTP calls outside row locks
        try:
            intent = await gateway.create_intent(
                booking_id=reservation.reservation_code,
                amount=total_amount,
                currency=policy.currency,
                customer_email=buyer_email,
                metadata={
                    "property_id": str(property_obj.id),
                    "user_id": str(user_id),
                    "customer_name": buyer_name,
                    "customer_phone": buyer_phone,
                },
            )
            final_booking_status = BookingStatus.PENDING
            final_payment_status = PaymentStatus.UNPAID
            final_tx_id = intent.transaction_id

            if intent.status == "succeeded":
                final_booking_status = BookingStatus.CONFIRMED
                final_payment_status = PaymentStatus.PAID
            elif intent.status == "authorized":
                capture_res = await gateway.capture_or_confirm(intent.transaction_id, total_amount)
                final_tx_id = capture_res.transaction_id or final_tx_id
                if capture_res.status == "succeeded":
                    final_booking_status = BookingStatus.CONFIRMED
                    final_payment_status = PaymentStatus.PAID
        except Exception as gw_err:
            # Release hold immediately if payment intent creation fails
            rel_res = (
                await db.execute(
                    select(Reservation)
                    .where(Reservation.id == reservation.id)
                    .options(
                        selectinload(Reservation.room_items),
                        selectinload(Reservation.guide_items),
                    )
                )
            ).scalar_one_or_none()
            if rel_res and rel_res.status == BookingStatus.PENDING:
                await cls._release_reservation_inventory(db, rel_res)
                rel_res.status = BookingStatus.CANCELLED
                rel_res.payment_status = PaymentStatus.FAILED
                rel_res.expires_at = None
                await db.commit()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Payment initialization failed: {gw_err}",
            )

        reservation.payment_provider = intent.provider
        reservation.payment_transaction_id = final_tx_id
        reservation.status = final_booking_status
        reservation.payment_status = final_payment_status
        reservation.expires_at = (
            hold_expires_at
            if (final_booking_status == BookingStatus.PENDING and final_payment_status == PaymentStatus.UNPAID)
            else None
        )
        await db.commit()

        # Step 4: Dispatch Transactional Communications ONLY when CONFIRMED & PAID
        if final_booking_status == BookingStatus.CONFIRMED and final_payment_status == PaymentStatus.PAID:
            await cls._dispatch_confirmed_notifications(db, reservation)

        resp = await cls.get_reservation_by_id(db, reservation.id)
        resp.payment_redirect_url = intent.redirect_url
        resp.payment_client_secret = intent.client_secret
        return resp

    @classmethod
    def _resolve_gateway_for_reservation(cls, provider_name: Optional[str]):
        if provider_name and provider_name.strip().lower() in PaymentGatewayFactory._providers:
            return PaymentGatewayFactory.get_active_gateway(provider_name)
        return PaymentGatewayFactory.get_active_gateway()

    @classmethod
    async def _dispatch_confirmed_notifications(cls, db: AsyncSession, res: Reservation) -> None:
        """Dispatch traveler confirmation, vendor alert, and guide alert (if bundled) for CONFIRMED/PAID reservations."""
        try:
            prop_res = await db.execute(
                select(Property)
                .options(selectinload(Property.vendor))
                .where(Property.id == res.property_id)
            )
            prop_obj = prop_res.scalar_one_or_none()
            prop_name = prop_obj.name if prop_obj else "Booked Property"

            user_res = await db.execute(select(User).where(User.id == res.user_id))
            buyer = user_res.scalar_one_or_none()
            buyer_email = buyer.email if buyer else "traveler@example.com"
            buyer_name = buyer.full_name if buyer else "Traveler"

            g_items_res = await db.execute(
                select(GuideBookingItem)
                .options(selectinload(GuideBookingItem.guide).selectinload(LocalGuide.user))
                .where(GuideBookingItem.reservation_id == res.id)
            )
            g_items = g_items_res.scalars().all()

            guide_name: Optional[str] = None
            for g_item in g_items:
                g_obj = g_item.guide
                if not g_obj:
                    continue
                if guide_name is None:
                    guide_name = g_obj.full_name
                guide_email = (
                    g_obj.user.email
                    if g_obj.user and g_obj.user.email
                    else f"guide-{g_obj.id}@plan-e.example.com"
                )
                await NotificationService.dispatch_guide_alert(
                    guide_email=guide_email,
                    guide_name=g_obj.full_name,
                    reservation_code=res.reservation_code,
                    service_date=str(g_item.service_date),
                    duration_days=g_item.duration_days,
                    property_name=prop_name,
                )

            await NotificationService.dispatch_booking_confirmation(
                reservation_code=res.reservation_code,
                traveler_email=buyer_email,
                traveler_name=buyer_name,
                property_name=prop_name,
                check_in_date=str(res.check_in_date),
                check_out_date=str(res.check_out_date),
                total_nights=res.total_nights,
                total_amount=float(res.total_amount),
                currency=res.currency,
                guide_name=guide_name,
            )

            if prop_obj and prop_obj.vendor and prop_obj.vendor.contact_email:
                await NotificationService.dispatch_vendor_alert(
                    vendor_email=prop_obj.vendor.contact_email,
                    property_name=prop_name,
                    reservation_code=res.reservation_code,
                    guest_count=res.guest_count,
                    check_in_date=str(res.check_in_date),
                    check_out_date=str(res.check_out_date),
                )
        except Exception as notif_err:
            logging.getLogger("plane.booking").warning(f"Notification dispatch error: {notif_err}")

    @classmethod
    async def _set_guide_calendar_booked(
        cls,
        db: AsyncSession,
        guide_id: uuid.UUID,
        service_date: date,
        duration_days: int,
        booked: bool,
    ) -> None:
        """Lock and flip GuideAvailability rows for a guide service window."""
        for day_idx in range(duration_days):
            target_d = service_date + timedelta(days=day_idx)
            g_stmt = (
                select(GuideAvailability)
                .where(
                    GuideAvailability.guide_id == guide_id,
                    GuideAvailability.availability_date == target_d,
                )
                .with_for_update()
            )
            guide_avail = (await db.execute(g_stmt)).scalar_one_or_none()
            if booked:
                if not guide_avail or not guide_avail.is_available or guide_avail.is_booked:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Replacement guide unavailable on {target_d}.",
                    )
                guide_avail.is_booked = True
            else:
                if guide_avail:
                    guide_avail.is_booked = False

    @classmethod
    async def _release_reservation_inventory(cls, db: AsyncSession, res: Reservation) -> None:
        """Restore RoomAllocation.booked_count and GuideAvailability.is_booked under row locks in deterministic order."""
        for room_item in sorted(res.room_items, key=lambda item: str(item.room_type_id)):
            for day_idx in range(res.total_nights):
                target_d = res.check_in_date + timedelta(days=day_idx)
                alloc_stmt = (
                    select(RoomAllocation)
                    .where(
                        RoomAllocation.room_type_id == room_item.room_type_id,
                        RoomAllocation.allocation_date == target_d,
                    )
                    .with_for_update()
                )
                alloc = (await db.execute(alloc_stmt)).scalar_one_or_none()
                if alloc:
                    alloc.booked_count = max(0, alloc.booked_count - room_item.rooms_count)

        for guide_item in sorted(res.guide_items, key=lambda item: str(item.guide_id)):
            if getattr(guide_item, "guide_status", "ASSIGNED") in ("DECLINED", "REMOVED"):
                continue
            await cls._set_guide_calendar_booked(
                db,
                guide_item.guide_id,
                guide_item.service_date,
                guide_item.duration_days,
                booked=False,
            )

    @classmethod
    async def confirm_payment(
        cls,
        db: AsyncSession,
        current_user: User,
        reservation_id: uuid.UUID,
        transaction_id: Optional[str] = None,
    ) -> ReservationResponse:
        stmt = select(Reservation).where(Reservation.id == reservation_id).with_for_update()
        res = (await db.execute(stmt)).scalar_one_or_none()
        if not res:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reservation not found.")

        if res.user_id != current_user.id and current_user.role.value != "ADMIN":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized.")

        if res.status in (BookingStatus.CANCELLED, BookingStatus.REFUNDED):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot confirm payment for a cancelled or refunded reservation.",
            )

        if res.status == BookingStatus.CONFIRMED and res.payment_status == PaymentStatus.PAID:
            return await cls.get_reservation_by_id(db, res.id)

        if res.status != BookingStatus.PENDING or res.payment_status != PaymentStatus.UNPAID:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Reservation is not in a pending unpaid state.",
            )

        if res.expires_at is not None:
            exp_utc = (
                res.expires_at.replace(tzinfo=timezone.utc)
                if res.expires_at.tzinfo is None
                else res.expires_at
            )
            if exp_utc < datetime.now(timezone.utc):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Reservation hold has expired.",
                )

        if not res.payment_transaction_id and transaction_id and (res.payment_provider or "").lower() != "mock":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Client-supplied transaction ID is not permitted without a recorded payment intent.",
            )
        if transaction_id and res.payment_transaction_id and transaction_id != res.payment_transaction_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Transaction ID does not match reservation payment intent.",
            )

        gateway = cls._resolve_gateway_for_reservation(res.payment_provider)
        target_tx = res.payment_transaction_id or transaction_id or str(res.id)
        try:
            capture_res = await gateway.capture_or_confirm(target_tx, res.total_amount)
        except ValueError as err:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(err))
        if capture_res.status != "succeeded":
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=f"Payment capture did not succeed (status={capture_res.status}).",
            )
        if capture_res.currency and capture_res.currency.upper() != res.currency.upper():
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail="Captured currency does not match reservation currency.",
            )
        if capture_res.amount < res.total_amount:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail="Captured amount is less than reservation total.",
            )

        res.status = BookingStatus.CONFIRMED
        res.payment_status = PaymentStatus.PAID
        res.payment_transaction_id = capture_res.transaction_id or target_tx
        res.expires_at = None
        await db.commit()
        await cls._dispatch_confirmed_notifications(db, res)
        return await cls.get_reservation_by_id(db, res.id)

    @classmethod
    async def handle_payment_webhook(
        cls,
        db: AsyncSession,
        provider: str,
        raw_body: bytes,
        signature_header: Optional[str] = None,
    ) -> ReservationResponse:
        provider_key = provider.strip().lower()
        is_prod = (settings.ENVIRONMENT or "").strip().lower() == "production"

        if provider_key not in PaymentGatewayFactory._providers:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported payment provider: {provider}",
            )
        if is_prod and provider_key == "mock":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Mock webhooks are disabled in production.",
            )

        if provider_key == "stripe":
            if not StripePaymentGateway.verify_webhook_signature(raw_body, signature_header):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid webhook signature.",
                )

        payload: dict = {}
        if raw_body:
            try:
                decoded_body = raw_body.decode("utf-8")
                payload = json.loads(decoded_body)
                if not isinstance(payload, dict):
                    raise ValueError("Webhook payload must be an object.")
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                from urllib.parse import parse_qs
                try:
                    decoded_body = raw_body.decode("utf-8")
                    parsed_qs = parse_qs(decoded_body, keep_blank_values=True)
                    if not parsed_qs:
                        raise ValueError("empty")
                    payload = {k: v[0] if len(v) == 1 else v for k, v in parsed_qs.items()}
                except Exception:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid webhook payload.")

        if provider_key == "sslcommerz":
            if not SSLCommerzPaymentGateway.verify_ipn_payload(payload):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid SSLCommerz IPN signature.",
                )

        data_obj = payload.get("data", {}).get("object", {}) if isinstance(payload.get("data"), dict) else {}
        tx_id = payload.get("transaction_id") or payload.get("tran_id") or data_obj.get("id")
        res_id_raw = payload.get("reservation_id") or (
            data_obj.get("metadata", {}).get("reservation_id") if isinstance(data_obj.get("metadata"), dict) else None
        )
        ev_status = payload.get("status") or data_obj.get("status")
        if isinstance(ev_status, str) and ev_status.upper() in ("VALID", "VALIDATED"):
            ev_status = "succeeded"
        if not ev_status and payload.get("type") == "payment_intent.succeeded":
            ev_status = "succeeded"

        res: Optional[Reservation] = None
        if tx_id:
            res = (
                await db.execute(
                    select(Reservation)
                    .where(Reservation.payment_transaction_id == str(tx_id))
                    .with_for_update()
                )
            ).scalar_one_or_none()
        if not res and res_id_raw:
            try:
                res_uuid = uuid.UUID(str(res_id_raw))
                res = (
                    await db.execute(
                        select(Reservation)
                        .where(Reservation.id == res_uuid)
                        .with_for_update()
                    )
                ).scalar_one_or_none()
            except ValueError:
                res = None

        if not res:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Matching reservation not found.")

        if res.payment_provider and res.payment_provider.strip().lower() != provider_key:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Webhook provider does not match reservation payment provider.",
            )

        if tx_id and res.payment_transaction_id and str(tx_id) != str(res.payment_transaction_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Webhook transaction ID does not match reservation.",
            )

        if res.status in (BookingStatus.CANCELLED, BookingStatus.REFUNDED):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot confirm webhook for a cancelled or refunded reservation.",
            )

        if res.status == BookingStatus.CONFIRMED and res.payment_status == PaymentStatus.PAID:
            return await cls.get_reservation_by_id(db, res.id)

        if res.status != BookingStatus.PENDING or res.payment_status != PaymentStatus.UNPAID:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Reservation is not in a pending unpaid state.",
            )

        if ev_status != "succeeded":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported or non-succeeded webhook status: {ev_status}",
            )

        # Verify reported currency and amount unconditionally (no bypass if omitted on live providers)
        ev_currency = payload.get("currency") or data_obj.get("currency")
        if not ev_currency or str(ev_currency).upper() != res.currency.upper():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Webhook currency missing or mismatched.",
            )
        ev_amount = data_obj.get("amount_received") if data_obj.get("amount_received") is not None else data_obj.get("amount")
        try:
            if ev_amount is not None:
                paid_dec = Decimal(str(ev_amount)) / Decimal("100")
            elif payload.get("amount") is not None:
                paid_dec = Decimal(str(payload["amount"]))
            else:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Webhook amount missing.",
                )
        except (InvalidOperation, ValueError):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Malformed webhook amount.",
            )
        if paid_dec < res.total_amount:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Webhook paid amount is less than reservation total.",
            )

        gateway = cls._resolve_gateway_for_reservation(provider_key)
        capture_res = await gateway.capture_or_confirm(
            str(tx_id or res.payment_transaction_id or res.id), res.total_amount
        )
        if capture_res.status != "succeeded":
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=f"Payment capture did not succeed (status={capture_res.status}).",
            )
        if capture_res.currency and capture_res.currency.upper() != res.currency.upper():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Gateway capture currency mismatch.",
            )
        if capture_res.amount < res.total_amount:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Gateway capture amount is less than reservation total.",
            )

        res.status = BookingStatus.CONFIRMED
        res.payment_status = PaymentStatus.PAID
        res.payment_transaction_id = capture_res.transaction_id or res.payment_transaction_id
        res.expires_at = None
        await db.commit()
        await cls._dispatch_confirmed_notifications(db, res)
        return await cls.get_reservation_by_id(db, res.id)

    @classmethod
    async def handle_sslcommerz_callback(
        cls,
        db: AsyncSession,
        outcome: str,
        payload: dict,
    ) -> str:
        """
        Handle SSLCommerz browser POST return callback safely.
        Returns relative Consumer Portal redirect URL (/consumer?booking_status=...&code=...).
        """
        normalized_outcome = (outcome or "").strip().lower()
        if normalized_outcome not in ("success", "fail", "cancel"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid SSLCommerz callback outcome.",
            )

        tran_id = str(payload.get("tran_id") or "").strip()
        if not tran_id:
            return "/consumer?booking_status=failed&code=unknown"

        stmt = (
            select(Reservation)
            .where(Reservation.payment_transaction_id == tran_id)
            .options(
                selectinload(Reservation.room_items),
                selectinload(Reservation.guide_items),
            )
            .with_for_update()
        )
        res = (await db.execute(stmt)).scalar_one_or_none()
        if not res:
            return "/consumer?booking_status=failed&code=unknown"

        if not SSLCommerzPaymentGateway.verify_ipn_payload(payload):
            return f"/consumer?booking_status=failed&code={res.reservation_code}"

        if normalized_outcome == "success":
            if res.status in (BookingStatus.CANCELLED, BookingStatus.REFUNDED):
                return f"/consumer?booking_status=failed&code={res.reservation_code}"
            if res.status == BookingStatus.CONFIRMED and res.payment_status == PaymentStatus.PAID:
                return f"/consumer?booking_status=success&code={res.reservation_code}"
            if res.status != BookingStatus.PENDING or res.payment_status != PaymentStatus.UNPAID:
                return f"/consumer?booking_status=failed&code={res.reservation_code}"

            gateway = cls._resolve_gateway_for_reservation(res.payment_provider or "sslcommerz")
            val_id = str(payload.get("val_id") or "").strip()
            try:
                if val_id and hasattr(gateway, "validate_by_val_id"):
                    validation_res = await gateway.validate_by_val_id(val_id, res.total_amount)
                else:
                    validation_res = await gateway.capture_or_confirm(tran_id, res.total_amount)
            except Exception as val_err:
                logging.getLogger("plane.booking").warning(
                    f"SSLCommerz callback validation failed for {res.reservation_code}: {val_err}"
                )
                return f"/consumer?booking_status=failed&code={res.reservation_code}"

            is_live = getattr(gateway, "_uses_live_http", lambda: False)()
            if val_id and (is_live or validation_res.transaction_id):
                if validation_res.transaction_id != res.payment_transaction_id:
                    return f"/consumer?booking_status=failed&code={res.reservation_code}"
            if validation_res.status != "succeeded":
                return f"/consumer?booking_status=failed&code={res.reservation_code}"
            if validation_res.currency and validation_res.currency.upper() != res.currency.upper():
                return f"/consumer?booking_status=failed&code={res.reservation_code}"
            if validation_res.amount < res.total_amount:
                return f"/consumer?booking_status=failed&code={res.reservation_code}"

            res.status = BookingStatus.CONFIRMED
            res.payment_status = PaymentStatus.PAID
            res.expires_at = None
            await db.commit()
            await cls._dispatch_confirmed_notifications(db, res)
            return f"/consumer?booking_status=success&code={res.reservation_code}"

        # outcome in ("fail", "cancel")
        mapped = "failed" if normalized_outcome == "fail" else "cancelled"
        if res.status != BookingStatus.PENDING or res.payment_status != PaymentStatus.UNPAID:
            if res.status == BookingStatus.CONFIRMED and res.payment_status == PaymentStatus.PAID:
                return f"/consumer?booking_status=success&code={res.reservation_code}"
            return f"/consumer?booking_status={mapped}&code={res.reservation_code}"

        gateway = cls._resolve_gateway_for_reservation(res.payment_provider or "sslcommerz")
        is_live = getattr(gateway, "_uses_live_http", lambda: False)()
        if is_live:
            try:
                check_res = await gateway.capture_or_confirm(tran_id, res.total_amount)
                if check_res.status == "succeeded":
                    return f"/consumer?booking_status=success&code={res.reservation_code}"
            except Exception:
                pass

        await cls._release_reservation_inventory(db, res)
        res.status = BookingStatus.CANCELLED
        res.payment_status = PaymentStatus.FAILED
        res.expires_at = None
        await db.commit()
        return f"/consumer?booking_status={mapped}&code={res.reservation_code}"

    @classmethod
    async def expire_stale_pending_reservations(
        cls,
        db: AsyncSession,
        now: Optional[datetime] = None,
    ) -> int:
        """
        Sweep expired PENDING/UNPAID reservations and restore room & guide inventory.
        Returns the number of reservations expired.
        """
        cutoff = now or datetime.now(timezone.utc)
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=timezone.utc)

        stmt = (
            select(Reservation)
            .where(
                Reservation.status == BookingStatus.PENDING,
                Reservation.payment_status == PaymentStatus.UNPAID,
                Reservation.expires_at.is_not(None),
                Reservation.expires_at < cutoff,
            )
            .options(
                selectinload(Reservation.room_items),
                selectinload(Reservation.guide_items),
            )
        )
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        else:
            stmt = stmt.with_for_update()

        stale_reservations = (await db.execute(stmt)).scalars().all()
        expired_count = 0
        for res in stale_reservations:
            if res.expires_at is None:
                continue
            exp_utc = (
                res.expires_at.replace(tzinfo=timezone.utc)
                if res.expires_at.tzinfo is None
                else res.expires_at
            )
            if exp_utc >= cutoff:
                continue
            await cls._release_reservation_inventory(db, res)
            res.status = BookingStatus.CANCELLED
            res.payment_status = PaymentStatus.FAILED
            res.expires_at = None
            expired_count += 1

        if expired_count > 0:
            await db.commit()
        return expired_count


    @classmethod
    async def cancel_reservation(cls, db: AsyncSession, current_user: User, reservation_id: uuid.UUID) -> Reservation:
        cancel_lock = cls._cancel_locks.setdefault(reservation_id, asyncio.Lock())
        async with cancel_lock:
            # Lock reservation row with FOR UPDATE to serialize concurrent cancellations
            stmt = (
                select(Reservation)
                .where(Reservation.id == reservation_id)
                .options(
                    selectinload(Reservation.property),
                    selectinload(Reservation.room_items),
                    selectinload(Reservation.guide_items),
                )
                .with_for_update()
            )
            result = await db.execute(stmt)
            res = result.scalar_one_or_none()

            if not res:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reservation not found.")

            if res.user_id != current_user.id and current_user.role.value != "ADMIN":
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized.")

            if res.status in (BookingStatus.CANCELLED, BookingStatus.REFUNDED):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Reservation already cancelled.")
            if res.status == BookingStatus.COMPLETED:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Completed reservations cannot be cancelled.")

            # Enforce check-in & statutory cooling-off policy for non-admin self-cancellations
            if current_user.role.value != "ADMIN":
                today = date.today()
                if today >= res.check_in_date:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Reservations cannot be self-cancelled on or after the check-in date.",
                    )
                prop_country = res.property.country if getattr(res, "property", None) else None
                policy = cls._resolve_billing_policy(prop_country)
                created_utc = (
                    res.created_at.replace(tzinfo=timezone.utc)
                    if res.created_at and res.created_at.tzinfo is None
                    else (res.created_at or datetime.now(timezone.utc))
                )
                within_cooling_off = (datetime.now(timezone.utc) - created_utc).total_seconds() <= (
                    policy.cooling_off_hours * 3600
                )
                days_before_checkin = (res.check_in_date - today).days
                if not within_cooling_off and days_before_checkin < 2:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Statutory cooling-off cancellation window has elapsed within 48 hours of check-in.",
                    )

            was_paid = res.payment_status == PaymentStatus.PAID

            # Atomically claim cancellation lock in DB before calling external refund gateway
            prev_status = res.status
            prev_payment_status = res.payment_status
            claim_stmt = (
                update(Reservation)
                .where(
                    Reservation.id == res.id,
                    Reservation.status == prev_status,
                )
                .values(
                    status=BookingStatus.CANCELLED,
                    payment_status=PaymentStatus.REFUNDED if was_paid else prev_payment_status,
                    expires_at=None,
                )
            )
            claim_res = await db.execute(claim_stmt)
            if claim_res.rowcount != 1:
                await db.rollback()
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Reservation already cancelled.")

            # Execute refund BEFORE final commit
            if was_paid:
                try:
                    gateway = cls._resolve_gateway_for_reservation(res.payment_provider)
                    refund_res = await gateway.process_refund(
                        transaction_id=res.payment_transaction_id or str(res.id),
                        amount=res.total_amount,
                        currency=res.currency,
                        reason="Customer cancellation within statutory policy",
                    )
                    if refund_res.status == "failed":
                        raise RuntimeError("Payment gateway returned failed refund status.")
                except HTTPException:
                    await db.rollback()
                    raise
                except Exception as refund_err:
                    logging.getLogger("plane.booking").error(f"Refund processing failed for {res.id}: {refund_err}")
                    await db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Payment gateway refund failed. Please try again or contact support.",
                    )

            # Restore room & guide allocations
            await cls._release_reservation_inventory(db, res)

            res.status = BookingStatus.CANCELLED
            res.expires_at = None
            if was_paid:
                res.payment_status = PaymentStatus.REFUNDED
            await db.commit()
            await db.refresh(res)

        # Step 4: Dispatch cancellation notification (resilient)
        try:
            user_stmt = select(User).where(User.id == res.user_id)
            user_res = await db.execute(user_stmt)
            buyer = user_res.scalar_one_or_none()
            buyer_email = buyer.email if buyer else "traveler@example.com"
            buyer_name = buyer.full_name if buyer else "Traveler"

            prop_name = res.property.name if (hasattr(res, 'property') and res.property) else "Booked Property"
            await NotificationService.dispatch_cancellation_confirmation(
                reservation_code=res.reservation_code,
                traveler_email=buyer_email,
                traveler_name=buyer_name,
                property_name=prop_name,
                refund_amount=float(res.total_amount if was_paid else 0),
                currency=res.currency,
            )
        except Exception as notif_err:
            logging.getLogger("plane.booking").warning(f"Post-cancellation notification error: {notif_err}")

        return res

    @staticmethod
    def _to_response(res: Reservation) -> ReservationResponse:
        room_items_resp = [
            RoomBookingItemResponse(
                id=item.id,
                room_type_id=item.room_type_id,
                room_name=item.room_type.name,
                rooms_count=item.rooms_count,
                price_per_night=item.price_per_night,
                total_price=item.total_price,
            )
            for item in res.room_items
        ]

        guide_item_resp = None
        if res.guide_items:
            g_item = res.guide_items[0]
            guide_item_resp = GuideBookingItemResponse(
                id=g_item.id,
                guide_id=g_item.guide_id,
                guide_name=g_item.guide.full_name,
                guide_photo_url=g_item.guide.profile_photo_url,
                service_date=g_item.service_date,
                duration_days=g_item.duration_days,
                daily_rate=g_item.daily_rate,
                total_guide_fee=g_item.total_guide_fee,
                guide_status=getattr(g_item, "guide_status", "ASSIGNED"),
                substitution_deadline_at=getattr(g_item, "substitution_deadline_at", None),
                special_requirements=g_item.special_requirements,
            )

        return ReservationResponse(
            id=res.id,
            reservation_code=res.reservation_code,
            user_id=res.user_id,
            property_id=res.property_id,
            property_name=res.property.name,
            property_type=res.property.property_type.value,
            booking_type=res.booking_type,
            status=res.status,
            payment_status=res.payment_status,
            payment_provider=res.payment_provider,
            payment_transaction_id=res.payment_transaction_id,
            expires_at=res.expires_at,
            check_in_date=res.check_in_date,
            check_out_date=res.check_out_date,
            total_nights=res.total_nights,
            guest_count=res.guest_count,
            room_subtotal=res.room_subtotal,
            guide_subtotal=res.guide_subtotal,
            platform_fee=res.platform_fee,
            tax_amount=res.tax_amount,
            total_amount=res.total_amount,
            currency=res.currency,
            special_requests=res.special_requests,
            room_items=room_items_resp,
            guide_item=guide_item_resp,
            created_at=res.created_at,
        )

    @classmethod
    async def get_reservation_by_id(cls, db: AsyncSession, reservation_id: uuid.UUID) -> ReservationResponse:
        stmt = (
            select(Reservation)
            .where(Reservation.id == reservation_id)
            .options(
                selectinload(Reservation.property),
                selectinload(Reservation.room_items).selectinload(RoomBookingItem.room_type),
                selectinload(Reservation.guide_items).selectinload(GuideBookingItem.guide),
            )
        )
        result = await db.execute(stmt)
        res = result.scalar_one_or_none()
        if not res:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reservation not found.")
        return cls._to_response(res)

    @classmethod
    async def admin_override_reservation(
        cls,
        db: AsyncSession,
        actor: User,
        reservation_id: uuid.UUID,
        req: AdminBookingOverrideRequest,
    ) -> dict:
        """Apply an audited administrative state/refund override under a row lock."""
        stmt = (
            select(Reservation)
            .where(Reservation.id == reservation_id)
            .options(
                selectinload(Reservation.property),
                selectinload(Reservation.room_items),
                selectinload(Reservation.guide_items),
            )
            .with_for_update()
        )
        res = (await db.execute(stmt)).scalar_one_or_none()
        if not res:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reservation not found.")

        before_state = {
            "status": res.status.value,
            "payment_status": res.payment_status.value,
        }
        already_released = res.status in (BookingStatus.CANCELLED, BookingStatus.REFUNDED)

        if req.issue_refund and res.payment_status == PaymentStatus.PAID:
            try:
                gateway = cls._resolve_gateway_for_reservation(res.payment_provider)
                refund_res = await gateway.process_refund(
                    transaction_id=res.payment_transaction_id or str(res.id),
                    amount=res.total_amount,
                    currency=res.currency,
                    reason=req.reason,
                )
                if refund_res.status == "failed":
                    raise RuntimeError("Payment gateway returned failed refund status.")
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Payment gateway refund failed: {exc}",
                )
            res.payment_status = PaymentStatus.REFUNDED
            if req.status is None:
                res.status = BookingStatus.REFUNDED

        if req.status is not None:
            res.status = req.status
        if req.payment_status is not None and not req.issue_refund:
            res.payment_status = req.payment_status

        if not already_released and res.status in (BookingStatus.CANCELLED, BookingStatus.REFUNDED):
            await cls._release_reservation_inventory(db, res)
            res.expires_at = None

        after_state = {
            "status": res.status.value,
            "payment_status": res.payment_status.value,
        }
        audit_entry = AuditLog(
            actor_user_id=actor.id,
            action="BOOKING_OVERRIDE",
            target_type="reservation",
            target_id=str(res.id),
            reason=req.reason,
            before_state=before_state,
            after_state=after_state,
        )
        db.add(audit_entry)
        await db.commit()
        reservation_resp = await cls.get_reservation_by_id(db, res.id)
        return {"reservation": reservation_resp, "audit_log_id": str(audit_entry.id)}

    @classmethod
    async def decline_bundled_guide(
        cls,
        db: AsyncSession,
        actor: User,
        reservation_id: uuid.UUID,
        req: GuideDeclineRequest,
    ) -> ReservationResponse:
        """Allow guide, resort vendor, or admin to mark a guide declined and open substitution grace period."""
        stmt = (
            select(Reservation)
            .where(Reservation.id == reservation_id)
            .options(
                selectinload(Reservation.property),
                selectinload(Reservation.guide_items).selectinload(GuideBookingItem.guide),
            )
            .with_for_update()
        )
        res = (await db.execute(stmt)).scalar_one_or_none()
        if not res:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reservation not found.")
        if res.status in (BookingStatus.CANCELLED, BookingStatus.REFUNDED, BookingStatus.COMPLETED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot modify guide assignment on closed reservations.",
            )
        if not res.guide_items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reservation does not include a bundled guide.",
            )

        g_item = res.guide_items[0]
        if actor.role != UserRole.ADMIN:
            is_guide_owner = g_item.guide and g_item.guide.user_id == actor.id
            vendor_id = (
                await db.execute(select(VendorProfile.id).where(VendorProfile.user_id == actor.id))
            ).scalar_one_or_none()
            is_resort_vendor = vendor_id is not None and res.property and res.property.vendor_id == vendor_id
            if not is_guide_owner and not is_resort_vendor:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized to decline guide.")

        before_state = {
            "guide_id": str(g_item.guide_id),
            "guide_status": getattr(g_item, "guide_status", "ASSIGNED"),
        }
        if getattr(g_item, "guide_status", "ASSIGNED") == "ASSIGNED":
            await cls._set_guide_calendar_booked(
                db, g_item.guide_id, g_item.service_date, g_item.duration_days, booked=False
            )

        g_item.guide_status = "SUBSTITUTION_PENDING"
        g_item.substitution_deadline_at = datetime.now(timezone.utc) + timedelta(hours=req.grace_period_hours)

        db.add(
            AuditLog(
                actor_user_id=actor.id,
                action="GUIDE_DECLINE",
                target_type="guide_booking_item",
                target_id=str(g_item.id),
                reason=req.reason,
                before_state=before_state,
                after_state={
                    "guide_id": str(g_item.guide_id),
                    "guide_status": g_item.guide_status,
                    "substitution_deadline_at": g_item.substitution_deadline_at.isoformat(),
                },
            )
        )
        await db.commit()
        return await cls.get_reservation_by_id(db, res.id)

    @classmethod
    async def substitute_bundled_guide(
        cls,
        db: AsyncSession,
        actor: User,
        reservation_id: uuid.UUID,
        req: GuideSubstituteRequest,
    ) -> ReservationResponse:
        """Assign an approved resort-linked replacement guide while preserving room allocations."""
        stmt = (
            select(Reservation)
            .where(Reservation.id == reservation_id)
            .options(
                selectinload(Reservation.property),
                selectinload(Reservation.guide_items),
            )
            .with_for_update()
        )
        res = (await db.execute(stmt)).scalar_one_or_none()
        if not res:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reservation not found.")
        if res.status in (BookingStatus.CANCELLED, BookingStatus.REFUNDED, BookingStatus.COMPLETED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot substitute guide on closed reservations.",
            )
        if not res.guide_items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reservation does not include a bundled guide.",
            )

        if actor.role != UserRole.ADMIN and res.user_id != actor.id:
            vendor_id = (
                await db.execute(select(VendorProfile.id).where(VendorProfile.user_id == actor.id))
            ).scalar_one_or_none()
            if not (vendor_id is not None and res.property and res.property.vendor_id == vendor_id):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized to substitute guide.")

        rep_guide = (
            await db.execute(
                select(LocalGuide).where(
                    LocalGuide.id == req.replacement_guide_id,
                    LocalGuide.is_active == True,
                    LocalGuide.is_verified == True,
                )
            )
        ).scalar_one_or_none()
        if not rep_guide:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Replacement certified guide not found or inactive.",
            )

        link = (
            await db.execute(
                select(ResortGuideAssociation).where(
                    ResortGuideAssociation.resort_id == res.property_id,
                    ResortGuideAssociation.guide_id == rep_guide.id,
                )
            )
        ).scalar_one_or_none()
        if not link:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Replacement guide is not associated with this resort.",
            )

        g_item = res.guide_items[0]
        before_state = {
            "guide_id": str(g_item.guide_id),
            "guide_status": getattr(g_item, "guide_status", "ASSIGNED"),
        }
        if getattr(g_item, "guide_status", "ASSIGNED") == "ASSIGNED":
            await cls._set_guide_calendar_booked(
                db, g_item.guide_id, g_item.service_date, g_item.duration_days, booked=False
            )

        await cls._set_guide_calendar_booked(
            db, rep_guide.id, g_item.service_date, g_item.duration_days, booked=True
        )
        g_item.guide_id = rep_guide.id
        g_item.guide_status = "ASSIGNED"
        g_item.substitution_deadline_at = None

        db.add(
            AuditLog(
                actor_user_id=actor.id,
                action="GUIDE_SUBSTITUTE",
                target_type="guide_booking_item",
                target_id=str(g_item.id),
                reason=req.reason,
                before_state=before_state,
                after_state={"guide_id": str(rep_guide.id), "guide_status": "ASSIGNED"},
            )
        )
        await db.commit()
        return await cls.get_reservation_by_id(db, res.id)

    @classmethod
    async def get_user_reservations(cls, db: AsyncSession, user_id: uuid.UUID) -> List[ReservationResponse]:
        stmt = (
            select(Reservation)
            .where(Reservation.user_id == user_id)
            .options(
                selectinload(Reservation.property),
                selectinload(Reservation.room_items).selectinload(RoomBookingItem.room_type),
                selectinload(Reservation.guide_items).selectinload(GuideBookingItem.guide),
            )
            .order_by(Reservation.created_at.desc())
        )
        result = await db.execute(stmt)
        return [cls._to_response(res) for res in result.scalars().all()]
