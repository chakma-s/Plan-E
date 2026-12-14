"""Unit and endpoint smoke tests for app/core/regional_policy.py."""

from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.regional_policy import (
    REGIONAL_PRESETS,
    RegionalPolicyManager,
)
from app.main import app


@pytest.fixture(autouse=True)
def reset_regional_policy_override():
    RegionalPolicyManager._active_region_override = None
    yield
    RegionalPolicyManager._active_region_override = None


@pytest.mark.parametrize(
    ("code", "currency", "symbol", "tax_rate", "tax_mode", "fee_pct", "cooling_h", "consent"),
    [
        ("GLOBAL", "BDT", "৳", 8.5, "exclusive", 5.0, 24, True),
        ("US", "USD", "$", 8.5, "exclusive", 5.0, 24, False),
        ("EU", "EUR", "€", 19.0, "inclusive", 5.0, 48, True),
        ("GB", "GBP", "£", 20.0, "inclusive", 5.0, 48, True),
        ("IN", "INR", "₹", 12.0, "inclusive", 5.0, 24, True),
        ("BD", "BDT", "৳", 15.0, "inclusive", 4.5, 24, True),
        ("AE", "AED", "د.إ", 5.0, "exclusive", 5.0, 24, False),
    ],
)
def test_all_seven_regional_presets(
    code, currency, symbol, tax_rate, tax_mode, fee_pct, cooling_h, consent
):
    assert set(REGIONAL_PRESETS.keys()) == {"GLOBAL", "US", "EU", "GB", "IN", "BD", "AE"}
    policy = RegionalPolicyManager.get_policy(code)
    assert policy.region_code == code
    assert policy.currency == currency
    assert policy.currency_symbol == symbol
    assert policy.tax_rate_percentage == tax_rate
    assert policy.tax_display_mode == tax_mode
    assert policy.platform_fee_percentage == fee_pct
    assert policy.cooling_off_hours == cooling_h
    assert policy.requires_explicit_consent is consent
    assert len(policy.disclosures) >= 3


def test_policy_precedence_case_insensitivity_and_fallback():
    # Default with no override -> GLOBAL
    assert RegionalPolicyManager.get_policy().region_code == "GLOBAL"

    # set_active_region is case-insensitive and ignores unknown codes
    RegionalPolicyManager.set_active_region("eu")
    assert RegionalPolicyManager.get_policy().region_code == "EU"

    RegionalPolicyManager.set_active_region("ZZ")
    assert RegionalPolicyManager.get_policy().region_code == "EU"

    # Explicit region_code overrides active override
    assert RegionalPolicyManager.get_policy("gb").region_code == "GB"

    # Unknown explicit region falls back to GLOBAL
    assert RegionalPolicyManager.get_policy("UNKNOWN").region_code == "GLOBAL"

    # Empty string is falsy -> falls through to override (or GLOBAL if unset)
    assert RegionalPolicyManager.get_policy("").region_code == "EU"
    RegionalPolicyManager._active_region_override = None
    assert RegionalPolicyManager.get_policy("").region_code == "GLOBAL"


def test_calculate_totals_exclusive_tax_with_and_without_guide_fee():
    # US: 8.5% exclusive tax, 5.0% platform fee
    totals = RegionalPolicyManager.calculate_totals(
        subtotal=Decimal("200.00"),
        guide_fee=Decimal("50.00"),
        region_code="US",
    )
    assert totals == {
        "room_subtotal": Decimal("200.00"),
        "guide_subtotal": Decimal("50.00"),
        "platform_fee": Decimal("12.50"),
        "tax_amount": Decimal("21.25"),
        "total_amount": Decimal("283.75"),
    }

    totals_no_guide = RegionalPolicyManager.calculate_totals(
        subtotal=Decimal("100.00"),
        region_code="US",
    )
    assert totals_no_guide["guide_subtotal"] == Decimal("0.00")
    assert totals_no_guide["platform_fee"] == Decimal("5.00")
    assert totals_no_guide["tax_amount"] == Decimal("8.50")
    assert totals_no_guide["total_amount"] == Decimal("113.50")


def test_calculate_totals_inclusive_tax_bd_and_eu():
    # BD: 15% inclusive VAT, 4.5% platform fee
    bd_totals = RegionalPolicyManager.calculate_totals(
        subtotal=Decimal("115.00"),
        guide_fee=Decimal("0.00"),
        region_code="BD",
    )
    # Extracted tax from inclusive 115.00 at 15% = 115 * (0.15 / 1.15) = 15.00
    assert bd_totals["tax_amount"] == Decimal("15.00")
    assert bd_totals["platform_fee"] == Decimal("5.18")  # 115 * 0.045 = 5.175 -> 5.18 ROUND_HALF_UP
    assert bd_totals["total_amount"] == Decimal("120.18")

    # EU: 19% inclusive VAT, 5.0% platform fee
    eu_totals = RegionalPolicyManager.calculate_totals(
        subtotal=Decimal("100.00"),
        guide_fee=Decimal("19.00"),
        region_code="EU",
    )
    # 119.00 * (0.19 / 1.19) = 19.00; fee = 119 * 0.05 = 5.95
    assert eu_totals["tax_amount"] == Decimal("19.00")
    assert eu_totals["platform_fee"] == Decimal("5.95")
    assert eu_totals["total_amount"] == Decimal("124.95")


def test_calculate_totals_round_half_up_precision():
    # US 5.0% fee on 10.10 = 0.505 -> ROUND_HALF_UP -> 0.51
    totals = RegionalPolicyManager.calculate_totals(
        subtotal=Decimal("10.10"),
        region_code="US",
    )
    assert totals["platform_fee"] == Decimal("0.51")


@pytest.mark.asyncio
async def test_compliance_policy_endpoint_header_resolution():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res_eu = await ac.get("/api/v1/compliance/policy", headers={"X-Region-Code": "EU"})
        assert res_eu.status_code == 200
        assert res_eu.json()["data"]["region_code"] == "EU"
        assert res_eu.json()["data"]["currency"] == "EUR"

        res_cf = await ac.get("/api/v1/compliance/policy", headers={"cf-ipcountry": "bd"})
        assert res_cf.status_code == 200
        assert res_cf.json()["data"]["region_code"] == "BD"
        assert res_cf.json()["data"]["platform_fee_percentage"] == 4.5

        # X-Region-Code takes priority over cf-ipcountry
        res_prio = await ac.get(
            "/api/v1/compliance/policy",
            headers={"X-Region-Code": "US", "cf-ipcountry": "EU"},
        )
        assert res_prio.status_code == 200
        assert res_prio.json()["data"]["region_code"] == "US"

        # Unknown region header falls back to GLOBAL
        res_unk = await ac.get("/api/v1/compliance/policy", headers={"X-Region-Code": "XX"})
        assert res_unk.status_code == 200
        assert res_unk.json()["data"]["region_code"] == "GLOBAL"


@pytest.mark.asyncio
async def test_admin_can_persist_regional_policy_override(client: AsyncClient, db_session):
    admin_tok = (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "admin@plane-travel.com", "password": "Password123!"},
        )
    ).json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {admin_tok}"}

    upd = await client.put(
        "/api/v1/compliance/policy",
        json={"region_code": "GB"},
        headers=headers,
    )
    assert upd.status_code == 200
    assert upd.json()["data"]["region_code"] == "GB"
    assert upd.json()["data"]["currency"] == "GBP"

    # Simulate fresh worker process with empty in-memory cache loading from DB
    RegionalPolicyManager._active_region_override = None
    res = await client.get("/api/v1/compliance/policy")
    assert res.status_code == 200
    assert res.json()["data"]["region_code"] == "GB"
