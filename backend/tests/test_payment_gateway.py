"""Unit tests for app/services/payment_gateway.py."""

from decimal import Decimal
from typing import Any, Dict, Optional

import pytest

from app.services.payment_gateway import (
    MockRegionalPaymentGateway,
    PaymentGatewayFactory,
    PaymentGatewayInterface,
    PaymentIntentResult,
    RefundResult,
)


@pytest.fixture(autouse=True)
def restore_payment_gateway_factory():
    saved_providers = dict(PaymentGatewayFactory._providers)
    saved_key = PaymentGatewayFactory._active_provider_key
    yield
    PaymentGatewayFactory._providers = saved_providers
    PaymentGatewayFactory._active_provider_key = saved_key


class _CustomStubGateway(PaymentGatewayInterface):
    provider_name = "custom_stub"

    async def create_intent(
        self,
        booking_id: str,
        amount: Decimal,
        currency: str,
        customer_email: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PaymentIntentResult:
        return PaymentIntentResult(
            transaction_id=f"stub_tx_{booking_id}",
            status="authorized",
            amount=amount,
            currency=currency,
            provider=self.provider_name,
            metadata=metadata or {},
        )

    async def capture_or_confirm(
        self,
        transaction_id: str,
        amount: Optional[Decimal] = None,
    ) -> PaymentIntentResult:
        return PaymentIntentResult(
            transaction_id=transaction_id,
            status="succeeded",
            amount=amount or Decimal("0.00"),
            currency="USD",
            provider=self.provider_name,
        )

    async def process_refund(
        self,
        transaction_id: str,
        amount: Decimal,
        currency: str,
        reason: Optional[str] = None,
    ) -> RefundResult:
        return RefundResult(
            refund_id="stub_ref_1",
            transaction_id=transaction_id,
            amount=amount,
            currency=currency,
            status="succeeded",
            provider=self.provider_name,
        )


@pytest.mark.asyncio
async def test_mock_regional_payment_gateway_lifecycle():
    gw = MockRegionalPaymentGateway()

    intent = await gw.create_intent(
        booking_id="OTA-123",
        amount=Decimal("450.50"),
        currency="USD",
        customer_email="traveler@example.com",
        metadata={"nights": 2},
    )
    assert intent.transaction_id.startswith("mock_tx_")
    assert intent.status == "succeeded"
    assert intent.amount == Decimal("450.50")
    assert intent.currency == "USD"
    assert intent.client_secret == f"secret_{intent.transaction_id}"
    assert intent.provider == "standard_mock"
    assert intent.metadata == {"nights": 2}

    intent_default_meta = await gw.create_intent(
        booking_id="OTA-124",
        amount=Decimal("100.00"),
        currency="BDT",
        customer_email="traveler@example.com",
    )
    assert intent_default_meta.metadata == {}

    captured = await gw.capture_or_confirm(intent.transaction_id, Decimal("450.50"))
    assert captured.transaction_id == intent.transaction_id
    assert captured.status == "succeeded"
    assert captured.amount == Decimal("450.50")

    captured_none = await gw.capture_or_confirm(intent.transaction_id)
    assert captured_none.amount == Decimal("0.00")

    refund = await gw.process_refund(
        transaction_id=intent.transaction_id,
        amount=Decimal("450.50"),
        currency="USD",
        reason="Customer requested cancellation",
    )
    assert refund.refund_id.startswith("mock_ref_")
    assert refund.transaction_id == intent.transaction_id
    assert refund.amount == Decimal("450.50")
    assert refund.currency == "USD"
    assert refund.status == "succeeded"
    assert refund.provider == "standard_mock"


def test_payment_gateway_factory_registration_and_switching():
    default_gw = PaymentGatewayFactory.get_active_gateway()
    assert isinstance(default_gw, MockRegionalPaymentGateway)

    stub = _CustomStubGateway()
    PaymentGatewayFactory.register_provider("BkashMock", stub)
    PaymentGatewayFactory.set_active_provider("bkashmock")
    assert PaymentGatewayFactory.get_active_gateway() is stub

    # Unknown provider key must be safely ignored
    PaymentGatewayFactory.set_active_provider("nonexistent_gateway")
    assert PaymentGatewayFactory.get_active_gateway() is stub
