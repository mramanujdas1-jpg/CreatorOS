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
