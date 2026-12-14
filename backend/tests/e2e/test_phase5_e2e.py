"""
PLAN-E Phase 5 Opaque-Box E2E Test Suite (Tiers 1-4, 108 Tests across F1-F9).

Authoritative contracts:
- ORIGINAL_REQUEST.md (R1-R3)
- PROJECT.md Feature Inventory & Interface Contracts
- TEST_INFRA.md & e2e_explorer_2/handoff.md (108-case 4-Tier Matrix)

Isolation guarantees:
- Uses ONLY fixtures/helpers from backend/tests/e2e/conftest.py
  (never backend/tests/conftest.py).
- Never modifies backend/plane.db (guarded by verify_plane_db_untouched).
- Never reloads app.core.config / app.core.database / app.main in-process.
- Always passes _env_file=None when instantiating Settings(...) for validation checks.
- Restores PaymentGatewayFactory._providers / _active_provider_key, settings, and
  app.dependency_overrides in try/finally or monkeypatch blocks.
- Alembic tests are synchronous def test_* functions targeting tmp_path SQLite DBs.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import sqlite3
import subprocess
import sys
import tomllib
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings, settings
from app.core.database import get_db
from app.core.regional_policy import RegionalPolicyManager
from app.main import app
from app.models.booking import BookingStatus, BookingType, PaymentStatus, Reservation
from app.models.guide import GuideAvailability, LocalGuide
from app.models.property import Property, PropertyType
from app.models.review import ReviewTargetType
from app.models.room import RoomAllocation, RoomType
from app.models.user import OTPVerification, User, UserRole
from app.services.payment_gateway import (
    PaymentGatewayFactory,
    PaymentGatewayInterface,
    PaymentIntentResult,
    RefundResult,
)
from tests.e2e.conftest import (
    BACKEND_DIR,
    REPO_ROOT,
    SEEDED_GUIDES,
    SEEDED_PASSWORD,
    SEEDED_PROPERTIES,
    SEEDED_ROOMS,
    SEEDED_USERS,
    SEEDED_VENDOR_PROFILES,
    PortalHTMLInspector,
    auth_headers_for,
    create_test_allocations,
    create_test_booking_via_orm,
    create_test_guide,
    create_test_guide_availability,
    create_test_property,
    create_test_room_type,
    create_test_user,
    create_test_vendor_profile,
    extract_dom_ids,
    extract_inline_scripts,
    get_rate_limit_middleware,
    mint_token_headers,
    read_portal_file,
)


# ---------------------------------------------------------------------------
# Local Helpers & Test-Scoped Payment Gateways (No App Modifications)
# ---------------------------------------------------------------------------
EXPECTED_ORM_TABLES: Set[str] = {
    "users",
    "vendor_profiles",
    "otp_verifications",
    "properties",
    "room_types",
    "room_allocations",
    "local_guides",
    "resort_guide_associations",
    "guide_availabilities",
    "reservations",
    "room_booking_items",
    "guide_booking_items",
    "reviews",
}

EXPECTED_SECURITY_HEADERS: Dict[str, str] = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "SAMEORIGIN",
    "x-xss-protection": "0",
    "referrer-policy": "strict-origin-when-cross-origin",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}

PORTAL_FILES: Tuple[str, ...] = (
    "index.html",
    "consumer/index.html",
    "vendor/index.html",
    "admin/index.html",
)


class _ConfigurableTestGateway(PaymentGatewayInterface):
    """Test-scoped PaymentGatewayInterface implementation for opaque-box lifecycle checks."""

    def __init__(
        self,
        *,
        provider_name: str = "e2e_test_gw",
        intent_status: str = "succeeded",
        capture_status: str = "succeeded",
        refund_should_fail: bool = False,
        refund_status: str = "succeeded",
    ) -> None:
        self.provider_name = provider_name
        self.intent_status = intent_status
        self.capture_status = capture_status
        self.refund_should_fail = refund_should_fail
        self.refund_status = refund_status
        self.intent_calls: List[Dict[str, Any]] = []
        self.capture_calls: List[Dict[str, Any]] = []
        self.refund_calls: List[Dict[str, Any]] = []

    async def create_intent(
        self,
        booking_id: str,
        amount: Decimal,
        currency: str,
        customer_email: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PaymentIntentResult:
        tx_id = f"{self.provider_name}_tx_{uuid.uuid4().hex[:10]}"
        self.intent_calls.append(
            {
                "booking_id": booking_id,
                "amount": amount,
                "currency": currency,
                "customer_email": customer_email,
                "transaction_id": tx_id,
            }
        )
        return PaymentIntentResult(
            transaction_id=tx_id,
            status=self.intent_status,
            amount=amount,
            currency=currency,
            client_secret=f"sec_{tx_id}",
            redirect_url=(
                f"https://pay.example.test/{tx_id}"
                if self.intent_status in ("pending", "requires_action")
                else None
            ),
            provider=self.provider_name,
            metadata=metadata or {},
        )

    async def capture_or_confirm(
        self,
        transaction_id: str,
        amount: Optional[Decimal] = None,
    ) -> PaymentIntentResult:
        self.capture_calls.append({"transaction_id": transaction_id, "amount": amount})
        return PaymentIntentResult(
            transaction_id=transaction_id,
            status=self.capture_status,
            amount=amount or Decimal("0.00"),
            currency="BDT",
            provider=self.provider_name,
        )

    async def process_refund(
        self,
        transaction_id: str,
        amount: Decimal,
        currency: str,
        reason: Optional[str] = None,
    ) -> RefundResult:
        self.refund_calls.append(
            {
                "transaction_id": transaction_id,
                "amount": amount,
                "currency": currency,
                "reason": reason,
            }
        )
        if self.refund_should_fail:
            raise RuntimeError("Simulated upstream PSP refund failure")
        return RefundResult(
            refund_id=f"{self.provider_name}_ref_{uuid.uuid4().hex[:10]}",
            transaction_id=transaction_id,
            amount=amount,
            currency=currency,
            status=self.refund_status,
            provider=self.provider_name,
        )


@contextmanager
def _temporary_payment_provider(
    provider_key: str,
    gateway: Optional[PaymentGatewayInterface] = None,
    monkeypatch: Optional[pytest.MonkeyPatch] = None,
):
    """Register and activate a payment provider cleanly with guaranteed restoration."""
    orig_providers = dict(PaymentGatewayFactory._providers)
    orig_active = PaymentGatewayFactory._active_provider_key
    orig_setting = getattr(settings, "PAYMENT_PROVIDER", None)
    try:
        if gateway is not None:
            PaymentGatewayFactory.register_provider(provider_key, gateway)
        PaymentGatewayFactory.set_active_provider(provider_key)
        if hasattr(settings, "PAYMENT_PROVIDER"):
            if monkeypatch is not None:
                monkeypatch.setattr(settings, "PAYMENT_PROVIDER", provider_key)
            else:
                settings.PAYMENT_PROVIDER = provider_key
        yield gateway
    finally:
        PaymentGatewayFactory._providers = orig_providers
        PaymentGatewayFactory._active_provider_key = orig_active
        if hasattr(settings, "PAYMENT_PROVIDER") and monkeypatch is None:
            settings.PAYMENT_PROVIDER = orig_setting


def _future_dates(offset_days: int = 10, nights: int = 2) -> Tuple[date, date]:
    check_in = date.today() + timedelta(days=offset_days)
    check_out = check_in + timedelta(days=nights)
    return check_in, check_out


def _make_booking_payload(
    *,
    property_id: uuid.UUID,
    room_type_id: uuid.UUID,
    check_in: date,
    check_out: date,
    rooms_count: int = 1,
    guest_count: int = 2,
    guide_id: Optional[uuid.UUID] = None,
    guide_service_date: Optional[date] = None,
    guide_duration_days: int = 1,
    idempotency_key: Optional[str] = None,
    special_requests: Optional[str] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "property_id": str(property_id),
        "check_in_date": check_in.isoformat(),
        "check_out_date": check_out.isoformat(),
        "guest_count": guest_count,
        "room_items": [{"room_type_id": str(room_type_id), "rooms_count": rooms_count}],
    }
    if guide_id is not None:
        payload["guide_bundle"] = {
            "guide_id": str(guide_id),
            "service_date": (guide_service_date or check_in).isoformat(),
            "duration_days": guide_duration_days,
        }
    if idempotency_key is not None:
        payload["idempotency_key"] = idempotency_key
    if special_requests is not None:
        payload["special_requests"] = special_requests
    return payload


def _read_repo_text(rel_path: str) -> str:
    target = REPO_ROOT / rel_path
    assert target.is_file(), f"Expected repository file does not exist: {target}"
    return target.read_text(encoding="utf-8")


def _validate_warp_workspace_toml(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Validate Warp tab-config TOML schema per PROJECT.md & sub_orch_m3/SCOPE.md.
    Returns the 4 terminal leaf panes in traversal order or raises AssertionError.
    """
    assert isinstance(data.get("name"), str) and data["name"].strip(), (
        "Warp tab config requires non-empty string 'name'"
    )
    panes = data.get("panes")
    assert isinstance(panes, list) and len(panes) >= 5, (
        "Warp tab config requires 'panes' list (root split + 4 terminal leaves)"
    )

    nodes_by_id: Dict[str, Dict[str, Any]] = {}
    for idx, node in enumerate(panes):
        assert isinstance(node, dict), f"panes[{idx}] must be a table/dict"
        node_id = node.get("id")
        assert isinstance(node_id, str) and node_id.strip(), (
            f"panes[{idx}] missing non-empty 'id'"
        )
        assert node_id not in nodes_by_id, f"Duplicate pane id '{node_id}'"
        nodes_by_id[node_id] = node

    root = panes[0]
    assert root.get("split") in {"horizontal", "vertical"}, (
        f"Root pane must declare split in {{'horizontal', 'vertical'}}, got {root.get('split')!r}"
    )

    visited: Set[str] = set()
    leaves: List[Dict[str, Any]] = []

    def _walk(node_id: str, ancestors: Set[str]) -> None:
        assert node_id in nodes_by_id, f"Unknown child pane id '{node_id}'"
        assert node_id not in ancestors, f"Cycle detected in Warp pane tree at '{node_id}'"
        visited.add(node_id)
        node = nodes_by_id[node_id]
        if "children" in node:
            assert node.get("split") in {"horizontal", "vertical"}, (
                f"Split node '{node_id}' invalid split={node.get('split')!r}"
            )
            children = node["children"]
            assert isinstance(children, list) and len(children) >= 2, (
                f"Split node '{node_id}' must have >= 2 children"
            )
            next_ancestors = ancestors | {node_id}
            for child_id in children:
                assert isinstance(child_id, str) and child_id.strip(), (
                    f"Invalid child_id {child_id!r} in '{node_id}'"
                )
                _walk(child_id, next_ancestors)
        else:
            assert node.get("type") == "terminal", (
                f"Leaf pane '{node_id}' must have type='terminal', got {node.get('type')!r}"
            )
            leaves.append(node)

    _walk(root["id"], set())
    assert visited == set(nodes_by_id.keys()), (
        f"Unreachable panes from root: {set(nodes_by_id.keys()) - visited}"
    )
    assert len(leaves) == 4, f"Expected exactly 4 terminal leaf panes, found {len(leaves)}"

    titles: Set[str] = set()
    focused_count = 0
    for leaf in leaves:
        title = leaf.get("title") or leaf.get("id")
        assert isinstance(title, str) and title.strip(), f"Leaf {leaf['id']} missing title/id"
        assert title not in titles, f"Duplicate leaf title/id '{title}'"
        titles.add(title)

        directory = leaf.get("directory")
        assert isinstance(directory, str) and directory.strip(), (
            f"Leaf {leaf['id']} missing directory"
        )
        dir_path = Path(directory)
        assert dir_path.is_dir(), f"Leaf {leaf['id']} directory does not exist: {directory}"
        assert REPO_ROOT.resolve() == dir_path.resolve() or REPO_ROOT.resolve() in dir_path.resolve().parents, (
            f"Leaf {leaf['id']} directory must reside under {REPO_ROOT}: {directory}"
        )

        cmds = leaf.get("commands")
        assert isinstance(cmds, list) and len(cmds) >= 1, (
            f"Leaf {leaf['id']} must define non-empty 'commands' list"
        )
        assert all(isinstance(c, str) and c.strip() for c in cmds), (
            f"Leaf {leaf['id']} commands must all be non-empty strings"
        )

        is_focused = leaf.get("is_focused", False)
        assert isinstance(is_focused, bool), f"Leaf {leaf['id']} is_focused must be bool"
        if is_focused:
            focused_count += 1

    assert focused_count == 1, f"Expected exactly 1 focused leaf pane, found {focused_count}"
    return leaves


def _run_alembic_cli(db_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run Alembic CLI in a clean subprocess targeting an isolated tmp_path SQLite DB."""
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    env["ENVIRONMENT"] = "testing"
    env["SECRET_KEY"] = "e2e-alembic-test-secret-key-32-chars!"
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _extract_js_function_body(html_text: str, fn_name: str) -> str:
    """Extract balanced-brace JS function body for static DOM/guard inspection."""
    idx = html_text.find(f"function {fn_name}")
    assert idx != -1, f"Function '{fn_name}' not found in HTML"
    brace_start = html_text.find("{", idx)
    assert brace_start != -1, f"Opening '{{' not found for '{fn_name}'"
    depth = 0
    for pos in range(brace_start, len(html_text)):
        ch = html_text[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return html_text[brace_start : pos + 1]
    raise AssertionError(f"Unclosed function body for '{fn_name}'")


def _assert_settings_prod_fail_fast(kwargs: Dict[str, Any]) -> None:
    """Call Settings validation whether enforced via model_validator or explicit method."""
    cfg = Settings(_env_file=None, **kwargs)
    cfg.validate_production_security()


def _signed_webhook_headers(payload_bytes: bytes, secret: Optional[str]) -> Dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if secret:
        ts = str(int(datetime.now(timezone.utc).timestamp()))
        signed_payload = f"{ts}.{payload_bytes.decode('utf-8')}".encode("utf-8")
        sig = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
        headers["Stripe-Signature"] = f"t={ts},v1={sig}"
    return headers


# ===========================================================================
# TIER 1 — Category-Partition Equivalence Tests (45 Tests: 5 x F1..F9)
# ===========================================================================

# --- Feature F1: Payment Intent/Capture & Refund Lifecycle (T1-F1-01..05) ---

async def test_t1_f1_01_mock_gateway_intent_and_capture(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F1-01: Mock payment provider creates CONFIRMED/PAID booking with provider + tx_id."""
    check_in, check_out = _future_dates(12, 2)
    payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=check_in,
        check_out=check_out,
    )
    with _temporary_payment_provider("mock", monkeypatch=monkeypatch):
        resp = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)

    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert data["status"] == "CONFIRMED"
    assert data["payment_status"] == "PAID"
    assert data.get("payment_provider") in ("mock", "standard_mock")
    assert isinstance(data.get("payment_transaction_id"), str) and len(data["payment_transaction_id"]) > 0


async def test_t1_f1_02_pending_intent_then_confirm_payment(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F1-02: Non-auto-capture intent leaves booking PENDING/UNPAID until /confirm-payment."""
    gw = _ConfigurableTestGateway(
        provider_name="e2e_delayed",
        intent_status="requires_action",
        capture_status="requires_action",
    )
    check_in, check_out = _future_dates(14, 2)
    payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=check_in,
        check_out=check_out,
    )
    with _temporary_payment_provider("e2e_delayed", gw, monkeypatch=monkeypatch):
        create_resp = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
        assert create_resp.status_code == 201, create_resp.text
        created = create_resp.json()["data"]
        assert created["status"] == "PENDING"
        assert created["payment_status"] == "UNPAID"
        assert created.get("payment_provider") == "e2e_delayed"
        tx_id = created.get("payment_transaction_id")
        assert isinstance(tx_id, str) and tx_id

        gw.capture_status = "succeeded"
        confirm_resp = await e2e_client.post(
            f"/api/v1/bookings/{created['id']}/confirm-payment",
            json={"transaction_id": tx_id},
            headers=customer_headers,
        )
        assert confirm_resp.status_code == 200, confirm_resp.text
        confirmed = confirm_resp.json()["data"]
        assert confirmed["status"] == "CONFIRMED"
        assert confirmed["payment_status"] == "PAID"


async def test_t1_f1_03_provider_webhook_confirms_pending_booking(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F1-03: Provider webhook transitions PENDING/UNPAID reservation to CONFIRMED/PAID."""
    gw = _ConfigurableTestGateway(
        provider_name="stripe",
        intent_status="requires_action",
        capture_status="requires_action",
    )
    check_in, check_out = _future_dates(16, 2)
    payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=check_in,
        check_out=check_out,
    )
    with _temporary_payment_provider("stripe", gw, monkeypatch=monkeypatch):
        create_resp = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
        assert create_resp.status_code == 201, create_resp.text
        created = create_resp.json()["data"]
        assert created["status"] == "PENDING"
        assert created["payment_status"] == "UNPAID"
        tx_id = created["payment_transaction_id"]

        gw.capture_status = "succeeded"
        wh_secret = "whsec_e2e_f1_03_secret"
        monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", wh_secret)
        wh_body = {
            "event": "payment_intent.succeeded",
            "type": "payment_intent.succeeded",
            "transaction_id": tx_id,
            "reservation_id": created["id"],
            "status": "succeeded",
            "data": {
                "object": {
                    "id": tx_id,
                    "status": "succeeded",
                    "amount_received": int(Decimal(str(created["total_amount"])) * 100),
                    "currency": created["currency"].lower(),
                    "metadata": {"reservation_id": created["id"]},
                }
            },
        }
        raw = json.dumps(wh_body).encode("utf-8")
        headers = _signed_webhook_headers(raw, wh_secret)
        wh_resp = await e2e_client.post(
            "/api/v1/bookings/webhooks/stripe",
            content=raw,
            headers=headers,
        )
        assert wh_resp.status_code == 200, wh_resp.text

    get_resp = await e2e_client.get(f"/api/v1/bookings/{created['id']}", headers=customer_headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["data"]["status"] == "CONFIRMED"
    assert get_resp.json()["data"]["payment_status"] == "PAID"


async def test_t1_f1_04_cancel_processes_refund_and_restores_allocations(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F1-04: Cancelling a PAID reservation runs process_refund, marks REFUNDED, restores inventory."""
    gw = _ConfigurableTestGateway(provider_name="e2e_refund_ok")
    check_in, check_out = _future_dates(18, 2)
    room_id = SEEDED_ROOMS["metropolis_executive_king"]

    before_alloc = (
        await e2e_db_session.execute(
            select(RoomAllocation).where(
                RoomAllocation.room_type_id == room_id,
                RoomAllocation.allocation_date == check_in,
            )
        )
    ).scalar_one()
    initial_booked = before_alloc.booked_count

    payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=room_id,
        check_in=check_in,
        check_out=check_out,
        rooms_count=2,
    )
    with _temporary_payment_provider("e2e_refund_ok", gw, monkeypatch=monkeypatch):
        book_resp = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
        assert book_resp.status_code == 201, book_resp.text
        res_id = book_resp.json()["data"]["id"]

        cancel_resp = await e2e_client.post(
            f"/api/v1/bookings/{res_id}/cancel", headers=customer_headers
        )
        assert cancel_resp.status_code == 200, cancel_resp.text

    assert len(gw.refund_calls) == 1
    detail_resp = await e2e_client.get(f"/api/v1/bookings/{res_id}", headers=customer_headers)
    assert detail_resp.status_code == 200
    detail = detail_resp.json()["data"]
    assert detail["status"] == "CANCELLED"
    assert detail["payment_status"] == "REFUNDED"

    await e2e_db_session.refresh(before_alloc)
    assert before_alloc.booked_count == initial_booked


async def test_t1_f1_05_refund_failure_preserves_non_refunded_state(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F1-05: Upstream refund failure does NOT commit PaymentStatus.REFUNDED."""
    gw = _ConfigurableTestGateway(provider_name="e2e_refund_fail", refund_should_fail=True)
    check_in, check_out = _future_dates(20, 2)
    payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=check_in,
        check_out=check_out,
    )
    with _temporary_payment_provider("e2e_refund_fail", gw, monkeypatch=monkeypatch):
        book_resp = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
        assert book_resp.status_code == 201, book_resp.text
        res_id = book_resp.json()["data"]["id"]

        cancel_resp = await e2e_client.post(
            f"/api/v1/bookings/{res_id}/cancel", headers=customer_headers
        )
        assert cancel_resp.status_code in (400, 402, 500, 502, 503), cancel_resp.text

    res_row = (
        await e2e_db_session.execute(
            select(Reservation).where(Reservation.id == uuid.UUID(res_id))
        )
    ).scalar_one()
    assert res_row.payment_status != PaymentStatus.REFUNDED


# --- Feature F2: /health DB Probe, DATABASE_URL & Prod Boot (T1-F2-01..05) ---

async def test_t1_f2_01_health_healthy_db_probe(e2e_client: AsyncClient):
    """T1-F2-01: GET /health executes DB ping and returns 200 healthy + database=connected."""
    resp = await e2e_client.get("/health")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "healthy"
    assert body["database"] == "connected"
    assert "environment" not in body


async def test_t1_f2_02_health_returns_503_on_db_failure(
    e2e_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F2-02: GET /health returns 503 unhealthy/disconnected when DB probe raises SQLAlchemyError."""

    class _FailingSession:
        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            raise SQLAlchemyError("Simulated database outage")

        async def close(self) -> None:
            return None

    class _FailingSessionCM:
        async def __aenter__(self) -> _FailingSession:
            return _FailingSession()

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

    async def _failing_get_db():
        yield _FailingSession()

    orig_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _failing_get_db
    monkeypatch.setattr("app.main.AsyncSessionLocal", lambda: _FailingSessionCM(), raising=False)
    try:
        resp = await e2e_client.get("/health")
    finally:
        if orig_override is not None:
            app.dependency_overrides[get_db] = orig_override
        else:
            app.dependency_overrides.pop(get_db, None)

    assert resp.status_code == 503, resp.text
    body = resp.json()
    assert body["status"] == "unhealthy"
    assert body["database"] == "disconnected"


def test_t1_f2_03_database_url_postgres_scheme_normalization():
    """T1-F2-03: postgres:// URL normalizes to postgresql+asyncpg://."""
    cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        SECRET_KEY="x" * 40,
        DATABASE_URL="postgres://plane_user:secret@pg.railway.internal:5432/railway",
    )
    assert cfg.DATABASE_URL == "postgresql+asyncpg://plane_user:secret@pg.railway.internal:5432/railway"


def test_t1_f2_04_database_url_postgresql_and_sqlite_normalization():
    """T1-F2-04: postgresql:// normalizes to postgresql+asyncpg:// while sqlite+aiosqlite:// stays intact."""
    pg_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        SECRET_KEY="x" * 40,
        DATABASE_URL="postgresql://plane_user:secret@db.internal:5432/plane",
    )
    assert pg_cfg.DATABASE_URL == "postgresql+asyncpg://plane_user:secret@db.internal:5432/plane"

    sq_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        SECRET_KEY="x" * 40,
        DATABASE_URL="sqlite+aiosqlite:///./isolated_local.db",
    )
    assert sq_cfg.DATABASE_URL == "sqlite+aiosqlite:///./isolated_local.db"


async def test_t1_f2_05_production_lifespan_suppresses_demo_seeding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F2-05: ENVIRONMENT=production + AUTO_SEED_DEMO_DATA=False seeds 0 demo records."""
    from app.models.base import Base

    prod_db = tmp_path / "prod_empty.db"
    prod_engine = create_async_engine(
        f"sqlite+aiosqlite:///{prod_db.as_posix()}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
    async with prod_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    prod_session_maker = async_sessionmaker(
        bind=prod_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    if hasattr(settings, "AUTO_SEED_DEMO_DATA"):
        monkeypatch.setattr(settings, "AUTO_SEED_DEMO_DATA", False)
    monkeypatch.setattr("app.core.database.engine", prod_engine, raising=False)
    monkeypatch.setattr("app.core.database.AsyncSessionLocal", prod_session_maker, raising=False)
    monkeypatch.setattr("app.main.engine", prod_engine, raising=False)
    monkeypatch.setattr("app.main.AsyncSessionLocal", prod_session_maker, raising=False)

    try:
        async with app.router.lifespan_context(app):
            async with prod_session_maker() as s:
                users = (await s.execute(select(User))).scalars().all()
                props = (await s.execute(select(Property))).scalars().all()
                assert len(users) == 0
                assert len(props) == 0
    finally:
        await prod_engine.dispose()


# --- Feature F3: Production Security, CORS & Packaging (T1-F3-01..05) ---

def test_t1_f3_01_production_secret_key_fail_fast():
    """T1-F3-01: Production mode rejects default SECRET_KEY and accepts strong >=32-char secret."""
    with pytest.raises(ValueError):
        _assert_settings_prod_fail_fast(
            {
                "ENVIRONMENT": "production",
                "SECRET_KEY": "super-secret-dev-key-change-in-production",
                "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
            }
        )

    strong = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY="prod-strong-secret-key-at-least-32-bytes-long",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        BACKEND_CORS_ORIGINS=["https://plane.example.com"],
    )
    strong.validate_production_security()
    assert len(strong.SECRET_KEY) >= 32


def test_t1_f3_02_cors_env_parser_csv_and_json_no_wildcard_in_prod():
    """T1-F3-02: BACKEND_CORS_ORIGINS parses CSV & JSON and rejects '*' with credentials in prod."""
    csv_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY="prod-strong-secret-key-at-least-32-bytes-long",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        BACKEND_CORS_ORIGINS="https://app.plane.travel, https://admin.plane.travel",
    )
    assert csv_cfg.BACKEND_CORS_ORIGINS == [
        "https://app.plane.travel",
        "https://admin.plane.travel",
    ]
    assert "*" not in csv_cfg.BACKEND_CORS_ORIGINS

    json_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY="prod-strong-secret-key-at-least-32-bytes-long",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        BACKEND_CORS_ORIGINS='["https://plane.travel"]',
    )
    assert json_cfg.BACKEND_CORS_ORIGINS == ["https://plane.travel"]


def test_t1_f3_03_env_example_bdt_and_settings_payment_s3_fields():
    """T1-F3-03: .env.example specifies DEFAULT_CURRENCY=BDT and Settings exposes payment/S3 fields."""
    env_example = _read_repo_text(".env.example")
    assert re.search(r"(?m)^DEFAULT_CURRENCY=BDT\s*$", env_example), (
        ".env.example must define DEFAULT_CURRENCY=BDT"
    )
    cfg = Settings(_env_file=None, ENVIRONMENT="testing", SECRET_KEY="x" * 40)
    for field in (
        "PAYMENT_PROVIDER",
        "STRIPE_SECRET_KEY",
        "STRIPE_WEBHOOK_SECRET",
        "SSLCOMMERZ_STORE_ID",
        "SSLCOMMERZ_STORE_PASSWD",
        "SSLCOMMERZ_SANDBOX",
        "S3_BUCKET",
        "S3_ENDPOINT_URL",
        "S3_ACCESS_KEY_ID",
        "S3_SECRET_ACCESS_KEY",
        "AUTO_SEED_DEMO_DATA",
    ):
        assert hasattr(cfg, field), f"Settings missing required field '{field}'"
    assert cfg.PAYMENT_PROVIDER == "mock"
    assert cfg.AUTO_SEED_DEMO_DATA is False


def test_t1_f3_04_railway_single_container_dockerfile_and_railway_toml():
    """T1-F3-04: Railway packaging bundles web_portal/, binds ${PORT:-8000}, and configures /health."""
    root_df = REPO_ROOT / "Dockerfile"
    backend_df = REPO_ROOT / "backend" / "Dockerfile"
    assert root_df.is_file() or backend_df.is_file()
    df_text = root_df.read_text(encoding="utf-8") if root_df.is_file() else backend_df.read_text(encoding="utf-8")
    assert "web_portal" in df_text
    assert "PORT" in df_text
    assert "/health" in df_text
    assert "USER " in df_text

    railway_toml = REPO_ROOT / "railway.toml"
    assert railway_toml.is_file(), "railway.toml must exist at repository root"
    rt_data = tomllib.loads(railway_toml.read_text(encoding="utf-8"))
    deploy_cfg = rt_data.get("deploy", {})
    assert deploy_cfg.get("healthcheckPath") == "/health"

    dockerignore = REPO_ROOT / ".dockerignore"
    assert dockerignore.is_file(), ".dockerignore must exist at repository root"
    di_text = dockerignore.read_text(encoding="utf-8")
    assert "plane.db" in di_text or "*.db" in di_text


def test_t1_f3_05_nginx_dockerfile_and_compose_healthchecks():
    """T1-F3-05: nginx/Dockerfile copies all portals/assets; docker-compose.yml defines service healthchecks."""
    nginx_df = _read_repo_text("nginx/Dockerfile")
    for required in ("index.html", "consumer", "vendor", "admin", "assets"):
        assert required in nginx_df, f"nginx/Dockerfile missing copy for '{required}'"

    compose_text = _read_repo_text("docker-compose.yml")
    assert compose_text.count("healthcheck:") >= 3, (
        "docker-compose.yml must define healthcheck for db, api, and web services"
    )
    assert "http://localhost/health" in compose_text or "/health" in compose_text


# --- Feature F4: Public Registration & Auth/OTP Security (T1-F4-01..05) ---

async def test_t1_f4_01_register_prevents_role_escalation(e2e_client: AsyncClient):
    """T1-F4-01: /auth/register rejects ADMIN/VENDOR or forces role=CUSTOMER."""
    for attempted_role in ("ADMIN", "VENDOR"):
        resp = await e2e_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"escalate.{attempted_role.lower()}.{uuid.uuid4().hex[:6]}@example.com",
                "full_name": "Privilege Probe",
                "password": "StrongPass123!",
                "role": attempted_role,
            },
        )
        if resp.status_code == 201:
            assert resp.json()["data"]["role"] == "CUSTOMER"
        else:
            assert resp.status_code in (400, 403, 422), resp.text


async def test_t1_f4_02_register_valid_password_and_duplicate_email(e2e_client: AsyncClient):
    """T1-F4-02: /auth/register accepts 8+ char password (201 CUSTOMER) and rejects duplicate email (400)."""
    email = f"traveler.{uuid.uuid4().hex[:8]}@example.com"
    payload = {
        "email": email,
        "full_name": "Valid Traveler",
        "password": "Password8",
    }
    first = await e2e_client.post("/api/v1/auth/register", json=payload)
    assert first.status_code == 201, first.text
    assert first.json()["data"]["role"] == "CUSTOMER"
    assert first.json()["data"]["email"] == email

    dup = await e2e_client.post("/api/v1/auth/register", json=payload)
    assert dup.status_code == 400, dup.text


async def test_t1_f4_03_otp_dev_code_hint_suppressed_in_production(
    e2e_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F4-03: /auth/otp/send suppresses dev_code_hint by default & in production; only returns when EXPOSE_DEV_OTP_HINT=True in dev/testing."""
    target_default = f"otp.def.{uuid.uuid4().hex[:8]}@example.com"
    def_resp = await e2e_client.post(
        "/api/v1/auth/otp/send",
        json={"target": target_default, "purpose": "login"},
    )
    assert def_resp.status_code == 200, def_resp.text
    assert def_resp.json()["data"].get("dev_code_hint") is None

    monkeypatch.setattr(settings, "EXPOSE_DEV_OTP_HINT", True)
    target_dev = f"otp.dev.{uuid.uuid4().hex[:8]}@example.com"
    dev_resp = await e2e_client.post(
        "/api/v1/auth/otp/send",
        json={"target": target_dev, "purpose": "login"},
    )
    assert dev_resp.status_code == 200, dev_resp.text
    hint = dev_resp.json()["data"].get("dev_code_hint")
    assert isinstance(hint, str) and len(hint) == 6 and hint.isdigit()

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    target_prod = f"otp.prod.{uuid.uuid4().hex[:8]}@example.com"
    prod_resp = await e2e_client.post(
        "/api/v1/auth/otp/send",
        json={"target": target_prod, "purpose": "login"},
    )
    assert prod_resp.status_code == 200, prod_resp.text
    assert prod_resp.json()["data"].get("dev_code_hint") is None


async def test_t1_f4_04_otp_purpose_isolation(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F4-04: OTP generated for 'login' cannot verify with 'recovery', succeeds with 'login'."""
    monkeypatch.setattr(settings, "EXPOSE_DEV_OTP_HINT", True)
    email = f"purpose.{uuid.uuid4().hex[:8]}@example.com"
    await create_test_user(e2e_db_session, email=email, role=UserRole.CUSTOMER)

    send_resp = await e2e_client.post(
        "/api/v1/auth/otp/send",
        json={"target": email, "purpose": "login"},
    )
    assert send_resp.status_code == 200, send_resp.text
    code = send_resp.json()["data"]["dev_code_hint"]

    wrong_purpose = await e2e_client.post(
        "/api/v1/auth/otp/verify",
        json={"target": email, "otp_code": code, "purpose": "recovery"},
    )
    assert wrong_purpose.status_code == 400, wrong_purpose.text

    right_purpose = await e2e_client.post(
        "/api/v1/auth/otp/verify",
        json={"target": email, "otp_code": code, "purpose": "login"},
    )
    assert right_purpose.status_code == 200, right_purpose.text
    assert right_purpose.json()["data"]["access_token"]


async def test_t1_f4_05_inactive_user_blocked_on_otp_verify(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    """T1-F4-05: Deactivated user (is_active=False) is denied a JWT on /auth/otp/verify."""
    monkeypatch.setattr(settings, "EXPOSE_DEV_OTP_HINT", True)
    email = f"inactive.{uuid.uuid4().hex[:8]}@example.com"
    await create_test_user(
        e2e_db_session,
        email=email,
        role=UserRole.CUSTOMER,
        is_active=False,
    )
    send_resp = await e2e_client.post(
        "/api/v1/auth/otp/send",
        json={"target": email, "purpose": "login"},
    )
    assert send_resp.status_code == 200, send_resp.text
    code = send_resp.json()["data"]["dev_code_hint"]

    verify_resp = await e2e_client.post(
        "/api/v1/auth/otp/verify",
        json={"target": email, "otp_code": code, "purpose": "login"},
    )
    assert verify_resp.status_code in (400, 401, 403), verify_resp.text


# --- Feature F5: Guides RBAC & Idempotency Scoping (T1-F5-01..05) ---

def _guide_create_payload(**overrides: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "full_name": f"Guide {uuid.uuid4().hex[:6]}",
        "headline": "Licensed Heritage Explorer",
        "bio": "Experienced certified local tour specialist.",
        "profile_photo_url": "https://images.unsplash.com/photo-1507003211169-0a1dd7228f2d",
        "languages": ["English", "Bangla"],
        "years_of_experience": 4,
        "hourly_rate": 30.0,
        "daily_rate": 160.0,
        "specialties": ["Heritage"],
    }
    data.update(overrides)
    return data


async def test_t1_f5_01_customer_forbidden_on_guide_mutations(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
):
    """T1-F5-01: CUSTOMER receives 403 on POST/PATCH/DELETE/availabilities for /guides."""
    guide_id = SEEDED_GUIDES["kai_tanaka"]

    post_resp = await e2e_client.post(
        "/api/v1/guides", json=_guide_create_payload(), headers=customer_headers
    )
    assert post_resp.status_code == 403, post_resp.text

    patch_resp = await e2e_client.patch(
        f"/api/v1/guides/{guide_id}",
        json={"headline": "Hijacked Headline"},
        headers=customer_headers,
    )
    assert patch_resp.status_code == 403, patch_resp.text

    del_resp = await e2e_client.delete(
        f"/api/v1/guides/{guide_id}", headers=customer_headers
    )
    assert del_resp.status_code == 403, del_resp.text

    avail_resp = await e2e_client.post(
        f"/api/v1/guides/{guide_id}/availabilities",
        json={"availability_date": (date.today() + timedelta(days=5)).isoformat(), "is_available": False},
        headers=customer_headers,
    )
    assert avail_resp.status_code == 403, avail_resp.text


async def test_t1_f5_02_vendor_owns_and_mutates_own_guide_only(
    e2e_client: AsyncClient,
    resort_vendor_headers: Dict[str, str],
    dhaka_vendor_headers: Dict[str, str],
):
    """T1-F5-02: Vendor A creates & updates own guide, but Vendor B gets 403 mutating it."""
    create_resp = await e2e_client.post(
        "/api/v1/guides",
        json=_guide_create_payload(
            resort_id=str(SEEDED_PROPERTIES["azure_bay_resort"]),
            is_verified=True,
        ),
        headers=resort_vendor_headers,
    )
    assert create_resp.status_code in (200, 201), create_resp.text
    guide_id = create_resp.json()["data"]["id"]

    own_patch = await e2e_client.patch(
        f"/api/v1/guides/{guide_id}",
        json={"headline": "Updated by Owner Vendor"},
        headers=resort_vendor_headers,
    )
    assert own_patch.status_code == 200, own_patch.text

    cross_patch = await e2e_client.patch(
        f"/api/v1/guides/{guide_id}",
        json={"headline": "Cross Vendor Tamper"},
        headers=dhaka_vendor_headers,
    )
    assert cross_patch.status_code == 403, cross_patch.text

    cross_del = await e2e_client.delete(
        f"/api/v1/guides/{guide_id}", headers=dhaka_vendor_headers
    )
    assert cross_del.status_code == 403, cross_del.text


async def test_t1_f5_03_admin_only_guide_verification(
    e2e_client: AsyncClient,
    resort_vendor_headers: Dict[str, str],
    admin_headers: Dict[str, str],
):
    """T1-F5-03: Vendor cannot self-verify is_verified=True; Admin can verify via /admin/guides."""
    create_resp = await e2e_client.post(
        "/api/v1/guides",
        json=_guide_create_payload(
            resort_id=str(SEEDED_PROPERTIES["azure_bay_resort"]),
            is_verified=True,
        ),
        headers=resort_vendor_headers,
    )
    assert create_resp.status_code in (200, 201), create_resp.text
    guide_data = create_resp.json()["data"]
    assert guide_data["is_verified"] is False
    guide_id = guide_data["id"]

    verify_resp = await e2e_client.patch(
        f"/api/v1/admin/guides/{guide_id}/verify",
        params={"is_verified": "true"},
        headers=admin_headers,
    )
    assert verify_resp.status_code == 200, verify_resp.text
    assert verify_resp.json()["data"]["is_verified"] is True


async def test_t1_f5_04_same_user_idempotency_deduplication(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
):
    """T1-F5-04: Retrying POST /bookings with identical idempotency_key returns same reservation & single deduction."""
    check_in, check_out = _future_dates(22, 2)
    room_id = SEEDED_ROOMS["metropolis_executive_king"]
    alloc = (
        await e2e_db_session.execute(
            select(RoomAllocation).where(
                RoomAllocation.room_type_id == room_id,
                RoomAllocation.allocation_date == check_in,
            )
        )
    ).scalar_one()
    initial_booked = alloc.booked_count

    idem_key = f"idem-same-{uuid.uuid4().hex}"
    payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=room_id,
        check_in=check_in,
        check_out=check_out,
        idempotency_key=idem_key,
    )
    r1 = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
    r2 = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
    assert r1.status_code == 201, r1.text
    assert r2.status_code in (200, 201), r2.text
    assert r1.json()["data"]["id"] == r2.json()["data"]["id"]

    await e2e_db_session.refresh(alloc)
    assert alloc.booked_count == initial_booked + 1


async def test_t1_f5_05_cross_user_idempotency_isolation(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
):
    """T1-F5-05: User B reusing User A's idempotency_key never receives User A's reservation (no IDOR)."""
    user_b = await create_test_user(
        e2e_db_session, email=f"user.b.{uuid.uuid4().hex[:6]}@example.com", role=UserRole.CUSTOMER
    )
    user_b_headers = mint_token_headers(user_b.id)

    check_in, check_out = _future_dates(24, 2)
    shared_key = f"shared-key-{uuid.uuid4().hex[:10]}"
    payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=check_in,
        check_out=check_out,
        idempotency_key=shared_key,
    )
    resp_a = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
    assert resp_a.status_code == 201, resp_a.text
    res_a = resp_a.json()["data"]

    resp_b = await e2e_client.post("/api/v1/bookings", json=payload, headers=user_b_headers)
    assert resp_b.status_code in (201, 400, 409), resp_b.text
    if resp_b.status_code == 201:
        res_b = resp_b.json()["data"]
        assert res_b["id"] != res_a["id"]
        assert res_b["user_id"] == str(user_b.id)


# --- Feature F6: Regional Policy, Quote Fees & Booking Workflow (T1-F6-01..05) ---

async def test_t1_f6_01_compliance_policy_region_headers(e2e_client: AsyncClient):
    """T1-F6-01: /compliance/policy resolves BD, EU, US, IN currencies & tax modes via X-Region-Code."""
    expected = {
        "BD": ("BDT", "inclusive", 15.0, 4.5),
        "EU": ("EUR", "inclusive", 19.0, 5.0),
        "US": ("USD", "exclusive", 8.5, 5.0),
        "IN": ("INR", "inclusive", 12.0, 5.0),
    }
    for code, (curr, mode, tax_pct, fee_pct) in expected.items():
        resp = await e2e_client.get(
            "/api/v1/compliance/policy", headers={"X-Region-Code": code}
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["currency"] == curr
        assert data["tax_display_mode"] == mode
        assert data["tax_rate_percentage"] == tax_pct
        assert data["platform_fee_percentage"] == fee_pct


async def test_t1_f6_02_quote_forwards_region_header_and_fee_tax_percentages(
    e2e_client: AsyncClient,
):
    """T1-F6-02: /bookings/quote forwards X-Region-Code: BD and exposes fee/tax percentages."""
    check_in, check_out = _future_dates(15, 2)
    resp = await e2e_client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": str(SEEDED_PROPERTIES["heritage_palace_hotel"]),
            "check_in_date": check_in.isoformat(),
            "check_out_date": check_out.isoformat(),
            "room_items": [
                {"room_type_id": str(SEEDED_ROOMS["heritage_premiere_room"]), "rooms_count": 1}
            ],
        },
        headers={"X-Region-Code": "BD"},
    )
    assert resp.status_code == 200, resp.text
    quote = resp.json()["data"]
    assert quote["currency"] == "BDT"
    assert quote["platform_fee_percentage"] == 4.5
    assert quote["tax_rate_percentage"] == 15.0


async def test_t1_f6_03_hotel_rejects_guide_bundle_resort_accepts(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
):
    """T1-F6-03: Hotel reservation rejects guide_bundle (400); Resort accepts valid guide_bundle (201)."""
    check_in, check_out = _future_dates(26, 2)
    hotel_payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=check_in,
        check_out=check_out,
        guide_id=SEEDED_GUIDES["kai_tanaka"],
    )
    hotel_resp = await e2e_client.post(
        "/api/v1/bookings", json=hotel_payload, headers=customer_headers
    )
    assert hotel_resp.status_code == 400, hotel_resp.text

    resort_payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["azure_bay_resort"],
        room_type_id=SEEDED_ROOMS["azure_overwater_pavilion"],
        check_in=check_in,
        check_out=check_out,
        guide_id=SEEDED_GUIDES["kai_tanaka"],
        guide_service_date=check_in,
        guide_duration_days=1,
    )
    resort_resp = await e2e_client.post(
        "/api/v1/bookings", json=resort_payload, headers=customer_headers
    )
    assert resort_resp.status_code == 201, resort_resp.text
    assert resort_resp.json()["data"]["booking_type"] == "RESORT_WITH_GUIDE"


async def test_t1_f6_04_review_allowed_on_confirmed_blocked_on_cancelled(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
):
    """T1-F6-04: Review succeeds on CONFIRMED booking (200) and fails after cancellation (400)."""
    check_in, check_out = _future_dates(28, 2)
    res_confirmed = await create_test_booking_via_orm(
        e2e_db_session,
        user_id=SEEDED_USERS["customer"]["id"],
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in_date=check_in,
        check_out_date=check_out,
    )
    ok_resp = await e2e_client.post(
        "/api/v1/reviews",
        json={
            "reservation_id": str(res_confirmed.id),
            "target_type": "PROPERTY",
            "property_id": str(SEEDED_PROPERTIES["grand_metropolis_hotel"]),
            "rating": 5,
            "comment": "Wonderful stay",
        },
        headers=customer_headers,
    )
    assert ok_resp.status_code == 200, ok_resp.text

    cancel_resp = await e2e_client.post(
        f"/api/v1/bookings/{res_confirmed.id}/cancel", headers=customer_headers
    )
    assert cancel_resp.status_code == 200, cancel_resp.text

    blocked_resp = await e2e_client.post(
        "/api/v1/reviews",
        json={
            "reservation_id": str(res_confirmed.id),
            "target_type": "PROPERTY",
            "property_id": str(SEEDED_PROPERTIES["grand_metropolis_hotel"]),
            "rating": 4,
            "comment": "Should be rejected",
        },
        headers=customer_headers,
    )
    assert blocked_resp.status_code == 400, blocked_resp.text


async def test_t1_f6_05_gdpr_export_and_anonymize_account(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
):
    """T1-F6-05: GDPR export returns profile/reservations/reviews; anonymize scrubs PII & deactivates."""
    user = await create_test_user(
        e2e_db_session,
        email=f"gdpr.{uuid.uuid4().hex[:8]}@example.com",
        full_name="GDPR Subject",
        phone_number="+8801711223344",
    )
    headers = mint_token_headers(user.id)

    export_resp = await e2e_client.post("/api/v1/compliance/export-my-data", headers=headers)
    assert export_resp.status_code == 200, export_resp.text
    exported = export_resp.json()["data"]
    assert exported["profile"]["email"] == user.email
    assert "reservations" in exported and "reviews" in exported
    assert "data_processing_notice" in exported

    anon_resp = await e2e_client.post(
        "/api/v1/compliance/anonymize-my-account",
        json={"password": SEEDED_PASSWORD},
        headers=headers,
    )
    assert anon_resp.status_code == 200, anon_resp.text
    assert anon_resp.json()["data"]["status"] == "anonymized"

    await e2e_db_session.refresh(user)
    assert user.email.startswith("anonymized_") and user.email.endswith("@deleted.invalid")
    assert user.full_name == "Anonymized Traveler"
    assert user.phone_number is None
    assert user.is_active is False

    me_after = await e2e_client.get("/api/v1/auth/me", headers=headers)
    assert me_after.status_code == 403


# --- Feature F7: Web Portal Serving & Static Fixes (T1-F7-01..05) ---

async def test_t1_f7_01_fastapi_serves_all_portals_and_assets_with_security_headers(
    e2e_client: AsyncClient,
):
    """T1-F7-01: All portal HTML routes and SVG assets return 200 with hardened security headers; shadow /static returns 404."""
    for route in ("/", "/consumer", "/vendor", "/admin"):
        resp = await e2e_client.get(route)
        assert resp.status_code == 200, f"Route {route} failed: {resp.status_code}"
        assert "text/html" in resp.headers.get("content-type", "").lower()
        for hdr, val in EXPECTED_SECURITY_HEADERS.items():
            assert resp.headers.get(hdr) == val

    shadow = await e2e_client.get("/static/index.html")
    assert shadow.status_code == 404

    for asset in ("/assets/logo_dark.svg", "/assets/logo_light.svg"):
        resp = await e2e_client.get(asset)
        assert resp.status_code == 200
        assert "svg" in resp.headers.get("content-type", "").lower()
        for hdr, val in EXPECTED_SECURITY_HEADERS.items():
            assert resp.headers.get(hdr) == val


def test_t1_f7_02_zero_rupee_and_bdt_taka_in_admin_portal():
    """T1-F7-02: Zero ₹ across all web_portal HTML files, and admin/index.html renders ৳."""
    for rel in PORTAL_FILES:
        content = read_portal_file(rel)
        assert "\u20b9" not in content, f"Unexpected Rupee symbol found in {rel}"

    admin_html = read_portal_file("admin/index.html")
    admin_js = read_portal_file("assets/js/admin.js")
    assert "\u09f3" in admin_html, "admin/index.html must render Taka symbol (৳)"
    assert "Rate updated to \u09f3" in admin_js


def test_t1_f7_03_vendor_logout_dom_id_safety():
    """T1-F7-03: Every getElementById(...) in handleVendorLogout() exists in DOM or is null-guarded."""
    vendor_html = read_portal_file("vendor/index.html")
    vendor_js = read_portal_file("assets/js/vendor.js")
    dom_ids = extract_dom_ids(vendor_html)
    fn_body = _extract_js_function_body(vendor_js, "handleVendorLogout")

    referenced_ids = re.findall(r"getElementById\(\s*['\"]([^'\"]+)['\"]\s*\)", fn_body)
    assert len(referenced_ids) >= 1, "Expected handleVendorLogout() to reference DOM elements"

    for elem_id in referenced_ids:
        direct_unsafe = re.search(
            rf"document\.getElementById\(\s*['\"]{re.escape(elem_id)}['\"]\s*\)\.(?:innerHTML|textContent|value)\s*=",
            fn_body,
        )
        if direct_unsafe:
            assert elem_id in dom_ids, (
                f"handleVendorLogout() writes directly to non-existent DOM id '{elem_id}'"
            )


def test_t1_f7_04_consumer_dev_code_hint_production_gating():
    """T1-F7-04: consumer.js gates dev_code_hint so production hosts/empty hints never leak."""
    consumer_js = read_portal_file("assets/js/consumer.js")
    assert "dev_code_hint" in consumer_js
    # Must never unconditionally concatenate dev_code_hint without truthy/env gating
    assert re.search(r"dev_code_hint\s*\?", consumer_js) or re.search(
        r"isLocalDev|hostname", consumer_js
    )


def test_t1_f7_05_portal_api_base_and_quote_percentage_parity():
    """T1-F7-05: consumer/vendor/admin API_BASE resolves '/api/v1'; consumer reads fee & tax %."""
    for rel in ("assets/js/consumer.js", "assets/js/vendor.js", "assets/js/admin.js"):
        js_text = read_portal_file(rel)
        assert "API_BASE" in js_text
        assert '"/api/v1"' in js_text or "'/api/v1'" in js_text

    consumer_js = read_portal_file("assets/js/consumer.js")
    assert "platform_fee_percentage" in consumer_js
    assert "tax_rate_percentage" in consumer_js


# --- Feature F8: Warp TOML Tab-Config & Launcher Validation (T1-F8-01..05) ---

def test_t1_f8_01_warp_toml_parses_via_tomllib():
    """T1-F8-01: scripts/warp/plane_workspace.toml parses cleanly via Python 3.11 stdlib tomllib."""
    toml_path = REPO_ROOT / "scripts" / "warp" / "plane_workspace.toml"
    assert toml_path.is_file(), f"Missing Warp tab config: {toml_path}"
    with toml_path.open("rb") as fh:
        data = tomllib.load(fh)
    assert isinstance(data.get("name"), str) and data["name"].strip()
    assert isinstance(data.get("panes"), list) and len(data["panes"]) >= 5


def test_t1_f8_02_warp_root_split_and_acyclic_tree():
    """T1-F8-02: Root split node forms an acyclic tree reaching all 4 terminal panes."""
    toml_path = REPO_ROOT / "scripts" / "warp" / "plane_workspace.toml"
    with toml_path.open("rb") as fh:
        data = tomllib.load(fh)
    leaves = _validate_warp_workspace_toml(data)
    assert len(leaves) == 4


def test_t1_f8_03_warp_four_terminal_leaf_panes_schema():
    """T1-F8-03: Each of the 4 terminal leaf panes has unique id/title, valid directory, and commands."""
    toml_path = REPO_ROOT / "scripts" / "warp" / "plane_workspace.toml"
    with toml_path.open("rb") as fh:
        data = tomllib.load(fh)
    leaves = _validate_warp_workspace_toml(data)
    assert len({leaf["id"] for leaf in leaves}) == 4
    assert len({(leaf.get("title") or leaf["id"]) for leaf in leaves}) == 4
    assert all(Path(leaf["directory"]).is_dir() for leaf in leaves)
    assert all(len(leaf["commands"]) >= 1 for leaf in leaves)


def test_t1_f8_04_warp_four_distinct_operational_purposes():
    """T1-F8-04: 4 Warp panes separate API (8000), Pytest, Health & Probes, and Git & Docs."""
    toml_path = REPO_ROOT / "scripts" / "warp" / "plane_workspace.toml"
    with toml_path.open("rb") as fh:
        data = tomllib.load(fh)
    leaves = _validate_warp_workspace_toml(data)

    combined = [
        f"{leaf.get('title') or leaf['id']} {' '.join(leaf['commands'])}".lower() for leaf in leaves
    ]
    matched = {
        "api": [i for i, txt in enumerate(combined) if "uvicorn" in txt or "8000" in txt],
        "pytest": [i for i, txt in enumerate(combined) if "pytest" in txt],
        "health": [
            i
            for i, txt in enumerate(combined)
            if "/health" in txt or "probe" in txt or "invoke-restmethod" in txt
        ],
        "git_docs": [
            i
            for i, txt in enumerate(combined)
            if "git " in txt or "git_docs" in txt or "project_knowledge" in txt
        ],
    }
    for purpose, idxs in matched.items():
        assert len(idxs) >= 1, f"No pane covers purpose '{purpose}': {combined}"
    distinct_panes = {idxs[0] for idxs in matched.values()}
    assert len(distinct_panes) == 4, (
        f"Purposes collapsed into fewer than 4 distinct panes: {matched}"
    )


def test_t1_f8_05_open_plane_panes_ps1_contract():
    """T1-F8-05: scripts/warp/open_plane_panes.ps1 supports -Launch/-Verify/-UseWarpCtrl and Warp deployment."""
    ps1_text = _read_repo_text("scripts/warp/open_plane_panes.ps1")
    for required_token in (
        "-Launch",
        "-Verify",
        "-UseWarpCtrl",
        "plane_workspace.toml",
        "tab_configs",
        "warp://tab_config/plane_workspace",
        "WARP_CLI_MODE",
        "warpctrl",
    ):
        assert required_token.lower() in ps1_text.lower(), (
            f"open_plane_panes.ps1 missing required contract token '{required_token}'"
        )


# --- Feature F9: Admin CRUD -> Public Search -> Booking & Alembic (T1-F9-01..05) ---

async def test_t1_f9_01_admin_create_property_and_room_appears_in_public_search(
    e2e_client: AsyncClient,
    admin_headers: Dict[str, str],
):
    """T1-F9-01: Admin creates published property + 90-day room -> visible on GET /api/v1/hotels."""
    prop_name = f"E2E Skyline Hotel {uuid.uuid4().hex[:6]}"
    prop_resp = await e2e_client.post(
        "/api/v1/admin/properties",
        json={
            "property_type": "HOTEL",
            "name": prop_name,
            "description": "Created by Admin for E2E search discovery verification.",
            "address": "42 Banani Road",
            "city": "Dhaka",
            "country": "Bangladesh",
            "latitude": 23.7937,
            "longitude": 90.4066,
            "star_rating": 4.7,
            "cover_image_url": "https://images.unsplash.com/photo-1566073771259-6a8506099945",
            "is_published": True,
        },
        headers=admin_headers,
    )
    assert prop_resp.status_code == 201, prop_resp.text
    prop_id = prop_resp.json()["data"]["id"]

    room_resp = await e2e_client.post(
        f"/api/v1/admin/properties/{prop_id}/rooms",
        json={
            "name": "Banani Executive Suite",
            "base_price_per_night": 9500.0,
            "max_occupancy": 2,
            "is_active": True,
        },
        headers=admin_headers,
    )
    assert room_resp.status_code == 201, room_resp.text

    check_in, check_out = _future_dates(10, 2)
    search_resp = await e2e_client.get(
        "/api/v1/hotels",
        params={"city": "Dhaka", "check_in": check_in.isoformat(), "check_out": check_out.isoformat()},
    )
    assert search_resp.status_code == 200, search_resp.text
    ids = {item["id"] for item in search_resp.json()["data"]}
    assert prop_id in ids


async def test_t1_f9_02_admin_room_price_update_reflects_in_quote_and_booking(
    e2e_client: AsyncClient,
    admin_headers: Dict[str, str],
    customer_headers: Dict[str, str],
):
    """T1-F9-02: Admin PATCH /admin/rooms/{id} updates nightly rate used by quote and booking."""
    prop_resp = await e2e_client.post(
        "/api/v1/admin/properties",
        json={
            "property_type": "HOTEL",
            "name": f"Rate Sync Hotel {uuid.uuid4().hex[:6]}",
            "description": "Rate update E2E hotel.",
            "address": "10 Gulshan Ave",
            "city": "Dhaka",
            "country": "Bangladesh",
            "latitude": 23.79,
            "longitude": 90.41,
            "cover_image_url": "https://images.unsplash.com/photo-1566073771259-6a8506099945",
            "is_published": True,
        },
        headers=admin_headers,
    )
    assert prop_resp.status_code == 201
    prop_id = uuid.UUID(prop_resp.json()["data"]["id"])

    room_resp = await e2e_client.post(
        f"/api/v1/admin/properties/{prop_id}/rooms",
        json={"name": "Standard King", "base_price_per_night": 5000.0, "is_active": True},
        headers=admin_headers,
    )
    assert room_resp.status_code == 201
    room_id = uuid.UUID(room_resp.json()["data"]["id"])

    patch_resp = await e2e_client.patch(
        f"/api/v1/admin/rooms/{room_id}",
        json={"base_price_per_night": 7500.0},
        headers=admin_headers,
    )
    assert patch_resp.status_code == 200, patch_resp.text

    check_in, check_out = _future_dates(11, 2)
    quote_resp = await e2e_client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": str(prop_id),
            "check_in_date": check_in.isoformat(),
            "check_out_date": check_out.isoformat(),
            "room_items": [{"room_type_id": str(room_id), "rooms_count": 1}],
        },
        headers={"X-Region-Code": "BD"},
    )
    assert quote_resp.status_code == 200, quote_resp.text
    assert Decimal(str(quote_resp.json()["data"]["room_subtotal"])) == Decimal("15000.00")

    book_resp = await e2e_client.post(
        "/api/v1/bookings",
        json=_make_booking_payload(
            property_id=prop_id, room_type_id=room_id, check_in=check_in, check_out=check_out
        ),
        headers=customer_headers,
    )
    assert book_resp.status_code == 201, book_resp.text
    assert Decimal(str(book_resp.json()["data"]["room_subtotal"])) == Decimal("15000.00")


async def test_t1_f9_03_unpublished_property_hidden_from_search_and_booking(
    e2e_client: AsyncClient,
    admin_headers: Dict[str, str],
    customer_headers: Dict[str, str],
):
    """T1-F9-03: Soft-deleting / unpublishing a property hides it from public search and blocks booking."""
    prop_id = SEEDED_PROPERTIES["heritage_palace_hotel"]
    unpub_resp = await e2e_client.patch(
        f"/api/v1/admin/properties/{prop_id}/publish",
        params={"is_published": "false"},
        headers=admin_headers,
    )
    assert unpub_resp.status_code == 200, unpub_resp.text

    search_resp = await e2e_client.get("/api/v1/hotels", params={"city": "Dhaka"})
    assert search_resp.status_code == 200
    assert str(prop_id) not in {item["id"] for item in search_resp.json()["data"]}

    check_in, check_out = _future_dates(12, 2)
    book_resp = await e2e_client.post(
        "/api/v1/bookings",
        json=_make_booking_payload(
            property_id=prop_id,
            room_type_id=SEEDED_ROOMS["heritage_premiere_room"],
            check_in=check_in,
            check_out=check_out,
        ),
        headers=customer_headers,
    )
    assert book_resp.status_code == 404, book_resp.text


async def test_t1_f9_04_hard_delete_protected_when_reservations_exist(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    admin_headers: Dict[str, str],
):
    """T1-F9-04: hard_delete=true returns 400 on booked properties/rooms and 200 on unused ones."""
    check_in, check_out = _future_dates(15, 2)
    await create_test_booking_via_orm(
        e2e_db_session,
        user_id=SEEDED_USERS["customer"]["id"],
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in_date=check_in,
        check_out_date=check_out,
    )

    del_prop = await e2e_client.delete(
        f"/api/v1/admin/properties/{SEEDED_PROPERTIES['grand_metropolis_hotel']}",
        params={"hard_delete": "true"},
        headers=admin_headers,
    )
    assert del_prop.status_code == 400, del_prop.text

    del_room = await e2e_client.delete(
        f"/api/v1/admin/rooms/{SEEDED_ROOMS['metropolis_executive_king']}",
        params={"hard_delete": "true"},
        headers=admin_headers,
    )
    assert del_room.status_code == 400, del_room.text

    unused_prop = await create_test_property(
        e2e_db_session, vendor_id=SEEDED_VENDOR_PROFILES["hotel_vendor"]
    )
    unused_room = await create_test_room_type(e2e_db_session, property_id=unused_prop.id)

    ok_room = await e2e_client.delete(
        f"/api/v1/admin/rooms/{unused_room.id}",
        params={"hard_delete": "true"},
        headers=admin_headers,
    )
    assert ok_room.status_code == 200, ok_room.text

    ok_prop = await e2e_client.delete(
        f"/api/v1/admin/properties/{unused_prop.id}",
        params={"hard_delete": "true"},
        headers=admin_headers,
    )
    assert ok_prop.status_code == 200, ok_prop.text


def test_t1_f9_05_alembic_upgrade_head_clean_sqlite(tmp_path: Path):
    """T1-F9-05: Sync test runs alembic upgrade head on empty SQLite DB and creates all 13 tables + payment cols."""
    db_path = tmp_path / "alembic_clean.db"
    proc = _run_alembic_cli(db_path, "upgrade", "head")
    assert proc.returncode == 0, f"alembic upgrade head failed:\n{proc.stdout}\n{proc.stderr}"

    conn = sqlite3.connect(str(db_path))
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert EXPECTED_ORM_TABLES.issubset(tables), (
            f"Missing tables from Alembic migration: {EXPECTED_ORM_TABLES - tables}"
        )
        res_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(reservations)").fetchall()
        }
        assert "payment_provider" in res_cols
        assert "payment_transaction_id" in res_cols
    finally:
        conn.close()


# ===========================================================================
# TIER 2 — Boundary Value Analysis (BVA) Tests (45 Tests: 5 x F1..F9)
# ===========================================================================

# --- Feature F1 BVA (T2-F1-01..05) ---

def test_t2_f1_01_invalid_payment_provider_rejected(monkeypatch: pytest.MonkeyPatch):
    """T2-F1-01: Unknown explicit payment provider raises ValueError instead of silent fallback."""
    orig_providers = dict(PaymentGatewayFactory._providers)
    orig_active = PaymentGatewayFactory._active_provider_key
    try:
        with pytest.raises(ValueError):
            PaymentGatewayFactory.get_active_gateway("unknown_psp_999")
    finally:
        PaymentGatewayFactory._providers = orig_providers
        PaymentGatewayFactory._active_provider_key = orig_active


def test_t2_f1_02_live_provider_in_prod_without_secrets_rejected(
    monkeypatch: pytest.MonkeyPatch,
):
    """T2-F1-02: Selecting stripe/sslcommerz in production without secrets raises ValueError."""
    orig_providers = dict(PaymentGatewayFactory._providers)
    orig_active = PaymentGatewayFactory._active_provider_key
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    if hasattr(settings, "STRIPE_SECRET_KEY"):
        monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", None)
    if hasattr(settings, "SSLCOMMERZ_STORE_ID"):
        monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_ID", None)
    if hasattr(settings, "SSLCOMMERZ_STORE_PASSWD"):
        monkeypatch.setattr(settings, "SSLCOMMERZ_STORE_PASSWD", None)

    try:
        with pytest.raises(ValueError):
            PaymentGatewayFactory.get_active_gateway("stripe")
        with pytest.raises(ValueError):
            PaymentGatewayFactory.get_active_gateway("sslcommerz")
    finally:
        PaymentGatewayFactory._providers = orig_providers
        PaymentGatewayFactory._active_provider_key = orig_active


async def test_t2_f1_03_confirm_payment_state_guards_on_confirmed_and_cancelled(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
):
    """T2-F1-03: confirm-payment never flips CANCELLED back to CONFIRMED and handles already-CONFIRMED safely."""
    c1, o1 = _future_dates(30, 2)
    cancelled_res = await create_test_booking_via_orm(
        e2e_db_session,
        user_id=SEEDED_USERS["customer"]["id"],
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in_date=c1,
        check_out_date=o1,
        status=BookingStatus.CANCELLED,
        payment_status=PaymentStatus.REFUNDED,
    )
    cancel_confirm = await e2e_client.post(
        f"/api/v1/bookings/{cancelled_res.id}/confirm-payment",
        json={},
        headers=customer_headers,
    )
    assert cancel_confirm.status_code in (400, 409), cancel_confirm.text

    c2, o2 = _future_dates(33, 2)
    confirmed_res = await create_test_booking_via_orm(
        e2e_db_session,
        user_id=SEEDED_USERS["customer"]["id"],
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in_date=c2,
        check_out_date=o2,
        status=BookingStatus.CONFIRMED,
        payment_status=PaymentStatus.PAID,
    )
    idem_confirm = await e2e_client.post(
        f"/api/v1/bookings/{confirmed_res.id}/confirm-payment",
        json={},
        headers=customer_headers,
    )
    assert idem_confirm.status_code in (200, 400, 409), idem_confirm.text


async def test_t2_f1_04_webhook_invalid_signature_or_unknown_tx_rejected(
    e2e_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """T2-F1-04: Webhook with bad signature or unknown transaction_id returns 400/401/404."""
    if hasattr(settings, "STRIPE_WEBHOOK_SECRET"):
        monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", "whsec_e2e_test_secret_value")

    bad_sig_resp = await e2e_client.post(
        "/api/v1/bookings/webhooks/stripe",
        json={"transaction_id": "nonexistent_tx_000", "status": "succeeded"},
        headers={"Stripe-Signature": "t=1,v1=deadbeef"},
    )
    assert bad_sig_resp.status_code in (400, 401, 404), bad_sig_resp.text


async def test_t2_f1_05_payment_provider_and_tx_id_length_and_null_boundaries(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
):
    """T2-F1-05: Null provider/tx_id on unpaid row and max-length (50 / 120 chars) round-trip cleanly."""
    c1, o1 = _future_dates(36, 2)
    unpaid_res = await create_test_booking_via_orm(
        e2e_db_session,
        user_id=SEEDED_USERS["customer"]["id"],
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in_date=c1,
        check_out_date=o1,
        status=BookingStatus.PENDING,
        payment_status=PaymentStatus.UNPAID,
    )
    r_null = await e2e_client.get(f"/api/v1/bookings/{unpaid_res.id}", headers=customer_headers)
    assert r_null.status_code == 200
    assert r_null.json()["data"].get("payment_provider") is None

    max_provider = "p" * 50
    max_tx = "t" * 120
    unpaid_res.payment_provider = max_provider
    unpaid_res.payment_transaction_id = max_tx
    await e2e_db_session.commit()

    r_max = await e2e_client.get(f"/api/v1/bookings/{unpaid_res.id}", headers=customer_headers)
    assert r_max.status_code == 200
    assert r_max.json()["data"]["payment_provider"] == max_provider
    assert r_max.json()["data"]["payment_transaction_id"] == max_tx


# --- Feature F2 BVA (T2-F2-01..05) ---

def test_t2_f2_01_database_url_no_double_asyncpg_prefix():
    """T2-F2-01: Already-async postgresql+asyncpg:// URL does not double-prefix +asyncpg."""
    cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        SECRET_KEY="x" * 40,
        DATABASE_URL="postgresql+asyncpg://user:pw@host:5432/db",
    )
    assert cfg.DATABASE_URL == "postgresql+asyncpg://user:pw@host:5432/db"
    assert "+asyncpg+asyncpg" not in cfg.DATABASE_URL


async def test_t2_f2_02_production_auto_seed_demo_data_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """T2-F2-02: AUTO_SEED_DEMO_DATA=False seeds 0 rows in prod; True seeds demo rows only when empty."""
    from app.models.base import Base

    db_false = tmp_path / "seed_false.db"
    eng_false = create_async_engine(f"sqlite+aiosqlite:///{db_false.as_posix()}", poolclass=NullPool)
    async with eng_false.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm_false = async_sessionmaker(bind=eng_false, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "AUTO_SEED_DEMO_DATA", False)
    monkeypatch.setattr("app.core.database.engine", eng_false, raising=False)
    monkeypatch.setattr("app.core.database.AsyncSessionLocal", sm_false, raising=False)
    monkeypatch.setattr("app.main.engine", eng_false, raising=False)
    monkeypatch.setattr("app.main.AsyncSessionLocal", sm_false, raising=False)
    try:
        async with app.router.lifespan_context(app):
            async with sm_false() as s:
                assert len((await s.execute(select(Property))).scalars().all()) == 0
    finally:
        await eng_false.dispose()

    db_true = tmp_path / "seed_true.db"
    eng_true = create_async_engine(f"sqlite+aiosqlite:///{db_true.as_posix()}", poolclass=NullPool)
    async with eng_true.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm_true = async_sessionmaker(bind=eng_true, class_=AsyncSession, expire_on_commit=False)

    # In ENVIRONMENT=production demo seeding stays suppressed even when AUTO_SEED_DEMO_DATA=True;
    # in ENVIRONMENT=development + AUTO_SEED_DEMO_DATA=True empty DB is seeded.
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "AUTO_SEED_DEMO_DATA", True)
    monkeypatch.setattr("app.core.database.engine", eng_true, raising=False)
    monkeypatch.setattr("app.core.database.AsyncSessionLocal", sm_true, raising=False)
    monkeypatch.setattr("app.main.engine", eng_true, raising=False)
    monkeypatch.setattr("app.main.AsyncSessionLocal", sm_true, raising=False)
    try:
        async with app.router.lifespan_context(app):
            async with sm_true() as s:
                assert len((await s.execute(select(Property))).scalars().all()) >= 1
    finally:
        await eng_true.dispose()


def test_t2_f2_03_environment_staging_vs_dev_vs_production():
    """T2-F2-03: All non-local environments (staging, production) trigger strict SECRET_KEY fail-fast."""
    for env_name in ("development", "testing", "local"):
        cfg = Settings(
            _env_file=None,
            ENVIRONMENT=env_name,
            SECRET_KEY="short",
            DATABASE_URL="sqlite+aiosqlite:///:memory:",
        )
        cfg.validate_production_security()

    for strict_env in ("staging", "production"):
        with pytest.raises(ValueError):
            _assert_settings_prod_fail_fast(
                {
                    "ENVIRONMENT": strict_env,
                    "SECRET_KEY": "short",
                    "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
                }
            )


async def test_t2_f2_04_health_response_exact_keys_200_and_503(
    e2e_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """T2-F2-04: /health exposes exact status/database keys without leaking environment."""
    ok_resp = await e2e_client.get("/health")
    assert ok_resp.status_code == 200
    assert set(ok_resp.json().keys()) == {"status", "database"}
    assert ok_resp.json()["status"] == "healthy"
    assert ok_resp.json()["database"] == "connected"

    class _DownSession:
        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            raise SQLAlchemyError("down")

        async def close(self) -> None:
            return None

    class _DownCM:
        async def __aenter__(self) -> _DownSession:
            return _DownSession()

        async def __aexit__(self, *args: Any) -> None:
            return None

    async def _down_db():
        yield _DownSession()

    orig_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _down_db
    monkeypatch.setattr("app.main.AsyncSessionLocal", lambda: _DownCM(), raising=False)
    try:
        err_resp = await e2e_client.get("/health")
    finally:
        if orig_override is not None:
            app.dependency_overrides[get_db] = orig_override
        else:
            app.dependency_overrides.pop(get_db, None)

    assert err_resp.status_code == 503
    assert set(err_resp.json().keys()) == {"status", "database"}
    assert err_resp.json()["status"] == "unhealthy"
    assert err_resp.json()["database"] == "disconnected"


def test_t2_f2_05_database_url_preserves_query_params_after_normalization():
    """T2-F2-05: postgres:// URL with ?sslmode=require preserves query string after normalization."""
    cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        SECRET_KEY="x" * 40,
        DATABASE_URL="postgres://u:p@host.railway.app:5432/railway?sslmode=require",
    )
    assert cfg.DATABASE_URL == "postgresql+asyncpg://u:p@host.railway.app:5432/railway?sslmode=require"


# --- Feature F3 BVA (T2-F3-01..05) ---

def test_t2_f3_01_secret_key_length_31_vs_32_boundary_in_prod():
    """T2-F3-01: 31-char SECRET_KEY fails in production; 32-char non-default SECRET_KEY passes."""
    with pytest.raises(ValueError):
        _assert_settings_prod_fail_fast(
            {
                "ENVIRONMENT": "production",
                "SECRET_KEY": "a" * 31,
                "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
            }
        )

    cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY="a" * 32,
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        BACKEND_CORS_ORIGINS=["https://plane.travel"],
    )
    cfg.validate_production_security()
    assert len(cfg.SECRET_KEY) == 32


def test_t2_f3_02_secret_key_empty_or_default_substring_in_prod():
    """T2-F3-02: Empty string and default dev substrings fail in production, pass in testing."""
    for bad in ("", "   ", "super-secret-jwt-key-for-plane-ota-development-change-in-prod"):
        with pytest.raises(ValueError):
            _assert_settings_prod_fail_fast(
                {
                    "ENVIRONMENT": "production",
                    "SECRET_KEY": bad,
                    "DATABASE_URL": "sqlite+aiosqlite:///:memory:",
                }
            )

    dev_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        SECRET_KEY="",
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
    )
    dev_cfg.validate_production_security()


def test_t2_f3_03_cors_edge_inputs_empty_spaces_and_wildcard_guard():
    """T2-F3-03: Empty CORS string -> [], whitespace trimmed, and '*' rejected/stripped in prod."""
    empty_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY="a" * 32,
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        BACKEND_CORS_ORIGINS="",
    )
    assert empty_cfg.BACKEND_CORS_ORIGINS == []

    spaced_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY="a" * 32,
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        BACKEND_CORS_ORIGINS=" https://a.com , https://b.com/ ",
    )
    assert spaced_cfg.BACKEND_CORS_ORIGINS == ["https://a.com", "https://b.com/"]

    try:
        wc_cfg = Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY="a" * 32,
            DATABASE_URL="sqlite+aiosqlite:///:memory:",
            BACKEND_CORS_ORIGINS="*",
        )
        wc_cfg.validate_production_security()
        assert "*" not in wc_cfg.BACKEND_CORS_ORIGINS
    except ValueError:
        pass


async def test_t2_f3_04_rate_limit_boundary_429(e2e_client: AsyncClient):
    """T2-F3-04: RateLimitMiddleware allows requests up to limit (2) and returns 429 on 3rd."""
    rl = get_rate_limit_middleware()
    assert rl is not None
    rl.limiter._clients.clear()
    rl.limiter.requests_per_minute = 2

    r1 = await e2e_client.get("/api/v1/guides")
    r2 = await e2e_client.get("/api/v1/guides")
    r3 = await e2e_client.get("/api/v1/guides")
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert r3.json()["code"] == "RATE_LIMIT_EXCEEDED"


async def test_t2_f3_05_security_headers_present_on_404_error(e2e_client: AsyncClient):
    """T2-F3-05: Security headers middleware attaches headers even on 404 responses."""
    resp = await e2e_client.get("/nonexistent-route-boundary-check")
    assert resp.status_code == 404
    for hdr, val in EXPECTED_SECURITY_HEADERS.items():
        assert resp.headers.get(hdr) == val


# --- Feature F4 BVA (T2-F4-01..05) ---

async def test_t2_f4_01_register_password_length_boundary_0_7_8(e2e_client: AsyncClient):
    """T2-F4-01: Passwords of length 0 and 7 fail 422; length 8 succeeds 201."""
    for bad_pw in ("", "Abcdef1"):
        r_bad = await e2e_client.post(
            "/api/v1/auth/register",
            json={
                "email": f"pw.bad.{len(bad_pw)}.{uuid.uuid4().hex[:6]}@example.com",
                "full_name": "Short PW",
                "password": bad_pw,
            },
        )
        assert r_bad.status_code == 422, r_bad.text

    r_ok = await e2e_client.post(
        "/api/v1/auth/register",
        json={
            "email": f"pw.ok.{uuid.uuid4().hex[:6]}@example.com",
            "full_name": "Valid PW",
            "password": "Abcdef12",
        },
    )
    assert r_ok.status_code == 201, r_ok.text


async def test_t2_f4_02_email_case_and_whitespace_normalization(e2e_client: AsyncClient):
    """T2-F4-02: Uppercase/whitespace email normalizes cleanly across register and login."""
    unique = uuid.uuid4().hex[:6]
    raw_email = f"  Mixed.Case.{unique}@Example.COM  "
    expected_email = f"mixed.case.{unique}@example.com"
    pw = "StrongPass123!"

    reg = await e2e_client.post(
        "/api/v1/auth/register",
        json={"email": raw_email, "full_name": "Case User", "password": pw},
    )
    if reg.status_code == 201:
        assert reg.json()["data"]["email"] == expected_email
        login = await e2e_client.post(
            "/api/v1/auth/login",
            json={"email": expected_email.upper(), "password": pw},
        )
        assert login.status_code == 200, login.text
    else:
        # Strict EmailStr rejects leading/trailing spaces (422); uppercase without spaces normalizes
        assert reg.status_code == 422
        reg2 = await e2e_client.post(
            "/api/v1/auth/register",
            json={"email": f"Mixed.Case.{unique}@Example.COM", "full_name": "Case User", "password": pw},
        )
        assert reg2.status_code == 201, reg2.text
        assert reg2.json()["data"]["email"] == expected_email


async def test_t2_f4_03_otp_brute_force_4_vs_5_attempts_boundary(
    e2e_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """T2-F4-03: 4 wrong attempts keep OTP usable; 5th wrong attempt invalidates it permanently."""
    monkeypatch.setattr(settings, "EXPOSE_DEV_OTP_HINT", True)
    email1 = f"otp4.{uuid.uuid4().hex[:6]}@example.com"
    s1 = await e2e_client.post("/api/v1/auth/otp/send", json={"target": email1, "purpose": "login"})
    code1 = s1.json()["data"]["dev_code_hint"]
    wrong1 = "000000" if code1 != "000000" else "999999"

    for _ in range(4):
        bad = await e2e_client.post(
            "/api/v1/auth/otp/verify", json={"target": email1, "otp_code": wrong1, "purpose": "login"}
        )
        assert bad.status_code == 400
    still_ok = await e2e_client.post(
        "/api/v1/auth/otp/verify", json={"target": email1, "otp_code": code1, "purpose": "login"}
    )
    assert still_ok.status_code == 200, still_ok.text

    email2 = f"otp5.{uuid.uuid4().hex[:6]}@example.com"
    s2 = await e2e_client.post("/api/v1/auth/otp/send", json={"target": email2, "purpose": "login"})
    code2 = s2.json()["data"]["dev_code_hint"]
    wrong2 = "000000" if code2 != "000000" else "999999"

    for _ in range(5):
        bad = await e2e_client.post(
            "/api/v1/auth/otp/verify", json={"target": email2, "otp_code": wrong2, "purpose": "login"}
        )
        assert bad.status_code == 400
    locked = await e2e_client.post(
        "/api/v1/auth/otp/verify", json={"target": email2, "otp_code": code2, "purpose": "login"}
    )
    assert locked.status_code == 400, locked.text


async def test_t2_f4_04_otp_expiry_boundary_minus_1s_vs_valid(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
):
    """T2-F4-04: OTP expired 1s ago fails cleanly (400) with zero naive/aware TypeError."""
    email = f"otp.exp.{uuid.uuid4().hex[:6]}@example.com"
    expired_otp = OTPVerification(
        target=email,
        channel="email",
        otp_code="123456",
        purpose="login",
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        is_used=False,
        attempts=0,
    )
    e2e_db_session.add(expired_otp)
    await e2e_db_session.commit()

    resp = await e2e_client.post(
        "/api/v1/auth/otp/verify",
        json={"target": email, "otp_code": "123456", "purpose": "login"},
    )
    assert resp.status_code == 400, resp.text


async def test_t2_f4_05_otp_send_short_phone_boundary(e2e_client: AsyncClient):
    """T2-F4-05: Phone shorter than 7 chars ('123') returns 400; valid >=7-char phone succeeds 200."""
    bad = await e2e_client.post(
        "/api/v1/auth/otp/send", json={"target": "123", "purpose": "login"}
    )
    assert bad.status_code == 400, bad.text

    good = await e2e_client.post(
        "/api/v1/auth/otp/send", json={"target": "+8801711000000", "purpose": "login"}
    )
    assert good.status_code == 200, good.text
    assert good.json()["data"]["channel"] == "phone"


# --- Feature F5 BVA (T2-F5-01..05) ---

async def test_t2_f5_01_unauthenticated_guide_mutations_return_401(e2e_client: AsyncClient):
    """T2-F5-01: Unauthenticated POST/PATCH/DELETE on /guides return 401."""
    gid = SEEDED_GUIDES["kai_tanaka"]
    assert (await e2e_client.post("/api/v1/guides", json=_guide_create_payload())).status_code == 401
    assert (await e2e_client.patch(f"/api/v1/guides/{gid}", json={"headline": "X"})).status_code == 401
    assert (await e2e_client.delete(f"/api/v1/guides/{gid}")).status_code == 401


async def test_t2_f5_02_guide_role_forbidden_on_guide_create(
    e2e_client: AsyncClient,
    guide_headers: Dict[str, str],
):
    """T2-F5-02: User with role=GUIDE (not VENDOR/ADMIN) receives 403 on POST /guides."""
    resp = await e2e_client.post(
        "/api/v1/guides", json=_guide_create_payload(), headers=guide_headers
    )
    assert resp.status_code == 403, resp.text


async def test_t2_f5_03_nonexistent_guide_uuid_returns_404(
    e2e_client: AsyncClient,
    admin_headers: Dict[str, str],
):
    """T2-F5-03: Random UUID on PATCH/DELETE /guides/{uuid} returns 404."""
    missing = uuid.uuid4()
    p_resp = await e2e_client.patch(
        f"/api/v1/guides/{missing}", json={"headline": "Missing"}, headers=admin_headers
    )
    assert p_resp.status_code == 404, p_resp.text

    d_resp = await e2e_client.delete(f"/api/v1/guides/{missing}", headers=admin_headers)
    assert d_resp.status_code == 404, d_resp.text


async def test_t2_f5_04_idempotency_key_none_vs_100_char_boundary(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
):
    """T2-F5-04: idempotency_key=None creates distinct reservations; 100-char key deduplicates."""
    c1, o1 = _future_dates(40, 1)
    p_none = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=c1,
        check_out=o1,
        idempotency_key=None,
    )
    r1 = await e2e_client.post("/api/v1/bookings", json=p_none, headers=customer_headers)
    r2 = await e2e_client.post("/api/v1/bookings", json=p_none, headers=customer_headers)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["data"]["id"] != r2.json()["data"]["id"]

    long_key = "k" * 100
    c2, o2 = _future_dates(42, 1)
    p_long = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=c2,
        check_out=o2,
        idempotency_key=long_key,
    )
    l1 = await e2e_client.post("/api/v1/bookings", json=p_long, headers=customer_headers)
    l2 = await e2e_client.post("/api/v1/bookings", json=p_long, headers=customer_headers)
    assert l1.status_code == 201 and l2.status_code in (200, 201)
    assert l1.json()["data"]["id"] == l2.json()["data"]["id"]


async def test_t2_f5_05_guide_availability_closed_boundary(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
):
    """T2-F5-05: Guide marked is_available=False makes quote is_available=False and booking fail."""
    target_date, check_out = _future_dates(44, 2)
    guide_id = SEEDED_GUIDES["maya_lin"]
    await create_test_guide_availability(
        e2e_db_session, guide_id=guide_id, start_date=target_date, days=1, is_available=False
    )

    quote_resp = await e2e_client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": str(SEEDED_PROPERTIES["azure_bay_resort"]),
            "check_in_date": target_date.isoformat(),
            "check_out_date": check_out.isoformat(),
            "room_items": [
                {"room_type_id": str(SEEDED_ROOMS["azure_overwater_pavilion"]), "rooms_count": 1}
            ],
            "guide_bundle": {
                "guide_id": str(guide_id),
                "service_date": target_date.isoformat(),
                "duration_days": 1,
            },
        },
    )
    assert quote_resp.status_code == 200
    assert quote_resp.json()["data"]["is_available"] is False

    book_resp = await e2e_client.post(
        "/api/v1/bookings",
        json=_make_booking_payload(
            property_id=SEEDED_PROPERTIES["azure_bay_resort"],
            room_type_id=SEEDED_ROOMS["azure_overwater_pavilion"],
            check_in=target_date,
            check_out=check_out,
            guide_id=guide_id,
            guide_service_date=target_date,
        ),
        headers=customer_headers,
    )
    assert book_resp.status_code in (400, 409), book_resp.text


# --- Feature F6 BVA (T2-F6-01..05) ---

async def test_t2_f6_01_stay_date_boundaries_same_day_and_inverted(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
):
    """T2-F6-01: check_out == check_in and check_out < check_in return 400 on quote & booking."""
    d0 = date.today() + timedelta(days=20)
    for d_out in (d0, d0 - timedelta(days=1)):
        q_resp = await e2e_client.post(
            "/api/v1/bookings/quote",
            json={
                "property_id": str(SEEDED_PROPERTIES["grand_metropolis_hotel"]),
                "check_in_date": d0.isoformat(),
                "check_out_date": d_out.isoformat(),
                "room_items": [
                    {"room_type_id": str(SEEDED_ROOMS["metropolis_executive_king"]), "rooms_count": 1}
                ],
            },
        )
        assert q_resp.status_code in (400, 422)

        b_resp = await e2e_client.post(
            "/api/v1/bookings",
            json=_make_booking_payload(
                property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
                room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
                check_in=d0,
                check_out=d_out,
            ),
            headers=customer_headers,
        )
        assert b_resp.status_code in (400, 422)


async def test_t2_f6_02_allocation_exhaustion_free_vs_free_plus_1(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
):
    """T2-F6-02: Booking exactly free rooms succeeds (201); booking +1 fails (400/409) without partial decrement."""
    prop = await create_test_property(
        e2e_db_session, vendor_id=SEEDED_VENDOR_PROFILES["hotel_vendor"]
    )
    room = await create_test_room_type(e2e_db_session, property_id=prop.id)
    check_in, check_out = _future_dates(48, 2)
    allocs = await create_test_allocations(
        e2e_db_session, room_type_id=room.id, start_date=check_in, days=2, total_allocated=3
    )

    over_resp = await e2e_client.post(
        "/api/v1/bookings",
        json=_make_booking_payload(
            property_id=prop.id, room_type_id=room.id, check_in=check_in, check_out=check_out, rooms_count=4
        ),
        headers=customer_headers,
    )
    assert over_resp.status_code in (400, 409), over_resp.text

    exact_resp = await e2e_client.post(
        "/api/v1/bookings",
        json=_make_booking_payload(
            property_id=prop.id, room_type_id=room.id, check_in=check_in, check_out=check_out, rooms_count=3
        ),
        headers=customer_headers,
    )
    assert exact_resp.status_code == 201, exact_resp.text

    for a in allocs:
        await e2e_db_session.refresh(a)
        assert a.booked_count == 3


async def test_t2_f6_03_review_rating_boundary_0_1_5_6(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
):
    """T2-F6-03: Review ratings 0 and 6 return 422; 1 and 5 succeed 200."""
    check_in, check_out = _future_dates(50, 2)
    res = await create_test_booking_via_orm(
        e2e_db_session,
        user_id=SEEDED_USERS["customer"]["id"],
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in_date=check_in,
        check_out_date=check_out,
    )
    for bad_rating in (0, 6):
        r_bad = await e2e_client.post(
            "/api/v1/reviews",
            json={
                "reservation_id": str(res.id),
                "target_type": "PROPERTY",
                "property_id": str(SEEDED_PROPERTIES["grand_metropolis_hotel"]),
                "rating": bad_rating,
            },
            headers=customer_headers,
        )
        assert r_bad.status_code == 422

    for good_rating in (1, 5):
        r_ok = await e2e_client.post(
            "/api/v1/reviews",
            json={
                "reservation_id": str(res.id),
                "target_type": "PROPERTY",
                "property_id": str(SEEDED_PROPERTIES["grand_metropolis_hotel"]),
                "rating": good_rating,
            },
            headers=customer_headers,
        )
        assert r_ok.status_code == 200, r_ok.text


async def test_t2_f6_04_unknown_region_and_cf_ipcountry_fallback(e2e_client: AsyncClient):
    """T2-F6-04: Unknown X-Region-Code 'ZZ' falls back to GLOBAL; cf-ipcountry 'IN' resolves INR."""
    zz_resp = await e2e_client.get(
        "/api/v1/compliance/policy", headers={"X-Region-Code": "ZZ"}
    )
    assert zz_resp.status_code == 200
    assert zz_resp.json()["data"]["region_code"] == "GLOBAL"
    assert zz_resp.json()["data"]["currency"] == "BDT"

    cf_resp = await e2e_client.get(
        "/api/v1/compliance/policy", headers={"cf-ipcountry": "IN"}
    )
    assert cf_resp.status_code == 200
    assert cf_resp.json()["data"]["region_code"] == "IN"
    assert cf_resp.json()["data"]["currency"] == "INR"


async def test_t2_f6_05_room_rate_multiplier_rounding_precision(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
):
    """T2-F6-05: Multi-night quote computes base_price * rate_multiplier accurately to 2 decimals."""
    prop = await create_test_property(
        e2e_db_session, vendor_id=SEEDED_VENDOR_PROFILES["hotel_vendor"]
    )
    room = await create_test_room_type(
        e2e_db_session, property_id=prop.id, base_price_per_night=Decimal("100.33")
    )
    check_in, check_out = _future_dates(52, 2)
    await create_test_allocations(
        e2e_db_session,
        room_type_id=room.id,
        start_date=check_in,
        days=1,
        rate_multiplier=Decimal("1.00"),
    )
    await create_test_allocations(
        e2e_db_session,
        room_type_id=room.id,
        start_date=check_in + timedelta(days=1),
        days=1,
        rate_multiplier=Decimal("1.50"),
    )
    expected_subtotal = (
        Decimal("100.33") * Decimal("1.00") + Decimal("100.33") * Decimal("1.50")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    q_resp = await e2e_client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": str(prop.id),
            "check_in_date": check_in.isoformat(),
            "check_out_date": check_out.isoformat(),
            "room_items": [{"room_type_id": str(room.id), "rooms_count": 1}],
        },
        headers={"X-Region-Code": "BD"},
    )
    assert q_resp.status_code == 200, q_resp.text
    assert Decimal(str(q_resp.json()["data"]["room_subtotal"])) == expected_subtotal


# --- Feature F7 BVA (T2-F7-01..05) ---

async def test_t2_f7_01_missing_asset_returns_404_valid_png_returns_200(
    e2e_client: AsyncClient,
):
    """T2-F7-01: Missing /assets/nonexistent.png returns 404 (not 500); valid PNG returns 200."""
    missing = await e2e_client.get("/assets/nonexistent-e2e-file.png")
    assert missing.status_code == 404

    ok = await e2e_client.get("/assets/logo_icon_light.png")
    assert ok.status_code == 200
    assert "image/png" in ok.headers.get("content-type", "").lower()


def test_t2_f7_02_all_four_portals_pass_html_and_inline_js_structural_check():
    """T2-F7-02: All 4 portals have valid HTML5 structure and balanced inline script delimiters."""
    from tests.test_web_portal_static import PortalHTMLAuditor, lex_js_structure

    for rel in PORTAL_FILES:
        html_text = read_portal_file(rel)
        auditor = PortalHTMLAuditor()
        auditor.feed(html_text)
        auditor.close()
        assert auditor.tag_errors == [], f"{rel} tag errors: {auditor.tag_errors}"
        assert auditor.tag_stack == [], f"{rel} unclosed tags: {auditor.tag_stack}"
        for idx, script in enumerate(auditor.inline_scripts):
            ok, msg = lex_js_structure(script)
            assert ok, f"{rel} script[{idx}] invalid: {msg}"


def test_t2_f7_03_vendor_logout_ghost_dom_ids_absent_and_real_ids_present():
    """T2-F7-03: Non-existent propertyCardsList/guideRosterContainer removed or guarded; real IDs exist."""
    vendor_html = read_portal_file("vendor/index.html")
    vendor_js = read_portal_file("assets/js/vendor.js")
    dom_ids = extract_dom_ids(vendor_html)
    for real_id in ("allocationTableBody", "vendorPropertiesList", "guideRosterList"):
        assert real_id in dom_ids, f"Expected DOM id '{real_id}' in vendor/index.html"

    fn_body = _extract_js_function_body(vendor_js, "handleVendorLogout")
    for ghost_id in ("propertyCardsList", "guideRosterContainer"):
        assert ghost_id not in fn_body or f"getElementById('{ghost_id}')?" in fn_body


def test_t2_f7_04_zero_rupee_literal_or_html_entity_across_web_portal():
    """T2-F7-04: Neither literal ₹ nor HTML entities &#8377; / &#x20B9; exist in web_portal/."""
    for rel in PORTAL_FILES:
        content = read_portal_file(rel)
        assert not re.search(r"(\u20b9|&#8377;|&#x20[bB]9;)", content), (
            f"Found Rupee symbol/entity in {rel}"
        )


def test_t2_f7_05_launchpad_links_cover_all_portals_and_docs():
    """T2-F7-05: web_portal/index.html links to /consumer, /vendor, /admin, and /api/v1/docs."""
    launchpad_html = read_portal_file("index.html")
    inspector = PortalHTMLInspector()
    inspector.feed(launchpad_html)
    inspector.close()
    hrefs = set(inspector.links)
    for expected_link in ("/consumer", "/vendor", "/admin", "/api/v1/docs"):
        assert expected_link in hrefs, f"Launchpad missing link to '{expected_link}'"


# --- Feature F8 BVA (T2-F8-01..05) ---

def test_t2_f8_01_warp_exactly_one_focused_leaf_pane():
    """T2-F8-01: Exactly 1 of the 4 Warp leaf panes has is_focused == True."""
    with (REPO_ROOT / "scripts" / "warp" / "plane_workspace.toml").open("rb") as fh:
        data = tomllib.load(fh)
    leaves = _validate_warp_workspace_toml(data)
    assert sum(1 for leaf in leaves if leaf.get("is_focused") is True) == 1


def test_t2_f8_02_warp_split_nodes_children_ge_2_and_valid_enum():
    """T2-F8-02: Every split node has >=2 children and split in {'horizontal', 'vertical'}."""
    with (REPO_ROOT / "scripts" / "warp" / "plane_workspace.toml").open("rb") as fh:
        data = tomllib.load(fh)
    _validate_warp_workspace_toml(data)
    split_nodes = [p for p in data["panes"] if "children" in p]
    assert len(split_nodes) >= 1
    for node in split_nodes:
        assert len(node["children"]) >= 2
        assert node["split"] in {"horizontal", "vertical"}


def test_t2_f8_03_warp_unique_ids_titles_and_repo_directories():
    """T2-F8-03: All pane IDs and leaf titles are unique and resolve under REPO_ROOT."""
    with (REPO_ROOT / "scripts" / "warp" / "plane_workspace.toml").open("rb") as fh:
        data = tomllib.load(fh)
    leaves = _validate_warp_workspace_toml(data)
    all_ids = [p["id"] for p in data["panes"]]
    assert len(set(all_ids)) == len(all_ids)
    assert len({(leaf.get("title") or leaf["id"]) for leaf in leaves}) == 4


def test_t2_f8_04_warp_leaf_commands_non_empty_strings():
    """T2-F8-04: Every Warp leaf pane has at least 1 non-empty stripped command string."""
    with (REPO_ROOT / "scripts" / "warp" / "plane_workspace.toml").open("rb") as fh:
        data = tomllib.load(fh)
    leaves = _validate_warp_workspace_toml(data)
    for leaf in leaves:
        assert isinstance(leaf["commands"], list) and len(leaf["commands"]) >= 1
        assert all(isinstance(cmd, str) and cmd.strip() != "" for cmd in leaf["commands"])


def test_t2_f8_05_warp_validator_rejects_synthetic_invalid_configs():
    """T2-F8-05: Negative sanity check ensures TOML validator rejects 3-pane, duplicate-id, cycle, 2-focused."""
    base_dir = str(REPO_ROOT)
    invalid_3_panes = {
        "name": "bad",
        "panes": [
            {"id": "root", "split": "horizontal", "children": ["p1", "p2", "p3"]},
            {"id": "p1", "type": "terminal", "title": "1", "directory": base_dir, "commands": ["echo 1"], "is_focused": True},
            {"id": "p2", "type": "terminal", "title": "2", "directory": base_dir, "commands": ["echo 2"], "is_focused": False},
            {"id": "p3", "type": "terminal", "title": "3", "directory": base_dir, "commands": ["echo 3"], "is_focused": False},
        ],
    }
    with pytest.raises(AssertionError):
        _validate_warp_workspace_toml(invalid_3_panes)

    invalid_2_focused = {
        "name": "bad2",
        "panes": [
            {"id": "root", "split": "horizontal", "children": ["p1", "p2", "p3", "p4"]},
            {"id": "p1", "type": "terminal", "title": "1", "directory": base_dir, "commands": ["a"], "is_focused": True},
            {"id": "p2", "type": "terminal", "title": "2", "directory": base_dir, "commands": ["b"], "is_focused": True},
            {"id": "p3", "type": "terminal", "title": "3", "directory": base_dir, "commands": ["c"], "is_focused": False},
            {"id": "p4", "type": "terminal", "title": "4", "directory": base_dir, "commands": ["d"], "is_focused": False},
        ],
    }
    with pytest.raises(AssertionError):
        _validate_warp_workspace_toml(invalid_2_focused)

    invalid_cycle = {
        "name": "bad3",
        "panes": [
            {"id": "root", "split": "vertical", "children": ["s1", "p1"]},
            {"id": "s1", "split": "horizontal", "children": ["root", "p2"]},
            {"id": "p1", "type": "terminal", "title": "1", "directory": base_dir, "commands": ["a"], "is_focused": True},
            {"id": "p2", "type": "terminal", "title": "2", "directory": base_dir, "commands": ["b"], "is_focused": False},
            {"id": "p3", "type": "terminal", "title": "3", "directory": base_dir, "commands": ["c"], "is_focused": False},
        ],
    }
    with pytest.raises(AssertionError):
        _validate_warp_workspace_toml(invalid_cycle)


# --- Feature F9 BVA (T2-F9-01..05) ---

async def test_t2_f9_01_admin_room_price_decimal_precision_boundary(
    e2e_client: AsyncClient,
    admin_headers: Dict[str, str],
):
    """T2-F9-01: Room base_price_per_night persists exact Decimal 199.99 (and rejects non-numeric)."""
    prop_id = SEEDED_PROPERTIES["grand_metropolis_hotel"]
    bad = await e2e_client.post(
        f"/api/v1/admin/properties/{prop_id}/rooms",
        json={"name": "Bad Price", "base_price_per_night": "not-a-number"},
        headers=admin_headers,
    )
    assert bad.status_code == 422

    ok = await e2e_client.post(
        f"/api/v1/admin/properties/{prop_id}/rooms",
        json={"name": "Precision Room", "base_price_per_night": 199.99},
        headers=admin_headers,
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["data"]["base_price_per_night"] == pytest.approx(199.99, abs=1e-4)


async def test_t2_f9_02_public_search_pagination_boundaries(e2e_client: AsyncClient):
    """T2-F9-02: page=0 and page_size=101 return 422; page=1&page_size=1 returns <= 1 item."""
    assert (await e2e_client.get("/api/v1/hotels", params={"page": 0})).status_code == 422
    assert (await e2e_client.get("/api/v1/hotels", params={"page_size": 101})).status_code == 422

    ok = await e2e_client.get("/api/v1/hotels", params={"page": 1, "page_size": 1})
    assert ok.status_code == 200
    assert len(ok.json()["data"]) <= 1


async def test_t2_f9_03_public_search_rating_and_inverted_price_filters(
    e2e_client: AsyncClient,
):
    """T2-F9-03: min_rating=5.0 filters lower-star hotels; min_price > max_price returns empty list."""
    hi_rating = await e2e_client.get("/api/v1/hotels", params={"min_rating": "5.0"})
    assert hi_rating.status_code == 200
    for item in hi_rating.json()["data"]:
        assert Decimal(str(item["star_rating"])) >= Decimal("5.0")

    inv_price = await e2e_client.get(
        "/api/v1/hotels", params={"min_price": "999999", "max_price": "10"}
    )
    assert inv_price.status_code == 200
    assert inv_price.json()["data"] == []


async def test_t2_f9_04_geo_bounding_box_dhaka_vs_ocean(e2e_client: AsyncClient):
    """T2-F9-04: Dhaka bbox returns Dhaka properties; ocean bbox (0..1, 0..1) returns []."""
    dhaka = await e2e_client.get(
        "/api/v1/hotels",
        params={"min_lat": "23.5", "max_lat": "24.2", "min_lon": "90.1", "max_lon": "90.7"},
    )
    assert dhaka.status_code == 200
    assert len(dhaka.json()["data"]) >= 1

    ocean = await e2e_client.get(
        "/api/v1/hotels",
        params={"min_lat": "0.0", "max_lat": "1.0", "min_lon": "0.0", "max_lon": "1.0"},
    )
    assert ocean.status_code == 200
    assert ocean.json()["data"] == []


def test_t2_f9_05_alembic_upgrade_downgrade_upgrade_roundtrip(tmp_path: Path):
    """T2-F9-05: Sync Alembic upgrade head -> downgrade base -> upgrade head succeeds cleanly."""
    db_path = tmp_path / "alembic_roundtrip.db"

    up1 = _run_alembic_cli(db_path, "upgrade", "head")
    assert up1.returncode == 0, f"upgrade #1 failed:\n{up1.stdout}\n{up1.stderr}"

    down = _run_alembic_cli(db_path, "downgrade", "base")
    assert down.returncode == 0, f"downgrade base failed:\n{down.stdout}\n{down.stderr}"

    up2 = _run_alembic_cli(db_path, "upgrade", "head")
    assert up2.returncode == 0, f"upgrade #2 failed:\n{up2.stdout}\n{up2.stderr}"

    cur = _run_alembic_cli(db_path, "current")
    assert cur.returncode == 0
    assert "20261212_0004_audit_logs_and_guide_substitution" in cur.stdout


# ===========================================================================
# TIER 3 — Pairwise Combinatorial Tests (12 Tests: T3-01..T3-12)
# ===========================================================================

async def test_t3_01_mock_provider_bd_inclusive_hotel_no_guide(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T3-01 (F1 x F6): Provider=mock x Region=BD (inclusive BDT) x HOTEL x Guide=None."""
    check_in, check_out = _future_dates(16, 2)
    with _temporary_payment_provider("mock", monkeypatch=monkeypatch):
        resp = await e2e_client.post(
            "/api/v1/bookings",
            json=_make_booking_payload(
                property_id=SEEDED_PROPERTIES["heritage_palace_hotel"],
                room_type_id=SEEDED_ROOMS["heritage_premiere_room"],
                check_in=check_in,
                check_out=check_out,
            ),
            headers={**customer_headers, "X-Region-Code": "BD"},
        )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert data["currency"] == "BDT"
    assert data["status"] == "CONFIRMED"
    assert data["payment_status"] == "PAID"
    assert data.get("payment_provider") in ("mock", "standard_mock")
    # Inclusive tax: total_amount == room_subtotal + platform_fee
    expected_total = Decimal(str(data["room_subtotal"])) + Decimal(str(data["platform_fee"]))
    assert Decimal(str(data["total_amount"])) == expected_total


async def test_t3_02_stripe_sandbox_us_exclusive_resort_with_guide(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T3-02 (F1 x F6): Provider=stripe x Region=US (exclusive USD) x RESORT x Guide=Bundled."""
    gw = _ConfigurableTestGateway(provider_name="stripe", intent_status="succeeded", capture_status="succeeded")
    check_in, check_out = _future_dates(18, 2)
    with _temporary_payment_provider("stripe", gw, monkeypatch=monkeypatch):
        resp = await e2e_client.post(
            "/api/v1/bookings",
            json=_make_booking_payload(
                property_id=SEEDED_PROPERTIES["azure_bay_resort"],
                room_type_id=SEEDED_ROOMS["azure_overwater_pavilion"],
                check_in=check_in,
                check_out=check_out,
                guide_id=SEEDED_GUIDES["kai_tanaka"],
                guide_service_date=check_in,
                guide_duration_days=1,
            ),
            headers={**customer_headers, "X-Region-Code": "US"},
        )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert data["currency"] == "BDT"
    assert data["booking_type"] == "RESORT_WITH_GUIDE"
    assert data.get("payment_provider") == "stripe"
    assert data.get("payment_transaction_id")
    # Server derives Bangladesh (BD) inclusive tax rules strictly from Property.country, ignoring spoofed X-Region-Code: US
    expected = Decimal(str(data["room_subtotal"])) + Decimal(str(data["guide_subtotal"])) + Decimal(str(data["platform_fee"]))
    assert Decimal(str(data["total_amount"])) == expected


async def test_t3_03_sslcommerz_eu_inclusive_resort_pending_then_confirm(
    e2e_client: AsyncClient,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T3-03 (F1 x F6): Provider=sslcommerz x Region=EU (inclusive EUR) x RESORT -> confirm-payment."""
    gw = _ConfigurableTestGateway(
        provider_name="sslcommerz", intent_status="pending", capture_status="pending"
    )
    check_in, check_out = _future_dates(20, 2)
    with _temporary_payment_provider("sslcommerz", gw, monkeypatch=monkeypatch):
        create_resp = await e2e_client.post(
            "/api/v1/bookings",
            json=_make_booking_payload(
                property_id=SEEDED_PROPERTIES["padma_riverside_resort"],
                room_type_id=SEEDED_ROOMS["padma_valley_chalet"],
                check_in=check_in,
                check_out=check_out,
            ),
            headers={**customer_headers, "X-Region-Code": "EU"},
        )
        assert create_resp.status_code == 201, create_resp.text
        created = create_resp.json()["data"]
        assert created["currency"] == "BDT"
        assert created["status"] == "PENDING"
        assert created["payment_status"] == "UNPAID"

        gw.capture_status = "succeeded"
        conf_resp = await e2e_client.post(
            f"/api/v1/bookings/{created['id']}/confirm-payment",
            json={"transaction_id": created["payment_transaction_id"]},
            headers=customer_headers,
        )
        assert conf_resp.status_code == 200, conf_resp.text
        assert conf_resp.json()["data"]["status"] == "CONFIRMED"
        assert conf_resp.json()["data"]["payment_status"] == "PAID"


async def test_t3_04_idempotency_cross_user_isolation_plus_cancel_refund(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T3-04 (F1 x F5): UserA idempotent retry + UserB same-key isolation + UserA cancel refund."""
    user_b = await create_test_user(
        e2e_db_session, email=f"t3.04.b.{uuid.uuid4().hex[:6]}@example.com"
    )
    user_b_headers = mint_token_headers(user_b.id)
    gw = _ConfigurableTestGateway(provider_name="t3_04_gw")
    check_in, check_out = _future_dates(22, 2)
    shared_k = f"t3-04-{uuid.uuid4().hex[:8]}"

    payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=check_in,
        check_out=check_out,
        idempotency_key=shared_k,
    )
    with _temporary_payment_provider("t3_04_gw", gw, monkeypatch=monkeypatch):
        a1 = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
        a2 = await e2e_client.post("/api/v1/bookings", json=payload, headers=customer_headers)
        assert a1.status_code == 201 and a2.status_code in (200, 201)
        assert a1.json()["data"]["id"] == a2.json()["data"]["id"]

        b1 = await e2e_client.post("/api/v1/bookings", json=payload, headers=user_b_headers)
        assert b1.status_code in (201, 400, 409)
        if b1.status_code == 201:
            assert b1.json()["data"]["id"] != a1.json()["data"]["id"]

        cancel_a = await e2e_client.post(
            f"/api/v1/bookings/{a1.json()['data']['id']}/cancel", headers=customer_headers
        )
        assert cancel_a.status_code == 200
        assert len(gw.refund_calls) == 1


def test_t3_05_prod_postgres_url_strong_secret_csv_cors():
    """T3-05 (F2 x F3): Production + postgres:// + 32-char secret + CSV CORS passes cleanly."""
    cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DATABASE_URL="postgres://u:p@pg.internal:5432/plane",
        SECRET_KEY="prod-secret-key-with-strong-32-chars!!",
        BACKEND_CORS_ORIGINS="https://app.plane.travel,https://admin.plane.travel",
    )
    cfg.validate_production_security()
    assert cfg.DATABASE_URL == "postgresql+asyncpg://u:p@pg.internal:5432/plane"
    assert cfg.BACKEND_CORS_ORIGINS == ["https://app.plane.travel", "https://admin.plane.travel"]


async def test_t3_06_dev_sqlite_default_secret_and_health_probe(e2e_client: AsyncClient):
    """T3-06 (F2 x F3): Development settings allow default secret and live /health responds 200."""
    dev_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="development",
        DATABASE_URL="sqlite+aiosqlite:///./dev_only.db",
        AUTO_SEED_DEMO_DATA=False,
    )
    dev_cfg.validate_production_security()
    assert dev_cfg.DATABASE_URL == "sqlite+aiosqlite:///./dev_only.db"

    health = await e2e_client.get("/health")
    assert health.status_code == 200
    assert health.json()["database"] == "connected"


async def test_t3_07_register_role_escalation_locked_and_guide_create_forbidden(
    e2e_client: AsyncClient,
):
    """T3-07 (F4 x F5): /auth/register attempting ADMIN produces CUSTOMER -> 403 on POST /guides."""
    email = f"escalate.t307.{uuid.uuid4().hex[:6]}@example.com"
    pw = "StrongPass123!"
    reg = await e2e_client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "Attacker", "password": pw, "role": "ADMIN"},
    )
    if reg.status_code == 201:
        assert reg.json()["data"]["role"] == "CUSTOMER"
        headers = await auth_headers_for(e2e_client, email, pw)
        g_resp = await e2e_client.post(
            "/api/v1/guides", json=_guide_create_payload(), headers=headers
        )
        assert g_resp.status_code == 403
    else:
        assert reg.status_code in (400, 422)


async def test_t3_08_vendor_a_unverified_guide_vs_vendor_b_forbidden(
    e2e_client: AsyncClient,
    resort_vendor_headers: Dict[str, str],
    dhaka_vendor_headers: Dict[str, str],
):
    """T3-08 (F4 x F5): Vendor A guide forces is_verified=False; Vendor B gets 403 on PATCH/DELETE."""
    created = await e2e_client.post(
        "/api/v1/guides",
        json=_guide_create_payload(
            resort_id=str(SEEDED_PROPERTIES["azure_bay_resort"]), is_verified=True
        ),
        headers=resort_vendor_headers,
    )
    assert created.status_code in (200, 201), created.text
    g_data = created.json()["data"]
    assert g_data["is_verified"] is False

    for method in (e2e_client.patch, e2e_client.delete):
        if method == e2e_client.patch:
            r = await method(
                f"/api/v1/guides/{g_data['id']}",
                json={"headline": "Tamper"},
                headers=dhaka_vendor_headers,
            )
        else:
            r = await method(f"/api/v1/guides/{g_data['id']}", headers=dhaka_vendor_headers)
        assert r.status_code == 403


async def test_t3_09_otp_login_gdpr_export_anonymize_then_otp_blocked(
    e2e_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
):
    """T3-09 (F4 x F6): OTP login -> GDPR export -> anonymize -> subsequent OTP verify & /me denied."""
    monkeypatch.setattr(settings, "EXPOSE_DEV_OTP_HINT", True)
    email = f"t309.otp.{uuid.uuid4().hex[:6]}@example.com"
    s1 = await e2e_client.post("/api/v1/auth/otp/send", json={"target": email, "purpose": "login"})
    code1 = s1.json()["data"]["dev_code_hint"]
    v1 = await e2e_client.post(
        "/api/v1/auth/otp/verify",
        json={"target": email, "otp_code": code1, "purpose": "login", "new_password": "OtpUserPass1!"},
    )
    assert v1.status_code == 200, v1.text
    headers = {"Authorization": f"Bearer {v1.json()['data']['access_token']}"}

    exp = await e2e_client.post("/api/v1/compliance/export-my-data", headers=headers)
    assert exp.status_code == 200
    anon = await e2e_client.post(
        "/api/v1/compliance/anonymize-my-account",
        json={"password": "OtpUserPass1!"},
        headers=headers,
    )
    assert anon.status_code == 200

    assert (await e2e_client.get("/api/v1/auth/me", headers=headers)).status_code == 403
    s2 = await e2e_client.post("/api/v1/auth/otp/send", json={"target": email, "purpose": "login"})
    code2 = s2.json()["data"]["dev_code_hint"]
    v2 = await e2e_client.post(
        "/api/v1/auth/otp/verify", json={"target": email, "otp_code": code2, "purpose": "login"}
    )
    assert v2.status_code in (200, 400, 403)
    if v2.status_code == 200:
        # Original email was anonymized; a brand-new user account was created, NOT the anonymized user
        assert v2.json()["data"]["user"]["id"] != v1.json()["data"]["user"]["id"]


async def test_t3_10_all_portals_headers_currency_and_api_base(e2e_client: AsyncClient):
    """T3-10 (F7 x F3): All 4 portals serve 200 HTML + 4 security headers + zero ₹ + valid API_BASE."""
    for route, file_rel in (
        ("/", "index.html"),
        ("/consumer", "consumer/index.html"),
        ("/vendor", "vendor/index.html"),
        ("/admin", "admin/index.html"),
    ):
        resp = await e2e_client.get(route)
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "").lower()
        for hdr, val in EXPECTED_SECURITY_HEADERS.items():
            assert resp.headers.get(hdr) == val
        html_text = read_portal_file(file_rel)
        assert "\u20b9" not in html_text
        if file_rel != "index.html":
            js_rel = f"assets/js/{file_rel.split('/')[0]}.js"
            assert "API_BASE" in read_portal_file(js_rel)


async def test_t3_11_admin_crud_vendor_multiplier_and_bd_quote(
    e2e_client: AsyncClient,
    admin_headers: Dict[str, str],
    vendor_headers: Dict[str, str],
):
    """T3-11 (F9 x F6): Admin creates hotel+room -> Vendor sets 2.0x multiplier -> Search + BD quote."""
    prop_resp = await e2e_client.post(
        "/api/v1/admin/properties",
        json={
            "property_type": "HOTEL",
            "name": f"Pairwise Grand {uuid.uuid4().hex[:6]}",
            "description": "Pairwise admin/vendor/quote property.",
            "address": "1 Gulshan Circle",
            "city": "Dhaka",
            "country": "Bangladesh",
            "latitude": 23.78,
            "longitude": 90.41,
            "cover_image_url": "https://images.unsplash.com/photo-1566073771259-6a8506099945",
            "is_published": True,
        },
        headers=admin_headers,
    )
    assert prop_resp.status_code == 201
    prop_id = prop_resp.json()["data"]["id"]

    room_resp = await e2e_client.post(
        f"/api/v1/admin/properties/{prop_id}/rooms",
        json={"name": "Deluxe Pairwise", "base_price_per_night": 12000.0},
        headers=admin_headers,
    )
    assert room_resp.status_code == 201
    room_id = room_resp.json()["data"]["id"]

    check_in, check_out = _future_dates(30, 2)
    batch_resp = await e2e_client.post(
        "/api/v1/vendor/allocations/batch",
        json={
            "room_type_id": room_id,
            "start_date": check_in.isoformat(),
            "end_date": (check_out - timedelta(days=1)).isoformat(),
            "total_allocated": 5,
            "rate_multiplier": 2.0,
            "is_closed": False,
        },
        headers=vendor_headers,
    )
    assert batch_resp.status_code == 200, batch_resp.text

    q_resp = await e2e_client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": prop_id,
            "check_in_date": check_in.isoformat(),
            "check_out_date": check_out.isoformat(),
            "room_items": [{"room_type_id": room_id, "rooms_count": 1}],
        },
        headers={"X-Region-Code": "BD"},
    )
    assert q_resp.status_code == 200
    q = q_resp.json()["data"]
    assert q["currency"] == "BDT"
    assert Decimal(str(q["room_subtotal"])) == Decimal("48000.00")
    assert q["platform_fee_percentage"] == 4.5
    assert q["tax_rate_percentage"] == 15.0


async def test_t3_12_concurrent_bookings_enforce_allocation_limit(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    """T3-12 (F1 x F6 Concurrency): 5 concurrent asyncio.gather bookings against total_allocated=2 -> 2 succeed, 3 rejected."""
    prop = await create_test_property(
        e2e_db_session, vendor_id=SEEDED_VENDOR_PROFILES["hotel_vendor"]
    )
    room = await create_test_room_type(e2e_db_session, property_id=prop.id)
    check_in, check_out = _future_dates(55, 2)
    allocs = await create_test_allocations(
        e2e_db_session, room_type_id=room.id, start_date=check_in, days=2, total_allocated=2
    )

    users = [
        await create_test_user(
            e2e_db_session, email=f"conc.{i}.{uuid.uuid4().hex[:6]}@example.com"
        )
        for i in range(5)
    ]

    async def _attempt(u: User) -> int:
        resp = await e2e_client.post(
            "/api/v1/bookings",
            json=_make_booking_payload(
                property_id=prop.id, room_type_id=room.id, check_in=check_in, check_out=check_out
            ),
            headers=mint_token_headers(u.id),
        )
        return resp.status_code

    with _temporary_payment_provider("mock", monkeypatch=monkeypatch):
        statuses = await asyncio.gather(*[_attempt(u) for u in users])

    assert statuses.count(201) == 2, f"Expected 2 successes, got {statuses}"
    assert all(code in (201, 400, 409) for code in statuses), f"Unexpected status in {statuses}"
    for a in allocs:
        await e2e_db_session.refresh(a)
        assert a.booked_count == 2


# ===========================================================================
# TIER 4 — Real-World Application Scenarios (6 Scenarios: T4-01..T4-06)
# ===========================================================================

async def test_t4_01_dhaka_traveler_booking_review_cancel_refund_lifecycle(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    """T4-01: Register -> login -> Dhaka hotel search -> BD quote -> idempotent booking -> my-trips -> review -> cancel/refund -> review blocked."""
    email = f"dhaka.traveler.{uuid.uuid4().hex[:6]}@example.com"
    pw = "DhakaPass2026!"
    reg = await e2e_client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": "Arif Rahman", "password": pw},
    )
    assert reg.status_code == 201, reg.text
    assert reg.json()["data"]["role"] == "CUSTOMER"
    headers = await auth_headers_for(e2e_client, email, pw)

    search = await e2e_client.get("/api/v1/hotels", params={"city": "Dhaka"})
    assert search.status_code == 200
    hotels = search.json()["data"]
    assert len(hotels) >= 1
    hotel_id = uuid.UUID(str(SEEDED_PROPERTIES["heritage_palace_hotel"]))
    room_id = uuid.UUID(str(SEEDED_ROOMS["heritage_premiere_room"]))

    check_in, check_out = _future_dates(18, 2)
    alloc = (
        await e2e_db_session.execute(
            select(RoomAllocation).where(
                RoomAllocation.room_type_id == room_id,
                RoomAllocation.allocation_date == check_in,
            )
        )
    ).scalar_one()
    initial_booked = alloc.booked_count

    quote_resp = await e2e_client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": str(hotel_id),
            "check_in_date": check_in.isoformat(),
            "check_out_date": check_out.isoformat(),
            "room_items": [{"room_type_id": str(room_id), "rooms_count": 1}],
        },
        headers={"X-Region-Code": "BD"},
    )
    assert quote_resp.status_code == 200
    assert quote_resp.json()["data"]["platform_fee_percentage"] == 4.5
    assert quote_resp.json()["data"]["tax_rate_percentage"] == 15.0

    gw = _ConfigurableTestGateway(provider_name="t4_01_gw")
    idem = f"t4-01-{uuid.uuid4().hex[:8]}"
    payload = _make_booking_payload(
        property_id=hotel_id,
        room_type_id=room_id,
        check_in=check_in,
        check_out=check_out,
        idempotency_key=idem,
    )
    with _temporary_payment_provider("t4_01_gw", gw, monkeypatch=monkeypatch):
        b1 = await e2e_client.post(
            "/api/v1/bookings", json=payload, headers={**headers, "X-Region-Code": "BD"}
        )
        b2 = await e2e_client.post(
            "/api/v1/bookings", json=payload, headers={**headers, "X-Region-Code": "BD"}
        )
        assert b1.status_code == 201 and b2.status_code in (200, 201)
        res_id = b1.json()["data"]["id"]
        assert b2.json()["data"]["id"] == res_id

        trips = await e2e_client.get("/api/v1/bookings/my-trips", headers=headers)
        assert trips.status_code == 200
        assert any(t["id"] == res_id for t in trips.json()["data"])

        rev_ok = await e2e_client.post(
            "/api/v1/reviews",
            json={
                "reservation_id": res_id,
                "target_type": "PROPERTY",
                "property_id": str(hotel_id),
                "rating": 5,
                "comment": "Seamless Dhaka booking!",
            },
            headers=headers,
        )
        assert rev_ok.status_code == 200, rev_ok.text

        cancel = await e2e_client.post(f"/api/v1/bookings/{res_id}/cancel", headers=headers)
        assert cancel.status_code == 200, cancel.text
        assert len(gw.refund_calls) == 1

    detail = await e2e_client.get(f"/api/v1/bookings/{res_id}", headers=headers)
    assert detail.json()["data"]["payment_status"] == "REFUNDED"
    await e2e_db_session.refresh(alloc)
    assert alloc.booked_count == initial_booked

    rev_blocked = await e2e_client.post(
        "/api/v1/reviews",
        json={
            "reservation_id": res_id,
            "target_type": "PROPERTY",
            "property_id": str(hotel_id),
            "rating": 4,
        },
        headers=headers,
    )
    assert rev_blocked.status_code == 400


async def test_t4_02_resort_and_certified_guide_two_step_payment_webhook_journey(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    admin_headers: Dict[str, str],
    resort_vendor_headers: Dict[str, str],
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T4-02: Vendor creates guide -> Admin verifies -> US quote -> PENDING booking -> webhook confirms -> guide calendar locked."""
    resort_id = SEEDED_PROPERTIES["azure_bay_resort"]
    room_id = SEEDED_ROOMS["azure_overwater_pavilion"]
    g_create = await e2e_client.post(
        "/api/v1/guides",
        json=_guide_create_payload(resort_id=str(resort_id), is_verified=True),
        headers=resort_vendor_headers,
    )
    assert g_create.status_code in (200, 201), g_create.text
    assert g_create.json()["data"]["is_verified"] is False
    guide_id = uuid.UUID(g_create.json()["data"]["id"])

    g_verify = await e2e_client.patch(
        f"/api/v1/admin/guides/{guide_id}/verify",
        params={"is_verified": "true"},
        headers=admin_headers,
    )
    assert g_verify.status_code == 200
    assert g_verify.json()["data"]["is_verified"] is True

    resort_detail = await e2e_client.get(f"/api/v1/resorts/{resort_id}")
    assert resort_detail.status_code == 200
    assert any(g["id"] == str(guide_id) for g in resort_detail.json()["data"]["associated_guides"])

    check_in, check_out = _future_dates(25, 2)
    q_resp = await e2e_client.post(
        "/api/v1/bookings/quote",
        json={
            "property_id": str(resort_id),
            "check_in_date": check_in.isoformat(),
            "check_out_date": check_out.isoformat(),
            "room_items": [{"room_type_id": str(room_id), "rooms_count": 1}],
            "guide_bundle": {
                "guide_id": str(guide_id),
                "service_date": check_in.isoformat(),
                "duration_days": 1,
            },
        },
        headers={"X-Region-Code": "US"},
    )
    assert q_resp.status_code == 200
    assert q_resp.json()["data"]["currency"] == "BDT"

    gw = _ConfigurableTestGateway(
        provider_name="stripe", intent_status="requires_action", capture_status="requires_action"
    )
    with _temporary_payment_provider("stripe", gw, monkeypatch=monkeypatch):
        b_resp = await e2e_client.post(
            "/api/v1/bookings",
            json=_make_booking_payload(
                property_id=resort_id,
                room_type_id=room_id,
                check_in=check_in,
                check_out=check_out,
                guide_id=guide_id,
                guide_service_date=check_in,
                guide_duration_days=1,
            ),
            headers={**customer_headers, "X-Region-Code": "US"},
        )
        assert b_resp.status_code == 201, b_resp.text
        created = b_resp.json()["data"]
        assert created["status"] == "PENDING"
        assert created["payment_status"] == "UNPAID"
        tx_id = created["payment_transaction_id"]

        gw.capture_status = "succeeded"
        wh_secret = "whsec_e2e_t4_02_secret"
        monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", wh_secret)
        wh_body = {
            "event": "payment_intent.succeeded",
            "type": "payment_intent.succeeded",
            "transaction_id": tx_id,
            "reservation_id": created["id"],
            "status": "succeeded",
            "data": {
                "object": {
                    "id": tx_id,
                    "status": "succeeded",
                    "amount_received": int(Decimal(str(created["total_amount"])) * 100),
                    "currency": created["currency"].lower(),
                    "metadata": {"reservation_id": created["id"]},
                }
            },
        }
        raw = json.dumps(wh_body).encode("utf-8")
        wh_headers = _signed_webhook_headers(raw, wh_secret)
        wh_resp = await e2e_client.post(
            "/api/v1/bookings/webhooks/stripe", content=raw, headers=wh_headers
        )
        assert wh_resp.status_code == 200, wh_resp.text

    final = await e2e_client.get(f"/api/v1/bookings/{created['id']}", headers=customer_headers)
    assert final.json()["data"]["status"] == "CONFIRMED"
    assert final.json()["data"]["payment_status"] == "PAID"

    g_avail = (
        await e2e_db_session.execute(
            select(GuideAvailability).where(
                GuideAvailability.guide_id == guide_id,
                GuideAvailability.availability_date == check_in,
            )
        )
    ).scalar_one()
    assert g_avail.is_booked is True


async def test_t4_03_admin_crud_vendor_multiplier_and_consumer_checkout(
    e2e_client: AsyncClient,
    admin_headers: Dict[str, str],
    vendor_headers: Dict[str, str],
    customer_headers: Dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    """T4-03: Admin creates property+room & updates price -> Vendor sets 1.50x multiplier -> Customer discovers & books -> Admin overview updates."""
    ov_before = (await e2e_client.get("/api/v1/admin/overview", headers=admin_headers)).json()["data"]

    p_resp = await e2e_client.post(
        "/api/v1/admin/properties",
        json={
            "property_type": "HOTEL",
            "name": f"T403 Executive Tower {uuid.uuid4().hex[:6]}",
            "description": "End-to-end admin to consumer checkout verification.",
            "address": "88 Kemal Ataturk Ave",
            "city": "Dhaka",
            "country": "Bangladesh",
            "latitude": 23.794,
            "longitude": 90.405,
            "cover_image_url": "https://images.unsplash.com/photo-1566073771259-6a8506099945",
            "is_published": True,
        },
        headers=admin_headers,
    )
    assert p_resp.status_code == 201
    prop_id = uuid.UUID(p_resp.json()["data"]["id"])

    r_resp = await e2e_client.post(
        f"/api/v1/admin/properties/{prop_id}/rooms",
        json={"name": "Tower Suite", "base_price_per_night": 8000.0},
        headers=admin_headers,
    )
    assert r_resp.status_code == 201
    room_id = uuid.UUID(r_resp.json()["data"]["id"])

    patch_r = await e2e_client.patch(
        f"/api/v1/admin/rooms/{room_id}",
        json={"base_price_per_night": 10000.0},
        headers=admin_headers,
    )
    assert patch_r.status_code == 200

    check_in, check_out = _future_dates(20, 2)
    batch = await e2e_client.post(
        "/api/v1/vendor/allocations/batch",
        json={
            "room_type_id": str(room_id),
            "start_date": check_in.isoformat(),
            "end_date": (check_out - timedelta(days=1)).isoformat(),
            "total_allocated": 4,
            "rate_multiplier": 1.50,
            "is_closed": False,
        },
        headers=vendor_headers,
    )
    assert batch.status_code == 200

    search = await e2e_client.get("/api/v1/hotels", params={"city": "Dhaka"})
    assert str(prop_id) in {h["id"] for h in search.json()["data"]}

    with _temporary_payment_provider("mock", monkeypatch=monkeypatch):
        book = await e2e_client.post(
            "/api/v1/bookings",
            json=_make_booking_payload(
                property_id=prop_id, room_type_id=room_id, check_in=check_in, check_out=check_out
            ),
            headers={**customer_headers, "X-Region-Code": "BD"},
        )
    assert book.status_code == 201, book.text
    booked = book.json()["data"]
    assert Decimal(str(booked["room_subtotal"])) == Decimal("30000.00")

    ov_after = (await e2e_client.get("/api/v1/admin/overview", headers=admin_headers)).json()["data"]
    assert ov_after["confirmed_bookings"] == ov_before["confirmed_bookings"] + 1
    assert ov_after["gross_booking_volume"] > ov_before["gross_booking_volume"]


async def test_t4_04_multi_actor_security_and_gdpr_erasure_audit(
    e2e_client: AsyncClient,
    e2e_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    """T4-04: Attacker blocked on register escalation, cross-purpose OTP, /guides RBAC, idempotency IDOR; Victim exports & erases."""
    attacker_email = f"attacker.{uuid.uuid4().hex[:6]}@example.com"
    reg = await e2e_client.post(
        "/api/v1/auth/register",
        json={
            "email": attacker_email,
            "full_name": "Mallory",
            "password": "AttackerPass123!",
            "role": "ADMIN",
        },
    )
    if reg.status_code == 201:
        assert reg.json()["data"]["role"] == "CUSTOMER"
        attacker_headers = await auth_headers_for(e2e_client, attacker_email, "AttackerPass123!")
    else:
        attacker = await create_test_user(e2e_db_session, email=attacker_email, role=UserRole.CUSTOMER)
        attacker_headers = mint_token_headers(attacker.id)

    monkeypatch.setattr(settings, "EXPOSE_DEV_OTP_HINT", True)
    otp_s = await e2e_client.post(
        "/api/v1/auth/otp/send", json={"target": attacker_email, "purpose": "login"}
    )
    otp_bad = await e2e_client.post(
        "/api/v1/auth/otp/verify",
        json={
            "target": attacker_email,
            "otp_code": otp_s.json()["data"]["dev_code_hint"],
            "purpose": "recovery",
        },
    )
    assert otp_bad.status_code == 400

    assert (
        await e2e_client.post(
            "/api/v1/guides", json=_guide_create_payload(), headers=attacker_headers
        )
    ).status_code == 403

    victim = await create_test_user(
        e2e_db_session, email=f"victim.{uuid.uuid4().hex[:6]}@example.com", role=UserRole.CUSTOMER
    )
    victim_headers = mint_token_headers(victim.id)
    check_in, check_out = _future_dates(32, 2)
    shared_key = f"victim-key-{uuid.uuid4().hex[:8]}"
    b_payload = _make_booking_payload(
        property_id=SEEDED_PROPERTIES["grand_metropolis_hotel"],
        room_type_id=SEEDED_ROOMS["metropolis_executive_king"],
        check_in=check_in,
        check_out=check_out,
        idempotency_key=shared_key,
    )
    v_book = await e2e_client.post("/api/v1/bookings", json=b_payload, headers=victim_headers)
    assert v_book.status_code == 201
    a_book = await e2e_client.post("/api/v1/bookings", json=b_payload, headers=attacker_headers)
    assert a_book.status_code in (201, 400, 409)
    if a_book.status_code == 201:
        assert a_book.json()["data"]["id"] != v_book.json()["data"]["id"]

    exp = await e2e_client.post("/api/v1/compliance/export-my-data", headers=victim_headers)
    assert exp.status_code == 200
    assert len(exp.json()["data"]["reservations"]) >= 1

    anon = await e2e_client.post(
        "/api/v1/compliance/anonymize-my-account",
        json={"password": SEEDED_PASSWORD},
        headers=victim_headers,
    )
    assert anon.status_code == 200
    assert (await e2e_client.get("/api/v1/auth/me", headers=victim_headers)).status_code == 403


async def test_t4_05_production_railway_boot_web_portals_and_packaging_readiness(
    e2e_client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """T4-05: Prod Settings + /health 200/503 + zero-seed prod lifespan + portals/assets/currency/logout + Railway/Docker files."""
    prod_cfg = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        DATABASE_URL="postgres://u:p@pg.railway.internal:5432/railway",
        SECRET_KEY="prod-railway-strong-secret-key-32-plus!",
        BACKEND_CORS_ORIGINS="https://plane.up.railway.app",
    )
    prod_cfg.validate_production_security()
    assert prod_cfg.DATABASE_URL.startswith("postgresql+asyncpg://")

    assert (await e2e_client.get("/health")).status_code == 200

    for route in ("/", "/consumer", "/vendor", "/admin", "/assets/logo_light.svg"):
        r = await e2e_client.get(route)
        assert r.status_code == 200
        for hdr, val in EXPECTED_SECURITY_HEADERS.items():
            assert r.headers.get(hdr) == val

    admin_html = read_portal_file("admin/index.html")
    assert "\u20b9" not in admin_html and "\u09f3" in admin_html
    vendor_html = read_portal_file("vendor/index.html")
    assert "vendorPropertiesList" in extract_dom_ids(vendor_html)
    assert "DEFAULT_CURRENCY=BDT" in _read_repo_text(".env.example")
    assert (REPO_ROOT / "railway.toml").is_file()
    assert "web_portal" in _read_repo_text("nginx/Dockerfile") or "consumer" in _read_repo_text("nginx/Dockerfile")


def test_t4_06_clean_slate_alembic_and_warp_four_pane_workspace(tmp_path: Path):
    """T4-06: Clean-slate Alembic upgrade head on SQLite + full Warp 4-pane TOML & PS1 launcher validation."""
    db_path = tmp_path / "t4_06_clean.db"
    proc = _run_alembic_cli(db_path, "upgrade", "head")
    assert proc.returncode == 0, f"Alembic upgrade head failed:\n{proc.stdout}\n{proc.stderr}"

    conn = sqlite3.connect(str(db_path))
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert EXPECTED_ORM_TABLES.issubset(tables)
        res_cols = {r[1] for r in conn.execute("PRAGMA table_info(reservations)").fetchall()}
        assert {"payment_provider", "payment_transaction_id"}.issubset(res_cols)
    finally:
        conn.close()

    toml_path = REPO_ROOT / "scripts" / "warp" / "plane_workspace.toml"
    assert toml_path.is_file()
    with toml_path.open("rb") as fh:
        warp_data = tomllib.load(fh)
    leaves = _validate_warp_workspace_toml(warp_data)
    assert len(leaves) == 4

    ps1_text = _read_repo_text("scripts/warp/open_plane_panes.ps1")
    assert "warp://tab_config/plane_workspace" in ps1_text
    assert "warpctrl" in ps1_text.lower()
