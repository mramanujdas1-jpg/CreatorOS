from app import mongo
from app.models.automation import ContentDraft
from app.models.user import User


class _FakeCollection:
    def __init__(self):
        self.docs: dict[int, dict] = {}

    def replace_one(self, filt: dict, doc: dict, upsert: bool = False):
        doc_id = filt["_id"]
        if upsert or doc_id in self.docs:
            self.docs[doc_id] = dict(doc)

    def delete_one(self, filt: dict):
        self.docs.pop(filt["_id"], None)

    def find(self):
        return list(self.docs.values())


class _FakeMongoDB(dict):
    def __getitem__(self, name: str) -> _FakeCollection:
        if name not in self:
            self[name] = _FakeCollection()
        return super().__getitem__(name)


def test_health_reports_not_configured_by_default(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "mongodb": "not_configured"}


def test_mongo_sync_and_startup_hydration(session_factory, monkeypatch):
    fake_db = _FakeMongoDB()
    monkeypatch.setattr(
        mongo.app_config,
        "settings",
        type(mongo.app_config.settings)(
            **{
                **mongo.app_config.settings.__dict__,
                "mongodb_url": "mongodb+srv://fake-cluster.mongodb.net/",
                "mongodb_database": "creatoros_test",
            }
        ),
    )
    monkeypatch.setattr(mongo, "get_mongo_db", lambda: fake_db)

    mongo.attach_mongo_sync(session_factory)

    # 1. Insert + Update + Delete mirrored to MongoDB
    with session_factory() as db:
        u = User(clerk_user_id="clerk_m1", name="Mongo User", role="creator")
        db.add(u)
        db.commit()
        uid = u.id

        d = ContentDraft(user_id=uid, title="Mongo Post", caption="Synced!", platform="linkedin")
        db.add(d)
        db.commit()
        did = d.id

        assert fake_db["users"].docs[uid]["name"] == "Mongo User"
        assert fake_db["content_drafts"].docs[did]["title"] == "Mongo Post"

        d.title = "Mongo Post Updated"
        db.commit()
        assert fake_db["content_drafts"].docs[did]["title"] == "Mongo Post Updated"

        db.delete(d)
        db.commit()
        assert did not in fake_db["content_drafts"].docs

    # 2. Clear SQLite table and hydrate back from MongoDB
    with session_factory() as db:
        db.query(User).delete()
        db.commit()
        assert db.query(User).count() == 0

    restored = mongo.hydrate_from_mongo(session_factory)
    assert restored >= 1
    with session_factory() as db:
        restored_user = db.get(User, uid)
        assert restored_user is not None
        assert restored_user.clerk_user_id == "clerk_m1"
