"""Shared LinkedIn member publishing helper for immediate and scheduled approved drafts."""
from pathlib import Path

from sqlalchemy.orm import Session

from ..integrations.base import PlatformError
from ..integrations.registry import ADAPTERS
from ..models.automation import ContentDraft, Notification
from ..models.media import MediaFile
from ..models.user import User, utcnow
from ..services import connection_service


def publish_linkedin_draft(db: Session, draft: ContentDraft, user: User, media_dir: Path) -> ContentDraft:
    """Publish an approved ContentDraft to LinkedIn and persist post ID / error state."""
    if draft.status != "approved":
        raise PlatformError("Draft must be approved before publishing.", "approval_required")
    if draft.platform != "linkedin":
        raise PlatformError("Only LinkedIn drafts can be published here.", "unsupported_platform")
    if draft.publish_status == "published" and draft.external_post_id:
        return draft

    adapter = ADAPTERS.get("linkedin")
    connection = connection_service.get_connection(db, user, "linkedin") if adapter else None
    if not adapter or not connection:
        msg = "Connect your LinkedIn account first."
        draft.publish_status = "failed"
        draft.publish_error = msg
        db.commit()
        raise PlatformError(msg, "not_connected")
    if not adapter.configured():
        msg = "LinkedIn is not set up on the server yet."
        draft.publish_status = "failed"
        draft.publish_error = msg
        db.commit()
        raise PlatformError(msg, "not_configured")

    draft.publish_status = "publishing"
    draft.publish_error = ""
    db.commit()

    try:
        token = connection_service.usable_token(db, connection, adapter)
        if connection.scopes and "w_member_social" not in connection.scopes.split():
            raise PlatformError("LinkedIn connection is missing w_member_social permission. Please reconnect LinkedIn.", "missing_scope")

        media_bytes = None
        media_kind = None
        media_mime = "application/octet-stream"
        if draft.media_file_id:
            media_item = db.get(MediaFile, draft.media_file_id)
            if not media_item or media_item.user_id != user.id:
                raise PlatformError("Attached media file was not found.", "missing_media")
            if media_item.kind not in ("image", "video"):
                raise PlatformError("LinkedIn supports image or video attachments only.", "invalid_media")
            file_path = media_dir / str(media_item.user_id) / media_item.stored_name
            if not file_path.is_file():
                raise PlatformError("Attached media file is missing from disk.", "missing_media")
            media_bytes = file_path.read_bytes()
            media_kind = media_item.kind
            media_mime = media_item.mime

        full_text = "\n\n".join(part for part in (draft.caption.strip(), draft.hashtags.strip()) if part) or draft.title
        post_id = adapter.publish_post(
            token,
            person_sub=connection.account_id,
            text=full_text[:3000],
            article_url=draft.article_url or "",
            article_title=draft.title,
            media_bytes=media_bytes,
            media_kind=media_kind,
            media_mime=media_mime,
            media_title=draft.title,
        )
        draft.publish_status = "published"
        draft.external_post_id = post_id or "published"
        draft.publish_error = ""
        draft.published_at = utcnow()
        db.add(
            Notification(
                user_id=user.id,
                kind="linkedin_published",
                title="Published to LinkedIn",
                body=f"Your post '{draft.title}' is live on LinkedIn (ID: {draft.external_post_id}).",
            )
        )
        db.commit()
        return draft
    except PlatformError as exc:
        draft.publish_status = "failed"
        draft.publish_error = str(exc)[:500]
        db.add(
            Notification(
                user_id=user.id,
                kind="linkedin_publish_failed",
                title="LinkedIn publish failed",
                body=f"Could not publish '{draft.title}': {draft.publish_error}",
            )
        )
        db.commit()
        raise
