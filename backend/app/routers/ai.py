"""AI endpoints powered by Gemini free tier: draft generation and photo tag suggestions."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models.user import User
from ..security.permissions import current_user
from ..services.gemini_service import AIError, gemini
from .media import MediaOut, _own, _out, _path

router = APIRouter(prefix="/api/ai", tags=["ai"])


class GenerateIn(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    platform: Literal["instagram", "youtube", "linkedin", "facebook", "tiktok"]
    tone: Literal["friendly", "professional", "educational", "storytelling", "bold"] = "friendly"
    language: str = Field(default="English", max_length=40)
    audience: str = Field(default="", max_length=150)

    @field_validator("topic")
    @classmethod
    def clean_topic(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Enter a topic of at least 3 characters.")
        return cleaned


class GenerateOut(BaseModel):
    title: str
    hooks: list[str]
    script: str
    caption: str
    hashtags: list[str]
    model: str
    draft_only: bool = True


@router.post("/generate", response_model=GenerateOut)
def generate_content(data: GenerateIn, user: User = Depends(current_user)):
    try:
        gemini.check_rate_limit(user.id)
        draft = gemini.generate_draft(
            topic=data.topic,
            platform=data.platform,
            tone=data.tone,
            language=data.language.strip() or "English",
            audience=data.audience.strip(),
        )
    except AIError as err:
        raise HTTPException(status_code=err.status_code, detail=str(err))
    return GenerateOut(**draft, model=settings.gemini_model, draft_only=True)


@router.post("/media/{media_id}/suggest-tags", response_model=MediaOut)
def suggest_media_tags(media_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    item = _own(db, user, media_id)
    if item.kind != "image":
        raise HTTPException(
            status_code=400,
            detail="Video frame tagging requires FFmpeg, which is added in Phase 5. Edit video tags manually for now.",
        )
    file_path = _path(item)
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Media file not found on disk.")
    try:
        gemini.check_rate_limit(user.id)
        tags = gemini.suggest_tags(image_bytes=file_path.read_bytes(), mime_type=item.mime)
    except AIError as err:
        raise HTTPException(status_code=err.status_code, detail=str(err))

    item.suggested_tags = ", ".join(tags)
    db.commit()
    return _out(item)
