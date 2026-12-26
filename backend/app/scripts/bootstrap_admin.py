"""Idempotent CLI utility to create or rotate the initial production Admin user.

Usage:
    ADMIN_EMAIL=ops@domain.com ADMIN_PASSWORD='...' python -m app.scripts.bootstrap_admin
"""

import argparse
import asyncio
import os
import sys
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.security import get_password_hash
from app.models.user import User, UserRole


async def bootstrap_admin(email: str, password: str, full_name: str) -> None:
    normalized_email = email.strip().lower()
    if len(password) < 12:
        raise ValueError("Admin password must be at least 12 characters long.")

    async with AsyncSessionLocal() as db:
        existing = (
            await db.execute(select(User).where(User.email == normalized_email))
        ).scalar_one_or_none()
        if existing:
            existing.role = UserRole.ADMIN
            existing.is_active = True
            existing.is_verified = True
            existing.password_hash = get_password_hash(password)
            existing.token_version = getattr(existing, "token_version", 0) + 1
            await db.commit()
            print(f"Updated existing administrator account: {normalized_email}")
            return

        admin_user = User(
            email=normalized_email,
            full_name=full_name.strip() or "System Administrator",
            password_hash=get_password_hash(password),
            role=UserRole.ADMIN,
            is_active=True,
            is_verified=True,
        )
        db.add(admin_user)
        await db.commit()
        print(f"Created administrator account: {normalized_email}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap initial Plan-E Admin account.")
    parser.add_argument("--email", default=os.environ.get("ADMIN_EMAIL", ""))
    parser.add_argument("--password", default=os.environ.get("ADMIN_PASSWORD", ""))
    parser.add_argument("--full-name", default=os.environ.get("ADMIN_FULL_NAME", "System Administrator"))
    args = parser.parse_args()

    if not args.email or not args.password:
        print("Error: --email / ADMIN_EMAIL and --password / ADMIN_PASSWORD are required.", file=sys.stderr)
        return 1

    asyncio.run(bootstrap_admin(args.email, args.password, args.full_name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
