"""AI endpoints powered by Gemini free tier: draft generation, photo tag suggestions, and Phase G voice command layer."""
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models.user import User
from ..security.permissions import current_user, require_role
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
def generate_content(data: GenerateIn, user: User = Depends(require_role("creator"))):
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
def suggest_media_tags(media_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    item = _own(db, user, media_id)
    if item.kind != "image":
        raise HTTPException(
            status_code=400,
            detail="Video frame tagging requires FFmpeg. Edit video tags manually for now.",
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


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    context_page: str = Field(default="workspace", max_length=60)


class ChatOut(BaseModel):
    reply: str
    used_gemini: bool = False


def _fallback_chat_reply(message: str, role: str, context_page: str) -> str:
    msg = message.lower()
    if role == "seller":
        if "creator" in msg or "find" in msg or "match" in msg:
            return (
                "Open Find Creators to filter opted-in creators by followers, views, niche, language, and location. "
                "Metrics are labeled Verified, Unverified, or Not available."
            )
        if "campaign" in msg:
            return "I can create a new brand campaign draft for you if you tell me the campaign title and confirm."
        return (
            "I'm your Brand AI Assistant. Ask me for content ideas based on your business type, "
            "or ask me to create a new campaign (I will always ask for your confirmation first)."
        )

    if "pause" in msg:
        return "I can pause or resume all Autopilot automation for you. Confirm below if you want me to proceed."
    if "video" in msg or "template" in msg or "edit" in msg:
        return (
            "Open AI Video Editor to run template-based FFmpeg edits (9:16, 1:1, or 16:9) with captions "
            "and audio filtered by mood from your Media Library."
        )
    if "linkedin" in msg:
        return (
            "LinkedIn is a B2B workspace under Platforms with a Post Writer (draft and approval) and a manual brand/contact tracker."
        )
    return (
        f"I'm your CreatorOS Voice Assistant (on {context_page}). Ask me to pause automation, switch a platform's Autopilot mode, "
        "or create a content draft — I will always ask for confirmation before running any action."
    )


CREATOR_VOICE_ACTIONS = {"pause_all_autopilot", "set_autopilot_mode", "create_content_draft"}
SELLER_VOICE_ACTIONS = {"create_campaign", "generate_brand_ideas"}


def _propose_action_fallback(message: str, role: str) -> tuple[str, dict[str, Any] | None]:
    msg = message.lower().strip()
    if role == "creator":
        if "pause" in msg and ("automation" in msg or "autopilot" in msg or "all" in msg):
            return (
                "I prepared a request to pause all Autopilot automation. Please confirm to execute.",
                {"action_type": "pause_all_autopilot", "label": "Pause all Autopilot automation", "params": {"paused": True}, "requires_confirmation": True},
            )
        if ("resume" in msg or "unpause" in msg) and ("automation" in msg or "autopilot" in msg or "all" in msg):
            return (
                "I prepared a request to resume Autopilot automation. Please confirm to execute.",
                {"action_type": "pause_all_autopilot", "label": "Resume Autopilot automation", "params": {"paused": False}, "requires_confirmation": True},
            )
        if "draft" in msg:
            return (
                "I prepared a content draft for your review queue. Please confirm to save it.",
                {"action_type": "create_content_draft", "label": "Create content draft (pending approval)", "params": {"title": message.strip()[:120], "platform": "youtube", "caption": message.strip()[:500]}, "requires_confirmation": True},
            )
        for plat in ("youtube", "instagram", "facebook", "linkedin"):
            for mode in ("manual", "copilot", "controlled"):
                if plat in msg and mode in msg:
                    return (
                        f"I prepared a request to set {plat.title()} Autopilot to {mode} mode. Please confirm.",
                        {"action_type": "set_autopilot_mode", "label": f"Set {plat.title()} Autopilot to {mode}", "params": {"platform": plat, "mode": mode}, "requires_confirmation": True},
                    )
    elif role == "seller":
        if "create campaign" in msg or "launch campaign" in msg or "new campaign" in msg:
            return (
                "I prepared a new campaign. Please confirm to create it.",
                {"action_type": "create_campaign", "label": "Create brand campaign", "params": {"title": message.strip()[:120], "objective": "Product Launch & Sales", "preferred_platform": "instagram"}, "requires_confirmation": True},
            )
        if "idea" in msg or "content" in msg:
            return (
                "I can generate draft content ideas for your business type. Please confirm to run Gemini.",
                {"action_type": "generate_brand_ideas", "label": "Generate AI brand content ideas (drafts only)", "params": {}, "requires_confirmation": True},
            )
    return _fallback_chat_reply(message, role, "workspace"), None


class VoiceCommandOut(BaseModel):
    reply: str
    proposed_action: dict[str, Any] | None = None
    used_gemini: bool = False


class VoiceExecuteIn(BaseModel):
    confirmed: bool = False
    action_type: str = Field(min_length=1, max_length=60)
    params: dict[str, Any] = Field(default_factory=dict)


@router.post("/chat", response_model=ChatOut)
def ai_chat(data: ChatIn, user: User = Depends(current_user)):
    reply, _ = _propose_action_fallback(data.message, user.role)
    if settings.gemini_api_key:
        try:
            gemini.check_rate_limit(user.id)
            prompt = (
                f"You are CreatorOS AI, a concise voice assistant for a '{user.role}' on page '{data.context_page}'. "
                f"Reply in 1-2 short sentences. Never claim to auto-publish or bypass approval.\nUser: {data.message.strip()}"
            )
            text = gemini._call([{"text": prompt}], json_mode=False)
            return ChatOut(reply=text.strip(), used_gemini=True)
        except AIError:
            pass
    return ChatOut(reply=reply, used_gemini=False)


@router.post("/voice-command", response_model=VoiceCommandOut)
def voice_command(data: ChatIn, user: User = Depends(current_user)):
    """Parse a voice or text command into a concise reply and an optional proposed_action that ALWAYS requires confirmation."""
    allowed = sorted(CREATOR_VOICE_ACTIONS if user.role == "creator" else SELLER_VOICE_ACTIONS)
    if settings.gemini_api_key:
        try:
            gemini.check_rate_limit(user.id)
            prompt = (
                "You are CreatorOS Voice Assistant. Return valid JSON only with keys: "
                "reply (string, 1-2 short spoken sentences) and "
                "proposed_action (null OR object {action_type, label, params}). "
                f"User role: {user.role}. Allowed action_type values: {allowed}. "
                "Never invent unsupported actions. Never execute anything without confirmation.\n"
                f"User: {data.message.strip()}"
            )
            raw = gemini._call([{"text": prompt}], json_mode=True).strip()
            if raw.startswith("```"):
                raw = raw.strip("`")
                if raw.startswith("json"):
                    raw = raw[4:].strip()
            parsed = json.loads(raw)
            action = parsed.get("proposed_action")
            if isinstance(action, dict) and action.get("action_type") in allowed:
                action = {
                    "action_type": action["action_type"],
                    "label": str(action.get("label") or action["action_type"])[:140],
                    "params": action.get("params") if isinstance(action.get("params"), dict) else {},
                    "requires_confirmation": True,
                }
            else:
                action = None
            return VoiceCommandOut(reply=str(parsed.get("reply") or "Ready."), proposed_action=action, used_gemini=True)
        except (AIError, json.JSONDecodeError, TypeError, ValueError):
            pass

    reply, action = _propose_action_fallback(data.message, user.role)
    return VoiceCommandOut(reply=reply, proposed_action=action, used_gemini=False)


@router.post("/voice-execute")
def voice_execute(data: VoiceExecuteIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Execute a previously proposed voice action ONLY after explicit user confirmation and role/ownership checks."""
    if not data.confirmed:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required before executing any action.")

    if data.action_type in CREATOR_VOICE_ACTIONS:
        if user.role != "creator":
            raise HTTPException(status_code=403, detail="Your account type cannot use this feature.")
        from .automation import (
            AutopilotPlatformIn,
            PauseAllIn,
            create_draft,
            set_autopilot_pause_all,
            update_autopilot_platform,
        )
        from ..schemas.automation import DraftIn

        if data.action_type == "pause_all_autopilot":
            paused = bool(data.params.get("paused", True))
            res = set_autopilot_pause_all(PauseAllIn(paused=paused), user=user, db=db)
            return {"executed": True, "action_type": data.action_type, "result": res}
        if data.action_type == "set_autopilot_mode":
            plat = str(data.params.get("platform", ""))
            mode = str(data.params.get("mode", "copilot"))
            if plat not in ("youtube", "instagram", "facebook", "linkedin") or mode not in ("manual", "copilot", "controlled"):
                raise HTTPException(status_code=400, detail="Invalid platform or mode.")
            res = update_autopilot_platform(plat, AutopilotPlatformIn(mode=mode, allowed_actions=[]), user=user, db=db)
            return {"executed": True, "action_type": data.action_type, "result": res}
        if data.action_type == "create_content_draft":
            title = str(data.params.get("title") or "Voice Draft").strip()[:150]
            platform = str(data.params.get("platform") or "youtube")
            if platform not in ("youtube", "instagram", "facebook", "linkedin", "tiktok"):
                platform = "youtube"
            caption = str(data.params.get("caption") or "").strip()[:2000]
            res = create_draft(DraftIn(title=title, caption=caption, platform=platform), user=user, db=db)
            return {"executed": True, "action_type": data.action_type, "result": {"id": res.id, "status": res.status}}

    if data.action_type in SELLER_VOICE_ACTIONS:
        if user.role != "seller":
            raise HTTPException(status_code=403, detail="Your account type cannot use this feature.")
        from .brand import CampaignIn, create_campaign, generate_brand_content_ideas

        if data.action_type == "create_campaign":
            title = str(data.params.get("title") or "Voice Campaign").strip()[:150]
            objective = str(data.params.get("objective") or "Product Launch & Sales").strip()[:200]
            plat = str(data.params.get("preferred_platform") or "instagram")
            res = create_campaign(CampaignIn(title=title, objective=objective, preferred_platform=plat), user=user, db=db)
            return {"executed": True, "action_type": data.action_type, "result": {"id": res["id"], "title": res["title"]}}
        if data.action_type == "generate_brand_ideas":
            res = generate_brand_content_ideas(user=user, db=db)
            return {"executed": True, "action_type": data.action_type, "result": {"ideas_count": len(res.get("ideas", [])), "draft_only": True}}

    raise HTTPException(status_code=400, detail="Unsupported voice action.")
