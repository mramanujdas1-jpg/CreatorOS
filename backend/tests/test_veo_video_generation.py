import base64
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException


def _user(db, sub, role="creator"):
    from app.models.user import User
    user = User(clerk_user_id=sub, name=sub, role=role)
    db.add(user)
    db.commit()
    return user


def _configure(monkeypatch):
    from app.services import veo_service
    monkeypatch.setattr(veo_service, "settings", SimpleNamespace(
        scheduler_enabled=True,
        google_cloud_project_id="creatoros-test-project",
        google_cloud_location="us-central1",
        google_cloud_service_account_json=json.dumps({
            "type": "service_account", "client_email": "veo-test@example.invalid", "private_key": "test-only-not-a-credential",
        }),
    ))


def _payload(*, key=None, **overrides):
    value = {
        "prompt": "A cinematic sunrise over a quiet coastline.",
        "model": "veo-3.1-fast-generate-001",
        "aspect_ratio": "9:16",
        "duration_seconds": 8,
        "resolution": "720p",
        "input_media_id": None,
        "request_key": key or str(uuid.uuid4()),
        "confirm_cost": True,
    }
    value.update(overrides)
    return value


def test_veo_config_and_role_authorization_do_not_expose_credentials(session_factory, monkeypatch):
    from app.routers.video import veo_generation_config
    from app.security.permissions import require_role
    from app.services import veo_service

    monkeypatch.setattr(veo_service, "settings", SimpleNamespace(
        scheduler_enabled=True, google_cloud_project_id="", google_cloud_location="us-central1", google_cloud_service_account_json="",
    ))
    db = session_factory()
    creator = _user(db, "veo_config_creator")
    seller = _user(db, "veo_config_seller", "seller")
    assert veo_service.is_configured() is False
    assert veo_generation_config(creator)["available"] is False
    guard = require_role("creator")
    assert guard(creator) is creator
    with pytest.raises(HTTPException) as forbidden:
        guard(seller)
    assert forbidden.value.status_code == 403

    _configure(monkeypatch)
    config = veo_generation_config(creator)
    assert config["available"] is True
    assert config["models"][0]["id"] == "veo-3.1-fast-generate-001"
    serialized = json.dumps(config)
    assert "test-only-not-a-credential" not in serialized
    assert "service_account" not in serialized
    db.close()


def test_veo_reports_disabled_worker_and_rejects_queue(session_factory, monkeypatch):
    from app.routers.video import VeoGenerationIn, create_veo_generation, veo_generation_config
    from app.models.video import VeoGenerationJob
    from app.services import veo_service
    from app.services.agent_tools import tools_for_role

    _configure(monkeypatch)
    monkeypatch.setattr(veo_service, "settings", SimpleNamespace(
        scheduler_enabled=False,
        google_cloud_project_id="creatoros-test-project",
        google_cloud_location="us-central1",
        google_cloud_service_account_json=json.dumps({
            "type": "service_account", "client_email": "veo-test@example.invalid", "private_key": "test-only-not-a-credential",
        }),
    ))
    db = session_factory()
    creator = _user(db, "veo_worker_disabled")
    status = veo_generation_config(creator)
    assert status["credentials_configured"] is True
    assert status["worker_enabled"] is False
    assert status["available"] is False
    assert "generate_video_with_veo" not in {tool["name"] for tool in tools_for_role("creator")}
    with pytest.raises(HTTPException) as failure:
        create_veo_generation(VeoGenerationIn(**_payload()), None, creator, db)
    assert failure.value.status_code == 503
    assert db.query(VeoGenerationJob).count() == 0
    db.close()


def test_missing_config_fails_closed(session_factory, monkeypatch):
    from app.routers.video import VeoGenerationIn, create_veo_generation
    from app.models.user import User
    from app.services import veo_service

    monkeypatch.setattr(veo_service, "settings", SimpleNamespace(
        google_cloud_project_id="", google_cloud_location="us-central1", google_cloud_service_account_json="",
    ))
    db = session_factory()
    creator = _user(db, "veo_missing_config")
    assert veo_service.is_configured() is False
    with pytest.raises(HTTPException) as failure:
        create_veo_generation(VeoGenerationIn(**_payload()), None, creator, db)
    assert failure.value.status_code == 503
    assert "not configured" in failure.value.detail.lower()
    db.close()


def test_generation_validation_prices_and_image_requirements(session_factory):
    from app.models.media import MediaFile
    from app.models.user import User
    from app.services.veo_service import VEO_MODELS, validate_generation_request

    db = session_factory()
    user = _user(db, "veo_validate_user")
    jpeg = MediaFile(user_id=user.id, original_name="start.jpg", stored_name="start.jpg", kind="image",
                     mime="image/jpeg", size_bytes=1024, tags="")
    wrong_type = MediaFile(user_id=user.id, original_name="start.webp", stored_name="start.webp", kind="image",
                           mime="image/webp", size_bytes=1024, tags="")
    oversized = MediaFile(user_id=user.id, original_name="big.png", stored_name="big.png", kind="image",
                          mime="image/png", size_bytes=20 * 1024 * 1024 + 1, tags="")
    db.add_all([jpeg, wrong_type, oversized])
    db.commit()

    prompt, price = validate_generation_request(prompt="  A subject moves naturally. ", model=VEO_MODELS["fast"],
        aspect_ratio="16:9", duration_seconds=8, resolution="720p", input_media=jpeg)
    assert prompt == "A subject moves naturally."
    assert price == 0.10
    invalid = [
        {"prompt": " ", "model": VEO_MODELS["fast"], "aspect_ratio": "9:16", "duration_seconds": 8, "resolution": "720p", "input_media": None},
        {"prompt": "x", "model": VEO_MODELS["fast"], "aspect_ratio": "1:1", "duration_seconds": 8, "resolution": "720p", "input_media": None},
        {"prompt": "x", "model": VEO_MODELS["fast"], "aspect_ratio": "16:9", "duration_seconds": 5, "resolution": "720p", "input_media": None},
        {"prompt": "x", "model": VEO_MODELS["fast"], "aspect_ratio": "16:9", "duration_seconds": 8, "resolution": "4k", "input_media": None},
        {"prompt": "x", "model": VEO_MODELS["fast"], "aspect_ratio": "16:9", "duration_seconds": 6, "resolution": "720p", "input_media": jpeg},
        {"prompt": "x", "model": VEO_MODELS["fast"], "aspect_ratio": "16:9", "duration_seconds": 8, "resolution": "720p", "input_media": wrong_type},
        {"prompt": "x", "model": VEO_MODELS["fast"], "aspect_ratio": "16:9", "duration_seconds": 8, "resolution": "720p", "input_media": oversized},
    ]
    for request in invalid:
        with pytest.raises(ValueError):
            validate_generation_request(**request)
    db.close()


def test_owned_generation_queue_is_idempotent_and_tenant_scoped(session_factory, monkeypatch):
    from app.models.media import MediaFile
    from app.models.video import VeoGenerationJob
    from app.routers.video import VeoGenerationIn, create_veo_generation, get_veo_generation

    _configure(monkeypatch)
    db = session_factory()
    creator = _user(db, "veo_owner_creator")
    other = _user(db, "veo_other_creator")
    image = MediaFile(user_id=other.id, original_name="private.png", stored_name="private.png", kind="image",
                      mime="image/png", size_bytes=100, tags="")
    db.add(image)
    db.commit()
    request = VeoGenerationIn(**_payload(input_media_id=image.id))
    with pytest.raises(HTTPException) as denied:
        create_veo_generation(request, None, creator, db)
    assert denied.value.status_code == 400
    assert "not in your media library" in denied.value.detail

    key = str(uuid.uuid4())
    data = VeoGenerationIn(**_payload(key=key))
    first = create_veo_generation(data, None, creator, db)
    duplicate = create_veo_generation(data, None, creator, db)
    assert first.id == duplicate.id
    assert first.status == "queued"
    assert first.progress_percent is None
    with pytest.raises(HTTPException) as changed_key:
        create_veo_generation(VeoGenerationIn(**_payload(key=key, prompt="Different prompt")), None, creator, db)
    assert changed_key.value.status_code == 400
    with pytest.raises(HTTPException) as other_user:
        get_veo_generation(first.id, None, other, db)
    assert other_user.value.status_code == 404
    assert db.query(VeoGenerationJob).count() == 1
    db.close()


def test_cost_confirmation_required_before_queue(session_factory, monkeypatch):
    from app.models.user import User
    from app.routers.video import VeoGenerationIn, create_veo_generation

    _configure(monkeypatch)
    db = session_factory()
    creator = _user(db, "veo_cost_confirmation")
    with pytest.raises(HTTPException) as failure:
        create_veo_generation(VeoGenerationIn(**_payload(confirm_cost=False)), None, creator, db)
    assert failure.value.status_code == 400
    assert "confirm the displayed estimated cost" in failure.value.detail.lower()
    db.close()


def test_queued_generation_cancellation_is_owner_scoped_and_cannot_cancel_after_submit(session_factory, monkeypatch):
    from app.models.video import VeoGenerationJob
    from app.routers.video import cancel_veo_generation

    _configure(monkeypatch)
    db = session_factory()
    owner = _user(db, "veo_cancel_owner")
    other = _user(db, "veo_cancel_other")
    job = VeoGenerationJob(
        user_id=owner.id, request_key=str(uuid.uuid4()), request_fingerprint="a" * 64,
        prompt="A safe test clip", model="veo-3.1-fast-generate-001", aspect_ratio="9:16",
        duration_seconds=8, resolution="720p", estimated_cost_usd=0.10,
        status="queued", operation_name="", error_message="",
    )
    db.add(job)
    db.commit()

    cancelled = cancel_veo_generation(job.id, None, owner, db)
    assert cancelled.status == "cancelled"
    with pytest.raises(HTTPException) as hidden:
        cancel_veo_generation(job.id, None, other, db)
    assert hidden.value.status_code == 404
    with pytest.raises(HTTPException) as already_cancelled:
        cancel_veo_generation(job.id, None, owner, db)
    assert already_cancelled.value.status_code == 409
    assert db.query(VeoGenerationJob).filter_by(user_id=owner.id).one().status == "cancelled"
    db.close()


def test_worker_submits_once_polls_and_verifies_saved_output(session_factory, monkeypatch, tmp_path):
    from app.models.user import User
    from app.models.video import VeoGenerationJob
    from app.services import veo_service

    db = session_factory()
    owner = _user(db, "veo_worker_user")
    job = VeoGenerationJob(
        user_id=owner.id, request_key=str(uuid.uuid4()), request_fingerprint="f" * 64,
        prompt="Sunrise", input_media_id=None, model=veo_service.VEO_MODELS["fast"],
        aspect_ratio="9:16", duration_seconds=8, resolution="720p", estimated_cost_usd=0.10,
        status="queued", operation_name="", error_message="",
    )
    db.add(job)
    db.commit()
    job_id = job.id
    db.close()

    submitted = []
    monkeypatch.setattr(veo_service, "_submit", lambda _db, _job: submitted.append(_job.id) or "op-1")
    mp4 = b"\x00\x00\x00\x18ftypmp42" + (b"\x00" * 100)
    monkeypatch.setattr(veo_service, "_poll", lambda _job: {
        "done": True,
        "response": {"videos": [{"bytesBase64Encoded": base64.b64encode(mp4).decode("ascii"), "mimeType": "video/mp4"}]},
    })
    monkeypatch.setattr(veo_service, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr("app.services.video_service.find_ffprobe", lambda: None)

    assert veo_service.process_next_veo_job(db_factory=session_factory) is True
    db = session_factory()
    queued = db.get(VeoGenerationJob, job_id)
    assert queued.status == "running"
    assert queued.operation_name == "op-1"
    assert submitted == [job_id]
    db.close()

    assert veo_service.process_next_veo_job(db_factory=session_factory) is True
    db = session_factory()
    complete = db.get(VeoGenerationJob, job_id)
    assert complete.status == "succeeded"
    assert complete.output_media_id is not None
    from app.models.media import MediaFile
    media = db.get(MediaFile, complete.output_media_id)
    assert media.user_id == owner.id
    assert media.mime == "video/mp4"
    assert Path(tmp_path, str(owner.id), media.stored_name).read_bytes() == mp4
    assert submitted == [job_id]
    db.close()


def test_image_to_video_sends_only_owned_validated_source_bytes(session_factory, monkeypatch, tmp_path):
    from app.models.media import MediaFile
    from app.models.user import User
    from app.models.video import VeoGenerationJob
    from app.services import veo_service

    db = session_factory()
    owner = _user(db, "veo_image_user")
    image = MediaFile(user_id=owner.id, original_name="start.png", stored_name="start.png", kind="image",
                      mime="image/png", size_bytes=8, tags="")
    db.add(image)
    db.commit()
    source = tmp_path / str(owner.id) / image.stored_name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x89PNG\r\n\x1a\n")
    job = VeoGenerationJob(user_id=owner.id, request_key=str(uuid.uuid4()), request_fingerprint="d" * 64,
        prompt="An image comes alive.", input_media_id=image.id, model=veo_service.VEO_MODELS["fast"],
        aspect_ratio="9:16", duration_seconds=8, resolution="720p", estimated_cost_usd=0.10,
        status="submitting", operation_name="", error_message="")
    db.add(job)
    db.commit()

    observed = {}
    monkeypatch.setattr(veo_service, "_credentials", lambda: ("creatoros-test-project", "fake-access-token"))
    monkeypatch.setattr(veo_service, "_path", lambda item: source if item.id == image.id and item.user_id == owner.id else tmp_path / "wrong")
    class Response:
        status_code = 200
        def json(self):
            return {"name": "projects/p/operations/op-image"}
    def fake_post(url, *, headers, json, timeout):
        observed.update({"url": url, "headers": headers, "body": json, "timeout": timeout})
        return Response()
    monkeypatch.setattr(veo_service.httpx, "post", fake_post)

    assert veo_service._submit(db, job) == "projects/p/operations/op-image"
    instance = observed["body"]["instances"][0]
    assert instance["prompt"] == "An image comes alive."
    assert instance["image"]["mimeType"] == "image/png"
    assert base64.b64decode(instance["image"]["bytesBase64Encoded"]) == b"\x89PNG\r\n\x1a\n"
    assert observed["body"]["parameters"]["sampleCount"] == 1
    assert "access-token" not in str(observed["body"])
    assert observed["headers"]["Authorization"] == "Bearer fake-access-token"
    db.close()


def test_failed_paid_submission_is_never_retried(session_factory, monkeypatch):
    from app.models.user import User
    from app.models.video import VeoGenerationJob
    from app.services import veo_service

    db = session_factory()
    owner = _user(db, "veo_fail_user")
    job = VeoGenerationJob(user_id=owner.id, request_key=str(uuid.uuid4()), request_fingerprint="e" * 64,
        prompt="Test", input_media_id=None, model=veo_service.VEO_MODELS["fast"], aspect_ratio="16:9",
        duration_seconds=8, resolution="720p", estimated_cost_usd=0.10, status="queued",
        operation_name="", error_message="")
    db.add(job)
    db.commit()
    job_id = job.id
    db.close()
    calls = []

    def fail(_db, _job):
        calls.append(_job.id)
        raise veo_service.VeoProviderError("provider_rejected")

    monkeypatch.setattr(veo_service, "_submit", fail)
    assert veo_service.process_next_veo_job(db_factory=session_factory) is True
    assert veo_service.process_next_veo_job(db_factory=session_factory) is False
    db = session_factory()
    result = db.get(VeoGenerationJob, job_id)
    assert result.status == "failed"
    assert result.error_message
    assert calls == [job_id]
    db.close()


def test_hey_os_groq_plan_requires_explicit_approval_before_enqueue(session_factory, monkeypatch):
    from app.models.agent import AgentConversation
    from app.models.video import VeoGenerationJob
    from app.routers import agent as agent_router
    from app.routers.agent import DecisionIn
    from app.services import veo_service

    _configure(monkeypatch)
    db = session_factory()
    creator = _user(db, "veo_agent_creator")
    conversation = AgentConversation(user_id=creator.id, title="Generate one short video")
    db.add(conversation)
    db.commit()
    plan_json = {"understood": "Generate one short video.", "clarification": "", "steps": [{
        "tool_name": "generate_video_with_veo", "title": "Generate a cinematic video", "arguments": {
            "prompt": "A cinematic sunrise over a quiet coastline.",
            "model": "veo-3.1-fast-generate-001", "aspect_ratio": "9:16",
            "duration_seconds": 8, "resolution": "720p", "input_media_id": None,
        },
    }]}
    gemini_called = []
    monkeypatch.setattr(agent_router, "hey_os_groq_service", SimpleNamespace(plan=lambda _prompt: json.dumps(plan_json)))
    monkeypatch.setattr(agent_router.gemini, "_call", lambda *_args, **_kwargs: gemini_called.append(True))
    parsed = agent_router._request_plan(db, creator, conversation, "Make a cinematic video", "speech_transcript")
    plan = agent_router._save_plan(db, creator, conversation, "Make a cinematic video", parsed, "speech_transcript")
    db.commit()
    task = db.query(agent_router.AgentTask).filter_by(plan_id=plan.id).one()
    assert task.status == "pending_approval"
    assert db.query(VeoGenerationJob).count() == 0
    assert gemini_called == []

    result = agent_router.decide_task(task.id, DecisionIn(approved=True), creator, db)
    result_task = result["plans"][0]["tasks"][0]
    assert result_task["status"] == "completed"
    assert result_task["result"]["record_type"] == "veo_generation"
    assert result_task["result"]["status"] == "queued"
    assert result_task["result"]["estimated_cost_usd"] == 0.10
    with pytest.raises(HTTPException) as duplicate_approval:
        agent_router.decide_task(task.id, DecisionIn(approved=True), creator, db)
    assert duplicate_approval.value.status_code == 409
    assert db.query(VeoGenerationJob).count() == 1
    assert veo_service.is_configured() is True
    db.close()
