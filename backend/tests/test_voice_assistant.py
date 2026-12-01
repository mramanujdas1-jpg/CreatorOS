def test_voice_command_never_executes_and_requires_confirmation(session_factory):
    from app.models.user import User
    from app.routers.ai import ChatIn, voice_command

    db = session_factory()
    creator = User(clerk_user_id="vg_c", name="Creator", role="creator", autopilot_paused=False)
    db.add(creator)
    db.commit()

    res = voice_command(ChatIn(message="Pause all automation please"), user=creator, db=db)
    assert res.proposed_action is not None
    assert res.proposed_action["action_type"] == "pause_all_autopilot"
    assert res.proposed_action["requires_confirmation"] is True
    db.refresh(creator)
    assert creator.autopilot_paused is False
    db.close()


def test_gemini_cannot_choose_voice_action_or_parameters(session_factory, monkeypatch):
    from types import SimpleNamespace
    from app.models.user import User
    from app.routers import ai
    from app.routers.ai import ChatIn

    monkeypatch.setattr(ai, "settings", SimpleNamespace(gemini_api_key="configured"))
    monkeypatch.setattr(ai.gemini, "check_rate_limit", lambda _user_id: None)
    monkeypatch.setattr(
        ai.gemini,
        "_call",
        lambda *_args, **_kwargs: '{"reply":"Ready","proposed_action":{"action_type":"pause_all_autopilot","params":{"paused":true}}}',
    )

    db = session_factory()
    creator = User(clerk_user_id="gemini_action", name="Creator", role="creator", autopilot_paused=False)
    db.add(creator)
    db.commit()
    result = ai.voice_command(ChatIn(message="Show me how this works"), user=creator, db=db)

    assert result.used_gemini is True
    assert result.proposed_action is None
    assert creator.autopilot_paused is False
    db.close()


def test_voice_execute_enforces_confirmation_roles_and_safe_actions(session_factory):
    from fastapi import HTTPException
    from app.models.automation import AutopilotLog, ContentDraft
    from app.models.brand import BrandProfile
    from app.models.user import User
    from app.routers.ai import VoiceExecuteIn, voice_execute

    db = session_factory()
    creator = User(clerk_user_id="vg_c2", name="Creator", role="creator", autopilot_paused=False)
    seller = User(clerk_user_id="vg_s2", name="Seller", role="seller")
    db.add_all([creator, seller])
    db.commit()

    # 1. Unconfirmed execution is rejected (400)
    try:
        voice_execute(VoiceExecuteIn(confirmed=False, action_type="pause_all_autopilot", params={"paused": True}), user=creator, db=db)
        assert False
    except HTTPException as exc:
        assert exc.status_code == 400

    # 2. Cross-role execution is rejected (403)
    try:
        voice_execute(VoiceExecuteIn(confirmed=True, action_type="pause_all_autopilot", params={"paused": True}), user=seller, db=db)
        assert False
    except HTTPException as exc:
        assert exc.status_code == 403

    try:
        voice_execute(VoiceExecuteIn(confirmed=True, action_type="create_campaign", params={"title": "Test"}), user=creator, db=db)
        assert False
    except HTTPException as exc:
        assert exc.status_code == 403

    # 3. Un-onboarded seller blocked (403)
    try:
        voice_execute(VoiceExecuteIn(confirmed=True, action_type="create_campaign", params={"title": "Test"}), user=seller, db=db)
        assert False
    except HTTPException as exc:
        assert exc.status_code == 403

    # 4. Confirmed creator actions execute safely
    res_pause = voice_execute(VoiceExecuteIn(confirmed=True, action_type="pause_all_autopilot", params={"paused": True}), user=creator, db=db)
    assert res_pause["executed"] is True and res_pause["result"]["paused_all"] is True
    assert db.query(AutopilotLog).filter_by(user_id=creator.id, action="pause_all_enabled").count() == 1

    res_draft = voice_execute(VoiceExecuteIn(confirmed=True, action_type="create_content_draft", params={"title": "Voice Note", "platform": "youtube", "caption": "Draft"}), user=creator, db=db)
    assert res_draft["executed"] is True and res_draft["result"]["status"] == "pending_approval"
    assert db.query(ContentDraft).filter_by(user_id=creator.id, status="pending_approval").count() == 1

    # 5. Onboarded seller can create campaign after confirmation
    db.add(BrandProfile(user_id=seller.id, brand_name="Aura", business_type="skincare", description="Serum", target_audience="18-35", goals="Launch", budget="$2k", onboarding_completed=True))
    db.commit()
    res_camp = voice_execute(VoiceExecuteIn(confirmed=True, action_type="create_campaign", params={"title": "Summer Glow"}), user=seller, db=db)
    assert res_camp["executed"] is True and res_camp["result"]["title"] == "Summer Glow"
    db.close()
