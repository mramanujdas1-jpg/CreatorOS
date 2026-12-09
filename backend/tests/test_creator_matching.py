def test_creator_optin_verified_unverified_and_match_ranking(session_factory):
    from app.models.brand import BrandProfile, CreatorDealProfile
    from app.models.user import User, utcnow
    from app.routers.brand import discover_creators

    db = session_factory()
    seller = User(clerk_user_id="e_s", name="Brand", role="seller")
    c_hidden = User(clerk_user_id="e_c1", name="Hidden Creator", role="creator")
    c_verified = User(clerk_user_id="e_c2", name="Verified Skincare", role="creator")
    c_unverified_mega = User(clerk_user_id="e_c3", name="Mega Unverified", role="creator")
    c_opted_out = User(clerk_user_id="e_c4", name="Opted Out", role="creator")
    db.add_all([seller, c_hidden, c_verified, c_unverified_mega, c_opted_out])
    db.commit()

    db.add(BrandProfile(
        user_id=seller.id, brand_name="Aura", business_type="skincare",
        description="Serum", target_audience="18-35", goals="Launch", budget="$2k", onboarding_completed=True,
    ))
    db.add_all([
        CreatorDealProfile(user_id=c_hidden.id, open_to_deals=True, niche="skincare", language="English", location="Mumbai"),
        CreatorDealProfile(
            user_id=c_verified.id, open_to_deals=True, niche="skincare", language="English", location="Delhi",
            share_verified_metrics=True, verified_platform="youtube", verified_followers=250000,
            verified_avg_views=80000, verified_source="YouTube Data API", verified_at=utcnow(),
        ),
        CreatorDealProfile(
            user_id=c_unverified_mega.id, open_to_deals=True, niche="gaming", language="Spanish",
            share_verified_metrics=False, self_reported_followers=5000000, self_reported_avg_views=500000,
        ),
        CreatorDealProfile(user_id=c_opted_out.id, open_to_deals=False, niche="skincare"),
    ])
    db.commit()

    all_matches = discover_creators(
        min_followers=None, min_views=None, niche="", language="", location="", user=seller, db=db
    )
    names = [m["name"] for m in all_matches]
    # Opted-out creator never appears
    assert "Opted Out" not in names
    # Verified niche match ranks ABOVE higher-follower unverified unrelated-niche creator
    assert names[0] == "Verified Skincare"
    assert all_matches[0]["metrics_status"] == "Verified"
    assert all_matches[0]["metrics_source"] == "YouTube Data API"
    assert any("skincare" in r.lower() for r in all_matches[0]["match_reasons"])

    # Hidden numbers stay None ("Not available"), never 0
    hidden = next(m for m in all_matches if m["name"] == "Hidden Creator")
    assert hidden["followers"] is None and hidden["avg_views"] is None
    assert hidden["metrics_status"] == "Not available"

    # Unverified self-reported creator is labeled Unverified
    mega = next(m for m in all_matches if m["name"] == "Mega Unverified")
    assert mega["metrics_status"] == "Unverified"

    # Seller-defined filters work
    filtered = discover_creators(
        min_followers=100000, min_views=50000, niche="skincare", language="English", location="Delhi", user=seller, db=db
    )
    assert [m["name"] for m in filtered] == ["Verified Skincare"]
    db.close()


def test_creator_search_filters_keywords_empty_states_and_pagination(client, mint, session_factory):
    from conftest import auth
    from app.models.brand import CreatorDealProfile
    from app.models.user import User

    seller = auth(mint(sub="directory_seller"))
    assert client.post("/api/me/onboard", headers=seller, json={"name": "Directory Brand", "role": "seller"}).status_code == 201
    assert client.put("/api/brand/profile", headers=seller, json={
        "brand_name": "Directory Brand", "business_type": "skincare", "description": "Brand",
        "target_audience": "Adults", "goals": "Test search", "budget": "$1,000",
    }).status_code == 200

    creators = [
        ("directory_verified", "Asha Creator", CreatorDealProfile(
            open_to_deals=True, niche="skincare", language="English, Hindi", location="Mumbai, India",
            bio="cinematography educator", share_verified_metrics=True, verified_platform="youtube",
            verified_followers=1200, verified_avg_views=800, verified_source="YouTube Data API",
        )),
        ("directory_unverified", "Arjun Creator", CreatorDealProfile(
            open_to_deals=True, niche="tech", language="Hindi", location="Delhi, India", bio="camera reviews",
            share_verified_metrics=False, self_reported_followers=5000, self_reported_avg_views=None,
        )),
        ("directory_unknown", "Nia Creator", CreatorDealProfile(
            open_to_deals=True, niche="food", language="English", bio="recipes",
        )),
        ("directory_partial", "Ravi Creator", CreatorDealProfile(
            open_to_deals=True, niche="tech", language="English", location="Pune", bio="hardware",
            share_verified_metrics=True, verified_platform="youtube", verified_followers=2500,
            verified_avg_views=None, verified_source="YouTube Data API",
        )),
        ("directory_incomplete", "Incomplete Creator", CreatorDealProfile(open_to_deals=True, niche="")),
        ("directory_opted_out", "Private Creator", CreatorDealProfile(open_to_deals=False, niche="skincare")),
        ("directory_no_profile", "Not Opted In", None),
    ]
    with session_factory() as db:
        for sub, name, profile in creators:
            user = User(clerk_user_id=sub, name=name, role="creator")
            db.add(user)
            db.flush()
            if profile is not None:
                profile.user_id = user.id
                db.add(profile)
        db.commit()

    def lookup(query=""):
        response = client.get(f"/api/brand/creators/search{query}", headers=seller)
        assert response.status_code == 200, response.text
        return response.json()

    all_rows = lookup()
    assert all_rows["eligible_total"] == 4
    assert all_rows["incomplete_profile_total"] == 1
    assert all_rows["total"] == 4
    assert {item["name"] for item in all_rows["items"]} == {"Asha Creator", "Arjun Creator", "Nia Creator", "Ravi Creator"}
    assert len({item["creator_user_id"] for item in all_rows["items"]}) == 4
    unknown = next(item for item in all_rows["items"] if item["name"] == "Nia Creator")
    assert unknown["followers"] is None and unknown["avg_views"] is None
    assert unknown["metrics_status"] == "Not available"
    partial = next(item for item in all_rows["items"] if item["name"] == "Ravi Creator")
    assert partial["followers"] == 2500 and partial["avg_views"] is None
    assert partial["metrics_status"] == "Verified"

    assert {item["name"] for item in lookup("?min_followers=1000")["items"]} == {"Asha Creator", "Arjun Creator", "Ravi Creator"}
    assert [item["name"] for item in lookup("?min_views=700")["items"]] == ["Asha Creator"]
    assert [item["name"] for item in lookup("?niche=SKINCARE")["items"]] == ["Asha Creator"]
    assert [item["name"] for item in lookup("?language=hInDi")["items"]] == ["Asha Creator", "Arjun Creator"]
    assert [item["name"] for item in lookup("?location=mUmBaI")["items"]] == ["Asha Creator"]
    assert [item["name"] for item in lookup("?q=ASHA")["items"]] == ["Asha Creator"]
    assert [item["name"] for item in lookup("?q=EDUCATOR")["items"]] == ["Asha Creator"]
    combined = lookup("?min_followers=1000&min_views=700&niche=skincare&language=HINDI&location=mumbai&q=cinematography")
    assert [item["name"] for item in combined["items"]] == ["Asha Creator"]

    first_page = lookup("?page=1&page_size=1")
    second_page = lookup("?page=2&page_size=1")
    assert first_page["total"] == 4 and first_page["total_pages"] == 4
    assert len(first_page["items"]) == len(second_page["items"]) == 1
    assert first_page["items"][0]["creator_user_id"] != second_page["items"][0]["creator_user_id"]
    assert lookup("?min_followers=999999&page=1")["items"] == []


def test_opt_in_requires_discovery_niche_and_search_is_seller_only(client, mint):
    from conftest import auth
    creator = auth(mint(sub="creator_missing_niche"))
    assert client.post("/api/me/onboard", headers=creator, json={"name": "Creator", "role": "creator"}).status_code == 201
    invalid = client.put("/api/brand/creator-profile", headers=creator, json={"open_to_deals": True, "niche": " "})
    assert invalid.status_code == 422
    assert client.get("/api/brand/creators/search", headers=creator).status_code == 403


def test_active_collaboration_partial_indexes_install_and_compile_for_postgresql(session_factory, monkeypatch):
    from sqlalchemy import Index, text, inspect
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex
    from app import main as main_app
    from app.models.brand import Collaboration

    engine = session_factory.kw["bind"]
    monkeypatch.setattr(main_app, "engine", engine)
    main_app._ensure_collaboration_indexes()
    installed = {index["name"] for index in inspect(engine).get_indexes("collaborations")}
    assert {"uq_active_collab_campaign_creator", "uq_active_collab_direct_creator"} <= installed

    indexes = (
        Index("uq_active_collab_campaign_creator", Collaboration.__table__.c.seller_user_id, Collaboration.__table__.c.creator_user_id, Collaboration.__table__.c.campaign_id, unique=True,
              sqlite_where=text("creator_user_id IS NOT NULL AND campaign_id IS NOT NULL AND status IN ('invited','applied','accepted')"),
              postgresql_where=text("creator_user_id IS NOT NULL AND campaign_id IS NOT NULL AND status IN ('invited','applied','accepted')")),
        Index("uq_active_collab_direct_creator", Collaboration.__table__.c.seller_user_id, Collaboration.__table__.c.creator_user_id, unique=True,
              sqlite_where=text("creator_user_id IS NOT NULL AND campaign_id IS NULL AND status IN ('invited','applied','accepted')"),
              postgresql_where=text("creator_user_id IS NOT NULL AND campaign_id IS NULL AND status IN ('invited','applied','accepted')")),
    )
    for index in indexes:
        sql = str(CreateIndex(index).compile(dialect=postgresql.dialect())).lower()
        assert "create unique index" in sql and "where" in sql
        assert "status in ('invited','applied','accepted')" in sql


def test_duplicate_index_migration_preserves_existing_active_collaborations(monkeypatch):
    from sqlalchemy import create_engine, inspect, text
    from app import main as main_app

    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE collaborations (id INTEGER PRIMARY KEY, seller_user_id INTEGER, "
            "creator_user_id INTEGER, campaign_id INTEGER, status VARCHAR(20))"
        ))
        connection.execute(text(
            "INSERT INTO collaborations (seller_user_id, creator_user_id, campaign_id, status) "
            "VALUES (1, 2, 3, 'invited'), (1, 2, 3, 'accepted')"
        ))
    monkeypatch.setattr(main_app, "engine", engine)
    main_app._ensure_collaboration_indexes()
    names = {index["name"] for index in inspect(engine).get_indexes("collaborations")}
    with engine.connect() as connection:
        preserved = connection.execute(text("SELECT COUNT(*) FROM collaborations")).scalar_one()
    assert "uq_active_collab_campaign_creator" not in names
    assert preserved == 2
    engine.dispose()


def test_creator_deal_profile_mongo_serialization_and_restoration(session_factory, monkeypatch):
    from app import mongo
    from app.models.brand import CreatorDealProfile
    from app.models.user import User

    assert mongo.ORDERED_MODELS.index(User) < mongo.ORDERED_MODELS.index(CreatorDealProfile)

    db = session_factory()
    u = User(clerk_user_id="m_c1", name="Mongo Creator", role="creator")
    db.add(u)
    db.commit()
    p = CreatorDealProfile(user_id=u.id, open_to_deals=True, niche="tech", language="English")
    db.add(p)
    db.commit()

    _, u_doc = mongo._row_to_doc(u)
    table, p_doc = mongo._row_to_doc(p)
    assert table == "creator_deal_profiles"
    assert p_doc["user_id"] == u.id and p_doc["open_to_deals"] is True

    # Restore into a fresh empty DB using fake Mongo collections
    db.query(CreatorDealProfile).delete()
    db.query(User).delete()
    db.commit()
    db.close()

    class _FakeCol:
        def __init__(self, docs):
            self._docs = docs

        def find(self):
            return list(self._docs)

    class _FakeDB(dict):
        def __getitem__(self, key):
            return _FakeCol(super().get(key, []))

    fake_mdb = _FakeDB({"users": [u_doc], "creator_deal_profiles": [p_doc]})
    monkeypatch.setattr(mongo, "get_mongo_db", lambda: fake_mdb)

    restored = mongo.hydrate_from_mongo(session_factory)
    assert restored == 2

    check_db = session_factory()
    restored_prof = check_db.query(CreatorDealProfile).filter_by(user_id=u.id).one()
    assert restored_prof.open_to_deals is True and restored_prof.niche == "tech"
    check_db.close()
