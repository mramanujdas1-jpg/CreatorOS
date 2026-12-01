"""Analytics, Gemini content analyzer, and user-chosen regional YouTube trends."""
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..integrations.base import PlatformError
from ..models.user import User
from ..security.permissions import require_role
from ..services import analytics_service
from ..services.gemini_service import AIError, gemini
from ..services.rate_limit_service import enforce_user_ai_limit

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


class RegionIn(BaseModel):
    region_code: str

    @field_validator("region_code")
    @classmethod
    def valid_iso_region(cls, value: str) -> str:
        code = value.strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", code):
            raise ValueError("Choose a valid 2-letter country/region code (for example IN, GB, US).")
        return code


@router.get("/overview")
def overview(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    try:
        return analytics_service.fetch_channel_analytics(db, user)
    except PlatformError as problem:
        raise HTTPException(status_code=502, detail=str(problem))


@router.get("/regions")
def regions(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    return {
        "saved_region": user.trend_region,
        "regions": analytics_service.fetch_regions(db, user),
    }


@router.patch("/region")
def save_region(data: RegionIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    user.trend_region = data.region_code
    db.commit()
    return {"region_code": user.trend_region}


@router.get("/trends")
def trends(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    try:
        return analytics_service.fetch_regional_trends(db, user)
    except PlatformError as problem:
        raise HTTPException(status_code=502, detail=str(problem))


@router.post("/content-analyzer")
def content_analyzer(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    try:
        data = analytics_service.fetch_channel_analytics(db, user)
    except PlatformError as problem:
        raise HTTPException(status_code=502, detail=str(problem))

    if not data["connected"]:
        raise HTTPException(status_code=400, detail="Connect YouTube first to analyze your channel.")
    if not data["videos"]:
        raise HTTPException(status_code=400, detail="No recent YouTube videos were found to analyze.")

    try:
        enforce_user_ai_limit(db, user.id)
        gemini.check_rate_limit(user.id)
        analysis = gemini.analyze_channel_content(
            channel_title=data["channel"]["title"],
            videos=data["videos"],
        )
    except AIError as err:
        raise HTTPException(status_code=err.status_code, detail=str(err))

    return {
        **analysis,
        "channel_title": data["channel"]["title"],
        "videos_analyzed": len(data["videos"]),
        "model": settings.gemini_model,
        "ai_label": "AI interpretation of your channel's public video data.",
    }
