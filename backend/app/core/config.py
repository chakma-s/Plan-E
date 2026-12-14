import json
from typing import Annotated, List, Optional, Union
from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "Plan-E Travel Reservation Engine"
    API_V1_STR: str = "/api/v1"
    VERSION: str = "1.0.0"
    ENVIRONMENT: str = "development"

    # Security & Authentication
    SECRET_KEY: str = "super-secret-jwt-key-for-plane-ota-development-change-in-prod"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60  # 1 hour default session lifetime
    GOOGLE_OAUTH_CLIENT_ID: Optional[str] = None
    GOOGLE_OAUTH_CLIENT_SECRET: Optional[str] = None
    GOOGLE_OAUTH_REDIRECT_URI: Optional[str] = None

    # Multi-Region & Global Compliance
    DEFAULT_REGION_CODE: str = "GLOBAL"  # e.g. US, EU, GB, IN, BD, AE, GLOBAL
    DEFAULT_CURRENCY: str = "BDT"
    REDIS_URL: Optional[str] = None
    RATE_LIMIT_PER_MINUTE: int = 120
    AUTH_RATE_LIMIT_PER_MINUTE: int = 20
    TRUST_PROXY_HEADERS: bool = False
    TRUSTED_PROXY_IPS: Annotated[List[str], NoDecode] = ["127.0.0.1/32", "::1/128"]
    EXPOSE_DEV_OTP_HINT: bool = False
    ALLOW_UNVERIFIED_DEV_WEBHOOKS: bool = False
    DISABLE_DOCS_IN_PROD: bool = True

    # Database (Default to local SQLite for instant zero-dependency execution; override via .env for Postgres)
    DATABASE_URL: str = "sqlite+aiosqlite:///./plane.db"
    ASYNC_POOL_SIZE: int = 20
    ASYNC_MAX_OVERFLOW: int = 10

    # Pricing & Business Engine
    PLATFORM_FEE_PERCENTAGE: float = 5.0  # 5% platform service fee
    DEFAULT_TAX_PERCENTAGE: float = 8.5   # 8.5% lodging tax
    TAX_DISPLAY_MODE: str = "exclusive"   # 'exclusive' or 'inclusive'

    # Mapbox Config
    MAPBOX_ACCESS_TOKEN: str = "pk.eyJ1IjoicGxhbmUtdHJhdmVsIiwiYSI6ImNsdGVzdHRva2VuIn0.demo"

    # Payment Providers
    PAYMENT_PROVIDER: str = "mock"
    STRIPE_SECRET_KEY: Optional[str] = None
    STRIPE_WEBHOOK_SECRET: Optional[str] = None
    SSLCOMMERZ_STORE_ID: Optional[str] = None
    SSLCOMMERZ_STORE_PASSWD: Optional[str] = None
    SSLCOMMERZ_SANDBOX: bool = True

    # Public Base URL & Hold TTL Expiry
    APP_PUBLIC_BASE_URL: str = "http://localhost:8000"
    PENDING_RESERVATION_TTL_MINUTES: int = 15
    HOLD_EXPIRY_SWEEP_INTERVAL_SECONDS: int = 60

    # Transactional Notifications (SMTP / Webhook SMS)
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_FROM_EMAIL: str = "noreply@plan-e.travel"
    SMTP_USE_TLS: bool = True

    SMS_WEBHOOK_URL: Optional[str] = None
    SMS_API_KEY: Optional[str] = None
    ALLOW_CONSOLE_NOTIFICATIONS_IN_PROD: bool = False

    # Object Storage (S3 / Cloudflare R2)
    S3_BUCKET: Optional[str] = None
    S3_ENDPOINT_URL: Optional[str] = None
    S3_ACCESS_KEY_ID: Optional[str] = None
    S3_SECRET_ACCESS_KEY: Optional[str] = None

    # Startup Seeding Control
    AUTO_SEED_DEMO_DATA: bool = False

    # CORS
    BACKEND_CORS_ORIGINS: Annotated[List[str], NoDecode] = [
        "http://localhost",
        "http://localhost:3000",
        "http://localhost:8000",
        "http://localhost:8080",
        "http://127.0.0.1",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:8000",
        "http://127.0.0.1:8080",
    ]

    @staticmethod
    def normalize_database_url(v: str) -> str:
        """Convert Railway/Heroku postgres:// or postgresql:// URLs to postgresql+asyncpg://."""
        if not isinstance(v, str):
            return v
        url = v.strip()
        if url.startswith("postgres://"):
            return "postgresql+asyncpg://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            return "postgresql+asyncpg://" + url[len("postgresql://"):]
        return url

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _validate_database_url(cls, v: str) -> str:
        return cls.normalize_database_url(v)

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def _parse_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            raw = v.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("BACKEND_CORS_ORIGINS JSON must be a list")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        raise ValueError("BACKEND_CORS_ORIGINS must be a list or string")

    @field_validator("TRUSTED_PROXY_IPS", mode="before")
    @classmethod
    def _parse_trusted_proxies(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            raw = v.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        return ["127.0.0.1/32", "::1/128"]

    def validate_production_security(self) -> None:
        """Fail fast if insecure configuration is used outside explicit local/dev/test environments."""
        env_norm = (self.ENVIRONMENT or "").strip().lower()
        local_envs = {"development", "local", "testing"}
        if env_norm not in local_envs:
            key = (self.SECRET_KEY or "").strip()
            key_lower = key.lower()
            insecure_markers = (
                "super-secret-jwt-key",
                "super-secret-dev-key-change-in-production",
                "change-in-prod",
            )
            if not key or len(key) < 32 or any(marker in key_lower for marker in insecure_markers):
                raise ValueError(
                    "CRITICAL SECURITY ERROR: Running in production with an insecure or short SECRET_KEY "
                    "(must be >= 32 characters and not a default placeholder)."
                )
        if env_norm == "production":
            self.EXPOSE_DEV_OTP_HINT = False
            self.ALLOW_UNVERIFIED_DEV_WEBHOOKS = False
        self.BACKEND_CORS_ORIGINS = [
            origin for origin in self.BACKEND_CORS_ORIGINS if origin not in ("*", "null")
        ]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="allow",
    )


settings = Settings()
settings.validate_production_security()
