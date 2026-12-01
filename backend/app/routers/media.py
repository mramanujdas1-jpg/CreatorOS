"""Media library: upload, list, tag and delete a creator's videos and photos.
Files are stored on disk under storage/media/<user id>/ with random names. The browser never gets a file path.
<img> and <video> tags cannot send a login header, so each file gets a short-lived signed link (30 minutes)."""
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models.media import MediaFile
from ..models.user import User
from ..security.permissions import require_role

router = APIRouter(prefix="/api/media", tags=["media"])

MEDIA_DIR = Path(os.getenv("MEDIA_DIR") or Path(__file__).resolve().parents[3] / "storage" / "media")
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}
VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".mkv": "video/x-matroska"}
AUDIO_TYPES = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg"}
LIMITS = {"image": 25 * 1024 * 1024, "video": 500 * 1024 * 1024, "audio": 50 * 1024 * 1024}
MAX_FILES = 500


class MediaOut(BaseModel):
    id: int
    name: str
    kind: str
    mime: str = ""
    size_bytes: int
    tags: str
    suggested_tags: str
    folder: str = ""
    created_at: datetime
    url: str


class TagsIn(BaseModel):
    tags: str = Field(max_length=500)
    clear_suggestions: bool = False


class FolderIn(BaseModel):
    folder: str = Field(max_length=80)


def _secret() -> str:
    if not settings.token_encryption_key:
        raise HTTPException(status_code=503, detail="TOKEN_ENCRYPTION_KEY is not set on the server yet.")
    return hashlib.sha256((settings.token_encryption_key + ":media-links").encode()).hexdigest()


def _public_base_url(request: Request | None = None) -> str:
    configured = settings.api_public_url.rstrip("/")
    if request is not None:
        req_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
        hostname = req_host.split(":")[0].lower()
        is_default_local = configured in ("http://localhost:8000", "http://127.0.0.1:8000", "")
        if is_default_local and hostname and hostname not in ("localhost", "127.0.0.1", "testserver"):
            proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
            return f"{proto}://{req_host}".rstrip("/")
    return configured


def _out(item: MediaFile, request: Request | None = None) -> MediaOut:
    expires = datetime.now(timezone.utc) + timedelta(minutes=30)
    token = jwt.encode({"mid": item.id, "exp": expires}, _secret(), algorithm="HS256")
    base_url = _public_base_url(request)
    return MediaOut(id=item.id, name=item.original_name, kind=item.kind, mime=item.mime, size_bytes=item.size_bytes, tags=item.tags,
                    suggested_tags=item.suggested_tags or "", folder=item.folder or "", created_at=item.created_at,
                    url=f"{base_url}/api/media/file/{token}")


def _path(item: MediaFile) -> Path:
    return MEDIA_DIR / str(item.user_id) / item.stored_name


def _own(db: Session, user: User, media_id: int) -> MediaFile:
    item = db.scalar(select(MediaFile).where(MediaFile.id == media_id, MediaFile.user_id == user.id))
    if not item:
        raise HTTPException(status_code=404, detail="Not found.")
    return item


def _signature_ok(ext: str, head: bytes) -> bool:
    """Checks the first bytes of the file, so a renamed file of another type is refused."""
    if ext in (".jpg", ".jpeg"):
        return head[:3] == b"\xff\xd8\xff"
    if ext == ".png":
        return head[:8] == b"\x89PNG\r\n\x1a\n"
    if ext == ".gif":
        return head[:4] == b"GIF8"
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext in (".mp4", ".mov"):
        return head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free")
    if ext in (".webm", ".mkv"):
        return head[:4] == b"\x1a\x45\xdf\xa3"
    if ext == ".mp3":
        return head[:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
    if ext == ".wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if ext == ".ogg":
        return head[:4] == b"OggS"
    if ext == ".m4a":
        return head[4:8] == b"ftyp"
    if ext == ".aac":
        return (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xF6) == 0xF0) or head[4:8] == b"ftyp"
    return False


@router.get("", response_model=list[MediaOut])
def list_media(request: Request, kind: str | None = None, q: str | None = None, folder: str | None = None, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    query = select(MediaFile).where(MediaFile.user_id == user.id)
    if kind in ("image", "video", "audio"):
        query = query.where(MediaFile.kind == kind)
    if folder is not None and folder.strip():
        query = query.where(MediaFile.folder == folder.strip())
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(MediaFile.original_name.ilike(like), MediaFile.tags.ilike(like)))
    return [_out(item, request) for item in db.scalars(query.order_by(MediaFile.id.desc()).limit(200)).all()]


@router.post("", response_model=MediaOut, status_code=201)
async def upload(request: Request, file: UploadFile = File(...), user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    ext = Path(file.filename or "").suffix.lower()
    mime = IMAGE_TYPES.get(ext) or VIDEO_TYPES.get(ext) or AUDIO_TYPES.get(ext)
    if not mime:
        raise HTTPException(status_code=415, detail="That file type is not allowed. Use MP4, MOV, WebM, MKV, JPG, PNG, WebP, GIF, MP3, WAV, M4A, AAC or OGG.")
    kind = "image" if ext in IMAGE_TYPES else ("audio" if ext in AUDIO_TYPES else "video")
    declared_ct = (file.content_type or "").split(";")[0].strip().lower()
    if declared_ct and declared_ct != "application/octet-stream" and not declared_ct.startswith(f"{kind}/"):
        raise HTTPException(status_code=415, detail=f"Unsupported content type '{declared_ct}' for a {kind} file.")
    count = db.scalar(select(func.count()).select_from(MediaFile).where(MediaFile.user_id == user.id))
    if count >= MAX_FILES:
        raise HTTPException(status_code=409, detail=f"The library is full ({MAX_FILES} files). Delete some files first.")
    head = await file.read(16)
    if len(head) == 0:
        raise HTTPException(status_code=400, detail="The selected file is empty (0 bytes).")
    if not _signature_ok(ext, head):
        raise HTTPException(status_code=415, detail="This file does not look like a real " + ext.lstrip(".").upper() + " file.")

    folder = MEDIA_DIR / str(user.id)
    folder.mkdir(parents=True, exist_ok=True)
    stored = f"{uuid.uuid4().hex}{ext}"
    path, size, limit = folder / stored, len(head), LIMITS[kind]
    try:
        with open(path, "wb") as out:
            out.write(head)
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(status_code=413, detail=f"Too large. {kind.title()}s can be up to {limit // (1024 * 1024)} MB.")
                out.write(chunk)
    except Exception:
        path.unlink(missing_ok=True)
        raise

    clean_name = Path((file.filename or "").replace("\\", "/")).name.strip() or f"upload{ext}"
    item = MediaFile(user_id=user.id, original_name=clean_name[:255], stored_name=stored,
                     kind=kind, mime=mime, size_bytes=size, tags="")
    db.add(item)
    db.commit()
    return _out(item, request)


@router.get("/file/{token}")
def serve(token: str, db: Session = Depends(get_db)):
    """Serves a file to anyone holding a valid signed link. Links expire after 30 minutes."""
    try:
        claims = jwt.decode(token, _secret(), algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status_code=403, detail="This link expired. Reload the page.")
    item = db.get(MediaFile, claims.get("mid"))
    if not item or not _path(item).is_file():
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(_path(item), media_type=item.mime)


@router.patch("/{media_id}", response_model=MediaOut)
def set_tags(request: Request, media_id: int, data: TagsIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    item = _own(db, user, media_id)
    seen: list[str] = []
    for tag in data.tags.split(","):
        tag = tag.strip().lower()[:30]
        if tag and tag not in seen:
            seen.append(tag)
    item.tags = ", ".join(seen[:20])
    if data.clear_suggestions:
        item.suggested_tags = ""
    db.commit()
    return _out(item, request)


@router.patch("/{media_id}/folder", response_model=MediaOut)
def set_folder(request: Request, media_id: int, data: FolderIn, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    item = _own(db, user, media_id)
    item.folder = data.folder.strip()[:80]
    db.commit()
    return _out(item, request)


@router.get("/{media_id}/probe")
def probe_media(media_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    from ..services.video_service import probe_media_file
    item = _own(db, user, media_id)
    path = _path(item)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Media file not found on disk.")
    return probe_media_file(path, item.kind)


@router.delete("/{media_id}", status_code=204)
def delete(media_id: int, user: User = Depends(require_role("creator")), db: Session = Depends(get_db)):
    item = _own(db, user, media_id)
    _path(item).unlink(missing_ok=True)
    db.delete(item)
    db.commit()
    