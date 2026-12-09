import json

from app.models.agent import AgentAuditEvent, AgentConversation, AgentMessage, AgentPreference, AgentTask
from app.models.automation import ContentDraft
from app.models.brand import BrandProfile, Campaign
from app.models.video import VideoProject
from app.models.user import User
from app.routers import agent as agent_router
from conftest import auth


def _onboard(client, mint, *, sub, role):
    headers = auth(mint(sub=sub))
    response = client.post("/api/me/onboard", json={"name": sub, "role": role}, headers=headers)
    assert response.status_code == 201
    return headers


def _set_plan(monkeypatch, plan):
    from types import SimpleNamespace

    monkeypatch.setattr(agent_router, "settings", SimpleNamespace(gemini_api_key="test-key"))
    monkeypatch.setattr(agent_router.gemini, "check_rate_limit", lambda _user_id: None)
    monkeypatch.setattr(agent_router.gemini, "_call", lambda *_args, **_kwargs: json.dumps(plan))


def test_tool_registry_is_role_scoped_and_requires_auth(client, mint):
    creator = _onboard(client, mint, sub="agent_tools_creator", role="creator")
    seller = _onboard(client, mint, sub="agent_tools_seller", role="seller")

    assert client.get("/api/agent/tools").status_code == 401
    creator_tools = client.get("/api/agent/tools", headers=creator).json()["tools"]
    seller_tools = client.get("/api/agent/tools", headers=seller).json()["tools"]
    assert [tool["name"] for tool in creator_tools] == ["create_content_draft", "create_video_project"]
    assert [tool["name"] for tool in seller_tools] == ["create_campaign"]
    assert all(tool["requires_approval"] for tool in creator_tools + seller_tools)


def test_agent_retry_counter_schema_compiles_for_postgresql():
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable

    ddl = str(CreateTable(AgentTask.__table__).compile(dialect=postgresql.dialect()))
    assert "retry_count INTEGER" in ddl


def test_multistep_plan_waits_for_approval_and_verifies_each_result(client, mint, session_factory, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Prepare two Instagram drafts.",
        "clarification": "",
        "steps": [
            {"tool_name": "create_content_draft", "title": "Prepare launch draft", "arguments": {"title": "Product launch", "caption": "Meet the new product.", "platform": "instagram"}},
            {"tool_name": "create_content_draft", "title": "Prepare follow-up draft", "arguments": {"title": "Launch follow-up", "caption": "Here is how it works.", "platform": "instagram"}},
        ],
    })
    headers = _onboard(client, mint, sub="agent_multistep", role="creator")
    created = client.post("/api/agent/conversations", json={"message": "Prepare two launch posts"}, headers=headers)
    assert created.status_code == 201
    body = created.json()
    plan = body["plans"][0]
    first, second = plan["tasks"]
    assert plan["status"] == "awaiting_approval"
    assert first["status"] == "pending_approval" and second["status"] == "blocked"
    with session_factory() as db:
        assert db.query(ContentDraft).count() == 0

    assert client.post(f"/api/agent/tasks/{second['id']}/decision", json={"approved": True}, headers=headers).status_code == 409
    run_first = client.post(f"/api/agent/tasks/{first['id']}/decision", json={"approved": True}, headers=headers)
    assert run_first.status_code == 200
    assert client.post(f"/api/agent/tasks/{first['id']}/decision", json={"approved": True}, headers=headers).status_code == 409
    after_first = run_first.json()["plans"][0]["tasks"]
    assert after_first[0]["status"] == "completed"
    assert after_first[0]["result"]["record_type"] == "content_draft"
    assert after_first[0]["result"]["status"] == "pending_approval"
    assert after_first[1]["status"] == "pending_approval"

    run_second = client.post(f"/api/agent/tasks/{second['id']}/decision", json={"approved": True}, headers=headers)
    assert run_second.status_code == 200
    assert run_second.json()["plans"][0]["status"] == "completed"
    with session_factory() as db:
        rows = db.query(ContentDraft).order_by(ContentDraft.id).all()
        assert [row.title for row in rows] == ["Product launch", "Launch follow-up"]
        assert db.query(AgentAuditEvent).filter_by(event="task_completed", status="completed").count() == 2


def test_commit_acknowledgement_error_does_not_mark_completed_action_failed(client, mint, session_factory, monkeypatch):
    from sqlalchemy.orm import Session
    from app.models.automation import ContentDraft

    _set_plan(monkeypatch, {
        "understood": "Create a post draft.", "clarification": "",
        "steps": [{"tool_name": "create_content_draft", "title": "Draft", "arguments": {
            "title": "Saved once", "caption": "A safe caption", "platform": "instagram",
        }}],
    })
    headers = _onboard(client, mint, sub="agent_commit_ack", role="creator")
    pending = client.post("/api/agent/conversations", json={"message": "Create a post draft"}, headers=headers).json()
    task_id = pending["plans"][0]["tasks"][0]["id"]

    commit = Session.commit
    fail_after_commit = True

    def commit_then_lose_acknowledgement(db):
        nonlocal fail_after_commit
        is_tool_commit = any(isinstance(row, ContentDraft) for row in db.new)
        commit(db)
        if fail_after_commit and is_tool_commit:
            fail_after_commit = False
            raise RuntimeError("simulated lost commit acknowledgement")

    monkeypatch.setattr(Session, "commit", commit_then_lose_acknowledgement)
    response = client.post(f"/api/agent/tasks/{task_id}/decision", json={"approved": True}, headers=headers)

    assert response.status_code == 200
    assert response.json()["plans"][0]["tasks"][0]["status"] == "completed"
    with session_factory() as db:
        assert db.query(ContentDraft).filter_by(title="Saved once").count() == 1
        assert db.query(AgentAuditEvent).filter_by(event="task_completed", status="completed").count() == 1


def test_planner_cannot_invent_tools_or_cross_account_roles(client, mint, session_factory, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Send a direct message.",
        "clarification": "",
        "steps": [{"tool_name": "send_instagram_dm", "title": "Send a message", "arguments": {"text": "Hello"}}],
    })
    headers = _onboard(client, mint, sub="agent_unknown_tool", role="creator")
    response = client.post("/api/agent/conversations", json={"message": "Message my followers"}, headers=headers)
    assert response.status_code == 201
    plan = response.json()["plans"][0]
    assert plan["tasks"] == []
    assert plan["status"] == "needs_clarification"
    assert "does not provide" in plan["clarification"]
    with session_factory() as db:
        assert db.query(ContentDraft).count() == 0
        assert db.query(Campaign).count() == 0


def test_planner_rejects_a_real_tool_from_the_wrong_role(client, mint, session_factory, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Create a campaign.", "clarification": "",
        "steps": [{"tool_name": "create_campaign", "title": "Campaign", "arguments": {"title": "Summer launch", "objective": "Introduce the range", "preferred_platform": "instagram"}}],
    })
    headers = _onboard(client, mint, sub="agent_cross_role", role="creator")
    response = client.post("/api/agent/conversations", json={"message": "Create a campaign"}, headers=headers)
    plan = response.json()["plans"][0]
    assert plan["tasks"] == []
    assert plan["status"] == "needs_clarification"
    assert "not available for this account type" in plan["clarification"]
    with session_factory() as db:
        assert db.query(Campaign).count() == 0


def test_server_validates_planner_arguments_and_never_partially_saves_bad_plan(client, mint, session_factory, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Create a draft.",
        "steps": [{"tool_name": "create_content_draft", "title": "Draft", "arguments": {"title": "x", "caption": "Hi", "platform": "instagram", "owner_id": 999}}],
    })
    headers = _onboard(client, mint, sub="agent_invalid_args", role="creator")
    response = client.post("/api/agent/conversations", json={"message": "Create a post"}, headers=headers)
    plan = response.json()["plans"][0]
    assert plan["status"] == "needs_clarification"
    assert plan["tasks"] == []
    with session_factory() as db:
        assert db.query(ContentDraft).count() == 0


def test_tenant_isolation_for_conversations_tasks_and_approval(client, mint, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Create a draft.", "clarification": "",
        "steps": [{"tool_name": "create_content_draft", "title": "Draft", "arguments": {"title": "My draft", "caption": "A caption", "platform": "youtube"}}],
    })
    owner = _onboard(client, mint, sub="agent_owner", role="creator")
    other = _onboard(client, mint, sub="agent_other", role="creator")
    body = client.post("/api/agent/conversations", json={"message": "Create a draft"}, headers=owner).json()
    conversation_id = body["id"]
    task_id = body["plans"][0]["tasks"][0]["id"]
    assert client.get(f"/api/agent/conversations/{conversation_id}", headers=other).status_code == 404
    assert client.post(f"/api/agent/tasks/{task_id}/decision", json={"approved": True}, headers=other).status_code == 404


def test_cancel_and_reject_do_not_execute_actions(client, mint, session_factory, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Create a draft.", "clarification": "",
        "steps": [{"tool_name": "create_content_draft", "title": "Draft", "arguments": {"title": "My draft", "caption": "A caption", "platform": "youtube"}}],
    })
    headers = _onboard(client, mint, sub="agent_cancel", role="creator")
    body = client.post("/api/agent/conversations", json={"message": "Create a draft"}, headers=headers).json()
    plan = body["plans"][0]
    result = client.post(f"/api/agent/plans/{plan['id']}/cancel", json={}, headers=headers)
    assert result.status_code == 200
    assert result.json()["plans"][0]["tasks"][0]["status"] == "cancelled"
    assert client.post(f"/api/agent/tasks/{plan['tasks'][0]['id']}/decision", json={"approved": True}, headers=headers).status_code == 409
    with session_factory() as db:
        assert db.query(ContentDraft).count() == 0


def test_explicit_rejection_records_cancellation(client, mint, session_factory, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Create a draft.", "clarification": "",
        "steps": [{"tool_name": "create_content_draft", "title": "Draft", "arguments": {"title": "Rejected draft", "caption": "A caption", "platform": "youtube"}}],
    })
    headers = _onboard(client, mint, sub="agent_reject", role="creator")
    body = client.post("/api/agent/conversations", json={"message": "Create a draft"}, headers=headers).json()
    task = body["plans"][0]["tasks"][0]
    rejected = client.post(f"/api/agent/tasks/{task['id']}/decision", json={"approved": False}, headers=headers)
    assert rejected.status_code == 200
    assert rejected.json()["plans"][0]["status"] == "cancelled"
    with session_factory() as db:
        assert db.query(ContentDraft).count() == 0
        assert db.query(AgentAuditEvent).filter_by(event="plan_rejected").count() == 1


def test_frontend_cors_allows_agent_preference_put(client):
    response = client.options("/api/agent/preferences", headers={
        "Origin": "https://creatoros-frontend-theta.vercel.app",
        "Access-Control-Request-Method": "PUT",
        "Access-Control-Request-Headers": "authorization,content-type",
    })
    assert response.status_code == 200
    assert "PUT" in response.headers["access-control-allow-methods"]


def test_execution_failure_is_recorded_without_false_success(client, mint, session_factory, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Create a campaign.", "clarification": "",
        "steps": [{"tool_name": "create_campaign", "title": "Summer", "arguments": {"title": "Summer launch", "objective": "Introduce the summer range", "preferred_platform": "instagram"}}],
    })
    headers = _onboard(client, mint, sub="agent_exec_failure", role="seller")
    body = client.post("/api/agent/conversations", json={"message": "Create a campaign"}, headers=headers).json()
    task = body["plans"][0]["tasks"][0]
    failed = client.post(f"/api/agent/tasks/{task['id']}/decision", json={"approved": True}, headers=headers)
    assert failed.status_code == 200
    result = failed.json()["plans"][0]["tasks"][0]
    assert result["status"] == "failed"
    assert "Complete your brand profile" in result["error"]
    assert result["result"] is None
    with session_factory() as db:
        assert db.query(Campaign).count() == 0
        assert db.query(AgentAuditEvent).filter_by(event="task_failed", status="failed").count() == 1


def test_failed_task_retry_requires_fresh_approval_and_is_bounded(client, mint, session_factory, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Create a campaign.", "clarification": "",
        "steps": [{"tool_name": "create_campaign", "title": "Summer", "arguments": {
            "title": "Summer launch", "objective": "Introduce the summer range", "preferred_platform": "instagram",
        }}],
    })
    headers = _onboard(client, mint, sub="agent_retry_bounded", role="seller")
    body = client.post("/api/agent/conversations", json={"message": "Create a campaign"}, headers=headers).json()
    task_id = body["plans"][0]["tasks"][0]["id"]
    failed = client.post(f"/api/agent/tasks/{task_id}/decision", json={"approved": True}, headers=headers).json()
    assert failed["plans"][0]["tasks"][0]["status"] == "failed"

    other = _onboard(client, mint, sub="agent_retry_other", role="seller")
    assert client.post(f"/api/agent/tasks/{task_id}/retry", json={}, headers=other).status_code == 404

    for retry_number in range(1, 4):
        queued = client.post(f"/api/agent/tasks/{task_id}/retry", json={}, headers=headers)
        assert queued.status_code == 200
        task = queued.json()["plans"][0]["tasks"][0]
        assert task["status"] == "pending_approval"
        assert task["retry_count"] == retry_number
        assert client.post(f"/api/agent/tasks/{task_id}/decision", json={"approved": True}, headers=headers).json()["plans"][0]["tasks"][0]["status"] == "failed"

    assert client.post(f"/api/agent/tasks/{task_id}/retry", json={}, headers=headers).status_code == 409
    with session_factory() as db:
        assert db.query(Campaign).count() == 0
        assert db.query(AgentAuditEvent).filter_by(event="task_retry_requested", status="pending_approval").count() == 3


def test_preferences_are_explicit_reviewable_and_tenant_scoped(client, mint, session_factory, monkeypatch):
    owner = _onboard(client, mint, sub="agent_pref_owner", role="creator")
    other = _onboard(client, mint, sub="agent_pref_other", role="creator")
    saved = client.put("/api/agent/preferences", json={"key": "writing_tone", "value": "Warm and concise"}, headers=owner)
    assert saved.status_code == 200
    assert saved.json()["key"] == "writing_tone"
    assert client.get("/api/agent/preferences", headers=other).json() == []
    assert client.put("/api/agent/preferences", json={"key": "bad key", "value": "x"}, headers=owner).status_code == 422
    assert client.delete("/api/agent/preferences/writing_tone", headers=other).status_code == 404
    assert client.get("/api/agent/preferences", headers=owner).json()[0]["value"] == "Warm and concise"

    observed = []
    plan = {"understood": "I heard the request.", "clarification": "What kind of post?", "steps": []}
    _set_plan(monkeypatch, plan)
    monkeypatch.setattr(agent_router.hey_os_groq_service, "plan", lambda prompt: (observed.append(prompt) or json.dumps(plan)))
    voice_ready = client.post("/api/agent/conversations", json={"message": "Create a post", "input_mode": "speech_transcript"}, headers=owner)
    assert voice_ready.status_code == 201
    assert voice_ready.json()["messages"][0]["input_mode"] == "speech_transcript"
    assert '"role": "creator"' in observed[0]
    assert '"writing_tone": "Warm and concise"' in observed[0]
    assert client.get("/api/agent/tools", headers=owner).json()["text_to_speech_available"] is False

    assert client.delete("/api/agent/preferences/writing_tone", headers=owner).status_code == 204
    with session_factory() as db:
        assert db.query(AgentPreference).count() == 0


def test_hey_os_uses_groq_and_keeps_voice_plans_pending_approval(client, mint, session_factory, monkeypatch):
    headers = _onboard(client, mint, sub="agent_hey_os_groq", role="creator")
    plan = {"understood": "I heard your request.", "clarification": "", "steps": [{
        "tool_name": "create_content_draft", "title": "Draft", "arguments": {
            "title": "Launch draft", "caption": "A short launch post.", "platform": "instagram",
        },
    }]}
    called = []
    monkeypatch.setattr(agent_router, "settings", type("Settings", (), {"gemini_api_key": "gemini-test"})())
    monkeypatch.setattr(agent_router.gemini, "check_rate_limit", lambda _user_id: None)
    monkeypatch.setattr(agent_router.gemini, "_call", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("voice must not use Gemini")))
    monkeypatch.setattr(agent_router.hey_os_groq_service, "plan", lambda prompt: (called.append(prompt) or json.dumps(plan)))

    response = client.post("/api/agent/conversations", json={
        "message": "Create a launch post", "input_mode": "speech_transcript",
    }, headers=headers)
    assert response.status_code == 201
    task = response.json()["plans"][0]["tasks"][0]
    assert task["status"] == "pending_approval"
    assert task["requires_approval"] is True
    assert called and "Server tool registry" in called[0]
    with session_factory() as db:
        assert db.query(ContentDraft).count() == 0
        assert db.query(AgentAuditEvent).filter_by(event="plan_created").count() == 1


def test_typed_agent_planning_stays_on_gemini(client, mint, monkeypatch):
    headers = _onboard(client, mint, sub="agent_typed_gemini", role="creator")
    plan = {"understood": "I reviewed your request.", "clarification": "What should the post cover?", "steps": []}
    observed = []
    _set_plan(monkeypatch, plan)
    monkeypatch.setattr(agent_router.gemini, "_call", lambda parts, **_kw: (observed.append(parts[0]["text"]) or json.dumps(plan)))
    monkeypatch.setattr(agent_router.hey_os_groq_service, "plan", lambda *_a: (_ for _ in ()).throw(AssertionError("typed requests must not use Groq")))

    response = client.post("/api/agent/conversations", json={"message": "Draft something for Instagram"}, headers=headers)
    assert response.status_code == 201
    assert observed


def test_missing_groq_key_is_clear_and_does_not_fall_back(client, mint, monkeypatch):
    from app.services import hey_os_groq_service

    headers = _onboard(client, mint, sub="agent_groq_missing_key", role="creator")
    monkeypatch.setattr(hey_os_groq_service, "settings", type("Settings", (), {"hey_os_groq_api_key": ""})())
    gemini_calls = []
    monkeypatch.setattr(agent_router.gemini, "_call", lambda *_a, **_kw: gemini_calls.append(True))
    unauthenticated = client.post("/api/agent/conversations", json={
        "message": "Make a draft", "input_mode": "speech_transcript",
    })
    assert unauthenticated.status_code == 401
    response = client.post("/api/agent/conversations", json={
        "message": "Make a draft", "input_mode": "speech_transcript",
    }, headers=headers)
    assert response.status_code == 503
    assert "HEY_OS_GROQ_API_KEY" in response.json()["detail"]
    assert not gemini_calls


def test_groq_provider_error_is_returned_without_gemini_fallback(client, mint, monkeypatch):
    from app.services.gemini_service import AIError

    headers = _onboard(client, mint, sub="agent_groq_failure", role="creator")
    gemini_calls = []
    monkeypatch.setattr(agent_router.hey_os_groq_service, "plan", lambda _prompt: (_ for _ in ()).throw(AIError("Hey OS is temporarily rate limited. Please wait and try again.", 429)))
    monkeypatch.setattr(agent_router.gemini, "_call", lambda *_a, **_kw: gemini_calls.append(True))
    response = client.post("/api/agent/conversations", json={
        "message": "Make a draft", "input_mode": "speech_transcript",
    }, headers=headers)
    assert response.status_code == 429
    assert "rate limited" in response.json()["detail"]
    assert not gemini_calls


def test_agent_creates_video_project_only_after_approval_and_enforces_media_ownership(client, mint, session_factory, monkeypatch):
    owner = _onboard(client, mint, sub="agent_video_owner", role="creator")
    other = _onboard(client, mint, sub="agent_video_other", role="creator")
    uploaded = client.post("/api/media", files={
        "file": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32, "video/mp4")
    }, headers=owner).json()
    observed = []
    _set_plan(monkeypatch, {"understood": "Prepare a portrait edit.", "clarification": "", "steps": [
        {"tool_name": "create_video_project", "title": "Portrait draft", "arguments": {
            "title": "Portrait draft", "aspect_ratio": "4:5", "media_ids": [uploaded["id"]]
        }}
    ]})
    monkeypatch.setattr(agent_router.gemini, "_call", lambda parts, **_kwargs: (observed.append(parts[0]["text"]) or json.dumps({
        "understood": "Prepare a portrait edit.", "clarification": "", "steps": [
            {"tool_name": "create_video_project", "title": "Portrait draft", "arguments": {
                "title": "Portrait draft", "aspect_ratio": "4:5", "media_ids": [uploaded["id"]]
            }}
        ]
    })))
    pending = client.post("/api/agent/conversations", json={"message": "Make an editable 4:5 project"}, headers=owner)
    assert pending.status_code == 201
    task = pending.json()["plans"][0]["tasks"][0]
    assert task["status"] == "pending_approval"
    assert '"available_video_media"' in observed[0]
    with session_factory() as db:
        assert db.query(VideoProject).count() == 0
    completed = client.post(f"/api/agent/tasks/{task['id']}/decision", json={"approved": True}, headers=owner)
    assert completed.status_code == 200
    result = completed.json()["plans"][0]["tasks"][0]
    assert result["status"] == "completed"
    assert result["result"]["record_type"] == "video_project"
    with session_factory() as db:
        project = db.query(VideoProject).one()
        assert project.user_id == client.get("/api/me", headers=owner).json()["id"]
        assert project.aspect_ratio == "4:5"
    assert client.get(f"/api/video/projects/{result['result']['id']}", headers=other).status_code == 404


def test_agent_cannot_use_another_users_video_media(client, mint, session_factory, monkeypatch):
    owner = _onboard(client, mint, sub="agent_media_owner", role="creator")
    other = _onboard(client, mint, sub="agent_media_other", role="creator")
    uploaded = client.post("/api/media", files={
        "file": ("private.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32, "video/mp4")
    }, headers=owner).json()
    _set_plan(monkeypatch, {"understood": "Create a project.", "clarification": "", "steps": [
        {"tool_name": "create_video_project", "title": "Cross tenant", "arguments": {
            "title": "Cross tenant", "aspect_ratio": "9:16", "media_ids": [uploaded["id"]]
        }}
    ]})
    pending = client.post("/api/agent/conversations", json={"message": "Create a project"}, headers=other).json()
    task = pending["plans"][0]["tasks"][0]
    completed = client.post(f"/api/agent/tasks/{task['id']}/decision", json={"approved": True}, headers=other)
    result = completed.json()["plans"][0]["tasks"][0]
    assert result["status"] == "failed"
    assert "not in your library" in result["error"]
    with session_factory() as db:
        assert db.query(VideoProject).count() == 0


def test_credential_like_text_is_redacted_before_storage_and_gemini(client, mint, session_factory, monkeypatch):
    secret = "hunter2supersecret"
    observed_prompts = []
    plan = {
        "understood": f"Create a draft; password={secret}",
        "clarification": "",
        "steps": [{
            "tool_name": "create_content_draft",
            "title": "Draft",
            "arguments": {"title": "Private note", "caption": f"Password={secret}", "platform": "instagram"},
        }],
    }
    _set_plan(monkeypatch, plan)
    monkeypatch.setattr(
        agent_router.gemini,
        "_call",
        lambda parts, **_kwargs: (observed_prompts.append(parts[0]["text"]) or json.dumps(plan)),
    )
    headers = _onboard(client, mint, sub="agent_redact", role="creator")
    response = client.post(
        "/api/agent/conversations",
        json={"message": f"Create a draft; password={secret}"},
        headers=headers,
    )
    assert response.status_code == 201
    assert secret not in observed_prompts[0]
    assert secret not in json.dumps(response.json())

    conversation_id = response.json()["id"]
    with session_factory() as db:
        conversation = db.get(AgentConversation, conversation_id)
        messages = db.query(AgentMessage).filter_by(conversation_id=conversation_id).all()
        task = db.query(AgentTask).filter_by(user_id=conversation.user_id).one()
        assert secret not in conversation.title
        assert all(secret not in message.content for message in messages)
        assert secret not in task.arguments_json

    preference = client.put(
        "/api/agent/preferences",
        json={"key": "response_style", "value": f"Keep it clear; client_secret={secret}"},
        headers=headers,
    )
    assert preference.status_code == 200
    assert secret not in preference.text
    assert secret not in client.get("/api/agent/preferences", headers=headers).text


def test_seller_campaign_requires_approval_and_uses_only_own_brand_context(client, mint, session_factory, monkeypatch):
    _set_plan(monkeypatch, {
        "understood": "Create a launch campaign.", "clarification": "",
        "steps": [{"tool_name": "create_campaign", "title": "Launch", "arguments": {"title": "Summer launch", "objective": "Introduce new products", "preferred_platform": "instagram"}}],
    })
    headers = _onboard(client, mint, sub="agent_seller_campaign", role="seller")
    with session_factory() as db:
        seller = db.query(User).filter_by(clerk_user_id="agent_seller_campaign").one()
        db.add(BrandProfile(user_id=seller.id, brand_name="Northstar", business_type="beauty", budget="$500", onboarding_completed=True))
        db.commit()
    body = client.post("/api/agent/conversations", json={"message": "Create a launch campaign"}, headers=headers).json()
    task = body["plans"][0]["tasks"][0]
    with session_factory() as db:
        assert db.query(Campaign).count() == 0
    completed = client.post(f"/api/agent/tasks/{task['id']}/decision", json={"approved": True}, headers=headers).json()
    assert completed["plans"][0]["tasks"][0]["result"]["status"] == "active"
    with session_factory() as db:
        campaign = db.query(Campaign).one()
        assert campaign.user_id == db.query(User).filter_by(clerk_user_id="agent_seller_campaign").one().id
        assert campaign.business_type == "beauty"
