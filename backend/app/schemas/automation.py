from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, computed_field, field_validator

Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
Platform = Literal["instagram", "facebook", "youtube", "tiktok"]
PLATFORM_NAMES = {"instagram": "Instagram", "facebook": "Facebook", "youtube": "YouTube", "tiktok": "TikTok"}
DAY_ORDER = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class PlanIn(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    time_of_day: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[Day] = Field(min_length=1)
    timezone: str
    enabled: bool = True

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
    platform: Platform


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]


class DraftOut(BaseModel):
    id: int
    title: str
    caption: str
    platform: str
    status: str
    created_at: datetime
    decided_at: datetime | None
    model_config = {"from_attributes": True}

    @computed_field
    @property
    def note(self) -> str | None:
        if self.status == "approved":
            return f"Approved. It will wait here until a {PLATFORM_NAMES.get(self.platform, self.platform)} account is connected. Publishing is not available yet."
        return None
