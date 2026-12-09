"""Video editor endpoints: FFmpeg availability status, background edit jobs, project store, AI planner, and studio render."""
import json
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..database import SessionLocal, get_db
from ..models.media import MediaFile
from ..models.user import User, utcnow
from ..models.video import VeoGenerationJob, VideoJob, VideoProject
from ..security.permissions import require_role
from ..services.gemini_service import AIError, gemini
from ..services.rate_limit_service import enforce_user_ai_limit
from ..services.video_service import (
    MAX_DURATION_SEC,
    extract_audio_mp3,
    find_ffmpeg,
    extract_video_frame_samples,
    probe_media_file,
    process_video_job,
    configured_retry_count,
    terminate_video_process,
)
from ..services.veo_service import (
    VEO_MODELS, VeoConfigurationError, enqueue_generation, estimate_cost_usd, generation_readiness,
    request_fingerprint,
)
from . import media as media_router

router = APIRouter(prefix="/api/video", tags=["video"])


class VeoGenerationIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    model: Literal["veo-3.1-fast-generate-001", "veo-3.1-generate-001"] = "veo-3.1-fast-generate-001"
    aspect_ratio: Literal["9:16", "16:9"] = "9:16"
    duration_seconds: Literal[4, 6, 8] = 8
    resolution: Literal["720p", "1080p", "4k"] = "720p"
    input_media_id: int | None = Field(default=None, ge=1)
    request_key: str = Field(min_length=36, max_length=36)
    confirm_cost: bool = False

    @field_validator("request_key")
    @classmethod
    def validate_request_key(cls, value: str) -> str:
        import uuid
        try:
            return str(uuid.UUID(value))
        except ValueError as error:
            raise ValueError("A valid request id is required.") from error


class VeoGenerationOut(BaseModel):
    id: int
    prompt: str
    model: str
    aspect_ratio: str
    duration_seconds: int
    resolution: str
    estimated_cost_usd: float
    status: str
    progress_percent: int | None
    input_media_id: int | None
    output_media_id: int | None
    output_url: str | None
    error_message: str
    cancellable: bool
    created_at: datetime
    finished_at: datetime | None


def _veo_out(db: Session, job: VeoGenerationJob, request: Request | None = None) -> VeoGenerationOut:
    output_url = None
    if job.output_media_id:
        media_item = db.get(MediaFile, job.output_media_id)
        if media_item and media_item.user_id == job.user_id:
            output_url = media_router._out(media_item, request).url
    progress = 100 if job.status == "succeeded" else None
    return VeoGenerationOut(
        id=job.id, prompt=job.prompt, model=job.model, aspect_ratio=job.aspect_ratio,
        duration_seconds=job.duration_seconds, resolution=job.resolution,
        estimated_cost_usd=job.estimated_cost_usd, status=job.status,
        progress_percent=progress, input_media_id=job.input_media_id,
        output_media_id=job.output_media_id, output_url=output_url,
        error_message=job.error_message, cancellable=job.status == "queued",
        created_at=job.created_at, finished_at=job.finished_at,
    )


@router.get("/generation/config")
def veo_generation_config(user: User = Depends(require_role("creator"))):
    readiness = generation_readiness()
    return {
        **readiness,
        "billing_quota_checked": False,
        "storage_notice": "The API and its enabled worker must share durable MEDIA_DIR storage for generated files.",
        "provider_notice": "Google Cloud billing, project access and Veo quota are not checked here. Verify them before a paid request; provider rejections appear on the job.",
        "models": [
            {"id": VEO_MODELS["fast"], "label": "Veo 3.1 Fast", "resolutions": ["720p", "1080p"]},
            {"id": VEO_MODELS["quality"], "label": "Veo 3.1 Quality", "resolutions": ["720p", "1080p", "4k"]},
        ],
        "aspect_ratios": ["9:16", "16:9"],
        "durations_seconds": [4, 6, 8],
        "estimated_prices_usd": {
            "veo-3.1-fast-generate-001": {r: estimate_cost_usd(VEO_MODELS["fast"], r) for r in ("720p", "1080p")},
            "veo-3.1-generate-001": {r: estimate_cost_usd(VEO_MODELS["quality"], r) for r in ("720p", "1080p", "4k")},
        },
        "notice": "Estimated published per-video price for one audio-enabled output. Provider billing and project access may differ.",
    }


@router.get("/generations", response_model=list[VeoGenerationOut])
def list_veo_generations(request: Request, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    jobs = db.scalars(select(VeoGenerationJob).where(VeoGenerationJob.user_id == user.id)
                      .order_by(VeoGenerationJob.id.desc()).limit(20)).all()
    return [_veo_out(db, job, request) for job in jobs]


@router.post("/generations", response_model=VeoGenerationOut, status_code=202)
def create_veo_generation(data: VeoGenerationIn, request: Request,
                          user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    try:
        job = enqueue_generation(
            db, user_id=user.id, prompt=data.prompt, model=data.model, aspect_ratio=data.aspect_ratio,
            duration_seconds=data.duration_seconds, resolution=data.resolution,
            input_media_id=data.input_media_id, request_key=data.request_key, confirm_cost=data.confirm_cost,
        )
        db.commit()
    except VeoConfigurationError:
        db.rollback()
        raise HTTPException(status_code=503, detail="Veo generation is not configured. Ask an administrator to configure Google Cloud access.")
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error))
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(VeoGenerationJob).where(
            VeoGenerationJob.user_id == user.id, VeoGenerationJob.request_key == data.request_key
        ))
        if existing:
            fingerprint = request_fingerprint(prompt=data.prompt, model=data.model, aspect_ratio=data.aspect_ratio,
                duration_seconds=data.duration_seconds, resolution=data.resolution, input_media_id=data.input_media_id)
            if existing.request_fingerprint == fingerprint:
                return _veo_out(db, existing, request)
            raise HTTPException(status_code=409, detail="This request key was already used for different generation settings.")
        raise HTTPException(status_code=409, detail="A generation request is already in progress. Refresh its status before trying again.")
    except Exception:
        db.rollback()
        raise
    return _veo_out(db, job, request)


@router.get("/generations/{job_id}", response_model=VeoGenerationOut)
def get_veo_generation(job_id: int, request: Request, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    job = db.scalar(select(VeoGenerationJob).where(VeoGenerationJob.id == job_id, VeoGenerationJob.user_id == user.id))
    if job is None:
        raise HTTPException(status_code=404, detail="Generation job not found.")
    return _veo_out(db, job, request)


@router.post("/generations/{job_id}/cancel", response_model=VeoGenerationOut)
def cancel_veo_generation(job_id: int, request: Request, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    changed = db.execute(update(VeoGenerationJob).where(
        VeoGenerationJob.id == job_id, VeoGenerationJob.user_id == user.id, VeoGenerationJob.status == "queued"
    ).values(status="cancelled", active_slot=None, error_message="Cancelled before provider submission.", finished_at=utcnow(), updated_at=utcnow()))
    db.commit()
    if changed.rowcount != 1:
        job = db.scalar(select(VeoGenerationJob).where(VeoGenerationJob.id == job_id, VeoGenerationJob.user_id == user.id))
        if job is None:
            raise HTTPException(status_code=404, detail="Generation job not found.")
        raise HTTPException(status_code=409, detail="Generation can only be cancelled before provider submission.")
    job = db.scalar(select(VeoGenerationJob).where(VeoGenerationJob.id == job_id, VeoGenerationJob.user_id == user.id))
    return _veo_out(db, job, request)


class VideoJobIn(BaseModel):
    media_ids: list[int] = Field(min_length=1, max_length=5)
    aspect_ratio: Literal["9:16", "1:1", "16:9", "4:5"] = "9:16"
    template: Literal["custom", "vertical_30s", "square_15s", "landscape_clean"] = "custom"
    start_sec: float | None = Field(default=None, ge=0, le=3600)
    end_sec: float | None = Field(default=None, gt=0, le=3600)
    output_name: str = Field(default="edited-clip.mp4", min_length=1, max_length=120)

    @field_validator("output_name")
    @classmethod
    def clean_output_name(cls, value: str) -> str:
        cleaned = value.strip().replace("\\", "/").split("/")[-1]
        if not cleaned:
            cleaned = "edited-clip.mp4"
        if not cleaned.lower().endswith(".mp4"):
            cleaned = f"{cleaned}.mp4"
        return cleaned


class VideoJobOut(BaseModel):
    id: int
    source_media_ids: list[int]
    output_media_id: int | None
    output_url: str | None
    output_name: str
    template: str
    aspect_ratio: str
    status: str
    progress_percent: int | None
    render_duration_sec: float | None
    attempts: int
    max_retries: int
    next_retry_at: datetime | None
    cancellable: bool
    error_message: str
    created_at: datetime
    finished_at: datetime | None


def _job_out(db: Session, job: VideoJob) -> VideoJobOut:
    output_url = None
    if job.output_media_id:
        media_item = db.get(MediaFile, job.output_media_id)
        if media_item:
            output_url = media_router._out(media_item).url
    return VideoJobOut(
        id=job.id,
        source_media_ids=[int(x) for x in job.source_media_ids.split(",") if x.strip()],
        output_media_id=job.output_media_id,
        output_url=output_url,
        output_name=job.output_name,
        template=job.template,
        aspect_ratio=job.aspect_ratio,
        status=job.status,
        progress_percent=job.progress_percent,
        render_duration_sec=job.render_duration_sec,
        attempts=job.attempts,
        max_retries=job.max_retries,
        next_retry_at=job.next_retry_at,
        cancellable=job.status in ("queued", "processing", "retry_wait", "cancelling"),
        error_message=job.error_message,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )


@router.get("/status")
def video_status(_user: User = Depends(require_role("creator"))):
    ffmpeg_ok = bool(find_ffmpeg())
    ai_ok = bool(settings.gemini_api_key)
    return {
        "ffmpeg_available": ffmpeg_ok,
        "max_duration_sec": int(MAX_DURATION_SEC),
        "subtitles_available": ffmpeg_ok and ai_ok,
        "ai_available": ai_ok,
        "ai_model": settings.gemini_model,
    }


@router.get("/jobs", response_model=list[VideoJobOut])
def list_jobs(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    jobs = db.scalars(select(VideoJob).where(VideoJob.user_id == user.id).order_by(VideoJob.id.desc()).limit(25)).all()
    return [_job_out(db, j) for j in jobs]


@router.get("/jobs/{job_id}", response_model=VideoJobOut)
def get_job(job_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    job = db.scalar(select(VideoJob).where(VideoJob.id == job_id, VideoJob.user_id == user.id))
    if not job:
        raise HTTPException(status_code=404, detail="Not found.")
    return _job_out(db, job)


@router.post("/jobs/{job_id}/cancel", response_model=VideoJobOut)
def cancel_job(job_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    job = db.scalar(select(VideoJob).where(VideoJob.id == job_id, VideoJob.user_id == user.id))
    if job is None:
        raise HTTPException(status_code=404, detail="Not found.")
    if job.status in ("queued", "retry_wait"):
        result = db.execute(
            update(VideoJob).where(
                VideoJob.id == job.id, VideoJob.user_id == user.id,
                VideoJob.status.in_(["queued", "retry_wait"]), VideoJob.cancel_requested.is_(False),
            ).values(status="cancelled", cancel_requested=True, next_retry_at=None,
                     error_message="Render cancelled.", finished_at=utcnow())
        )
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=409, detail="The render changed state before it could be cancelled.")
        db.commit()
    elif job.status == "processing":
        result = db.execute(
            update(VideoJob).where(
                VideoJob.id == job.id, VideoJob.user_id == user.id,
                VideoJob.status == "processing", VideoJob.cancel_requested.is_(False),
            ).values(status="cancelling", cancel_requested=True)
        )
        if result.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=409, detail="The render changed state before it could be cancelled.")
        db.commit()
        terminate_video_process(job.id)
    elif job.status == "cancelling":
        pass
    else:
        raise HTTPException(status_code=409, detail="Only queued, retrying, or running renders can be cancelled.")
    db.refresh(job)
    return _job_out(db, job)


@router.post("/jobs", response_model=VideoJobOut, status_code=202)
def create_job(
    data: VideoJobIn,
    background: BackgroundTasks,
    user: User = Depends(require_role("creator")),
    db: Session = Depends(get_db),
):
    if not find_ffmpeg():
        raise HTTPException(status_code=503, detail="FFmpeg is not installed on the server yet.")
    if data.start_sec is not None and data.end_sec is not None and data.end_sec <= data.start_sec:
        raise HTTPException(status_code=422, detail="End time must be greater than start time.")
    if len(data.media_ids) > 1 and (data.start_sec is not None or data.end_sec is not None):
        raise HTTPException(status_code=422, detail="Trim times apply to a single video. Clear trim times when merging multiple clips.")

    user_active = db.scalar(
        select(func.count()).select_from(VideoJob).where(
            VideoJob.user_id == user.id, VideoJob.status.in_(["queued", "processing", "retry_wait", "cancelling"])
        )
    )
    if user_active >= 1:
        raise HTTPException(status_code=409, detail="You already have a video export running. Wait for it to finish.")

    global_active = db.scalar(
        select(func.count()).select_from(VideoJob).where(VideoJob.status.in_(["queued", "processing", "retry_wait", "cancelling"]))
    )
    if global_active >= 2:
        raise HTTPException(status_code=429, detail="The video processor is busy with other exports. Try again shortly.")

    media_count = db.scalar(select(func.count()).select_from(MediaFile).where(MediaFile.user_id == user.id))
    if media_count >= media_router.MAX_FILES:
        raise HTTPException(status_code=409, detail=f"The Media library is full ({media_router.MAX_FILES} files). Delete some files first.")

    rows = db.scalars(select(MediaFile).where(MediaFile.id.in_(data.media_ids), MediaFile.user_id == user.id)).all()
    by_id = {row.id: row for row in rows}
    if len(by_id) != len(set(data.media_ids)):
        raise HTTPException(status_code=404, detail="One or more selected media files were not found.")
    if any(by_id[mid].kind != "video" for mid in data.media_ids):
        raise HTTPException(status_code=400, detail="Only video files can be edited here.")

    job = VideoJob(
        user_id=user.id,
        source_media_ids=",".join(str(mid) for mid in data.media_ids),
        output_name=data.output_name,
        template=data.template,
        aspect_ratio=data.aspect_ratio,
        status="queued",
        render_spec_json=json.dumps({"renderer": "simple", "start_sec": data.start_sec, "end_sec": data.end_sec}),
        max_retries=configured_retry_count(),
    )
    db.add(job)
    db.commit()

    # Use the active DB bind so both production and test engines execute cleanly in background tasks.
    bg_factory = SessionLocal if db.get_bind() is SessionLocal.kw.get("bind") else None
    if bg_factory is None:
        from sqlalchemy.orm import sessionmaker
        bg_factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)

    background.add_task(process_video_job, job.id, media_router.MEDIA_DIR, db_factory=bg_factory)
    return _job_out(db, job)


# ---- Studio Project Management ----

class ProjectIn(BaseModel):
    title: str = Field(default="Untitled Project", min_length=1, max_length=150)
    aspect_ratio: Literal["9:16", "1:1", "16:9", "4:5", "custom"] = "9:16"
    width: int = Field(default=1080, ge=320, le=1920)
    height: int = Field(default=1920, ge=320, le=1920)
    fps: int = Field(default=30, ge=24, le=60)
    timeline: dict = Field(default_factory=dict)


class ProjectPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    aspect_ratio: Literal["9:16", "1:1", "16:9", "4:5", "custom"] | None = None
    width: int | None = Field(default=None, ge=320, le=1920)
    height: int | None = Field(default=None, ge=320, le=1920)
    fps: int | None = Field(default=None, ge=24, le=60)
    timeline: dict | None = None


class ProjectOut(BaseModel):
    id: int
    title: str
    aspect_ratio: str
    width: int
    height: int
    fps: int
    timeline: dict
    created_at: datetime
    updated_at: datetime


def _project_out(proj: VideoProject) -> ProjectOut:
    try:
        tl = json.loads(proj.timeline_json or "{}")
    except json.JSONDecodeError:
        tl = {}
    return ProjectOut(
        id=proj.id,
        title=proj.title,
        aspect_ratio=proj.aspect_ratio,
        width=proj.width,
        height=proj.height,
        fps=proj.fps,
        timeline=tl if isinstance(tl, dict) else {},
        created_at=proj.created_at,
        updated_at=proj.updated_at,
    )


def _own_project(db: Session, user: User, project_id: int) -> VideoProject:
    proj = db.scalar(select(VideoProject).where(VideoProject.id == project_id, VideoProject.user_id == user.id))
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found.")
    return proj


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    rows = db.scalars(select(VideoProject).where(VideoProject.user_id == user.id).order_by(VideoProject.updated_at.desc()).limit(50)).all()
    return [_project_out(r) for r in rows]


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(data: ProjectIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    proj = VideoProject(
        user_id=user.id,
        title=data.title.strip() or "Untitled Project",
        aspect_ratio=data.aspect_ratio,
        width=data.width,
        height=data.height,
        fps=data.fps,
        timeline_json=json.dumps(data.timeline),
    )
    db.add(proj)
    db.commit()
    return _project_out(proj)


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    return _project_out(_own_project(db, user, project_id))


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def update_project(project_id: int, data: ProjectPatch, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    proj = _own_project(db, user, project_id)
    if data.title is not None:
        proj.title = data.title.strip() or proj.title
    if data.aspect_ratio is not None:
        proj.aspect_ratio = data.aspect_ratio
    if data.width is not None:
        proj.width = data.width
    if data.height is not None:
        proj.height = data.height
    if data.fps is not None:
        proj.fps = data.fps
    if data.timeline is not None:
        proj.timeline_json = json.dumps(data.timeline)
    proj.updated_at = utcnow()
    db.commit()
    return _project_out(proj)


@router.post("/projects/{project_id}/duplicate", response_model=ProjectOut, status_code=201)
def duplicate_project(project_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    src = _own_project(db, user, project_id)
    copy = VideoProject(
        user_id=user.id,
        title=f"{src.title[:135]} (Copy)",
        aspect_ratio=src.aspect_ratio,
        width=src.width,
        height=src.height,
        fps=src.fps,
        timeline_json=src.timeline_json,
    )
    db.add(copy)
    db.commit()
    return _project_out(copy)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    proj = _own_project(db, user, project_id)
    db.delete(proj)
    db.commit()


# ---- AI Video Edit Planner & Subtitle Generation ----

class AIPlanIn(BaseModel):
    instruction: str = Field(min_length=3, max_length=500)
    aspect_ratio: Literal["9:16", "1:1", "16:9", "4:5"] | None = None
    media_ids: list[int] | None = None


@router.post("/ai-plan")
def generate_ai_edit_plan(data: AIPlanIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    query = select(MediaFile).where(MediaFile.user_id == user.id)
    if data.media_ids:
        query = query.where(MediaFile.id.in_(data.media_ids))
    items = db.scalars(query.order_by(MediaFile.id.desc()).limit(40)).all()
    if data.media_ids and len({item.id for item in items}) != len(set(data.media_ids)):
        raise HTTPException(status_code=404, detail="One or more selected media files were not found.")
    if not items:
        raise HTTPException(status_code=400, detail="Upload at least one video, image, or audio file to your Media Library first.")

    catalog = []
    visual_samples = []
    sampled_video_count = 0
    analysis_truncated = False
    for item in items:
        path = media_router._path(item)
        probed = probe_media_file(path, item.kind) if path.is_file() else {"duration_sec": None}
        catalog.append({
            "id": item.id,
            "name": item.original_name,
            "kind": item.kind,
            "duration_sec": probed.get("duration_sec"),
            "tags": item.tags,
            "suggested_tags": item.suggested_tags,
        })
        if item.kind == "video" and sampled_video_count < 3 and probed.get("duration_sec"):
            for sample in extract_video_frame_samples(path, probed["duration_sec"], sample_count=3):
                visual_samples.append({"media_id": item.id, **sample})
            analysis_truncated = analysis_truncated or probed["duration_sec"] > 600
            sampled_video_count += 1

    try:
        enforce_user_ai_limit(db, user.id)
        gemini.check_rate_limit(user.id)
        plan = gemini.plan_video_edit(
            instruction=data.instruction.strip(),
            media_items=catalog,
            aspect_ratio=data.aspect_ratio,
            visual_samples=visual_samples,
        )
    except AIError as err:
        raise HTTPException(status_code=err.status_code, detail=str(err))

    return {
        **plan, "model": settings.gemini_model, "editable": True,
        "scene_analysis_truncated": analysis_truncated,
        "scene_analysis_note": "Only the first ten minutes of one or more selected videos were analyzed." if analysis_truncated else "",
    }


ROYALTY_FREE_MOODS = [
    {"id": "upbeat", "label": "Upbeat Pop / Travel", "license": "Creator-uploaded audio — license not verified", "bpm": "115–128 BPM"},
    {"id": "chill", "label": "Chill Lo-Fi / Vlog", "license": "Creator-uploaded audio — license not verified", "bpm": "75–92 BPM"},
    {"id": "energetic", "label": "Energetic / Fast Cut", "license": "Creator-uploaded audio — license not verified", "bpm": "130–145 BPM"},
    {"id": "cinematic", "label": "Cinematic / Storytelling", "license": "Creator-uploaded audio — license not verified", "bpm": "80–100 BPM"},
    {"id": "corporate", "label": "Clean Explainer / B2B", "license": "Creator-uploaded audio — license not verified", "bpm": "95–110 BPM"},
]


@router.get("/music-library")
def music_library(
    mood: str = "",
    user: User = Depends(require_role("creator")),
    db: Session = Depends(get_db),
):
    """Return mood categories and the creator's uploaded audio tracks matching that mood."""
    audio_rows = db.scalars(
        select(MediaFile).where(MediaFile.user_id == user.id, MediaFile.kind == "audio").order_by(MediaFile.id.desc()).limit(50)
    ).all()
    mood_q = mood.strip().lower()
    tracks = []
    for item in audio_rows:
        haystack = f"{item.original_name} {item.tags} {item.suggested_tags}".lower()
        if mood_q and mood_q not in haystack:
            continue
        out = media_router._out(item)
        tracks.append({
            "id": out.id,
            "name": out.name,
            "tags": out.tags,
            "url": out.url,
            "license": "Creator-uploaded audio — license not verified",
        })
    return {
        "moods": ROYALTY_FREE_MOODS,
        "tracks": tracks,
        "notice": "Only your uploaded audio tracks from Media Library are listed here (license not verified by CreatorOS). Instagram and TikTok trending audio has no official API.",
    }


class TemplateEditIn(BaseModel):
    media_ids: list[int] = Field(min_length=1, max_length=5)
    template: Literal["vertical_30s", "square_15s", "landscape_clean"] = "vertical_30s"
    mood: Literal["none", "upbeat", "chill", "energetic", "cinematic", "corporate"] = "none"
    audio_media_id: int | None = None
    caption_text: str = Field(default="", max_length=160)
    output_name: str = Field(default="template-edit.mp4", min_length=1, max_length=120)


@router.post("/template-edit", response_model=VideoJobOut, status_code=202)
def create_template_edit(
    data: TemplateEditIn,
    background: BackgroundTasks,
    user: User = Depends(require_role("creator")),
    db: Session = Depends(get_db),
):
    """Run a template-based FFmpeg edit with optional caption overlay and royalty-free mood audio."""
    if not find_ffmpeg():
        raise HTTPException(status_code=503, detail="FFmpeg is not installed on the server yet.")

    user_active = db.scalar(
        select(func.count()).select_from(VideoJob).where(
            VideoJob.user_id == user.id, VideoJob.status.in_(["queued", "processing", "retry_wait", "cancelling"])
        )
    )
    if user_active >= 1:
        raise HTTPException(status_code=409, detail="You already have a video export running. Wait for it to finish.")

    rows = db.scalars(select(MediaFile).where(MediaFile.id.in_(data.media_ids), MediaFile.user_id == user.id)).all()
    by_id = {r.id: r for r in rows}
    if len(by_id) != len(set(data.media_ids)):
        raise HTTPException(status_code=404, detail="One or more selected media files were not found.")
    if any(by_id[mid].kind != "video" for mid in data.media_ids):
        raise HTTPException(status_code=400, detail="Only video files can be used in template edits.")

    if data.audio_media_id is not None:
        audio_item = db.scalar(
            select(MediaFile).where(MediaFile.id == data.audio_media_id, MediaFile.user_id == user.id)
        )
        if not audio_item or audio_item.kind != "audio":
            raise HTTPException(status_code=400, detail="Selected music track must be an audio file in your Media Library.")

    aspect_map = {"vertical_30s": "9:16", "square_15s": "1:1", "landscape_clean": "16:9"}
    aspect = aspect_map[data.template]
    clean_name = VideoJobIn.clean_output_name(data.output_name)

    job = VideoJob(
        user_id=user.id,
        source_media_ids=",".join(str(mid) for mid in data.media_ids),
        output_name=clean_name,
        template=data.template,
        aspect_ratio=aspect,
        status="queued",
        render_spec_json=json.dumps({"renderer": "simple"}),
        max_retries=configured_retry_count(),
    )
    cap_sec = {"vertical_30s": 30.0, "square_15s": 15.0, "landscape_clean": 60.0}[data.template]
    clean_caption = data.caption_text.strip()

    render_payload = None
    if data.audio_media_id is not None or clean_caption:
        dims = {"9:16": (1080, 1920), "1:1": (1080, 1080), "16:9": (1920, 1080), "4:5": (1080, 1350)}[aspect]
        per_clip = max(3.0, round(cap_sec / len(data.media_ids), 2))
        render_payload = {
            "aspect_ratio": aspect,
            "width": dims[0],
            "height": dims[1],
            "fps": 30,
            "quality": "balanced",
            "output_format": "mp4",
            "output_name": clean_name,
            "main_clips": [
                {"media_id": mid, "start_sec": 0, "end_sec": per_clip, "trim_start": 0, "trim_end": per_clip}
                for mid in data.media_ids
            ],
            "overlay_clips": [],
            "audio_clips": (
                [{"media_id": data.audio_media_id, "start_sec": 0, "end_sec": cap_sec, "volume": 0.4}]
                if data.audio_media_id is not None else []
            ),
            "text_overlays": (
                [{"text": clean_caption, "start_sec": 0, "end_sec": min(5.0, cap_sec), "position": "bottom"}]
                if clean_caption else []
            ),
            "subtitles": [],
        }
        job.render_spec_json = json.dumps({"renderer": "studio", "spec": render_payload})

    db.add(job)
    db.commit()

    bg_factory = SessionLocal if db.get_bind() is SessionLocal.kw.get("bind") else None
    if bg_factory is None:
        from sqlalchemy.orm import sessionmaker
        bg_factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)
    background.add_task(process_video_job, job.id, media_router.MEDIA_DIR, db_factory=bg_factory)

    return _job_out(db, job)


class SubtitleGenIn(BaseModel):
    media_id: int
    language: str = Field(default="English", max_length=40)


@router.post("/subtitles/generate")
def generate_subtitles(data: SubtitleGenIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    ffmpeg_bin = find_ffmpeg()
    if not ffmpeg_bin:
        raise HTTPException(status_code=503, detail="FFmpeg is required to extract audio for subtitle generation.")
    item = media_router._own(db, user, data.media_id)
    if item.kind not in ("video", "audio"):
        raise HTTPException(status_code=400, detail="Subtitles can only be generated from video or audio files.")
    path = media_router._path(item)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Media file not found on disk.")

    with tempfile.TemporaryDirectory() as tmp_dir:
        mp3_path = Path(tmp_dir) / "speech.mp3"
        try:
            extract_audio_mp3(ffmpeg_bin, path, mp3_path, max_sec=MAX_DURATION_SEC)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        audio_bytes = mp3_path.read_bytes()

    try:
        enforce_user_ai_limit(db, user.id)
        gemini.check_rate_limit(user.id)
        subtitles = gemini.transcribe_audio_subtitles(
            audio_bytes=audio_bytes,
            mime_type="audio/mp3",
            language=data.language.strip() or "English",
        )
    except AIError as err:
        raise HTTPException(status_code=err.status_code, detail=str(err))

    return {"media_id": item.id, "subtitles": subtitles, "model": settings.gemini_model}


# ---- Full Multi-Track Studio Render ----

class _RenderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    media_id: int = Field(ge=1)
    start_sec: float = Field(default=0, ge=0, le=MAX_DURATION_SEC)
    duration_sec: float | None = Field(default=None, gt=0, le=MAX_DURATION_SEC)
    timeline_start: float = Field(default=0, ge=0, le=MAX_DURATION_SEC)
    mute: bool = False


class MainClipIn(_RenderInput):
    end_sec: float = Field(default=5, gt=0, le=MAX_DURATION_SEC)
    speed: float = Field(default=1, ge=0.5, le=2)
    volume: float = Field(default=1, ge=0, le=2)
    rotate: Literal[0, 90, 180, 270] = 0
    filter_preset: Literal["none", "warm", "cool", "bw", "vivid"] = "none"
    transition: Literal["none", "fade"] = "none"

    @model_validator(mode="after")
    def valid_trim(self):
        if self.end_sec <= self.start_sec:
            raise ValueError("Clip end must be later than its start.")
        return self


class OverlayClipIn(_RenderInput):
    duration_sec: float = Field(default=3, gt=0, le=60)
    scale: float = Field(default=0.35, ge=0.15, le=1)
    opacity: float = Field(default=1, ge=0.1, le=1)
    x_pct: float = Field(default=0.6, ge=0, le=1)
    y_pct: float = Field(default=0.1, ge=0, le=1)


class AudioClipIn(_RenderInput):
    duration_sec: float = Field(default=30, gt=0, le=MAX_DURATION_SEC)
    volume: float = Field(default=0.4, ge=0, le=2)
    fade_in: float = Field(default=0, ge=0, le=10)
    fade_out: float = Field(default=0, ge=0, le=10)


class TextOverlayIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=120)
    start_sec: float = Field(default=0, ge=0, le=MAX_DURATION_SEC)
    end_sec: float = Field(default=3, gt=0, le=MAX_DURATION_SEC)
    font_size: int = Field(default=42, ge=18, le=96)
    color: str = Field(default="#FFFFFF", pattern=r"^#[0-9A-Fa-f]{6}$")
    position: Literal["top", "center", "bottom"] = "top"

    @model_validator(mode="after")
    def valid_timing(self):
        if self.end_sec <= self.start_sec:
            raise ValueError("Overlay end must be later than its start.")
        return self


class SubtitleIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=160)
    start_sec: float = Field(ge=0, le=MAX_DURATION_SEC)
    end_sec: float = Field(gt=0, le=MAX_DURATION_SEC)

    @model_validator(mode="after")
    def valid_timing(self):
        if self.end_sec <= self.start_sec:
            raise ValueError("Subtitle end must be later than its start.")
        return self

class StudioRenderIn(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    aspect_ratio: Literal["9:16", "1:1", "16:9", "4:5", "custom"] = "9:16"
    width: int = Field(default=1080, ge=320, le=1920)
    height: int = Field(default=1920, ge=320, le=1920)
    fps: int = Field(default=30, ge=24, le=60)
    quality: Literal["high", "balanced", "compact"] = "balanced"
    output_format: Literal["mp4", "mov", "webm"] = "mp4"
    output_name: str = Field(default="studio-export.mp4", min_length=1, max_length=120)
    main_clips: list[MainClipIn] = Field(min_length=1, max_length=12)
    overlay_clips: list[OverlayClipIn] = Field(default_factory=list, max_length=6)
    audio_clips: list[AudioClipIn] = Field(default_factory=list, max_length=4)
    text_overlays: list[TextOverlayIn] = Field(default_factory=list, max_length=12)
    subtitles: list[SubtitleIn] = Field(default_factory=list, max_length=80)


@router.post("/render", response_model=VideoJobOut, status_code=202)
def render_studio(
    data: StudioRenderIn,
    background: BackgroundTasks,
    user: User = Depends(require_role("creator")),
    db: Session = Depends(get_db),
):
    if not find_ffmpeg():
        raise HTTPException(status_code=503, detail="FFmpeg is not installed on the server yet.")

    user_active = db.scalar(
        select(func.count()).select_from(VideoJob).where(
            VideoJob.user_id == user.id, VideoJob.status.in_(["queued", "processing", "retry_wait", "cancelling"])
        )
    )
    if user_active >= 1:
        raise HTTPException(status_code=409, detail="You already have a video export running. Wait for it to finish.")

    global_active = db.scalar(
        select(func.count()).select_from(VideoJob).where(VideoJob.status.in_(["queued", "processing", "retry_wait", "cancelling"]))
    )
    if global_active >= 2:
        raise HTTPException(status_code=429, detail="The video processor is busy with other exports. Try again shortly.")

    media_count = db.scalar(select(func.count()).select_from(MediaFile).where(MediaFile.user_id == user.id))
    if media_count >= media_router.MAX_FILES:
        raise HTTPException(status_code=409, detail=f"The Media library is full ({media_router.MAX_FILES} files). Delete some files first.")

    ids = [clip.media_id for clip in data.main_clips]
    ids += [clip.media_id for clip in data.overlay_clips]
    ids += [clip.media_id for clip in data.audio_clips]
    if not ids:
        raise HTTPException(status_code=422, detail="At least one valid media clip is required.")

    rows = db.scalars(select(MediaFile).where(MediaFile.id.in_(set(ids)), MediaFile.user_id == user.id)).all()
    if len(rows) != len(set(ids)):
        raise HTTPException(status_code=404, detail="One or more selected media files were not found.")
    media_by_id = {item.id: item for item in rows}
    if any(media_by_id[c.media_id].kind not in ("video", "image") for c in data.main_clips):
        raise HTTPException(status_code=400, detail="The main track accepts only video and image files.")
    if any(media_by_id[c.media_id].kind not in ("video", "image") for c in data.overlay_clips):
        raise HTTPException(status_code=400, detail="The overlay track accepts only video and image files.")
    if any(media_by_id[c.media_id].kind != "audio" for c in data.audio_clips):
        raise HTTPException(status_code=400, detail="The audio track accepts only audio files.")

    clean_name = data.output_name.strip().replace("\\", "/").split("/")[-1] or "studio-export"
    ext = f".{data.output_format}"
    if not clean_name.lower().endswith((".mp4", ".mov", ".webm")):
        clean_name = f"{clean_name}{ext}"
    else:
        clean_name = f"{Path(clean_name).stem}{ext}"

    job = VideoJob(
        user_id=user.id,
        source_media_ids=",".join(str(x) for x in list(dict.fromkeys(ids))[:15]),
        output_name=clean_name[:120],
        template="studio",
        aspect_ratio=data.aspect_ratio,
        status="queued",
        render_spec_json=json.dumps({"renderer": "studio", "spec": data.model_dump()}),
        max_retries=configured_retry_count(),
    )
    db.add(job)
    db.commit()

    bg_factory = SessionLocal if db.get_bind() is SessionLocal.kw.get("bind") else None
    if bg_factory is None:
        from sqlalchemy.orm import sessionmaker
        bg_factory = sessionmaker(bind=db.get_bind(), autoflush=False, expire_on_commit=False)

    background.add_task(process_video_job, job.id, media_router.MEDIA_DIR, db_factory=bg_factory)
    return _job_out(db, job)
