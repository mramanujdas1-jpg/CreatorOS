"""Server-owned tools available to the central agent. Models only select these names."""
import json
import uuid
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from ..models.automation import ContentDraft
from ..models.brand import BrandProfile, Campaign
from ..models.media import MediaFile
from ..models.user import User
from ..models.video import VideoProject
from .veo_service import VeoConfigurationError, enqueue_generation, generation_readiness


class StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateDraftArgs(StrictArgs):
    title: str = Field(min_length=3, max_length=150)
    caption: str = Field(min_length=1, max_length=2000)
    platform: Literal["instagram", "youtube", "linkedin", "facebook", "tiktok"]


class CreateCampaignArgs(StrictArgs):
    title: str = Field(min_length=3, max_length=150)
    objective: str = Field(min_length=3, max_length=200)
    preferred_platform: Literal["instagram", "youtube", "linkedin", "facebook", "tiktok"]


class CreateVideoProjectArgs(StrictArgs):
    title: str = Field(min_length=1, max_length=150)
    aspect_ratio: Literal["9:16", "16:9", "1:1", "4:5"] = "9:16"
    media_ids: list[int] = Field(min_length=1, max_length=12)


class GenerateVeoVideoArgs(StrictArgs):
    prompt: str = Field(min_length=1, max_length=2000)
    model: Literal["veo-3.1-fast-generate-001", "veo-3.1-generate-001"]
    aspect_ratio: Literal["9:16", "16:9"]
    duration_seconds: Literal[4, 6, 8]
    resolution: Literal["720p", "1080p", "4k"]
    input_media_id: int | None = Field(default=None, ge=1)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    label: str
    description: str
    roles: frozenset[str]
    arguments: type[BaseModel]
    requires_approval: bool = True


TOOL_REGISTRY: dict[str, ToolDefinition] = {
    "create_content_draft": ToolDefinition(
        name="create_content_draft",
        label="Create a content draft",
        description="Save a social post as a pending draft. This never publishes it.",
        roles=frozenset({"creator"}),
        arguments=CreateDraftArgs,
    ),
    "create_campaign": ToolDefinition(
        name="create_campaign",
        label="Create a campaign record",
        description="Create a campaign in the seller's own workspace. This does not contact creators or commit budget.",
        roles=frozenset({"seller"}),
        arguments=CreateCampaignArgs,
    ),
    "create_video_project": ToolDefinition(
        name="create_video_project",
        label="Create an editable video project",
        description="Create a saved video timeline from your own uploaded videos and images. It does not render or publish.",
        roles=frozenset({"creator"}),
        arguments=CreateVideoProjectArgs,
    ),
    "generate_video_with_veo": ToolDefinition(
        name="generate_video_with_veo",
        label="Generate a paid video with Google Veo",
        description="Queue one Google Veo 3.1 video generation from a prompt and optional owned JPEG/PNG image. This is a paid action and runs only after the user approves the plan; include model, aspect ratio, duration and resolution so the estimated cost can be reviewed. It never publishes or executes arbitrary code.",
        roles=frozenset({"creator"}),
        arguments=GenerateVeoVideoArgs,
    ),
}


def tools_for_role(role: str) -> list[dict]:
    return [
        {
            "name": tool.name,
            "label": tool.label,
            "description": tool.description,
            "arguments": tool.arguments.model_json_schema(),
            "requires_approval": tool.requires_approval,
        }
        for tool in TOOL_REGISTRY.values()
        if role in tool.roles and (tool.name != "generate_video_with_veo" or generation_readiness()["available"])
    ]


def validate_tool_call(role: str, name: object, arguments: object) -> tuple[ToolDefinition, dict]:
    if not isinstance(name, str) or name not in TOOL_REGISTRY:
        raise ValueError("The plan included a tool that CreatorOS does not provide.")
    tool = TOOL_REGISTRY[name]
    if role not in tool.roles:
        raise ValueError("The plan included a tool that is not available for this account type.")
    if not isinstance(arguments, dict):
        raise ValueError("The planned tool arguments were not a valid object.")
    try:
        parsed = tool.arguments.model_validate(arguments)
    except ValidationError as error:
        raise ValueError("The plan needs more details before it can be approved.") from error
    return tool, parsed.model_dump()


def execute_tool(db: Session, user: User, name: str, arguments: dict) -> dict:
    """Execute only validated, role-authorized local database tools; return a verified result."""
    tool, clean = validate_tool_call(user.role, name, arguments)
    if not tool.requires_approval:
        raise ValueError("This tool is not configured for approval-gated execution.")

    if name == "create_content_draft":
        draft = ContentDraft(
            user_id=user.id,
            title=clean["title"],
            caption=clean["caption"],
            platform=clean["platform"],
            status="pending_approval",
        )
        db.add(draft)
        db.flush()
        verified = db.get(ContentDraft, draft.id)
        if verified is None or verified.user_id != user.id or verified.status != "pending_approval":
            raise RuntimeError("The draft could not be verified after saving.")
        return {"record_type": "content_draft", "id": verified.id, "status": verified.status, "title": verified.title}

    if name == "create_campaign":
        brand = db.query(BrandProfile).filter_by(user_id=user.id, onboarding_completed=True).first()
        if brand is None:
            raise ValueError("Complete your brand profile before creating a campaign.")
        campaign = Campaign(
            user_id=user.id,
            title=clean["title"],
            business_type=brand.business_type,
            objective=clean["objective"],
            preferred_platform=clean["preferred_platform"],
            budget=brand.budget,
        )
        db.add(campaign)
        db.flush()
        verified = db.get(Campaign, campaign.id)
        if verified is None or verified.user_id != user.id or verified.title != clean["title"]:
            raise RuntimeError("The campaign could not be verified after saving.")
        return {"record_type": "campaign", "id": verified.id, "status": verified.status, "title": verified.title}

    if name == "create_video_project":
        ids = clean["media_ids"]
        if len(set(ids)) != len(ids):
            raise ValueError("Choose each media item only once.")
        rows = db.query(MediaFile).filter(MediaFile.id.in_(ids), MediaFile.user_id == user.id).all()
        if len(rows) != len(ids):
            raise ValueError("One or more selected media items are not in your library.")
        by_id = {row.id: row for row in rows}
        if any(by_id[mid].kind not in ("video", "image") for mid in ids):
            raise ValueError("Video projects can use only your uploaded videos and images on the main track.")
        tracks = {"main_video": [], "overlay": [], "images": [], "audio": [], "text": [], "subtitles": []}
        cursor = 0.0
        for mid in ids:
            row = by_id[mid]
            duration = 5.0 if row.kind == "image" else 10.0
            tracks["main_video"].append({
                "media_id": mid, "name": row.original_name, "kind": row.kind,
                "start_sec": 0, "end_sec": duration, "speed": 1, "volume": 1,
                "mute": False, "rotate": 0, "filter_preset": "none", "transition": "none",
                "timeline_start": cursor,
            })
            cursor += duration
        dimensions = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
        width, height = dimensions[clean["aspect_ratio"]]
        project = VideoProject(
            user_id=user.id, title=clean["title"].strip(), aspect_ratio=clean["aspect_ratio"],
            width=width, height=height, fps=30,
            timeline_json=json.dumps({"tracks": tracks}, ensure_ascii=False),
        )
        db.add(project)
        db.flush()
        verified = db.get(VideoProject, project.id)
        if verified is None or verified.user_id != user.id:
            raise RuntimeError("The video project could not be verified after saving.")
        return {"record_type": "video_project", "id": verified.id, "status": "saved", "title": verified.title}

    if name == "generate_video_with_veo":
        try:
            job = enqueue_generation(
                db, user_id=user.id, prompt=clean["prompt"], model=clean["model"],
                aspect_ratio=clean["aspect_ratio"], duration_seconds=clean["duration_seconds"],
                resolution=clean["resolution"], input_media_id=clean.get("input_media_id"),
                request_key=str(uuid.uuid4()), confirm_cost=True,
            )
        except VeoConfigurationError as error:
            raise ValueError("Google Veo is not configured for this workspace.") from error
        verified = db.get(type(job), job.id)
        if verified is None or verified.user_id != user.id or verified.status != "queued":
            raise RuntimeError("The Veo generation request could not be verified after queueing.")
        return {"record_type": "veo_generation", "id": verified.id, "status": "queued",
                "estimated_cost_usd": verified.estimated_cost_usd, "model": verified.model,
                "resolution": verified.resolution, "duration_seconds": verified.duration_seconds}

    raise ValueError("Unsupported tool.")
