import secrets
from typing import Optional
from urllib.parse import urlencode
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import (
    create_access_token,
    create_oauth_state_token,
    verify_oauth_state_token,
)
from app.schemas.user import (
    UserCreate,
    UserLogin,
    UserResponse,
    Token,
    VendorProfileCreate,
    VendorProfileResponse,
    SendOTPRequest,
    SendOTPResponse,
    VerifyOTPRequest,
)
from app.schemas.common import APIResponse
from app.services.auth_service import AuthService
from app.api.deps import (
    AUTH_COOKIE_NAME,
    PORTAL_CSRF_COOKIES,
    PORTAL_SESSION_COOKIES,
    get_current_user,
    resolve_portal_context,
)
from app.models.user import User

router = APIRouter()


def _set_session_cookie(
    response: Response, access_token: str, portal_ctx: Optional[str] = None
) -> None:
    is_prod = (settings.ENVIRONMENT or "").strip().lower() == "production"
    cookie_key = PORTAL_SESSION_COOKIES[portal_ctx] if portal_ctx else AUTH_COOKIE_NAME
    response.set_cookie(
        key=cookie_key,
        value=access_token,
        httponly=True,
        samesite="strict",
        secure=is_prod,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )
    if portal_ctx:
        response.set_cookie(
            key=PORTAL_CSRF_COOKIES[portal_ctx],
            value=secrets.token_urlsafe(24),
            httponly=False,
            samesite="strict",
            secure=is_prod,
            max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            path="/",
        )


def _clear_session_cookies(response: Response, portal_ctx: Optional[str] = None) -> None:
    if portal_ctx:
        response.delete_cookie(key=PORTAL_SESSION_COOKIES[portal_ctx], path="/")
        response.delete_cookie(key=PORTAL_CSRF_COOKIES[portal_ctx], path="/")
    else:
        response.delete_cookie(key=AUTH_COOKIE_NAME, path="/")


@router.post("/register", response_model=APIResponse[UserResponse], status_code=status.HTTP_201_CREATED)
async def register(user_in: UserCreate, db: AsyncSession = Depends(get_db)):
    user = await AuthService.register_user(db, user_in)
    return APIResponse(message="User registered successfully.", data=UserResponse.model_validate(user))


@router.post("/login", response_model=APIResponse[Token])
async def login(
    login_in: UserLogin,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    user = await AuthService.authenticate_user(db, login_in)
    access_token = create_access_token(
        subject=str(user.id),
        token_version=getattr(user, "token_version", 0),
    )
    _set_session_cookie(response, access_token, resolve_portal_context(request))
    return APIResponse(
        message="Login successful.",
        data=Token(
            access_token=access_token,
            token_type="bearer",
            user=UserResponse.model_validate(user),
        ),
    )


@router.post("/logout", response_model=APIResponse[dict])
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Revoke all currently issued JWT access tokens for this user."""
    current_user.token_version = getattr(current_user, "token_version", 0) + 1
    await db.commit()
    _clear_session_cookies(response, resolve_portal_context(request))
    return APIResponse(message="Logged out and existing session tokens revoked.", data={"revoked": True})


@router.get("/me", response_model=APIResponse[UserResponse])
async def get_me(current_user: User = Depends(get_current_user)):
    return APIResponse(data=UserResponse.model_validate(current_user))


@router.post("/vendor-profile", response_model=APIResponse[VendorProfileResponse], status_code=status.HTTP_201_CREATED)
async def create_vendor_profile(
    vendor_in: VendorProfileCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    profile = await AuthService.create_vendor_profile(db, current_user.id, vendor_in)
    return APIResponse(
        message="Vendor profile created successfully.",
        data=VendorProfileResponse.model_validate(profile),
    )


@router.post("/otp/send", response_model=APIResponse[SendOTPResponse])
async def send_otp(otp_in: SendOTPRequest, db: AsyncSession = Depends(get_db)):
    """Dispatch a 6-digit OTP to user's Email (Gmail) or Mobile Phone."""
    res = await AuthService.send_otp(db, otp_in)
    return APIResponse(message=res.message, data=res)


@router.post("/otp/verify", response_model=APIResponse[Token])
async def verify_otp(
    verify_in: VerifyOTPRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Validate 6-digit OTP code and authenticate/register user seamlessly."""
    token = await AuthService.verify_otp(db, verify_in)
    _set_session_cookie(response, token.access_token, resolve_portal_context(request))
    return APIResponse(message="Authentication verified successfully.", data=token)


OAUTH_STATE_COOKIE_NAME = "plane_oauth_state"


def _consumer_oauth_redirect(query_param: str, value: str, clear_state: bool = False) -> RedirectResponse:
    resp = RedirectResponse(
        url=f"/consumer?{urlencode({query_param: value})}",
        status_code=status.HTTP_302_FOUND,
    )
    if clear_state:
        resp.delete_cookie(key=OAUTH_STATE_COOKIE_NAME, path="/api/v1/auth/oauth")
    return resp


@router.get("/oauth/providers", response_model=APIResponse[dict])
async def get_oauth_providers():
    """Advertise enabled third-party OAuth providers without exposing secrets."""
    google_ready = bool(
        (settings.GOOGLE_OAUTH_CLIENT_ID or "").strip()
        and (settings.GOOGLE_OAUTH_CLIENT_SECRET or "").strip()
    )
    return APIResponse(data={"google": google_ready, "apple": False})


@router.get("/oauth/google/login")
async def google_oauth_login(request: Request):
    """Start server-side Google OAuth 2.0 Authorization Code flow with signed state."""
    client_id = (settings.GOOGLE_OAUTH_CLIENT_ID or "").strip()
    client_secret = (settings.GOOGLE_OAUTH_CLIENT_SECRET or "").strip()
    if not client_id or not client_secret:
        return _consumer_oauth_redirect("auth_error", "google_not_configured")

    state_token, nonce = create_oauth_state_token(provider="google", ttl_seconds=600)
    redirect_uri = AuthService.resolve_google_redirect_uri(request)
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state_token,
            "prompt": "select_account",
        }
    )

    is_prod = (settings.ENVIRONMENT or "").strip().lower() == "production"
    resp = RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)
    resp.set_cookie(
        key=OAUTH_STATE_COOKIE_NAME,
        value=nonce,
        httponly=True,
        samesite="lax",
        secure=is_prod,
        max_age=600,
        path="/api/v1/auth/oauth",
    )
    return resp


@router.get("/oauth/google/callback")
async def google_oauth_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Complete Google OAuth callback, mint consumer HttpOnly session cookie, and redirect safely."""
    if error:
        return _consumer_oauth_redirect("auth_error", "google_cancelled", clear_state=True)

    cookie_nonce = request.cookies.get(OAUTH_STATE_COOKIE_NAME)
    if not code or not verify_oauth_state_token(state, cookie_nonce, provider="google"):
        return _consumer_oauth_redirect("auth_error", "google_state_invalid", clear_state=True)

    try:
        redirect_uri = AuthService.resolve_google_redirect_uri(request)
        user = await AuthService.authenticate_google_user(db, code=code, redirect_uri=redirect_uri)
    except HTTPException as exc:
        detail_code = str(exc.detail or "google_auth_failed")
        allowed_codes = {
            "google_email_unverified",
            "account_inactive",
            "google_privileged_account",
            "google_auth_failed",
        }
        return _consumer_oauth_redirect(
            "auth_error",
            detail_code if detail_code in allowed_codes else "google_auth_failed",
            clear_state=True,
        )
    except Exception:
        return _consumer_oauth_redirect("auth_error", "google_auth_failed", clear_state=True)

    access_token = create_access_token(
        subject=str(user.id),
        token_version=getattr(user, "token_version", 0),
    )
    resp = _consumer_oauth_redirect("auth_status", "google_success", clear_state=True)
    _set_session_cookie(resp, access_token, portal_ctx="consumer")
    return resp

