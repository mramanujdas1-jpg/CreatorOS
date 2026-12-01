from types import SimpleNamespace

import pytest

from app.integrations.base import PlatformError
from app.models.automation import ContentDraft
from app.models.user import User
from app.services import linkedin_publish_service


def test_published_draft_replay_does_not_submit_twice(session_factory, tmp_path, monkeypatch):
    db = session_factory()
    user = User(clerk_user_id="publish_once_user", name="Creator", role="creator")
    db.add(user)
    db.commit()
    draft = ContentDraft(
        user_id=user.id,
        title="Approved post",
        caption="Ready to publish",
        platform="linkedin",
        status="approved",
        publish_status="scheduled",
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)

    calls = []

    class Adapter:
        def configured(self):
            return True

        def publish_post(self, *args, **kwargs):
            calls.append(1)
            return "urn:li:share:verified"

    monkeypatch.setattr(linkedin_publish_service, "ADAPTERS", {"linkedin": Adapter()})
    monkeypatch.setattr(
        linkedin_publish_service.connection_service,
        "get_connection",
        lambda *_args: SimpleNamespace(account_id="member-1", scopes="w_member_social"),
    )
    monkeypatch.setattr(linkedin_publish_service.connection_service, "usable_token", lambda *_args: "test-access")

    linkedin_publish_service.publish_linkedin_draft(db, draft, user, tmp_path)
    db.refresh(draft)
    assert draft.publish_status == "published"
    assert draft.external_post_id == "urn:li:share:verified"

    linkedin_publish_service.publish_linkedin_draft(db, draft, user, tmp_path)
    assert calls == [1]
    db.close()


def test_uncertain_publish_result_requires_manual_reconciliation(session_factory, tmp_path):
    db = session_factory()
    user = User(clerk_user_id="publish_uncertain_user", name="Creator", role="creator")
    db.add(user)
    db.commit()
    draft = ContentDraft(
        user_id=user.id,
        title="Post with uncertain outcome",
        caption="Check before retry",
        platform="linkedin",
        status="approved",
        publish_status="unknown",
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)

    with pytest.raises(PlatformError) as exc:
        linkedin_publish_service.publish_linkedin_draft(db, draft, user, tmp_path)
    assert exc.value.code == "result_unknown"
    assert "Check your LinkedIn profile" in str(exc.value)
    db.close()
