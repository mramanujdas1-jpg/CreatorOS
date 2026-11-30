"""Reminder plans, notifications and the approval queue. Every query is limited to the signed-in user."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..database import get_db
from ..integrations.base import PlatformError
from ..models.automation import ContentDraft, Notification, ReminderPlan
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
from ..security.permissions import current_user
from ..services.linkedin_publish_service import publish_linkedin_draft
from . import media as media_router

router = APIRouter(prefix="/api", tags=["automation"])
MAX_PLANS = 10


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
def list_plans(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(ReminderPlan).where(ReminderPlan.user_id == user.id).order_by(ReminderPlan.id)).all()


@router.post("/automation/plans", response_model=PlanOut, status_code=201)
def create_plan(data: PlanIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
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
def toggle_plan(plan_id: int, data: PlanToggle, user: User = Depends(current_user), db: Session = Depends(get_db)):
    plan = _own_plan(db, user, plan_id)
    plan.enabled = data.enabled
    db.commit()
    return plan


@router.delete("/automation/plans/{plan_id}", status_code=204)
def delete_plan(plan_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(_own_plan(db, user, plan_id))
    db.commit()


@router.get("/notifications", response_model=list[NotificationOut])
def list_notifications(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(Notification).where(Notification.user_id == user.id)
                      .order_by(Notification.id.desc()).limit(50)).all()


@router.post("/notifications/read-all", status_code=204)
def read_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None)).values(read_at=utcnow()))
    db.commit()


@router.get("/drafts", response_model=list[DraftOut])
def list_drafts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(ContentDraft).where(ContentDraft.user_id == user.id).order_by(ContentDraft.id.desc()).limit(50)).all()
    return [_draft_out(db, d) for d in rows]


@router.post("/drafts", response_model=DraftOut, status_code=201)
def create_draft(data: DraftIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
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
def edit_draft(draft_id: int, data: DraftEditIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    draft = db.scalar(select(ContentDraft).where(ContentDraft.id == draft_id, ContentDraft.user_id == user.id))
    if not draft:
        raise HTTPException(status_code=404, detail="Not found.")
    if draft.status != "pending_approval":
        raise HTTPException(status_code=409, detail="Only pending drafts can be edited.")
    if data.title is not None:
        draft.title = data.title.strip()
    if data.caption is not None:
        draft.caption = data.caption
    if data.hashtags is not None:
        draft.hashtags = data.hashtags.strip()
    if data.article_url is not None:
        draft.article_url = data.article_url.strip()
    db.commit()
    return _draft_out(db, draft)


@router.post("/drafts/{draft_id}/decision", response_model=DraftOut)
def decide(draft_id: int, data: DecisionIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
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
def publish_draft(draft_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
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
def schedule_draft(draft_id: int, data: ScheduleIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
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
