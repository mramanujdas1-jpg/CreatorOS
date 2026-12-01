from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


def utcnow() -> datetime:
    """Current UTC time without timezone info, so SQLite and PostgreSQL behave the same."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    """Our own record for a person who signed in with Clerk. Clerk keeps the email, phone, password and username.
    We keep only what the product needs: who they are in Clerk, a display name and their role."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    clerk_user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(20))  # "creator" or "seller", chosen once at onboarding
    trend_region: Mapped[str | None] = mapped_column(String(8), nullable=True, default=None)
    autopilot_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
