from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base
from .user import utcnow


class VideoJob(Base):
    """Background FFmpeg video edit job. Never alters original MediaFile rows."""
    __tablename__ = "video_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    source_media_ids: Mapped[str] = mapped_column(String(200))
    output_media_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("media_files.id", ondelete="SET NULL"), nullable=True)
    output_name: Mapped[str] = mapped_column(String(255))
    template: Mapped[str] = mapped_column(String(40), default="custom")
    aspect_ratio: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued, processing, succeeded, failed
    error_message: Mapped[str] = mapped_column(String(500), default="")
    render_spec_json: Mapped[str] = mapped_column(Text, default="{}")
    progress_percent: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    render_duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    worker_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class VideoProject(Base):
    """Editable multi-track video editing project storing timeline JSON independently of exported MP4s."""
    __tablename__ = "video_projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(150), default="Untitled Project")
    aspect_ratio: Mapped[str] = mapped_column(String(16), default="9:16")
    width: Mapped[int] = mapped_column(Integer, default=1080)
    height: Mapped[int] = mapped_column(Integer, default=1920)
    fps: Mapped[int] = mapped_column(Integer, default=30)
    timeline_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class VeoGenerationJob(Base):
    """A single explicitly approved Google Veo generation; provider requests are never retried."""
    __tablename__ = "veo_generation_jobs"
    __table_args__ = (
        UniqueConstraint("user_id", "request_key", name="uq_veo_user_request_key"),
        UniqueConstraint("user_id", "active_slot", name="uq_veo_user_active_slot"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    request_key: Mapped[str] = mapped_column(String(36))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    prompt: Mapped[str] = mapped_column(Text)
    input_media_id: Mapped[int | None] = mapped_column(ForeignKey("media_files.id", ondelete="SET NULL"), nullable=True)
    model: Mapped[str] = mapped_column(String(60))
    aspect_ratio: Mapped[str] = mapped_column(String(5))
    duration_seconds: Mapped[int] = mapped_column(Integer)
    resolution: Mapped[str] = mapped_column(String(8))
    estimated_cost_usd: Mapped[float] = mapped_column(Float)
    cost_confirmed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    active_slot: Mapped[int | None] = mapped_column(Integer, nullable=True, default=1)
    operation_name: Mapped[str] = mapped_column(String(500), default="")
    output_media_id: Mapped[int | None] = mapped_column(ForeignKey("media_files.id", ondelete="SET NULL"), nullable=True)
    error_message: Mapped[str] = mapped_column(String(500), default="")
    worker_locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
