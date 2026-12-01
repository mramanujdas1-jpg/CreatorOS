def test_all_new_models_in_ordered_models_and_dependency_order():
    from app import mongo
    from app.models.automation import AutomationRule, AutopilotLog, AutopilotSetting
    from app.models.brand import BrandProduct, BrandProfile, Campaign, Collaboration, CreatorDealProfile
    from app.models.social import LinkedInContact
    from app.models.user import User

    order = mongo.ORDERED_MODELS
    expected = (
        User,
        CreatorDealProfile,
        BrandProfile,
        BrandProduct,
        Campaign,
        Collaboration,
        LinkedInContact,
        AutopilotSetting,
        AutopilotLog,
        AutomationRule,
    )
    for model in expected:
        assert model in order

    # Parent tables must precede child foreign-key tables
    user_idx = order.index(User)
    for child in expected[1:]:
        assert user_idx < order.index(child)
    assert order.index(Campaign) < order.index(Collaboration)


def test_mocked_mongo_serialization_and_restoration_for_all_8_models(session_factory, monkeypatch):
    from app import mongo
    from app.models.automation import AutomationRule, AutopilotLog, AutopilotSetting
    from app.models.brand import BrandProduct, BrandProfile, Campaign, Collaboration
    from app.models.social import LinkedInContact
    from app.models.user import User

    db = session_factory()
    seller = User(clerk_user_id="mr_s", name="Seller", role="seller")
    creator = User(clerk_user_id="mr_c", name="Creator", role="creator")
    db.add_all([seller, creator])
    db.commit()

    bp = BrandProfile(user_id=seller.id, brand_name="Aura", business_type="skincare", onboarding_completed=True)
    prod = BrandProduct(user_id=seller.id, name="Serum", category="Skincare", price="$29")
    camp = Campaign(user_id=seller.id, title="Launch", business_type="skincare")
    db.add_all([bp, prod, camp])
    db.commit()

    collab = Collaboration(seller_user_id=seller.id, creator_user_id=creator.id, campaign_id=camp.id, creator_key=f"user:{creator.id}", creator_name="Creator")
    li = LinkedInContact(user_id=creator.id, kind="brand", name="Nykaa", status="Pitched")
    ap_set = AutopilotSetting(user_id=creator.id, platform="youtube", mode="copilot")
    ap_log = AutopilotLog(user_id=creator.id, platform="youtube", action="upload_reminder", mode="copilot", status="suggested", detail="Test")
    rule = AutomationRule(user_id=creator.id, platform="instagram", rule_type="comment_reply", name="Test Rule")
    db.add_all([collab, li, ap_set, ap_log, rule])
    db.commit()

    docs_by_table = {}
    for obj in (seller, creator, bp, prod, camp, collab, li, ap_set, ap_log, rule):
        table, doc = mongo._row_to_doc(obj)
        docs_by_table.setdefault(table, []).append(doc)

    # Clear all tables to simulate fresh SQLite initialization
    for model in (Collaboration, Campaign, BrandProduct, BrandProfile, LinkedInContact, AutopilotSetting, AutopilotLog, AutomationRule, User):
        db.query(model).delete()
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

    monkeypatch.setattr(mongo, "get_mongo_db", lambda: _FakeDB(docs_by_table))
    restored = mongo.hydrate_from_mongo(session_factory)
    assert restored == 10

    check_db = session_factory()
    assert check_db.query(BrandProfile).filter_by(brand_name="Aura").count() == 1
    assert check_db.query(BrandProduct).filter_by(name="Serum").count() == 1
    assert check_db.query(Campaign).filter_by(title="Launch").count() == 1
    restored_collab = check_db.query(Collaboration).one()
    assert restored_collab.campaign_id == camp.id and restored_collab.creator_user_id == creator.id
    assert check_db.query(LinkedInContact).filter_by(name="Nykaa").count() == 1
    assert check_db.query(AutopilotSetting).filter_by(platform="youtube").count() == 1
    assert check_db.query(AutopilotLog).filter_by(action="upload_reminder").count() == 1
    assert check_db.query(AutomationRule).filter_by(name="Test Rule").count() == 1
    check_db.close()
