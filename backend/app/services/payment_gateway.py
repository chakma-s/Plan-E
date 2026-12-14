"""
Plan-E: Pluggable Regional Payment Gateway Architecture.

Designed to allow seamless operation across any country/region in the world.
Completely decouples reservation transactions from specific payment gateway vendors.

Regional providers (e.g. bKash, Razorpay, M-Pesa, Adyen, Pix, Stripe, etc.)
can be plugged in simply by implementing the PaymentGatewayInterface.
"""

from abc import ABC, abstractmethod
import hashlib
import hmac
import re
import time
import uuid
from typing import Dict, Any, Optional
from decimal import Decimal
import httpx
from pydantic import BaseModel

from app.core.config import settings

_STRIPE_PI_RE = re.compile(r"^pi_[A-Za-z0-9]+$")


class PaymentIntentResult(BaseModel):
    transaction_id: str
    status: str  # "pending", "requires_action", "authorized", "succeeded"
    amount: Decimal
    currency: str
    client_secret: Optional[str] = None
    redirect_url: Optional[str] = None
    provider: str
    metadata: Dict[str, Any] = {}


class RefundResult(BaseModel):
    refund_id: str
    transaction_id: str
    amount: Decimal
    currency: str
    status: str  # "succeeded", "pending", "failed"
    provider: str


class PaymentGatewayInterface(ABC):
    """Abstract Strategy Interface for any regional or global payment gateway."""

    @abstractmethod
    async def create_intent(
        self,
        booking_id: str,
        amount: Decimal,
        currency: str,
        customer_email: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PaymentIntentResult:
        """Initialize a payment authorization / checkout session."""
        pass

    @abstractmethod
    async def capture_or_confirm(
        self,
        transaction_id: str,
        amount: Optional[Decimal] = None,
    ) -> PaymentIntentResult:
        """Confirm or capture authorized payment."""
        pass

    @abstractmethod
    async def process_refund(
        self,
        transaction_id: str,
        amount: Decimal,
        currency: str,
        reason: Optional[str] = None,
    ) -> RefundResult:
        """Execute a refund back to traveler in accordance with regional consumer policy."""
        pass


class MockRegionalPaymentGateway(PaymentGatewayInterface):
    """
    Standard zero-dependency mock provider.
    Enables immediate offline execution, local testing, and mock sandbox flows.
    """

    provider_name = "standard_mock"

    async def create_intent(
        self,
        booking_id: str,
        amount: Decimal,
        currency: str,
        customer_email: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PaymentIntentResult:
        import uuid
        tx_id = f"mock_tx_{uuid.uuid4().hex[:12]}"
        return PaymentIntentResult(
            transaction_id=tx_id,
            status="succeeded",
            amount=amount,
            currency=currency,
            client_secret=f"secret_{tx_id}",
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
        import uuid
        return RefundResult(
            refund_id=f"mock_ref_{uuid.uuid4().hex[:12]}",
            transaction_id=transaction_id,
            amount=amount,
            currency=currency,
            status="succeeded",
            provider=self.provider_name,
        )


class StripePaymentGateway(PaymentGatewayInterface):
    """Config-driven Stripe payment adapter with real Stripe REST API & webhook verification."""

    provider_name = "stripe"

    def validate_credentials(self) -> None:
        if (settings.ENVIRONMENT or "").strip().lower() == "production":
            if not settings.STRIPE_SECRET_KEY:
                raise ValueError("STRIPE_SECRET_KEY is required when using Stripe in production.")
            if not settings.STRIPE_WEBHOOK_SECRET:
                raise ValueError("STRIPE_WEBHOOK_SECRET is required when using Stripe in production.")

    def _uses_live_http(self) -> bool:
        is_prod = (settings.ENVIRONMENT or "").strip().lower() == "production"
        key = (settings.STRIPE_SECRET_KEY or "").strip()
        return is_prod or key.startswith(("sk_live_", "sk_test_", "rk_live_", "rk_test_"))

    @staticmethod
    def verify_webhook_signature(
        payload: bytes,
        signature_header: Optional[str],
        max_age_seconds: int = 300,
    ) -> bool:
        secret = settings.STRIPE_WEBHOOK_SECRET
        if not secret:
            env_norm = (settings.ENVIRONMENT or "").strip().lower()
            return bool(settings.ALLOW_UNVERIFIED_DEV_WEBHOOKS) and env_norm in (
                "development",
                "local",
                "testing",
            )
        if not signature_header:
            return False
        parts: Dict[str, str] = {}
        for item in signature_header.split(","):
            if "=" in item:
                k, v = item.split("=", 1)
                parts[k.strip()] = v.strip()
        ts_raw = parts.get("t")
        sig = parts.get("v1")
        if not ts_raw or not sig:
            return False
        try:
            ts_int = int(ts_raw)
        except ValueError:
            return False
        if abs(int(time.time()) - ts_int) > max_age_seconds:
            return False
        signed_payload = f"{ts_raw}.{payload.decode('utf-8')}".encode("utf-8")
        expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sig)

    async def create_intent(
        self,
        booking_id: str,
        amount: Decimal,
        currency: str,
        customer_email: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PaymentIntentResult:
        self.validate_credentials()
        if self._uses_live_http():
            minor_units = int((amount * Decimal("100")).quantize(Decimal("1")))
            form_data: Dict[str, str] = {
                "amount": str(minor_units),
                "currency": currency.lower(),
                "receipt_email": customer_email,
                "metadata[booking_id]": booking_id,
            }
            for k, v in (metadata or {}).items():
                form_data[f"metadata[{k}]"] = str(v)
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    "https://api.stripe.com/v1/payment_intents",
                    data=form_data,
                    auth=(settings.STRIPE_SECRET_KEY or "", ""),
                )
            if resp.status_code >= 400:
                raise RuntimeError(f"Stripe create_intent failed (HTTP {resp.status_code}).")
            data = resp.json()
            return PaymentIntentResult(
                transaction_id=data["id"],
                status=data.get("status", "requires_action"),
                amount=amount,
                currency=currency,
                client_secret=data.get("client_secret"),
                provider=self.provider_name,
                metadata=metadata or {},
            )

        tx_id = f"pi_{uuid.uuid4().hex[:14]}"
        return PaymentIntentResult(
            transaction_id=tx_id,
            status="requires_action",
            amount=amount,
            currency=currency,
            client_secret=f"{tx_id}_secret_{uuid.uuid4().hex[:8]}",
            provider=self.provider_name,
            metadata=metadata or {},
        )

    async def capture_or_confirm(
        self,
        transaction_id: str,
        amount: Optional[Decimal] = None,
    ) -> PaymentIntentResult:
        self.validate_credentials()
        if self._uses_live_http():
            if not _STRIPE_PI_RE.fullmatch(transaction_id or ""):
                raise ValueError("Invalid Stripe PaymentIntent ID format.")
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    f"https://api.stripe.com/v1/payment_intents/{transaction_id}",
                    auth=(settings.STRIPE_SECRET_KEY or "", ""),
                )
            if resp.status_code >= 400:
                raise RuntimeError(f"Stripe PaymentIntent verification failed (HTTP {resp.status_code}).")
            data = resp.json()
            remote_status = data.get("status", "requires_action")
            if remote_status == "requires_capture":
                async with httpx.AsyncClient(timeout=15.0) as client:
                    cap_resp = await client.post(
                        f"https://api.stripe.com/v1/payment_intents/{transaction_id}/capture",
                        auth=(settings.STRIPE_SECRET_KEY or "", ""),
                    )
                if cap_resp.status_code >= 400:
                    raise RuntimeError(f"Stripe capture failed (HTTP {cap_resp.status_code}).")
                data = cap_resp.json()
                remote_status = data.get("status", "requires_action")

            paid_amount = (
                Decimal(str(data["amount_received"])) / Decimal("100")
                if data.get("amount_received") is not None
                else (amount or Decimal("0.00"))
            )
            return PaymentIntentResult(
                transaction_id=data.get("id", transaction_id),
                status=remote_status,
                amount=paid_amount,
                currency=str(data.get("currency", "BDT")).upper(),
                provider=self.provider_name,
            )

        return PaymentIntentResult(
            transaction_id=transaction_id,
            status="succeeded",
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
        self.validate_credentials()
        if self._uses_live_http():
            if not _STRIPE_PI_RE.fullmatch(transaction_id or ""):
                raise ValueError("Invalid Stripe PaymentIntent ID format.")
            minor_units = int((amount * Decimal("100")).quantize(Decimal("1")))
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    "https://api.stripe.com/v1/refunds",
                    data={
                        "payment_intent": transaction_id,
                        "amount": str(minor_units),
                    },
                    auth=(settings.STRIPE_SECRET_KEY or "", ""),
                )
            if resp.status_code >= 400:
                raise RuntimeError(f"Stripe refund failed (HTTP {resp.status_code}).")
            data = resp.json()
            return RefundResult(
                refund_id=data["id"],
                transaction_id=transaction_id,
                amount=amount,
                currency=currency,
                status=data.get("status", "failed"),
                provider=self.provider_name,
            )

        return RefundResult(
            refund_id=f"re_{uuid.uuid4().hex[:14]}",
            transaction_id=transaction_id,
            amount=amount,
            currency=currency,
            status="succeeded",
            provider=self.provider_name,
        )


class SSLCommerzPaymentGateway(PaymentGatewayInterface):
    """Config-driven SSLCommerz payment adapter for Bangladesh/BDT checkout."""

    provider_name = "sslcommerz"

    def validate_credentials(self) -> None:
        if (settings.ENVIRONMENT or "").strip().lower() == "production":
            if not settings.SSLCOMMERZ_STORE_ID or not settings.SSLCOMMERZ_STORE_PASSWD:
                raise ValueError("SSLCOMMERZ_STORE_ID and SSLCOMMERZ_STORE_PASSWD are required in production.")
            if settings.SSLCOMMERZ_SANDBOX:
                raise ValueError("SSLCOMMERZ_SANDBOX must be False in production.")

    def _uses_live_http(self) -> bool:
        is_prod = (settings.ENVIRONMENT or "").strip().lower() == "production"
        return is_prod or bool(settings.SSLCOMMERZ_STORE_ID and settings.SSLCOMMERZ_STORE_PASSWD)

    @staticmethod
    def verify_ipn_payload(payload: Dict[str, Any]) -> bool:
        store_passwd = settings.SSLCOMMERZ_STORE_PASSWD
        if not store_passwd:
            env_norm = (settings.ENVIRONMENT or "").strip().lower()
            return bool(settings.ALLOW_UNVERIFIED_DEV_WEBHOOKS) and env_norm in (
                "development",
                "local",
                "testing",
            )
        verify_sign = payload.get("verify_sign")
        verify_key = payload.get("verify_key")
        if not verify_sign or not verify_key:
            return False
        keys = [k.strip() for k in str(verify_key).split(",") if k.strip()]
        hash_map: Dict[str, str] = {}
        for k in keys:
            hash_map[k] = str(payload.get(k, ""))
        hash_map["store_passwd"] = hashlib.md5(store_passwd.encode("utf-8")).hexdigest()
        ordered = "&".join(f"{k}={hash_map[k]}" for k in sorted(hash_map.keys()))
        computed = hashlib.md5(ordered.encode("utf-8")).hexdigest()
        return hmac.compare_digest(computed, str(verify_sign))

    async def create_intent(
        self,
        booking_id: str,
        amount: Decimal,
        currency: str,
        customer_email: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PaymentIntentResult:
        self.validate_credentials()
        meta = metadata or {}
        tx_id = f"sslcz_{uuid.uuid4().hex[:14]}"
        base_url = "https://sandbox.sslcommerz.com" if settings.SSLCOMMERZ_SANDBOX else "https://securepay.sslcommerz.com"
        public_base = settings.APP_PUBLIC_BASE_URL.rstrip("/")
        if self._uses_live_http():
            form_data = {
                "store_id": settings.SSLCOMMERZ_STORE_ID or "",
                "store_passwd": settings.SSLCOMMERZ_STORE_PASSWD or "",
                "total_amount": f"{amount:.2f}",
                "currency": currency.upper(),
                "tran_id": tx_id,
                "success_url": str(meta.get("success_url") or f"{public_base}{settings.API_V1_STR}/bookings/callbacks/sslcommerz/success"),
                "fail_url": str(meta.get("fail_url") or f"{public_base}{settings.API_V1_STR}/bookings/callbacks/sslcommerz/fail"),
                "cancel_url": str(meta.get("cancel_url") or f"{public_base}{settings.API_V1_STR}/bookings/callbacks/sslcommerz/cancel"),
                "ipn_url": str(meta.get("ipn_url") or f"{public_base}{settings.API_V1_STR}/bookings/webhooks/sslcommerz"),
                "cus_name": str(meta.get("customer_name") or "Plan-E Traveler"),
                "cus_email": customer_email,
                "cus_add1": str(meta.get("customer_address") or "Dhaka"),
                "cus_city": str(meta.get("customer_city") or "Dhaka"),
                "cus_country": str(meta.get("customer_country") or "Bangladesh"),
                "cus_phone": str(meta.get("customer_phone") or "+8801700000000"),
                "product_name": f"Reservation {booking_id}",
                "product_category": "Travel",
                "product_profile": "general",
                "shipping_method": "NO",
                "num_of_item": "1",
            }
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(f"{base_url}/gwprocess/v4/api.php", data=form_data)
            if resp.status_code >= 400:
                raise RuntimeError(f"SSLCommerz session init failed (HTTP {resp.status_code}).")
            data = resp.json()
            if data.get("status") != "SUCCESS" or not data.get("GatewayPageURL"):
                raise RuntimeError("SSLCommerz session initiation rejected.")
            return PaymentIntentResult(
                transaction_id=tx_id,
                status="pending",
                amount=amount,
                currency=currency,
                redirect_url=data["GatewayPageURL"],
                provider=self.provider_name,
                metadata=meta,
            )

        return PaymentIntentResult(
            transaction_id=tx_id,
            status="pending",
            amount=amount,
            currency=currency,
            redirect_url=f"{base_url}/gwprocess/v4/api.php?tran_id={tx_id}",
            provider=self.provider_name,
            metadata=meta,
        )

    async def validate_by_val_id(
        self,
        val_id: str,
        amount: Optional[Decimal] = None,
    ) -> PaymentIntentResult:
        self.validate_credentials()
        if self._uses_live_http():
            base_url = "https://sandbox.sslcommerz.com" if settings.SSLCOMMERZ_SANDBOX else "https://securepay.sslcommerz.com"
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    f"{base_url}/validator/api/validationserverAPI.php",
                    params={
                        "val_id": val_id,
                        "store_id": settings.SSLCOMMERZ_STORE_ID or "",
                        "store_passwd": settings.SSLCOMMERZ_STORE_PASSWD or "",
                        "format": "json",
                    },
                )
            if resp.status_code >= 400:
                raise RuntimeError(f"SSLCommerz val_id validation failed (HTTP {resp.status_code}).")
            data = resp.json()
            tx_status = str(data.get("status", "")).upper()
            tx_id = str(data.get("tran_id") or "")
            currency_val = str(data.get("currency_type") or "BDT").upper()
            if tx_status not in ("VALID", "VALIDATED"):
                return PaymentIntentResult(
                    transaction_id=tx_id,
                    status="pending",
                    amount=amount or Decimal("0.00"),
                    currency=currency_val,
                    provider=self.provider_name,
                )
            paid_amt = Decimal(str(data.get("amount", amount or "0.00")))
            return PaymentIntentResult(
                transaction_id=tx_id,
                status="succeeded",
                amount=paid_amt,
                currency=currency_val,
                provider=self.provider_name,
            )

        return PaymentIntentResult(
            transaction_id="",
            status="succeeded",
            amount=amount or Decimal("0.00"),
            currency="BDT",
            provider=self.provider_name,
        )

    async def capture_or_confirm(
        self,
        transaction_id: str,
        amount: Optional[Decimal] = None,
    ) -> PaymentIntentResult:
        self.validate_credentials()
        if self._uses_live_http():
            base_url = "https://sandbox.sslcommerz.com" if settings.SSLCOMMERZ_SANDBOX else "https://securepay.sslcommerz.com"
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    f"{base_url}/validator/api/merchantTransIDvalidationAPI.php",
                    params={
                        "tran_id": transaction_id,
                        "store_id": settings.SSLCOMMERZ_STORE_ID or "",
                        "store_passwd": settings.SSLCOMMERZ_STORE_PASSWD or "",
                        "format": "json",
                    },
                )
            if resp.status_code >= 400:
                raise RuntimeError(f"SSLCommerz validation failed (HTTP {resp.status_code}).")
            data = resp.json()
            elements = data.get("element") or []
            tx_info = elements[0] if isinstance(elements, list) and elements else data
            tx_status = str(tx_info.get("status", "")).upper()
            if tx_status not in ("VALID", "VALIDATED"):
                return PaymentIntentResult(
                    transaction_id=transaction_id,
                    status="pending",
                    amount=amount or Decimal("0.00"),
                    currency=str(tx_info.get("currency_type") or "BDT").upper(),
                    provider=self.provider_name,
                )
            paid_amt = Decimal(str(tx_info.get("amount", amount or "0.00")))
            return PaymentIntentResult(
                transaction_id=transaction_id,
                status="succeeded",
                amount=paid_amt,
                currency=str(tx_info.get("currency_type") or "BDT").upper(),
                provider=self.provider_name,
            )

        return PaymentIntentResult(
            transaction_id=transaction_id,
            status="succeeded",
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
        self.validate_credentials()
        if self._uses_live_http():
            base_url = "https://sandbox.sslcommerz.com" if settings.SSLCOMMERZ_SANDBOX else "https://securepay.sslcommerz.com"
            async with httpx.AsyncClient(timeout=15.0) as client:
                val_resp = await client.get(
                    f"{base_url}/validator/api/merchantTransIDvalidationAPI.php",
                    params={
                        "tran_id": transaction_id,
                        "store_id": settings.SSLCOMMERZ_STORE_ID or "",
                        "store_passwd": settings.SSLCOMMERZ_STORE_PASSWD or "",
                        "format": "json",
                    },
                )
                if val_resp.status_code >= 400:
                    raise RuntimeError("SSLCommerz transaction lookup failed prior to refund.")
                elements = val_resp.json().get("element") or []
                bank_tran_id = elements[0].get("bank_tran_id") if elements else None
                if not bank_tran_id:
                    raise RuntimeError("SSLCommerz bank_tran_id not available for refund.")
                ref_resp = await client.get(
                    f"{base_url}/validator/api/merchantTransIDvalidationAPI.php",
                    params={
                        "bank_tran_id": bank_tran_id,
                        "refund_amount": f"{amount:.2f}",
                        "refund_remarks": reason or "Customer cancellation",
                        "store_id": settings.SSLCOMMERZ_STORE_ID or "",
                        "store_passwd": settings.SSLCOMMERZ_STORE_PASSWD or "",
                        "v": "1",
                        "format": "json",
                    },
                )
            if ref_resp.status_code >= 400:
                raise RuntimeError(f"SSLCommerz refund failed (HTTP {ref_resp.status_code}).")
            ref_data = ref_resp.json()
            if str(ref_data.get("APIConnect", "")).upper() != "DONE":
                raise RuntimeError("SSLCommerz refund API authentication/connection failed.")
            if str(ref_data.get("status", "")).lower() not in ("success", "processing"):
                raise RuntimeError("SSLCommerz refund was not accepted by gateway.")
            refund_ref_id = str(ref_data.get("refund_ref_id") or "").strip()
            if not refund_ref_id:
                raise RuntimeError("SSLCommerz refund response missing refund_ref_id.")
            return RefundResult(
                refund_id=refund_ref_id,
                transaction_id=transaction_id,
                amount=amount,
                currency=currency,
                status="succeeded",
                provider=self.provider_name,
            )

        return RefundResult(
            refund_id=f"sslcz_ref_{uuid.uuid4().hex[:12]}",
            transaction_id=transaction_id,
            amount=amount,
            currency=currency,
            status="succeeded",
            provider=self.provider_name,
        )


class PaymentGatewayFactory:
    """Registry and factory for dynamically resolving the active payment provider."""

    _providers: Dict[str, PaymentGatewayInterface] = {
        "mock": MockRegionalPaymentGateway(),
        "stripe": StripePaymentGateway(),
        "sslcommerz": SSLCommerzPaymentGateway(),
    }
    _active_provider_key: str = "mock"

    @classmethod
    def register_provider(cls, name: str, provider: PaymentGatewayInterface):
        """Register a custom regional payment gateway provider."""
        cls._providers[name.lower()] = provider

    @classmethod
    def set_active_provider(cls, name: str):
        key = name.lower()
        if key in cls._providers:
            cls._active_provider_key = key

    @classmethod
    def get_active_gateway(cls, provider: Optional[str] = None) -> PaymentGatewayInterface:
        if provider is not None:
            key = provider.strip().lower()
            if key not in cls._providers:
                raise ValueError(f"Unknown payment provider: '{provider}'")
        else:
            if cls._active_provider_key != "mock":
                key = cls._active_provider_key
            else:
                key = (settings.PAYMENT_PROVIDER or "mock").strip().lower()
            if key not in cls._providers:
                raise ValueError(f"Unknown payment provider: '{key}'")

        if (settings.ENVIRONMENT or "").strip().lower() == "production" and key == "mock":
            raise ValueError("Mock payment gateway cannot be used in production.")

        gateway = cls._providers[key]
        validate_fn = getattr(gateway, "validate_credentials", None)
        if callable(validate_fn):
            validate_fn()
        return gateway
