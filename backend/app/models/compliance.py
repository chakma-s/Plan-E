from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class RegionalPolicyOverride(Base, TimestampMixin):
    """Persisted platform-wide active regional compliance policy override."""

    __tablename__ = "regional_policy_overrides"

    setting_key: Mapped[str] = mapped_column(String(32), primary_key=True, default="active_region")
    region_code: Mapped[str] = mapped_column(String(16), nullable=False, default="GLOBAL")
