"""Reminder plans, notifications and the approval queue. Every query is limited to the signed-in user."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..database import get_db
from ..integrations.base import PlatformError
from ..models.automation import AutomationRule, AutopilotLog, AutopilotSetting, ContentDraft, ContentDraftVersion, Notification, ReminderPlan
from ..models.media import MediaFile
from ..models.user import User, utcnow
from ..schemas.automation import (
    DAY_ORDER,
    PLATFORM_NAMES,
    DecisionIn,
    DraftEditIn,
    DraftIn,
    DraftOut,
    NotificationOut,
    PlanIn,
    PlanOut,
    PlanToggle,
    ScheduleIn,
)
from ..security.permissions import require_role
from ..services.linkedin_publish_service import publish_linkedin_draft
from . import media as media_router

router = APIRouter(prefix="/api", tags=["automation"])
MAX_PLANS = 10


class DraftVersionOut(BaseModel):
    id: int
    version_number: int
    title: str
    caption: str
    hashtags: str
    article_url: str
    saved_at: datetime


def _save_draft_version(db: Session, draft: ContentDraft) -> ContentDraftVersion:
    latest = db.scalar(select(ContentDraftVersion.version_number).where(
        ContentDraftVersion.draft_id == draft.id,
        ContentDraftVersion.user_id == draft.user_id,
    ).order_by(ContentDraftVersion.version_number.desc()).limit(1)) or 0
    version = ContentDraftVersion(
        draft_id=draft.id, user_id=draft.user_id, version_number=latest + 1,
        title=draft.title, caption=draft.caption or "", hashtags=draft.hashtags or "",
        article_url=draft.article_url or "",
    )
    db.add(version)
    return version


def _own_plan(db: Session, user: User, plan_id: int) -> ReminderPlan:
    plan = db.scalar(select(ReminderPlan).where(ReminderPlan.id == plan_id, ReminderPlan.user_id == user.id))
    if not plan:
        raise HTTPException(status_code=404, detail="Not found.")
    return plan


def _draft_out(db: Session, draft: ContentDraft) -> DraftOut:
    video_url = None
    if draft.media_file_id:
        media_item = db.get(MediaFile, draft.media_file_id)
        if media_item:
            video_url = media_router._out(media_item).url
    return DraftOut(
        id=draft.id,
        title=draft.title,
        caption=draft.caption,
        hashtags=draft.hashtags or "",
        platform=draft.platform,
        media_file_id=draft.media_file_id,
        video_url=video_url,
        article_url=draft.article_url or "",
        trend_note=draft.trend_note or "",
        status=draft.status,
        publish_status=draft.publish_status or "",
        external_post_id=draft.external_post_id or "",
        publish_error=draft.publish_error or "",
        scheduled_for=draft.scheduled_for,
        published_at=draft.published_at,
        created_at=draft.created_at,
        decided_at=draft.decided_at,
    )


@router.get("/automation/plans", response_model=list[PlanOut])
def list_plans(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    return db.scalars(select(ReminderPlan).where(ReminderPlan.user_id == user.id).order_by(ReminderPlan.id)).all()


@router.post("/automation/plans", response_model=PlanOut, status_code=201)
def create_plan(data: PlanIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    count = len(db.scalars(select(ReminderPlan.id).where(ReminderPlan.user_id == user.id)).all())
    if count >= MAX_PLANS:
        raise HTTPException(status_code=409, detail=f"You can have at most {MAX_PLANS} reminder plans.")
    days = ",".join(day for day in DAY_ORDER if day in data.days)
    plan = ReminderPlan(
        user_id=user.id,
        title=data.title.strip(),
        time_of_day=data.time_of_day,
        days=days,
        timezone=data.timezone,
        enabled=data.enabled,
        platform=data.platform,
        auto_prepare=data.auto_prepare,
        preferred_tags=data.preferred_tags.strip(),
        template=data.template,
    )
    db.add(plan)
    db.commit()
    return plan


@router.patch("/automation/plans/{plan_id}", response_model=PlanOut)
def toggle_plan(plan_id: int, data: PlanToggle, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    plan = _own_plan(db, user, plan_id)
    plan.enabled = data.enabled
    db.commit()
    return plan


@router.delete("/automation/plans/{plan_id}", status_code=204)
def delete_plan(plan_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    db.delete(_own_plan(db, user, plan_id))
    db.commit()


@router.get("/notifications", response_model=list[NotificationOut])
def list_notifications(user: User = Depends(require_role("creator", "seller")), db: Session = Depends(get_db)):
    return db.scalars(select(Notification).where(Notification.user_id == user.id)
                      .order_by(Notification.id.desc()).limit(50)).all()


@router.post("/notifications/read-all", status_code=204)
def read_all(user: User = Depends(require_role("creator", "seller")), db: Session = Depends(get_db)):
    db.execute(update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None)).values(read_at=utcnow()))
    db.commit()


@router.get("/drafts", response_model=list[DraftOut])
def list_drafts(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    rows = db.scalars(select(ContentDraft).where(ContentDraft.user_id == user.id).order_by(ContentDraft.id.desc()).limit(50)).all()
    return [_draft_out(db, d) for d in rows]


@router.post("/drafts", response_model=DraftOut, status_code=201)
def create_draft(data: DraftIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    """Adds an item to the approval queue."""
    if data.media_file_id is not None:
        item = db.scalar(select(MediaFile).where(MediaFile.id == data.media_file_id, MediaFile.user_id == user.id))
        if not item:
            raise HTTPException(status_code=404, detail="Attached media file not found.")
    draft = ContentDraft(
        user_id=user.id,
        title=data.title.strip(),
        caption=data.caption,
        hashtags=data.hashtags,
        platform=data.platform,
        media_file_id=data.media_file_id,
        article_url=data.article_url.strip(),
        trend_note=data.trend_note,
    )
    db.add(draft)
    db.add(Notification(user_id=user.id, kind="review_request", title="Ready for your review",
                        body=f"Can this go to {PLATFORM_NAMES[data.platform]}? {draft.title}"))
    db.commit()
    return _draft_out(db, draft)


@router.patch("/drafts/{draft_id}", response_model=DraftOut)
def edit_draft(draft_id: int, data: DraftEditIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    draft = db.scalar(select(ContentDraft).where(ContentDraft.id == draft_id, ContentDraft.user_id == user.id))
    if not draft:
        raise HTTPException(status_code=404, detail="Not found.")
    if draft.status != "pending_approval":
        raise HTTPException(status_code=409, detail="Only pending drafts can be edited.")
    next_values = {}
    if data.title is not None:
        title = data.title.strip()
        if not title:
            raise HTTPException(status_code=422, detail="Draft title cannot be empty.")
        next_values["title"] = title
    if data.caption is not None:
        next_values["caption"] = data.caption
    if data.hashtags is not None:
        next_values["hashtags"] = data.hashtags.strip()
    if data.article_url is not None:
        next_values["article_url"] = data.article_url.strip()
    if any(getattr(draft, key) != value for key, value in next_values.items()):
        _save_draft_version(db, draft)
        for key, value in next_values.items():
            setattr(draft, key, value)
    db.commit()
    return _draft_out(db, draft)


@router.get("/drafts/{draft_id}/versions", response_model=list[DraftVersionOut])
def list_draft_versions(draft_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    draft = db.scalar(select(ContentDraft).where(ContentDraft.id == draft_id, ContentDraft.user_id == user.id))
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found.")
    return db.scalars(select(ContentDraftVersion).where(
        ContentDraftVersion.draft_id == draft.id,
        ContentDraftVersion.user_id == user.id,
    ).order_by(ContentDraftVersion.version_number.desc())).all()


@router.post("/drafts/{draft_id}/versions/{version_id}/restore", response_model=DraftOut)
def restore_draft_version(draft_id: int, version_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    draft = db.scalar(select(ContentDraft).where(ContentDraft.id == draft_id, ContentDraft.user_id == user.id))
    version = db.scalar(select(ContentDraftVersion).where(
        ContentDraftVersion.id == version_id,
        ContentDraftVersion.draft_id == draft_id,
        ContentDraftVersion.user_id == user.id,
    ))
    if draft is None or version is None:
        raise HTTPException(status_code=404, detail="Draft version not found.")
    if draft.status != "pending_approval":
        raise HTTPException(status_code=409, detail="Only pending drafts can be restored.")
    if any(getattr(draft, key) != getattr(version, key) for key in ("title", "caption", "hashtags", "article_url")):
        _save_draft_version(db, draft)
        for key in ("title", "caption", "hashtags", "article_url"):
            setattr(draft, key, getattr(version, key))
        db.commit()
    return _draft_out(db, draft)


@router.post("/drafts/{draft_id}/decision", response_model=DraftOut)
def decide(draft_id: int, data: DecisionIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    draft = db.scalar(select(ContentDraft).where(ContentDraft.id == draft_id, ContentDraft.user_id == user.id))
    if not draft:
        raise HTTPException(status_code=404, detail="Not found.")
    if draft.status != "pending_approval":
        raise HTTPException(status_code=409, detail="This item was already decided.")
    draft.status = "approved" if data.decision == "approve" else "rejected"
    draft.decided_at = utcnow()
    db.commit()
    return _draft_out(db, draft)


@router.post("/drafts/{draft_id}/publish", response_model=DraftOut)
def publish_draft(draft_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    draft = db.scalar(select(ContentDraft).where(ContentDraft.id == draft_id, ContentDraft.user_id == user.id))
    if not draft:
        raise HTTPException(status_code=404, detail="Not found.")
    if draft.status != "approved":
        raise HTTPException(status_code=409, detail="Approve this draft before publishing.")
    try:
        publish_linkedin_draft(db, draft, user, media_router.MEDIA_DIR)
    except PlatformError as exc:
        status = 401 if exc.code == "expired" else (400 if exc.code in ("not_connected", "missing_media", "invalid_media", "unsupported_platform", "missing_scope") else 502)
        raise HTTPException(status_code=status, detail=str(exc))
    return _draft_out(db, draft)


@router.post("/drafts/{draft_id}/schedule", response_model=DraftOut)
def schedule_draft(draft_id: int, data: ScheduleIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    draft = db.scalar(select(ContentDraft).where(ContentDraft.id == draft_id, ContentDraft.user_id == user.id))
    if not draft:
        raise HTTPException(status_code=404, detail="Not found.")
    if draft.status != "approved":
        raise HTTPException(status_code=409, detail="Approve this draft before scheduling.")
    if draft.platform != "linkedin":
        raise HTTPException(status_code=400, detail="Scheduled publishing is currently supported for LinkedIn only.")
    from datetime import timezone
    sched = data.scheduled_for
    if sched.tzinfo is not None:
        sched = sched.astimezone(timezone.utc).replace(tzinfo=None)
    draft.scheduled_for = sched
    draft.publish_status = "scheduled"
    draft.publish_error = ""
    db.commit()
    return _draft_out(db, draft)


class RuleIn(BaseModel):
    platform: Literal["instagram", "youtube", "facebook"] = "instagram"
    rule_type: Literal["comment_reply", "story_reply", "dm_auto", "auto_upload", "auto_reel", "auto_content"]
    name: str = Field(min_length=2, max_length=120)
    trigger_keywords: str = Field(default="", max_length=300)
    reply_template: str = Field(default="", max_length=600)
    ai_smart_reply: bool = True
    enabled: bool = True


class RulePatchIn(BaseModel):
    enabled: bool | None = None
    ai_smart_reply: bool | None = None
    reply_template: str | None = Field(default=None, max_length=600)
    trigger_keywords: str | None = Field(default=None, max_length=300)


def _rule_out(rule: AutomationRule) -> dict:
    return {
        "id": rule.id,
        "platform": rule.platform,
        "rule_type": rule.rule_type,
        "name": rule.name,
        "trigger_keywords": rule.trigger_keywords,
        "reply_template": rule.reply_template,
        "ai_smart_reply": rule.ai_smart_reply,
        "enabled": rule.enabled,
        "created_at": rule.created_at,
    }


@router.get("/automation/rules")
def list_rules(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    rows = db.scalars(select(AutomationRule).where(AutomationRule.user_id == user.id).order_by(AutomationRule.id.desc())).all()
    return [_rule_out(r) for r in rows]


@router.post("/automation/rules", status_code=201)
def create_rule(data: RuleIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    rule = AutomationRule(
        user_id=user.id,
        platform=data.platform,
        rule_type=data.rule_type,
        name=data.name.strip(),
        trigger_keywords=data.trigger_keywords.strip(),
        reply_template=data.reply_template.strip(),
        ai_smart_reply=data.ai_smart_reply,
        enabled=data.enabled,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return _rule_out(rule)


@router.patch("/automation/rules/{rule_id}")
def update_rule(rule_id: int, data: RulePatchIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    rule = db.scalar(select(AutomationRule).where(AutomationRule.id == rule_id, AutomationRule.user_id == user.id))
    if not rule:
        raise HTTPException(status_code=404, detail="Automation rule not found.")
    if data.enabled is not None:
        rule.enabled = data.enabled
    if data.ai_smart_reply is not None:
        rule.ai_smart_reply = data.ai_smart_reply
    if data.reply_template is not None:
        rule.reply_template = data.reply_template.strip()
    if data.trigger_keywords is not None:
        rule.trigger_keywords = data.trigger_keywords.strip()
    db.commit()
    db.refresh(rule)
    return _rule_out(rule)


@router.delete("/automation/rules/{rule_id}", status_code=204)
def delete_rule(rule_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    rule = db.scalar(select(AutomationRule).where(AutomationRule.id == rule_id, AutomationRule.user_id == user.id))
    if not rule:
        raise HTTPException(status_code=404, detail="Automation rule not found.")
    db.delete(rule)
    db.commit()


# ---- Per-platform Autopilot settings, Pause-All switch, and Action History ----

AUTOPILOT_PLATFORMS: dict[str, dict] = {
    "youtube": {
        "label": "YouTube",
        "supported_actions": ["upload_reminder", "prepare_draft"],
        "unavailable_note": "Direct video upload and comment replies are not available yet (requires YouTube OAuth verification).",
    },
    "instagram": {
        "label": "Instagram",
        "supported_actions": ["upload_reminder", "prepare_draft"],
        "unavailable_note": "Comments, DMs, and story replies are waiting for Meta approval.",
    },
    "facebook": {
        "label": "Facebook",
        "supported_actions": ["upload_reminder", "prepare_draft"],
        "unavailable_note": "Page publishing and comment automation are waiting for Meta approval.",
    },
    "linkedin": {
        "label": "LinkedIn",
        "supported_actions": ["publish_scheduled_approved"],
        "unavailable_note": "LinkedIn supports approved member post scheduling only. No comment or video automation.",
    },
}


class PauseAllIn(BaseModel):
    paused: bool


class AutopilotPlatformIn(BaseModel):
    mode: Literal["manual", "copilot", "controlled"]
    allowed_actions: list[str] = Field(default_factory=list)


@router.get("/automation/autopilot")
def get_autopilot_settings(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    rows = db.scalars(select(AutopilotSetting).where(AutopilotSetting.user_id == user.id)).all()
    by_platform = {r.platform: r for r in rows}
    platforms = []
    for plat, meta in AUTOPILOT_PLATFORMS.items():
        row = by_platform.get(plat)
        allowed = [a for a in (row.allowed_actions.split(",") if row and row.allowed_actions else []) if a in meta["supported_actions"]]
        platforms.append({
            "platform": plat,
            "label": meta["label"],
            "mode": row.mode if row else "copilot",
            "allowed_actions": allowed if row else list(meta["supported_actions"]),
            "supported_actions": meta["supported_actions"],
            "unavailable_note": meta["unavailable_note"],
        })
    return {
        "paused_all": bool(user.autopilot_paused),
        "safety_note": "Personal or sensitive conversations always stay manual. Nothing publishes without approval unless a supported Controlled action is enabled.",
        "platforms": platforms,
    }


@router.put("/automation/autopilot/pause-all")
def set_autopilot_pause_all(data: PauseAllIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    user.autopilot_paused = data.paused
    db.add(AutopilotLog(
        user_id=user.id,
        platform="all",
        action="pause_all_enabled" if data.paused else "pause_all_disabled",
        mode="manual" if data.paused else "copilot",
        status="executed",
        detail="All automated actions paused by user." if data.paused else "Global pause lifted by user.",
    ))
    db.commit()
    return {"paused_all": bool(user.autopilot_paused)}


@router.put("/automation/autopilot/{platform}")
def update_autopilot_platform(
    platform: Literal["youtube", "instagram", "facebook", "linkedin"],
    data: AutopilotPlatformIn,
    user: User = Depends(require_role("creator")),
    db: Session = Depends(get_db),
):
    meta = AUTOPILOT_PLATFORMS[platform]
    unsupported = [a for a in data.allowed_actions if a not in meta["supported_actions"]]
    if unsupported:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported action(s) for {meta['label']}: {', '.join(unsupported)}.",
        )
    row = db.scalar(
        select(AutopilotSetting).where(AutopilotSetting.user_id == user.id, AutopilotSetting.platform == platform)
    )
    if not row:
        row = AutopilotSetting(user_id=user.id, platform=platform)
        db.add(row)
    row.mode = data.mode
    row.allowed_actions = ",".join(dict.fromkeys(data.allowed_actions))
    row.updated_at = utcnow()
    db.add(AutopilotLog(
        user_id=user.id,
        platform=platform,
        action="settings_updated",
        mode=data.mode,
        status="executed",
        detail=f"{meta['label']} set to {data.mode} mode (allowed: {row.allowed_actions or 'none'}).",
    ))
    db.commit()
    return {
        "platform": platform,
        "mode": row.mode,
        "allowed_actions": [a for a in row.allowed_actions.split(",") if a],
    }


@router.get("/automation/autopilot/history")
def list_autopilot_history(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(AutopilotLog).where(AutopilotLog.user_id == user.id).order_by(AutopilotLog.id.desc()).limit(100)
    ).all()
    return [
        {
            "id": r.id,
            "platform": r.platform,
            "action": r.action,
            "mode": r.mode,
            "status": r.status,
            "detail": r.detail,
            "created_at": r.created_at,
        }
        for r in rows
    ]
