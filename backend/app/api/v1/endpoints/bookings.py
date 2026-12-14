import json
import uuid
from typing import List, Optional
from urllib.parse import parse_qs, quote
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.api.deps import get_current_user
from app.models.user import User
from app.schemas.booking import (
    GuideDeclineRequest,
    GuideSubstituteRequest,
    PaymentConfirmRequest,
    PriceQuoteRequest,
    PriceQuoteResponse,
    ReservationCreateRequest,
    ReservationResponse,
)
from app.schemas.common import APIResponse
from app.services.booking_service import BookingService

router = APIRouter()


@router.post("/quote", response_model=APIResponse[PriceQuoteResponse])
async def get_price_quote(
    quote_req: PriceQuoteRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Real-time price calculation and allocation availability quote.
    Evaluates stay duration, room allocation rates, and optional Local Guide bundle fees.
    """
    quote = await BookingService.calculate_price_quote(db, quote_req)
    return APIResponse(data=quote)


@router.post("", response_model=APIResponse[ReservationResponse], status_code=status.HTTP_201_CREATED)
async def create_reservation(
    req: ReservationCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Execute an atomic, ACID-compliant reservation transaction.
    - Locks room allocation rows and decrements available inventory atomically.
    - Locks and reserves the certified Local Guide's calendar if bundled.
    - Itemizes room charges, guide fees, taxes, and platform service fees.
    """
    reservation = await BookingService.create_reservation(db, current_user.id, req)
    return APIResponse(
        message="Reservation created successfully.",
        data=reservation,
    )


@router.get("/my-reservations", response_model=APIResponse[List[ReservationResponse]])
@router.get("/my-trips", response_model=APIResponse[List[ReservationResponse]])
async def get_my_reservations(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retrieve all current and past reservations for the authenticated traveler.
    """
    reservations = await BookingService.get_user_reservations(db, current_user.id)
    return APIResponse(data=reservations)


@router.get("/callbacks/sslcommerz/{outcome}")
async def sslcommerz_browser_callback_get(
    outcome: str,
    tran_id: Optional[str] = None,
):
    """Read-only browser redirect for SSLCommerz return URLs (never mutates DB state)."""
    normalized = outcome.strip().lower()
    if normalized not in ("success", "fail", "cancel"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid SSLCommerz callback outcome.",
        )
    mapped = {"success": "success", "fail": "failed", "cancel": "cancelled"}[normalized]
    code_param = quote((tran_id or "").strip(), safe="")
    return RedirectResponse(
        url=f"/consumer?booking_status={mapped}&code={code_param}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/callbacks/sslcommerz/{outcome}")
async def sslcommerz_browser_callback_post(
    outcome: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Process SSLCommerz browser POST callback, validate server-to-server, and redirect 303."""
    normalized = outcome.strip().lower()
    if normalized not in ("success", "fail", "cancel"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid SSLCommerz callback outcome.",
        )

    payload: dict = {}
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type:
        try:
            body = await request.json()
            if isinstance(body, dict):
                payload = body
        except Exception:
            payload = {}
    elif "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        try:
            form = await request.form()
            payload = {k: v for k, v in form.items()}
        except Exception:
            payload = {}
    else:
        raw = await request.body()
        if raw:
            try:
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, dict):
                    payload = parsed
            except Exception:
                try:
                    parsed_qs = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
                    payload = {k: v[0] if len(v) == 1 else v for k, v in parsed_qs.items()}
                except Exception:
                    payload = {}

    for qk in ("tran_id", "val_id", "status", "amount", "currency"):
        if qk not in payload and qk in request.query_params:
            payload[qk] = request.query_params[qk]

    redirect_url = await BookingService.handle_sslcommerz_callback(db, normalized, payload)
    return RedirectResponse(url=redirect_url, status_code=status.HTTP_303_SEE_OTHER)


@router.get("/{reservation_id}", response_model=APIResponse[ReservationResponse])
async def get_reservation_by_id(
    reservation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retrieve itemized details and receipt for a specific reservation.
    """
    reservation = await BookingService.get_reservation_by_id(db, reservation_id)
    # Ensure user owns reservation or is admin
    if reservation.user_id != current_user.id and current_user.role.value != "ADMIN":
        from fastapi import HTTPException
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized access to reservation.")
    return APIResponse(data=reservation)


@router.post("/{reservation_id}/confirm-payment", response_model=APIResponse[ReservationResponse])
async def confirm_reservation_payment(
    reservation_id: uuid.UUID,
    payload: Optional[PaymentConfirmRequest] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Capture or confirm payment for a pending reservation."""
    tx_id = payload.transaction_id if payload else None
    reservation = await BookingService.confirm_payment(db, current_user, reservation_id, tx_id)
    return APIResponse(message="Payment confirmed successfully.", data=reservation)


@router.post("/webhooks/{provider}", response_model=APIResponse[ReservationResponse])
async def handle_payment_webhook(
    provider: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Process asynchronous payment provider webhook notifications."""
    raw_body = await request.body()
    sig_header = request.headers.get("stripe-signature")
    reservation = await BookingService.handle_payment_webhook(db, provider, raw_body, sig_header)
    return APIResponse(message="Webhook processed successfully.", data=reservation)


@router.post("/{reservation_id}/cancel", response_model=APIResponse[dict])
async def cancel_reservation(
    reservation_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    res = await BookingService.cancel_reservation(db, current_user, reservation_id)
    return APIResponse(message="Reservation cancelled successfully.", data={"id": res.id})


@router.post("/{reservation_id}/guide/decline", response_model=APIResponse[ReservationResponse])
async def decline_reservation_guide(
    reservation_id: uuid.UUID,
    payload: GuideDeclineRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Mark bundled local guide declined and open grace period for guide substitution without cancelling room stay."""
    updated = await BookingService.decline_bundled_guide(db, current_user, reservation_id, payload)
    return APIResponse(
        message="Bundled guide marked for substitution; room stay preserved.",
        data=updated,
    )


@router.post("/{reservation_id}/guide/substitute", response_model=APIResponse[ReservationResponse])
async def substitute_reservation_guide(
    reservation_id: uuid.UUID,
    payload: GuideSubstituteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Assign an approved resort-linked replacement local guide to an existing booking."""
    updated = await BookingService.substitute_bundled_guide(db, current_user, reservation_id, payload)
    return APIResponse(
        message="Replacement local guide assigned cleanly.",
        data=updated,
    )
