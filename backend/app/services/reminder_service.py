"""Turns reminder plans into notifications and (when enabled) background-prepared drafts.
The 30-second scheduler tick never blocks on FFmpeg or Gemini: heavy work runs in a daemon worker thread."""
import threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..database import SessionLocal
from ..models.automation import AutopilotLog, AutopilotSetting, ContentDraft, Notification, ReminderPlan
from ..models.media import MediaFile
from ..models.user import User, utcnow
from ..models.video import VideoJob
from ..integrations.base import PlatformError
from ..routers import media as media_router
from ..services.gemini_service import AIError, gemini
from ..services.rate_limit_service import consume_user_ai_allowance
from ..services.linkedin_publish_service import publish_linkedin_draft
from ..services.trend_service import fetch_youtube_trends
from ..services.video_service import TEMPLATE_DURATION_CAPS, find_ffmpeg, run_video_job

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MAX_AUTO_DRAFTS_PER_DAY = 3
TEMPLATE_ASPECT = {
    "vertical_30s": "9:16",
    "square_15s": "1:1",
    "landscape_clean": "16:9",
    "custom": "9:16",
}


def pick_source_video(db: Session, user_id: int, preferred_tags: str) -> MediaFile | None:
    """Pick the best video using manual tags + least-recently-used ordering. Prefers unedited originals."""
    videos = db.scalars(
        select(MediaFile).where(MediaFile.user_id == user_id, MediaFile.kind == "video").order_by(MediaFile.id.asc())
    ).all()
    if not videos:
        return None

    originals = [v for v in videos if not v.tags.startswith("edited,")]
    pool = originals or videos

    used_counts: dict[int, int] = dict(
        db.query(ContentDraft.media_file_id, func.count(ContentDraft.id))
        .filter(ContentDraft.user_id == user_id, ContentDraft.media_file_id.isnot(None))
        .group_by(ContentDraft.media_file_id)
        .all()
    )
    wanted = {t.strip().lower() for t in (preferred_tags or "").split(",") if t.strip()}

    def score(item: MediaFile):
        item_tags = {t.strip().lower() for t in (item.tags or "").split(",") if t.strip()}
        name_words = set((item.original_name or "").lower().replace(".", " ").replace("-", " ").split())
        tag_hits = len(wanted & (item_tags | name_words)) if wanted else 0
        # Higher tag_hits first, then fewer prior draft uses, then older upload
        return (-tag_hits, used_counts.get(item.id, 0), item.id)

    return min(pool, key=score)


def prepare_draft_job(
    plan_id: int,
    user_id: int,
    source_media_id: int,
    media_dir: Path,
    *,
    db_factory: sessionmaker[Session] = SessionLocal,
) -> int | None:
    """Background worker: fetches YouTube trends, asks Gemini for a draft, runs FFmpeg template, and queues ContentDraft."""
    db = db_factory()
    try:
        plan = db.get(ReminderPlan, plan_id)
        user = db.get(User, user_id)
        source = db.get(MediaFile, source_media_id)
        if not plan or not user or not source:
            return None

        trends, trend_note = fetch_youtube_trends(db, user)
        trend_context = f" Trending topics: {', '.join(trends)}." if trends else ""
        topic = f"{plan.title}. Clip: {source.original_name} ({source.tags or 'no tags'}).{trend_context}"

        try:
            if not consume_user_ai_allowance(db, user.id):
                raise AIError("Too many AI requests. Please wait a minute and try again.", 429)
            gemini.check_rate_limit(user.id)
            draft_data = gemini.generate_draft(
                topic=topic[:500],
                platform=plan.platform,
                tone="friendly",
                language="English",
                audience="",
            )
            title = draft_data["title"]
            caption = draft_data["caption"]
            hashtags = " ".join(f"#{t.lstrip('#')}" for t in draft_data["hashtags"])
        except AIError:
            title = f"{plan.title} ({source.original_name})"[:150]
            caption = f"Draft prepared for {plan.title}. Edit this caption before approving."
            hashtags = ""

        final_media_id = source.id
        if find_ffmpeg():
            aspect = TEMPLATE_ASPECT.get(plan.template, "9:16")
            cap_sec = TEMPLATE_DURATION_CAPS.get(plan.template, 30.0)
            vjob = VideoJob(
                user_id=user.id,
                source_media_ids=str(source.id),
                output_name=f"{plan.title[:60].strip().replace(' ', '-').lower() or 'auto'}.mp4",
                template=plan.template,
                aspect_ratio=aspect,
                # This worker renders synchronously to attach the output to its draft.
                # Mark it claimed before commit so the global queue worker cannot also render it.
                status="processing",
                attempts=1,
                progress_percent=0,
                worker_heartbeat_at=utcnow(),
            )
            db.add(vjob)
            db.commit()
            run_video_job(vjob.id, media_dir, start_sec=0.0, end_sec=cap_sec, db_factory=db_factory)
            db.expire_all()
            finished_job = db.get(VideoJob, vjob.id)
            if finished_job and finished_job.status == "succeeded" and finished_job.output_media_id:
                final_media_id = finished_job.output_media_id

        draft = ContentDraft(
            user_id=user.id,
            title=title[:150],
            caption=caption[:2000],
            hashtags=hashtags[:500],
            platform=plan.platform,
            media_file_id=final_media_id,
            trend_note=trend_note[:500],
            status="pending_approval",
        )
        db.add(draft)
        db.add(
            Notification(
                user_id=user.id,
                kind="review_request",
                title="Ready for your review",
                body=f"Prepared draft for {plan.title}: {draft.title}",
            )
        )
        db.commit()
        return draft.id
    finally:
        db.close()


def _autopilot_state(db: Session, user: User | None, platform: str) -> tuple[bool, str, set[str]]:
    if not user:
        return True, "manual", set()
    if user.autopilot_paused:
        return True, "manual", set()
    setting = db.scalar(
        select(AutopilotSetting).where(AutopilotSetting.user_id == user.id, AutopilotSetting.platform == platform)
    )
    if not setting:
        return False, "copilot", {"upload_reminder", "prepare_draft", "publish_scheduled_approved"}
    allowed = {a for a in (setting.allowed_actions or "").split(",") if a}
    return False, setting.mode, allowed


def _log_skipped_once(
    db: Session,
    *,
    user_id: int,
    platform: str,
    action: str,
    mode: str,
    detail: str,
) -> None:
    """Record a skipped/held AutopilotLog once per pause/setting state so 30s ticks do not flood history."""
    last_change = db.scalar(
        select(AutopilotLog.id)
        .where(
            AutopilotLog.user_id == user_id,
            AutopilotLog.action.in_(["pause_all_enabled", "pause_all_disabled", "settings_updated"]),
        )
        .order_by(AutopilotLog.id.desc())
        .limit(1)
    ) or 0
    existing = db.scalar(
        select(AutopilotLog.id)
        .where(
            AutopilotLog.user_id == user_id,
            AutopilotLog.platform == platform,
            AutopilotLog.action == action,
            AutopilotLog.status == "skipped",
            AutopilotLog.detail == detail,
            AutopilotLog.id > last_change,
        )
        .limit(1)
    )
    if existing is None:
        db.add(AutopilotLog(
            user_id=user_id,
            platform=platform,
            action=action,
            mode=mode,
            status="skipped",
            detail=detail,
        ))


def run_due_reminders(
    db: Session,
    now_utc: datetime,
    *,
    async_prepare: bool = True,
    db_factory: sessionmaker[Session] = SessionLocal,
) -> int:
    """now_utc is naive UTC. A plan fires once per local day, at or after its time, on its chosen days."""
    fired = 0
    for plan in db.scalars(select(ReminderPlan).where(ReminderPlan.enabled.is_(True))):
        local = now_utc.replace(tzinfo=timezone_utc()).astimezone(ZoneInfo(plan.timezone))
        if DAYS[local.weekday()] not in plan.days.split(","):
            continue
        hour, minute = (int(part) for part in plan.time_of_day.split(":"))
        if (local.hour, local.minute) < (hour, minute):
            continue
        today = local.date().isoformat()
        if plan.last_fired_on == today:
            continue

        owner = db.get(User, plan.user_id)
        paused_all, mode, allowed = _autopilot_state(db, owner, plan.platform)

        if paused_all:
            _log_skipped_once(
                db,
                user_id=plan.user_id,
                platform=plan.platform,
                action="reminder_skipped",
                mode="manual",
                detail=f"Plan '{plan.title}' skipped because Pause-All is active.",
            )
            continue

        # Claim the local day in the database so separate API workers cannot fire the same reminder twice.
        claimed = db.execute(
            update(ReminderPlan)
            .where(
                ReminderPlan.id == plan.id,
                ReminderPlan.enabled.is_(True),
                or_(ReminderPlan.last_fired_on.is_(None), ReminderPlan.last_fired_on != today),
            )
            .values(last_fired_on=today)
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            continue
        plan.last_fired_on = today

        if mode == "manual":
            db.add(AutopilotLog(
                user_id=plan.user_id,
                platform=plan.platform,
                action="manual_mode",
                mode="manual",
                status="skipped",
                detail=f"Plan '{plan.title}' skipped because {plan.platform} is in Manual mode.",
            ))
            continue

        fired += 1

        if not plan.auto_prepare:
            if mode == "controlled" and "upload_reminder" not in allowed:
                db.add(AutopilotLog(
                    user_id=plan.user_id,
                    platform=plan.platform,
                    action="upload_reminder",
                    mode=mode,
                    status="skipped",
                    detail=f"Upload reminder for '{plan.title}' skipped (not enabled in Controlled actions).",
                ))
                continue
            db.add(
                Notification(
                    user_id=plan.user_id,
                    kind="upload_reminder",
                    title="Time to make today's video",
                    body=f"Your plan: {plan.title}. Scheduled for {plan.time_of_day}.",
                )
            )
            db.add(AutopilotLog(
                user_id=plan.user_id,
                platform=plan.platform,
                action="upload_reminder",
                mode=mode,
                status="suggested",
                detail=f"Sent upload reminder for '{plan.title}'.",
            ))
            continue

        if mode == "controlled" and "prepare_draft" not in allowed:
            db.add(AutopilotLog(
                user_id=plan.user_id,
                platform=plan.platform,
                action="prepare_draft",
                mode=mode,
                status="skipped",
                detail=f"Auto-prepare for '{plan.title}' skipped (not enabled in Controlled actions).",
            ))
            continue

        since = now_utc - timedelta(hours=24)
        recent_auto = db.scalar(
            select(func.count()).select_from(ContentDraft).where(
                ContentDraft.user_id == plan.user_id,
                ContentDraft.media_file_id.isnot(None),
                ContentDraft.created_at >= since,
            )
        )
        if recent_auto >= MAX_AUTO_DRAFTS_PER_DAY:
            db.add(
                Notification(
                    user_id=plan.user_id,
                    kind="upload_reminder",
                    title="Auto-prepare cooldown reached",
                    body=f"Skipped auto-preparing {plan.title}: limit of {MAX_AUTO_DRAFTS_PER_DAY} prepared drafts per 24 hours reached.",
                )
            )
            continue

        source = pick_source_video(db, plan.user_id, plan.preferred_tags)
        if not source:
            db.add(
                Notification(
                    user_id=plan.user_id,
                    kind="upload_reminder",
                    title="Upload a video for your reminder",
                    body=f"Your plan '{plan.title}' fired, but your Media library has no videos yet.",
                )
            )
            continue

        db.add(AutopilotLog(
            user_id=plan.user_id,
            platform=plan.platform,
            action="prepare_draft",
            mode=mode,
            status="suggested",
            detail=f"Prepared draft for '{plan.title}' (awaiting your approval).",
        ))
        db.commit()
        if async_prepare:
            threading.Thread(
                target=prepare_draft_job,
                args=(plan.id, plan.user_id, source.id, media_router.MEDIA_DIR),
                kwargs={"db_factory": db_factory},
                daemon=True,
            ).start()
        else:
            prepare_draft_job(plan.id, plan.user_id, source.id, media_router.MEDIA_DIR, db_factory=db_factory)

    # Also publish any due, explicitly approved LinkedIn scheduled posts.
    due_posts = db.scalars(
        select(ContentDraft).where(
            ContentDraft.platform == "linkedin",
            ContentDraft.status == "approved",
            ContentDraft.publish_status == "scheduled",
            ContentDraft.scheduled_for.isnot(None),
            ContentDraft.scheduled_for <= now_utc,
        )
    ).all()
    for draft in due_posts:
        owner = db.get(User, draft.user_id)
        if not owner:
            continue
        paused_all, mode, allowed = _autopilot_state(db, owner, draft.platform)
        if paused_all or mode == "manual" or (mode == "controlled" and "publish_scheduled_approved" not in allowed):
            _log_skipped_once(
                db,
                user_id=owner.id,
                platform=draft.platform,
                action="publish_scheduled_post",
                mode=mode,
                detail=f"Scheduled post '{draft.title}' (#{draft.id}) held ({'paused' if paused_all else mode + ' mode'}).",
            )
            continue
        try:
            publish_linkedin_draft(db, draft, owner, media_router.MEDIA_DIR)
            db.add(AutopilotLog(
                user_id=owner.id,
                platform=draft.platform,
                action="publish_scheduled_post",
                mode=mode,
                status="executed",
                detail=f"Published approved scheduled post '{draft.title}'.",
            ))
        except PlatformError as exc:
            db.add(AutopilotLog(
                user_id=owner.id,
                platform=draft.platform,
                action="publish_scheduled_post",
                mode=mode,
                status="failed",
                detail=f"Failed to publish '{draft.title}': {str(exc)[:200]}",
            ))

    db.commit()
    return fired


def timezone_utc():
    from datetime import timezone
    return timezone.utc
