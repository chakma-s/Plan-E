import secrets
from typing import Optional
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token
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

