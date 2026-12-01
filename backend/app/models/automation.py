from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base
from .user import utcnow


class ReminderPlan(Base):
    """A repeating upload reminder, for example a daily vlog at 18:00 in the user's time zone."""
    __tablename__ = "reminder_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(100))
    time_of_day: Mapped[str] = mapped_column(String(5))   # "HH:MM"
    days: Mapped[str] = mapped_column(String(40))         # "mon,tue,wed"
    timezone: Mapped[str] = mapped_column(String(64))     # IANA name such as "Asia/Kolkata"
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_fired_on: Mapped[str | None] = mapped_column(String(10), nullable=True)  # local date, so it fires once a day
    platform: Mapped[str] = mapped_column(String(20), default="youtube")
    auto_prepare: Mapped[bool] = mapped_column(Boolean, default=False)
    preferred_tags: Mapped[str] = mapped_column(String(200), default="")
    template: Mapped[str] = mapped_column(String(40), default="vertical_30s")


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(150))
    body: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ContentDraft(Base):
    """Something waiting for the creator's yes or no before it may be published."""
    __tablename__ = "content_drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(150))
    caption: Mapped[str] = mapped_column(String(2000), default="")
    hashtags: Mapped[str] = mapped_column(String(500), default="")
    platform: Mapped[str] = mapped_column(String(20))
    media_file_id: Mapped[int | None] = mapped_column(ForeignKey("media_files.id", ondelete="SET NULL"), nullable=True)
    article_url: Mapped[str] = mapped_column(String(500), default="")
    trend_note: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending_approval")  # pending_approval, approved, rejected
    publish_status: Mapped[str] = mapped_column(String(30), default="")  # "", scheduled, publishing, published, failed
    external_post_id: Mapped[str] = mapped_column(String(120), default="")
    publish_error: Mapped[str] = mapped_column(String(500), default="")
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ContentDraftVersion(Base):
    """Immutable snapshots of prior editable draft content, scoped to its owner."""
    __tablename__ = "content_draft_versions"
    __table_args__ = (UniqueConstraint("draft_id", "version_number", name="uq_draft_version_number"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("content_drafts.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(150))
    caption: Mapped[str] = mapped_column(String(2000), default="")
    hashtags: Mapped[str] = mapped_column(String(500), default="")
    article_url: Mapped[str] = mapped_column(String(500), default="")
    saved_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AutomationRule(Base):
    """Creator social automation rule: comment auto-reply, story reply, auto-upload/reel, auto-content."""
    __tablename__ = "automation_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    platform: Mapped[str] = mapped_column(String(20), default="instagram")  # instagram, youtube, facebook
    rule_type: Mapped[str] = mapped_column(String(30))  # comment_reply, story_reply, dm_auto, auto_upload, auto_reel, auto_content
    name: Mapped[str] = mapped_column(String(120))
    trigger_keywords: Mapped[str] = mapped_column(String(300), default="")
    reply_template: Mapped[str] = mapped_column(String(600), default="")
    ai_smart_reply: Mapped[bool] = mapped_column(Boolean, default=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AutopilotSetting(Base):
    """Per-platform Autopilot mode (manual, copilot, controlled) and user-allowed actions."""
    __tablename__ = "autopilot_settings"
    __table_args__ = (UniqueConstraint("user_id", "platform", name="one_autopilot_per_platform"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    platform: Mapped[str] = mapped_column(String(20))
    mode: Mapped[str] = mapped_column(String(20), default="copilot")  # manual, copilot, controlled
    allowed_actions: Mapped[str] = mapped_column(String(300), default="upload_reminder,prepare_draft")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AutopilotLog(Base):
    """History log of every automated, suggested, or skipped Autopilot action."""
    __tablename__ = "autopilot_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    platform: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(60))
    mode: Mapped[str] = mapped_column(String(20), default="copilot")
    status: Mapped[str] = mapped_column(String(20), default="executed")  # executed, suggested, skipped, failed
    detail: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
