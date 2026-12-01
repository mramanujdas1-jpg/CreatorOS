from conftest import auth


def _onboard(client, mint, sub: str, role: str, name: str):
    headers = auth(mint(sub))
    res = client.post("/api/me/onboard", json={"name": name, "role": role}, headers=headers)
    assert res.status_code in (201, 409)
    return headers


def test_seller_onboarding_profile_and_content_ideas(client, mint, monkeypatch):
    from app.services.gemini_service import gemini

    seller = _onboard(client, mint, sub="seller_pb", role="seller", name="Brand Owner")
    creator = _onboard(client, mint, sub="creator_pb", role="creator", name="Creator PB")

    # Initially not onboarded
    initial = client.get("/api/brand/profile", headers=seller)
    assert initial.status_code == 200
    assert initial.json()["onboarding_completed"] is False

    # Un-onboarded seller cannot perform seller business operations until brand onboarding is complete
    assert client.post("/api/brand/content-ideas", headers=seller).status_code == 403
    assert client.post("/api/brand/products", json={"name": "Serum"}, headers=seller).status_code == 403
    assert client.post("/api/brand/campaigns", json={"title": "Launch"}, headers=seller).status_code == 403
    assert client.get("/api/brand/creators", headers=seller).status_code == 403
    assert client.post(
        "/api/brand/collaborations",
        json={"creator_key": "c1", "creator_name": "C1"},
        headers=seller,
    ).status_code == 403

    # Invalid onboarding payloads must return 422 and must NOT mark profile completed
    assert client.put(
        "/api/brand/profile",
        json={"brand_name": "", "business_type": "skincare", "description": "Serum", "target_audience": "18-35", "goals": "Launch", "budget": "$2k"},
        headers=seller,
    ).status_code == 422
    assert client.put(
        "/api/brand/profile",
        json={"brand_name": "   ", "business_type": "skincare", "description": "Serum", "target_audience": "18-35", "goals": "Launch", "budget": "$2k"},
        headers=seller,
    ).status_code == 422
    assert client.put(
        "/api/brand/profile",
        json={"brand_name": "Aura Skincare", "business_type": "skincare"},
        headers=seller,
    ).status_code == 422
    assert client.get("/api/brand/profile", headers=seller).json()["onboarding_completed"] is False

    # Complete seller onboarding
    saved = client.put(
        "/api/brand/profile",
        json={
            "brand_name": "  Aura Skincare  ",
            "business_type": "skincare",
            "description": "Vitamin C Serum",
            "target_audience": "Young adults 18-35",
            "goals": "Product launch & Reels",
            "budget": "$2,000 / month",
        },
        headers=seller,
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["brand_name"] == "Aura Skincare"
    assert body["onboarding_completed"] is True
    assert body["goals"] == "Product launch & Reels"
    assert body["budget"] == "$2,000 / month"

    # Edit existing completed profile
    edited = client.put(
        "/api/brand/profile",
        json={
            "brand_name": "Aura Glow",
            "business_type": "fashion",
            "description": "Apparel & Skincare",
            "target_audience": "Gen-Z",
            "goals": "Brand awareness",
            "budget": "$5,000 / month",
        },
        headers=seller,
    )
    assert edited.status_code == 200
    assert edited.json()["brand_name"] == "Aura Glow"
    assert edited.json()["onboarding_completed"] is True

    # Creator gets 403 on seller content ideas
    assert client.post("/api/brand/content-ideas", headers=creator).status_code == 403

    # Mock Gemini and verify draft-only brand content ideas
    monkeypatch.setattr(
        gemini,
        "_call",
        lambda parts, json_mode=False: '{"summary": "Focus on morning routine Reels.", "ideas": [{"title": "AM Glow Routine", "format": "30s Reel", "platform": "Instagram", "hook": "3 steps to brighter skin", "brief": "Show serum application."}]}',
    )
    ideas_res = client.post("/api/brand/content-ideas", headers=seller)
    assert ideas_res.status_code == 200
    ideas_body = ideas_res.json()
    assert ideas_body["draft_only"] is True
    assert len(ideas_body["ideas"]) == 1
    assert ideas_body["ideas"][0]["title"] == "AM Glow Routine"
