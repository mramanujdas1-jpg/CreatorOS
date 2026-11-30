from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, computed_field, field_validator

Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
Platform = Literal["instagram", "facebook", "youtube", "linkedin", "tiktok"]
Template = Literal["vertical_30s", "square_15s", "landscape_clean", "custom"]
PLATFORM_NAMES = {"instagram": "Instagram", "facebook": "Facebook", "youtube": "YouTube", "linkedin": "LinkedIn", "tiktok": "TikTok"}
DAY_ORDER = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class PlanIn(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    time_of_day: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[Day] = Field(min_length=1)
    timezone: str
    enabled: bool = True
    platform: Platform = "youtube"
    auto_prepare: bool = False
    preferred_tags: str = Field(default="", max_length=200)
    template: Template = "vertical_30s"

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown time zone")
        return value


class PlanToggle(BaseModel):
    enabled: bool


class PlanOut(BaseModel):
    id: int
    title: str
    time_of_day: str
    days: list[str]
    timezone: str
    enabled: bool
    platform: str
    auto_prepare: bool
    preferred_tags: str
    template: str
    model_config = {"from_attributes": True}

    @field_validator("days", mode="before")
    @classmethod
    def split_days(cls, value):
        return value.split(",") if isinstance(value, str) else value


class NotificationOut(BaseModel):
    id: int
    kind: str
    title: str
    body: str
    created_at: datetime
    read_at: datetime | None
    model_config = {"from_attributes": True}


class DraftIn(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    caption: str = Field(default="", max_length=2000)
    hashtags: str = Field(default="", max_length=500)
    platform: Platform
    media_file_id: int | None = None
    article_url: str = Field(default="", max_length=500)
    trend_note: str = Field(default="", max_length=500)


class DraftEditIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    caption: str | None = Field(default=None, max_length=2000)
    hashtags: str | None = Field(default=None, max_length=500)
    article_url: str | None = Field(default=None, max_length=500)


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]


class ScheduleIn(BaseModel):
    scheduled_for: datetime


class DraftOut(BaseModel):
    id: int
    title: str
    caption: str
    hashtags: str = ""
    platform: str
    media_file_id: int | None = None
    video_url: str | None = None
    article_url: str = ""
    trend_note: str = ""
    status: str
    publish_status: str = ""
    external_post_id: str = ""
    publish_error: str = ""
    scheduled_for: datetime | None = None
    published_at: datetime | None = None
    created_at: datetime
    decided_at: datetime | None
    model_config = {"from_attributes": True}

    @computed_field
    @property
    def note(self) -> str | None:
        if self.publish_status == "published" and self.external_post_id:
            return f"Published to {PLATFORM_NAMES.get(self.platform, self.platform)} (ID: {self.external_post_id})."
        if self.publish_status == "scheduled" and self.scheduled_for:
            return f"Scheduled for {PLATFORM_NAMES.get(self.platform, self.platform)}."
        if self.publish_status == "failed" and self.publish_error:
            return f"Publish failed: {self.publish_error}"
        if self.status == "approved":
            if self.platform == "linkedin":
                return "Approved. Click Publish to LinkedIn or schedule this post."
            return f"Approved. Download the video or copy the caption to post to {PLATFORM_NAMES.get(self.platform, self.platform)}. Publishing is not available yet."
        return None
