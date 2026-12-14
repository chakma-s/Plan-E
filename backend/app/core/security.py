from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import uuid
from typing import Any, Optional, Union
import jwt
from passlib.context import CryptContext

from app.core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against a bcrypt hash."""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """Generate bcrypt hash for a plaintext password."""
    return pwd_context.hash(password)


def _derive_purpose_key(purpose: bytes) -> bytes:
    """Derive a domain-separated subkey from SECRET_KEY so OTP HMAC and JWT keys never overlap."""
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), purpose, hashlib.sha256).digest()


def hash_otp_code(target: str, otp_code: str) -> str:
    """Derive a keyed HMAC-SHA256 digest for storing OTPs without plaintext persistence."""
    msg = f"{target.strip().lower()}:{otp_code.strip()}".encode("utf-8")
    otp_key = _derive_purpose_key(b"plane-otp-hmac-v1")
    return hmac.new(otp_key, msg, hashlib.sha256).hexdigest()


def verify_otp_code_hash(target: str, otp_code: str, stored_hash: str) -> bool:
    """Constant-time verification of an OTP against its stored HMAC digest."""
    expected = hash_otp_code(target, otp_code)
    return hmac.compare_digest(expected, stored_hash)


def create_access_token(
    subject: Union[str, Any],
    expires_delta: Optional[timedelta] = None,
    token_version: int = 0,
) -> str:
    """Generate a signed JWT access token."""
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode = {
        "exp": expire,
        "sub": str(subject),
        "iat": datetime.now(timezone.utc),
        "jti": uuid.uuid4().hex,
        "tv": int(token_version),
    }
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


def decode_access_token(token: str) -> Optional[dict]:
    """Decode and validate a JWT access token enforcing required security claims."""
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            options={"require": ["exp", "sub", "iat", "tv"]},
        )
        return payload
    except (jwt.PyJWTError, Exception):
        return None


def create_oauth_state_token(provider: str = "google", ttl_seconds: int = 600) -> tuple[str, str]:
    """Generate a domain-separated signed OAuth state JWT paired with a random cookie nonce."""
    nonce = secrets.token_urlsafe(24)
    expire = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
    payload = {
        "exp": expire,
        "iat": datetime.now(timezone.utc),
        "nonce": nonce,
        "provider": provider,
        "purpose": "oauth_state_v1",
    }
    state_jwt = jwt.encode(payload, _derive_purpose_key(b"plane-oauth-state-v1"), algorithm="HS256")
    return state_jwt, nonce


def verify_oauth_state_token(
    state_token: Optional[str],
    cookie_nonce: Optional[str],
    provider: str = "google",
) -> bool:
    """Validate signed OAuth state JWT and bind it in constant time to the HttpOnly cookie nonce."""
    if not state_token or not cookie_nonce:
        return False
    try:
        payload = jwt.decode(
            state_token,
            _derive_purpose_key(b"plane-oauth-state-v1"),
            algorithms=["HS256"],
            options={"require": ["exp", "iat", "nonce", "provider", "purpose"]},
        )
    except (jwt.PyJWTError, Exception):
        return False

    if payload.get("purpose") != "oauth_state_v1" or payload.get("provider") != provider:
        return False
    nonce_claim = str(payload.get("nonce") or "")
    return bool(nonce_claim) and hmac.compare_digest(nonce_claim, cookie_nonce)
