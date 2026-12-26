import ipaddress
import re
import uuid
import secrets
from datetime import datetime, timezone, timedelta
from typing import Optional
import httpx
from sqlalchemy import select, update, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException, Request, status

from app.models.user import User, VendorProfile, UserRole, OTPVerification
from app.schemas.user import (
    UserCreate,
    UserLogin,
    VendorProfileCreate,
    SendOTPRequest,
    SendOTPResponse,
    VerifyOTPRequest,
    Token,
    UserResponse,
)
from app.core.config import settings
from app.core.security import (
    get_password_hash,
    verify_password,
    create_access_token,
    hash_otp_code,
    verify_otp_code_hash,
)
from app.services.notification_service import NotificationService


class AuthService:
    @staticmethod
    async def get_user_by_email(db: AsyncSession, email: str) -> Optional[User]:
        stmt = select(User).where(User.email == email.lower().strip())
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    @staticmethod
    async def get_user_by_id(db: AsyncSession, user_id: uuid.UUID) -> Optional[User]:
        stmt = select(User).where(User.id == user_id)
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    _BD_LOCAL_MOBILE_RE = re.compile(r"^01[3-9]\d{8}$")
    _BD_CC_MOBILE_RE = re.compile(r"^8801[3-9]\d{8}$")

    @classmethod
    def normalize_phone(cls, phone: Optional[str]) -> Optional[str]:
        if not phone:
            return None
        cleaned = "".join(ch for ch in phone.strip() if ch.isdigit() or ch == "+")
        if not cleaned:
            return None
        if cls._BD_LOCAL_MOBILE_RE.fullmatch(cleaned):
            return f"+880{cleaned[1:]}"
        if cls._BD_CC_MOBILE_RE.fullmatch(cleaned):
            return f"+{cleaned}"
        return cleaned

    @classmethod
    async def register_user(cls, db: AsyncSession, user_in: UserCreate) -> User:
        existing = await cls.get_user_by_email(db, user_in.email)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User with this email already exists."
            )

        norm_phone = cls.normalize_phone(user_in.phone_number)
        if norm_phone:
            phone_dup = (
                await db.execute(select(User.id).where(User.phone_number == norm_phone).limit(1))
            ).scalar_one_or_none()
            if phone_dup:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="User with this phone number already exists.",
                )

        user = User(
            email=user_in.email.lower().strip(),
            password_hash=get_password_hash(user_in.password),
            full_name=user_in.full_name,
            phone_number=norm_phone,
            role=UserRole.CUSTOMER,
            is_active=True,
            is_verified=False,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user

    # Dummy precomputed bcrypt hash for constant-time unknown-user authentication
    _DUMMY_BCRYPT_HASH = "$2b$12$LQv3c1yqBWVHxkd0LHAkCOYz6TtxMQJqhN8/X4.d8xYq0O2H2p6W2"

    @classmethod
    async def authenticate_user(cls, db: AsyncSession, login_in: UserLogin) -> User:
        user = await cls.get_user_by_email(db, login_in.email)
        candidate_hash = user.password_hash if (user and user.password_hash.startswith("$2")) else cls._DUMMY_BCRYPT_HASH
        pw_ok = verify_password(login_in.password, candidate_hash)
        if not user or not user.password_hash.startswith("$2") or not pw_ok:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password."
            )
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is inactive."
            )
        return user

    @classmethod
    async def create_vendor_profile(
        cls, db: AsyncSession, user_id: uuid.UUID, vendor_in: VendorProfileCreate
    ) -> VendorProfile:
        user = await cls.get_user_by_id(db, user_id)
        if not user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
        
        # Check if profile exists
        stmt = select(VendorProfile).where(VendorProfile.user_id == user_id)
        result = await db.execute(stmt)
        if result.scalar_one_or_none():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Vendor profile already exists.")
        
        # Update user role to VENDOR if currently CUSTOMER
        if user.role == UserRole.CUSTOMER:
            user.role = UserRole.VENDOR
        
        vendor_profile = VendorProfile(
            user_id=user_id,
            business_name=vendor_in.business_name,
            tax_id=vendor_in.tax_id,
            contact_email=vendor_in.contact_email,
            contact_phone=vendor_in.contact_phone,
            is_verified=False,
        )
        db.add(vendor_profile)
        await db.commit()
        await db.refresh(vendor_profile)
        return vendor_profile

    @classmethod
    async def send_otp(cls, db: AsyncSession, req: SendOTPRequest) -> SendOTPResponse:
        raw_target = req.target.strip()
        if not raw_target:
            raise HTTPException(status_code=400, detail="Target email or phone number is required.")

        channel = "email" if "@" in raw_target else "phone"
        clean_target = raw_target.lower() if channel == "email" else (cls.normalize_phone(raw_target) or "")

        if channel == "phone" and len(clean_target) < 7:
            raise HTTPException(status_code=400, detail="Invalid phone number format.")

        if req.purpose == "recovery":
            user_filter = (
                User.email == clean_target.lower()
                if channel == "email"
                else User.phone_number == clean_target
            )
            user_res = await db.execute(select(User).where(user_filter))
            if not user_res.scalars().first():
                # Uniform non-enumerating response prevents account discovery
                return SendOTPResponse(
                    message=f"If an account matches this target, a verification code has been dispatched via {channel.upper()}.",
                    target=clean_target,
                    channel=channel,
                    expires_in_seconds=600,
                    dev_code_hint=None,
                )

        # Invalidate any prior active OTPs for this target
        stmt_inv = (
            update(OTPVerification)
            .where(
                and_(
                    OTPVerification.target == clean_target,
                    OTPVerification.is_used == False,
                )
            )
            .values(is_used=True)
        )
        await db.execute(stmt_inv)

        # Generate cryptographically secure 6-digit numeric OTP and store HMAC digest
        otp_code = f"{secrets.randbelow(900000) + 100000}"
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)

        otp_record = OTPVerification(
            target=clean_target,
            channel=channel,
            otp_code=hash_otp_code(clean_target, otp_code),
            purpose=req.purpose,
            expires_at=expires_at,
            is_used=False,
            attempts=0,
        )
        db.add(otp_record)
        await db.commit()

        # Multi-channel notification delivery (Email or SMS)
        await NotificationService.dispatch_otp(
            target=clean_target,
            channel=channel,
            otp_code=otp_code,
            purpose=req.purpose,
        )

        env_norm = (settings.ENVIRONMENT or "").strip().lower()
        show_hint = bool(settings.EXPOSE_DEV_OTP_HINT) and env_norm in ("development", "local", "testing")
        return SendOTPResponse(
            message=f"Verification code successfully dispatched via {channel.upper()}.",
            target=clean_target,
            channel=channel,
            expires_in_seconds=600,
            dev_code_hint=otp_code if show_hint else None,
        )

    @classmethod
    async def verify_otp(cls, db: AsyncSession, req: VerifyOTPRequest) -> Token:
        raw_target = req.target.strip()
        channel = "email" if "@" in raw_target else "phone"
        clean_target = raw_target.lower() if channel == "email" else (cls.normalize_phone(raw_target) or "")
        provided_code = req.otp_code.strip()

        # Look up valid, unexpired, unused OTP under max attempt cap
        now_utc = datetime.now(timezone.utc)
        stmt = (
            select(OTPVerification)
            .where(
                and_(
                    OTPVerification.target == clean_target,
                    OTPVerification.purpose == req.purpose,
                    OTPVerification.is_used == False,
                    OTPVerification.attempts < 5,
                    OTPVerification.expires_at >= now_utc,
                )
            )
            .order_by(OTPVerification.created_at.desc())
        )
        res = await db.execute(stmt)
        otp_record = res.scalars().first()

        if not otp_record or not verify_otp_code_hash(clean_target, provided_code, otp_record.otp_code):
            if otp_record:
                await db.execute(
                    update(OTPVerification)
                    .where(OTPVerification.id == otp_record.id, OTPVerification.is_used == False)
                    .values(attempts=OTPVerification.attempts + 1)
                )
                await db.execute(
                    update(OTPVerification)
                    .where(
                        OTPVerification.id == otp_record.id,
                        OTPVerification.attempts >= 5,
                    )
                    .values(is_used=True)
                )
                await db.commit()
            raise HTTPException(status_code=400, detail="Invalid or expired verification code.")

        if req.purpose == "recovery" and not req.new_password:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="new_password is required for password recovery.",
            )

        # Find user strictly by channel before committing OTP redemption
        user_filter = (
            User.email == clean_target.lower()
            if channel == "email"
            else User.phone_number == clean_target
        )
        user_res = await db.execute(select(User).where(user_filter))
        matched_users = user_res.scalars().all()
        if len(matched_users) > 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Account lookup ambiguous for this phone number. Please sign in with email.",
            )
        user = matched_users[0] if matched_users else None

        if user and not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is inactive.",
            )

        if user and user.role in (UserRole.ADMIN, UserRole.VENDOR):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Privileged accounts must authenticate with email and password.",
            )

        # Atomic conditional OTP redemption eliminates TOCTOU replay races
        if otp_record.expires_at is None:
            raise HTTPException(status_code=400, detail="Invalid or expired verification code.")
        exp_utc = (
            otp_record.expires_at.replace(tzinfo=timezone.utc)
            if otp_record.expires_at.tzinfo is None
            else otp_record.expires_at
        )
        if exp_utc < now_utc:
            raise HTTPException(status_code=400, detail="Invalid or expired verification code.")

        redeem_res = await db.execute(
            update(OTPVerification)
            .where(
                OTPVerification.id == otp_record.id,
                OTPVerification.is_used == False,
                OTPVerification.attempts < 5,
            )
            .values(is_used=True)
            .execution_options(synchronize_session=False)
        )
        if redeem_res.rowcount != 1:
            await db.rollback()
            raise HTTPException(status_code=400, detail="Invalid or expired verification code.")

        if req.purpose == "recovery":
            if not user:
                await db.rollback()
                raise HTTPException(status_code=404, detail="User account not found for password recovery.")
            user.password_hash = get_password_hash(req.new_password)
            user.is_verified = True
            user.token_version = getattr(user, "token_version", 0) + 1
            await db.commit()
            await db.refresh(user)
        else:
            if not user:
                # Instant frictionless account creation for new traveler
                assigned_email = clean_target if channel == "email" else f"traveler-{secrets.token_hex(4)}@plane-user.com"
                assigned_phone = clean_target if channel == "phone" else None
                display_name = req.full_name or (clean_target.split("@")[0].capitalize() if channel == "email" else "Traveler")
                temp_hash = get_password_hash(req.new_password or secrets.token_urlsafe(16))

                user = User(
                    email=assigned_email,
                    password_hash=temp_hash,
                    full_name=display_name,
                    phone_number=assigned_phone,
                    role=UserRole.CUSTOMER,
                    is_active=True,
                    is_verified=True,
                )
                db.add(user)
                await db.commit()
                await db.refresh(user)
            else:
                user.is_verified = True
                await db.commit()
                await db.refresh(user)

        # Issue signed JWT session token
        access_token = create_access_token(
            subject=str(user.id),
            token_version=getattr(user, "token_version", 0),
        )
        return Token(
            access_token=access_token,
            token_type="bearer",
            user=UserResponse.model_validate(user),
        )

    @staticmethod
    def resolve_google_redirect_uri(request: Request) -> str:
        """Compute canonical Google OAuth callback URL, honoring explicit override or trusted proxy headers."""
        if settings.GOOGLE_OAUTH_REDIRECT_URI:
            return settings.GOOGLE_OAUTH_REDIRECT_URI.strip().rstrip("/")

        env_norm = (settings.ENVIRONMENT or "").strip().lower()
        if env_norm == "production" and settings.APP_PUBLIC_BASE_URL:
            return f"{settings.APP_PUBLIC_BASE_URL.strip().rstrip('/')}/api/v1/auth/oauth/google/callback"

        scheme = request.url.scheme or "http"
        host = request.headers.get("host") or request.url.netloc

        if settings.TRUST_PROXY_HEADERS:
            peer_ip = request.client.host if request.client else ""
            is_trusted_peer = False
            try:
                peer_addr = ipaddress.ip_address(peer_ip)
                for cidr in (settings.TRUSTED_PROXY_IPS or []):
                    if peer_addr in ipaddress.ip_network(str(cidr).strip(), strict=False):
                        is_trusted_peer = True
                        break
            except ValueError:
                is_trusted_peer = False

            if is_trusted_peer:
                fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
                if fwd_proto in ("http", "https"):
                    scheme = fwd_proto
                fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
                if fwd_host:
                    host = fwd_host

        return f"{scheme}://{host}/api/v1/auth/oauth/google/callback"

    @staticmethod
    async def fetch_google_userinfo(code: str, redirect_uri: str) -> dict:
        """Exchange Google OAuth authorization code and fetch verified userinfo profile."""
        if not settings.GOOGLE_OAUTH_CLIENT_ID or not settings.GOOGLE_OAUTH_CLIENT_SECRET:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Google OAuth is not configured.",
            )

        async with httpx.AsyncClient(timeout=10.0) as client:
            token_resp = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
                    "client_secret": settings.GOOGLE_OAUTH_CLIENT_SECRET,
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if token_resp.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="google_auth_failed",
                )
            token_data = token_resp.json()
            access_token = (token_data.get("access_token") or "").strip()
            if not access_token:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="google_auth_failed",
                )

            info_resp = await client.get(
                "https://openidconnect.googleapis.com/v1/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if info_resp.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="google_auth_failed",
                )
            return info_resp.json()

    @classmethod
    async def authenticate_google_user(
        cls, db: AsyncSession, code: str, redirect_uri: str
    ) -> User:
        """Authenticate or provision a CUSTOMER user from verified Google OIDC profile claims."""
        profile = await cls.fetch_google_userinfo(code=code, redirect_uri=redirect_uri)
        raw_email = (profile.get("email") or "").strip().lower()
        email_verified = profile.get("email_verified") is True
        if not raw_email or not email_verified:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="google_email_unverified",
            )

        user = await cls.get_user_by_email(db, raw_email)
        if user:
            if not user.is_active:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="account_inactive",
                )
            if user.role in (UserRole.ADMIN, UserRole.VENDOR):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="google_privileged_account",
                )
            if not user.is_verified:
                user.is_verified = True
                await db.commit()
                await db.refresh(user)
            return user

        display_name = (profile.get("name") or raw_email.split("@")[0].capitalize()).strip()[:255]
        user = User(
            email=raw_email,
            password_hash=get_password_hash(secrets.token_urlsafe(32)),
            full_name=display_name or "Traveler",
            phone_number=None,
            role=UserRole.CUSTOMER,
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user

