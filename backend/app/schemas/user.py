import uuid
from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel, EmailStr, ConfigDict, Field
from app.models.user import UserRole


class UserBase(BaseModel):
    email: EmailStr
    full_name: str
    phone_number: Optional[str] = None
    role: UserRole = UserRole.CUSTOMER


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(..., min_length=1, max_length=255)
    phone_number: Optional[str] = Field(default=None, max_length=50)
    password: str = Field(..., min_length=8, max_length=256)


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=256)


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    phone_number: Optional[str] = Field(default=None, max_length=50)


class UserResponse(UserBase):
    id: uuid.UUID
    is_active: bool
    is_verified: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class TokenPayload(BaseModel):
    sub: Optional[str] = None
    exp: Optional[int] = None


class VendorProfileCreate(BaseModel):
    business_name: str
    tax_id: Optional[str] = None
    contact_email: EmailStr
    contact_phone: str


class VendorProfileResponse(VendorProfileCreate):
    id: uuid.UUID
    user_id: uuid.UUID
    is_verified: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SendOTPRequest(BaseModel):
    target: str  # Email address or phone number
    purpose: Literal["login", "signup", "recovery"] = "login"


class SendOTPResponse(BaseModel):
    message: str
    target: str
    channel: str
    expires_in_seconds: int = 600
    dev_code_hint: Optional[str] = None


class VerifyOTPRequest(BaseModel):
    target: str
    otp_code: str
    purpose: Literal["login", "signup", "recovery"] = "login"
    full_name: Optional[str] = None
    new_password: Optional[str] = Field(default=None, min_length=8)

