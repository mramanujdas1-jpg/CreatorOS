"""Who is signed in, and what they are allowed to do. Every protected route uses these dependencies."""
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models.user import User
from .clerk import TokenError, verify_session_token


def current_identity(request: Request) -> str:
    """The Clerk user id from a valid session token. The person may not have finished onboarding yet."""
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else ""
    if not token:
        raise HTTPException(status_code=401, detail="Sign in required.")
    try:
        return verify_session_token(token)["sub"]
    except TokenError as error:
        raise HTTPException(status_code=401, detail=str(error))


def current_user(clerk_user_id: str = Depends(current_identity), db: Session = Depends(get_db)) -> User:
    user = db.scalar(select(User).where(User.clerk_user_id == clerk_user_id))
    if not user:
        raise HTTPException(status_code=404, detail="not_onboarded")
    return user


def require_role(*roles: str):
    """Use as Depends(require_role("seller")). A creator calling a seller route gets 403."""
    def check(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="Your account type cannot use this feature.")
        return user
    return check
