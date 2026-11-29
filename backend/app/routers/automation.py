"""Reminder plans, notifications and the approval queue. Every query is limited to the signed-in user."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..database import get_db
from ..models.automation import ContentDraft, Notification, ReminderPlan
from ..models.user import User, utcnow
from ..schemas.automation import (DAY_ORDER, PLATFORM_NAMES, DecisionIn, DraftIn, DraftOut, NotificationOut, PlanIn, PlanOut, PlanToggle)
from ..security.permissions import current_user

router = APIRouter(prefix="/api", tags=["automation"])
MAX_PLANS = 10


def _own_plan(db: Session, user: User, plan_id: int) -> ReminderPlan:
    plan = db.scalar(select(ReminderPlan).where(ReminderPlan.id == plan_id, ReminderPlan.user_id == user.id))
    if not plan:
        raise HTTPException(status_code=404, detail="Not found.")
    return plan


@router.get("/automation/plans", response_model=list[PlanOut])
def list_plans(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(ReminderPlan).where(ReminderPlan.user_id == user.id).order_by(ReminderPlan.id)).all()


@router.post("/automation/plans", response_model=PlanOut, status_code=201)
def create_plan(data: PlanIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    count = len(db.scalars(select(ReminderPlan.id).where(ReminderPlan.user_id == user.id)).all())
    if count >= MAX_PLANS:
        raise HTTPException(status_code=409, detail=f"You can have at most {MAX_PLANS} reminder plans.")
    days = ",".join(day for day in DAY_ORDER if day in data.days)
    plan = ReminderPlan(user_id=user.id, title=data.title.strip(), time_of_day=data.time_of_day, days=days,
                        timezone=data.timezone, enabled=data.enabled)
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
    return db.scalars(select(ContentDraft).where(ContentDraft.user_id == user.id).order_by(ContentDraft.id.desc()).limit(50)).all()


@router.post("/drafts", response_model=DraftOut, status_code=201)
def create_draft(data: DraftIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Adds an item to the approval queue. Later the editing pipeline will create these automatically."""
    draft = ContentDraft(user_id=user.id, title=data.title.strip(), caption=data.caption, platform=data.platform)
    db.add(draft)
    db.add(Notification(user_id=user.id, kind="review_request", title="Ready for your review",
                        body=f"Can this go to {PLATFORM_NAMES[data.platform]}? {draft.title}"))
    db.commit()
    return draft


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
    return draft
