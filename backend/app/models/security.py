"""Small database-backed security state shared by API and worker processes."""
from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base
from .user import utcnow


class ApiRateLimitBucket(Base):
    __tablename__ = "api_rate_limit_buckets"

    # This is a one-way digest of a caller identity plus a limit category.
    # Raw authorization headers and client IP addresses are never stored.
    bucket_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_start: Mapped[int] = mapped_column(Integer)
    request_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
