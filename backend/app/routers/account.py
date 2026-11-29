"""Public settings, the current user, and one-time onboarding (choosing creator or seller)."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models.user import User
from ..schemas.account import OnboardIn, UserOut
from ..security.permissions import current_identity, current_user

router = APIRouter(prefix="/api", tags=["account"])


@router.get("/config/public")
def public_config():
    """Values the browser needs. The Clerk publishable key is public by design. Secrets never appear here."""
    return {"clerkPublishableKey": settings.clerk_publishable_key}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.post("/me/onboard", response_model=UserOut, status_code=201)
def onboard(data: OnboardIn, clerk_user_id: str = Depends(current_identity), db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.clerk_user_id == clerk_user_id)):
        raise HTTPException(status_code=409, detail="This account is already set up.")
    user = User(clerk_user_id=clerk_user_id, name=data.name, role=data.role)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This account is already set up.")
    return user
