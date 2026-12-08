"""Server-side Google Veo 3.1 client and single-attempt generation worker."""
import base64
import hashlib
import json
import logging
import re
import threading
import time
import uuid
from datetime import timedelta, timezone

import httpx
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..database import SessionLocal
from ..models.media import MediaFile
from ..models.user import User, utcnow
from ..models.video import VeoGenerationJob
from ..routers.media import MEDIA_DIR, _path

logger = logging.getLogger(__name__)

VEO_MODELS = {
    "fast": "veo-3.1-fast-generate-001",
    "quality": "veo-3.1-generate-001",
}
SUPPORTED_ASPECT_RATIOS = {"9:16", "16:9"}
SUPPORTED_DURATIONS = {4, 6, 8}
MAX_PROMPT_LENGTH = 2000
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_OUTPUT_BYTES = 250 * 1024 * 1024
ACTIVE_STATUSES = ("queued", "submitting", "running", "polling", "submission_unknown")
API_ROOT = "https://us-central1-aiplatform.googleapis.com/v1"
GOOGLE_SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
_TOKEN_LOCK = threading.Lock()
_TOKEN_CACHE: dict[tuple[str, str], tuple[str, float]] = {}


class VeoConfigurationError(RuntimeError):
    pass


class VeoProviderError(RuntimeError):
    def __init__(self, code: str, status_code: int | None = None):
        super().__init__(code)
        self.status_code = status_code


def estimate_cost_usd(model: str, resolution: str) -> float:
    """Published per-video Google list price for one audio-enabled output."""
    if model == VEO_MODELS["fast"]:
        prices = {"720p": 0.10, "1080p": 0.12}
    elif model == VEO_MODELS["quality"]:
        prices = {"720p": 0.40, "1080p": 0.40, "4k": 0.60}
    else:
        raise ValueError("Unsupported Veo model.")
    if resolution not in prices:
        raise ValueError("This resolution is not supported by the selected Veo model.")
    return prices[resolution]


def validate_generation_request(*, prompt: str, model: str, aspect_ratio: str, duration_seconds: int,
                                resolution: str, input_media: MediaFile | None) -> tuple[str, float]:
    prompt = prompt.strip()
    if not prompt or len(prompt) > MAX_PROMPT_LENGTH:
        raise ValueError(f"Describe the video in 1 to {MAX_PROMPT_LENGTH} characters.")
    if model not in VEO_MODELS.values():
        raise ValueError("Choose a supported Veo 3.1 model.")
    if aspect_ratio not in SUPPORTED_ASPECT_RATIOS:
        raise ValueError("Choose a 9:16 or 16:9 aspect ratio.")
    if duration_seconds not in SUPPORTED_DURATIONS:
        raise ValueError("Choose a 4, 6, or 8 second duration.")
    if resolution not in {"720p", "1080p", "4k"}:
        raise ValueError("Choose a supported resolution.")
    if model == VEO_MODELS["fast"] and resolution == "4k":
        raise ValueError("Veo Fast supports 720p or 1080p output.")
    if input_media is not None:
        if input_media.kind != "image":
            raise ValueError("Image-to-video requires an image from your media library.")
        if input_media.mime not in {"image/jpeg", "image/png"}:
            raise ValueError("Veo image-to-video accepts JPEG or PNG images.")
        if input_media.size_bytes > MAX_IMAGE_BYTES:
            raise ValueError("The source image must be 20 MB or smaller.")
        if duration_seconds != 8:
            raise ValueError("Veo image-to-video supports 8 second clips in this workflow.")
    return prompt, estimate_cost_usd(model, resolution)


def is_configured() -> bool:
    if not settings.google_cloud_project_id or settings.google_cloud_location != "us-central1":
        return False
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", settings.google_cloud_project_id):
        return False
    try:
        info = json.loads(settings.google_cloud_service_account_json)
    except (TypeError, ValueError):
        return False
    return bool(isinstance(info, dict) and info.get("type") == "service_account"
                and info.get("client_email") and info.get("private_key"))


def generation_readiness() -> dict[str, bool]:
    credentials_configured = is_configured()
    worker_enabled = bool(getattr(settings, "scheduler_enabled", False))
    return {
        "credentials_configured": credentials_configured,
        "worker_enabled": worker_enabled,
        "available": credentials_configured and worker_enabled,
    }


def _credentials() -> tuple[str, str]:
    project = settings.google_cloud_project_id
    if not project or not settings.google_cloud_service_account_json:
        raise VeoConfigurationError
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise VeoConfigurationError
    if settings.google_cloud_location != "us-central1":
        raise VeoConfigurationError
    try:
        from google.auth.transport.requests import Request as GoogleAuthRequest
        from google.oauth2 import service_account
        cache_key = (project, hashlib.sha256(settings.google_cloud_service_account_json.encode("utf-8")).hexdigest())
        with _TOKEN_LOCK:
            cached = _TOKEN_CACHE.get(cache_key)
            if cached and cached[1] > time.time() + 300:
                return project, cached[0]
            info = json.loads(settings.google_cloud_service_account_json)
            creds = service_account.Credentials.from_service_account_info(info, scopes=GOOGLE_SCOPES)
            creds.refresh(GoogleAuthRequest())
            token = creds.token
            if not token:
                raise VeoConfigurationError
            expiration = creds.expiry
            if expiration and expiration.tzinfo is None:
                expiration = expiration.replace(tzinfo=timezone.utc)
            expires = expiration.timestamp() if expiration else time.time() + 3000
            _TOKEN_CACHE[cache_key] = (token, expires)
            return project, token
    except VeoConfigurationError:
        raise
    except Exception as exc:
        # Never propagate credential parsing, signing, or token endpoint details.
        raise VeoConfigurationError from exc


def request_fingerprint(*, prompt: str, model: str, aspect_ratio: str, duration_seconds: int,
                        resolution: str, input_media_id: int | None) -> str:
    payload = json.dumps({
        "prompt": prompt.strip(), "model": model, "aspect_ratio": aspect_ratio,
        "duration_seconds": duration_seconds, "resolution": resolution,
        "input_media_id": input_media_id,
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def enqueue_generation(db: Session, *, user_id: int, prompt: str, model: str, aspect_ratio: str,
                       duration_seconds: int, resolution: str, input_media_id: int | None,
                       request_key: str, confirm_cost: bool) -> VeoGenerationJob:
    if not generation_readiness()["available"]:
        raise VeoConfigurationError
    if not confirm_cost:
        raise ValueError("Review and confirm the displayed estimated cost before generating.")
    input_media = None
    if input_media_id is not None:
        input_media = db.scalar(select(MediaFile).where(MediaFile.id == input_media_id, MediaFile.user_id == user_id))
        if input_media is None:
            raise ValueError("The selected image is not in your media library.")
    clean_prompt, cost = validate_generation_request(
        prompt=prompt, model=model, aspect_ratio=aspect_ratio, duration_seconds=duration_seconds,
        resolution=resolution, input_media=input_media,
    )
    fingerprint = request_fingerprint(prompt=clean_prompt, model=model, aspect_ratio=aspect_ratio,
                                      duration_seconds=duration_seconds, resolution=resolution,
                                      input_media_id=input_media_id)
    existing = db.scalar(select(VeoGenerationJob).where(
        VeoGenerationJob.user_id == user_id, VeoGenerationJob.request_key == request_key
    ))
    if existing:
        if existing.request_fingerprint != fingerprint:
            raise ValueError("This request key was already used for different generation settings.")
        return existing
    active = db.scalar(select(func.count()).select_from(VeoGenerationJob).where(
        VeoGenerationJob.user_id == user_id, VeoGenerationJob.status.in_(ACTIVE_STATUSES)
    )) or 0
    if active >= 1:
        raise ValueError("You already have a Veo generation in progress. Check its status before starting another.")
    job = VeoGenerationJob(
        user_id=user_id, request_key=request_key, request_fingerprint=fingerprint, prompt=clean_prompt,
        input_media_id=input_media_id, model=model, aspect_ratio=aspect_ratio,
        duration_seconds=duration_seconds, resolution=resolution, estimated_cost_usd=cost,
        cost_confirmed_at=utcnow(),
        status="queued", error_message="", operation_name="",
    )
    db.add(job)
    db.flush()
    return job


def _endpoint(project: str, model: str, method: str) -> str:
    return f"{API_ROOT}/projects/{project}/locations/us-central1/publishers/google/models/{model}:{method}"


def _provider_post(url: str, token: str, body: dict) -> dict:
    try:
        response = httpx.post(url, headers={"Authorization": f"Bearer {token}"}, json=body, timeout=90.0)
    except httpx.TimeoutException as exc:
        raise VeoProviderError("submission_timeout") from exc
    except httpx.HTTPError as exc:
        raise VeoProviderError("network_error") from exc
    if response.status_code >= 400:
        logger.warning("Veo provider rejected request with HTTP %s", response.status_code)
        raise VeoProviderError("provider_rejected", response.status_code)
    try:
        payload = response.json()
    except ValueError as exc:
        raise VeoProviderError("invalid_response") from exc
    if not isinstance(payload, dict):
        raise VeoProviderError("invalid_response")
    return payload


def _submit(db: Session, job: VeoGenerationJob) -> str:
    project, token = _credentials()
    instance: dict = {"prompt": job.prompt}
    if job.input_media_id is not None:
        source = db.scalar(select(MediaFile).where(MediaFile.id == job.input_media_id, MediaFile.user_id == job.user_id))
        if source is None or source.kind != "image" or source.mime not in {"image/jpeg", "image/png"}:
            raise VeoProviderError("source_image_unavailable")
        image_path = _path(source)
        if not image_path.is_file() or image_path.stat().st_size > MAX_IMAGE_BYTES:
            raise VeoProviderError("source_image_unavailable")
        content = image_path.read_bytes()
        instance["image"] = {"bytesBase64Encoded": base64.b64encode(content).decode("ascii"), "mimeType": source.mime}
    payload = _provider_post(_endpoint(project, job.model, "predictLongRunning"), token, {
        "instances": [instance],
        "parameters": {
            "aspectRatio": job.aspect_ratio,
            "durationSeconds": job.duration_seconds,
            "resolution": job.resolution,
            "sampleCount": 1,
        },
    })
    operation = payload.get("name")
    if not isinstance(operation, str) or not operation or len(operation) > 500:
        raise VeoProviderError("invalid_response")
    return operation


def _poll(job: VeoGenerationJob) -> dict:
    project, token = _credentials()
    payload = _provider_post(_endpoint(project, job.model, "fetchPredictOperation"), token,
                             {"operationName": job.operation_name})
    return payload


def _fail_job(db: Session, job: VeoGenerationJob, reason: str) -> None:
    messages = {
        "submission_timeout": "The provider did not confirm whether it accepted this request. It will not be retried; check the job status before starting another generation.",
        "network_error": "The provider could not be reached. This paid request was not automatically retried.",
        "provider_rejected": "Google Veo rejected the request. Check Google Cloud project access, API enablement, billing, quota, region and supported settings before trying again.",
        "provider_config": "Google Veo is not configured correctly. Ask an administrator to review server-side Google Cloud access.",
        "invalid_response": "Google Veo returned an unreadable response. This request will not be automatically retried.",
        "source_image_unavailable": "The selected source image is no longer available or no longer meets Veo requirements.",
        "provider_failed": "Google Veo could not complete this generation.",
        "provider_status_failed": "Google Veo no longer recognizes this operation. No new paid generation was sent.",
        "missing_output": "Google Veo completed without a downloadable video. The job is marked failed.",
        "oversize_output": "The generated video exceeded the safe storage limit and was not imported.",
        "interrupted": "The worker stopped before confirming this generation. It will not be automatically retried.",
    }
    job.status = "failed"
    job.active_slot = None
    job.error_message = messages.get(reason, "Video generation failed. It will not be automatically retried.")
    job.worker_locked_until = None
    job.finished_at = utcnow()
    job.updated_at = utcnow()
    db.commit()


def _mark_submission_unknown(db: Session, job: VeoGenerationJob) -> None:
    job.status = "submission_unknown"
    job.error_message = "Google did not confirm whether it accepted this paid request. It will not be retried; contact support before starting another generation."
    job.worker_locked_until = None
    job.updated_at = utcnow()
    db.commit()


def _store_output(db: Session, job: VeoGenerationJob, payload: dict) -> None:
    response = payload.get("response")
    videos = response.get("videos") if isinstance(response, dict) else None
    result_video = videos[0] if isinstance(videos, list) and videos and isinstance(videos[0], dict) else None
    if result_video and result_video.get("mimeType") not in (None, "video/mp4"):
        _fail_job(db, job, "missing_output")
        return
    encoded = result_video.get("bytesBase64Encoded") if result_video else None
    if not isinstance(encoded, str):
        _fail_job(db, job, "missing_output")
        return
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        _fail_job(db, job, "missing_output")
        return
    if not data or len(data) > MAX_OUTPUT_BYTES:
        _fail_job(db, job, "oversize_output" if len(data) > MAX_OUTPUT_BYTES else "missing_output")
        return
    if len(data) < 12 or data[4:8] != b"ftyp":
        _fail_job(db, job, "missing_output")
        return

    owner = db.get(User, job.user_id)
    if owner is None:
        _fail_job(db, job, "missing_output")
        return
    folder = MEDIA_DIR / str(job.user_id)
    folder.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}.mp4"
    path = folder / stored_name
    temporary = folder / f".{stored_name}.part"
    try:
        temporary.write_bytes(data)
        from .video_service import find_ffprobe, probe_media_file
        ffprobe_bin = find_ffprobe()
        if ffprobe_bin:
            inspected = probe_media_file(temporary, "video")
            if not inspected.get("width") or not inspected.get("duration_sec") or inspected["duration_sec"] <= 0:
                raise RuntimeError("generated media failed ffprobe validation")
        temporary.replace(path)
        item = MediaFile(user_id=job.user_id, original_name=f"veo-generation-{job.id}.mp4",
                         stored_name=stored_name, kind="video", mime="video/mp4", size_bytes=len(data), tags="ai-generated")
        db.add(item)
        db.flush()
        if db.scalar(select(MediaFile.id).where(MediaFile.id == item.id, MediaFile.user_id == job.user_id)) is None:
            raise RuntimeError("video not persisted")
        job.output_media_id = item.id
        job.status = "succeeded"
        job.active_slot = None
        job.error_message = ""
        job.worker_locked_until = None
        job.finished_at = utcnow()
        job.updated_at = utcnow()
        db.commit()
    except Exception:
        db.rollback()
        # A connection can fail while acknowledging COMMIT. Preserve a verified
        # output if the database actually committed the succeeded state.
        try:
            persisted = db.get(VeoGenerationJob, job.id)
            persisted_media = db.get(MediaFile, persisted.output_media_id) if persisted and persisted.output_media_id else None
            if persisted and persisted.status == "succeeded" and persisted_media and _path(persisted_media).is_file():
                return
        except Exception:
            pass
        path.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
        _fail_job(db, job, "missing_output")
        logger.exception("Could not persist Veo output for job %s", job.id)


def _process_claimed_job(db: Session, job: VeoGenerationJob) -> None:
    if job.status == "submitting":
        try:
            operation = _submit(db, job)
        except VeoConfigurationError:
            _fail_job(db, job, "provider_config")
            return
        except VeoProviderError as exc:
            if str(exc) in {"submission_timeout", "network_error", "invalid_response"} or (exc.status_code is not None and exc.status_code >= 500):
                _mark_submission_unknown(db, job)
                return
            _fail_job(db, job, str(exc))
            return
        except Exception as exc:
            logger.error("Veo submission failed for job %s (%s)", job.id, type(exc).__name__)
            _mark_submission_unknown(db, job)
            return
        job.operation_name = operation
        job.status = "running"
        job.error_message = ""
        job.worker_locked_until = None
        job.updated_at = utcnow()
        db.commit()
        return

    try:
        payload = _poll(job)
    except VeoConfigurationError:
        job.status = "running"
        job.worker_locked_until = None
        job.error_message = "Provider status is temporarily unavailable because server configuration needs attention."
        job.updated_at = utcnow()
        db.commit()
        return
    except VeoProviderError as exc:
        if exc.status_code is not None and exc.status_code not in (429,) and exc.status_code < 500:
            _fail_job(db, job, "provider_status_failed")
            return
        # Polling is read-only. Release the lock and poll again later; never resubmit generation.
        job.status = "running"
        job.worker_locked_until = None
        job.error_message = "Waiting to confirm provider status."
        job.updated_at = utcnow()
        db.commit()
        return
    except Exception as exc:
        logger.error("Veo status poll failed for job %s (%s)", job.id, type(exc).__name__)
        job.status = "running"
        job.worker_locked_until = None
        job.error_message = "Waiting to confirm provider status."
        job.updated_at = utcnow()
        db.commit()
        return

    if payload.get("done") is not True:
        job.status = "running"
        job.worker_locked_until = None
        job.error_message = ""
        job.updated_at = utcnow()
        db.commit()
        return
    if payload.get("error"):
        _fail_job(db, job, "provider_failed")
        return
    _store_output(db, job, payload)


def process_next_veo_job(*, db_factory: sessionmaker[Session] = SessionLocal) -> bool:
    """Submit one queued request or poll one accepted operation. Never repeats a submit request."""
    now = utcnow()
    lock_until = now + timedelta(minutes=3)
    with db_factory() as db:
        candidate = db.scalar(select(VeoGenerationJob).where(or_(
            VeoGenerationJob.status == "queued",
            (VeoGenerationJob.status == "running") &
            (VeoGenerationJob.worker_locked_until.is_(None) | (VeoGenerationJob.worker_locked_until <= now)),
        )).order_by(VeoGenerationJob.updated_at, VeoGenerationJob.id).limit(1))
        if candidate is None:
            return False
        if candidate.status == "queued":
            claimed = db.execute(update(VeoGenerationJob).where(
                VeoGenerationJob.id == candidate.id, VeoGenerationJob.status == "queued"
            ).values(status="submitting", worker_locked_until=lock_until, updated_at=now))
            db.commit()
            if claimed.rowcount == 1:
                job = db.get(VeoGenerationJob, candidate.id)
                if job:
                    _process_claimed_job(db, job)
                    return True
            return False
        claimed = db.execute(update(VeoGenerationJob).where(
            VeoGenerationJob.id == candidate.id,
            VeoGenerationJob.status == "running",
            or_(VeoGenerationJob.worker_locked_until.is_(None), VeoGenerationJob.worker_locked_until <= now),
        ).values(status="polling", worker_locked_until=lock_until, updated_at=now))
        db.commit()
        if claimed.rowcount != 1:
            return False
        job = db.get(VeoGenerationJob, candidate.id)
        if not job:
            return False
        _process_claimed_job(db, job)
        return True


def recover_interrupted_veo_jobs(*, db_factory: sessionmaker[Session] = SessionLocal) -> int:
    """Close ambiguous submit/poll claims without ever issuing a replacement paid request."""
    cutoff = utcnow() - timedelta(minutes=3)
    recovered = 0
    with db_factory() as db:
        claimed = db.scalars(select(VeoGenerationJob).where(
            VeoGenerationJob.status.in_(("submitting", "polling")),
            VeoGenerationJob.worker_locked_until <= cutoff,
        )).all()
        for job in claimed:
            if job.status == "submitting":
                job.status = "submission_unknown"
                job.error_message = "The worker stopped before confirming whether Google accepted this request. It will not be retried."
            else:
                job.status = "running"
                job.error_message = ""
            job.worker_locked_until = None
            job.updated_at = utcnow()
            recovered += 1
        if recovered:
            db.commit()
    return recovered
