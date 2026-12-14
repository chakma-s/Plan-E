import secrets
import uuid
from typing import Optional
from urllib.parse import urlparse
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.user import User, UserRole, VendorProfile
from app.services.auth_service import AuthService

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)
AUTH_COOKIE_NAME = "plane_access_token"
PORTAL_SESSION_COOKIES = {
    "consumer": "plane_consumer_session",
    "vendor": "plane_vendor_session",
    "admin": "plane_admin_session",
}
PORTAL_CSRF_COOKIES = {
    "consumer": "plane_consumer_csrf",
    "vendor": "plane_vendor_csrf",
    "admin": "plane_admin_csrf",
}


def resolve_portal_context(request: Request) -> Optional[str]:
    ctx = (request.headers.get("x-portal-context") or "").strip().lower()
    return ctx if ctx in PORTAL_SESSION_COOKIES else None


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
    bearer_token: Optional[str] = Depends(oauth2_scheme),
) -> User:
    token = bearer_token
    portal_ctx = resolve_portal_context(request)
    used_cookie = False
    if not token:
        if portal_ctx:
            token = request.cookies.get(PORTAL_SESSION_COOKIES[portal_ctx])
        else:
            token = request.cookies.get(AUTH_COOKIE_NAME)
        used_cookie = bool(token)

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if used_cookie and request.method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin") or request.headers.get("referer")
        expected_host = request.url.netloc
        if origin and urlparse(origin).netloc != expected_host:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-site cookie mutation rejected.",
            )
        if portal_ctx:
            csrf_cookie = request.cookies.get(PORTAL_CSRF_COOKIES[portal_ctx]) or ""
            csrf_header = request.headers.get("x-csrf-token") or ""
            if not csrf_cookie or not csrf_header or not secrets.compare_digest(csrf_cookie, csrf_header):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Missing or invalid CSRF token.",
                )

    payload = decode_access_token(token)
    if not payload or "sub" not in payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        user_id = uuid.UUID(payload["sub"])
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user identity in token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = await AuthService.get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive user account.",
        )
    if payload.get("tv", 0) != getattr(user, "token_version", 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session token has been revoked. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def get_optional_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
    bearer_token: Optional[str] = Depends(oauth2_scheme),
) -> Optional[User]:
    """Return authenticated active User when valid credentials are present, else None."""
    portal_ctx = resolve_portal_context(request)
    cookie_token = (
        request.cookies.get(PORTAL_SESSION_COOKIES[portal_ctx])
        if portal_ctx
        else request.cookies.get(AUTH_COOKIE_NAME)
    )
    token = bearer_token or cookie_token
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload or "sub" not in payload:
        return None
    try:
        user_id = uuid.UUID(payload["sub"])
    except (ValueError, TypeError):
        return None
    user = await AuthService.get_user_by_id(db, user_id)
    if not user or not user.is_active:
        return None
    if payload.get("tv", 0) != getattr(user, "token_version", 0):
        return None
    return user


async def get_current_active_vendor(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> User:
    if current_user.role not in [UserRole.VENDOR, UserRole.ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Vendor access permissions required.",
        )
    res = await db.execute(
        select(VendorProfile.is_verified).where(VendorProfile.user_id == current_user.id)
    )
    is_verified = res.scalar_one_or_none()
    if current_user.role == UserRole.VENDOR and not is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Vendor account is pending administrator verification.",
        )
    return current_user


async def get_current_active_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System Administrator privileges required.",
        )
    return current_user
