from conftest import auth


def _onboard(client, mint, sub="user_1", role="seller", name="Test User"):
    headers = auth(mint(sub))
    res = client.post("/api/me/onboard", json={"name": name, "role": role}, headers=headers)
    assert res.status_code in (201, 409)
    return headers


def test_brand_profile_and_creator_discovery(client, mint):
    headers = _onboard(client, mint, sub="seller_1", role="seller", name="Aura Brand")

    put_res = client.put(
        "/api/brand/profile",
        json={
            "brand_name": "Aura Skincare",
            "business_type": "skincare",
            "description": "Small-batch skincare for everyday routines.",
            "target_audience": "Gen-Z",
            "goals": "Introduce the new moisturizer line.",
            "budget": "$5,000",
        },
        headers=headers,
    )
    assert put_res.status_code == 200
    body = put_res.json()
    assert body["brand_name"] == "Aura Skincare"
    assert body["playbook"]["label"] == "Skincare & Beauty"
    assert len(body["playbook"]["recommended_formats"]) >= 1

    creator_headers = _onboard(client, mint, sub="opted_in_creator", role="creator", name="Opted In Creator")
    creator_profile = client.put(
        "/api/brand/creator-profile",
        json={
            "open_to_deals": True,
            "niche": "skincare",
            "bio": "Creates skincare education videos.",
            "self_reported_followers": 1_100_000,
            "self_reported_avg_views": 120_000,
        },
        headers=creator_headers,
    )
    assert creator_profile.status_code == 200

    creators_res = client.get(
        "/api/brand/creators?min_followers=1000000&min_views=100000&niche=skincare",
        headers=headers,
    )
    assert creators_res.status_code == 200
    creators = creators_res.json()
    assert len(creators) >= 1
    assert all(c["followers"] >= 1000000 and c["avg_views"] >= 100000 for c in creators)

    camp = client.post(
        "/api/brand/campaigns",
        json={"title": "Glow Launch", "min_followers": 1000000, "min_avg_views": 100000},
        headers=headers,
    )
    assert camp.status_code == 201
    collab = client.post(
        "/api/brand/collaborations",
        json={
            "creator_user_id": creators[0]["creator_user_id"],
            "creator_key": creators[0]["creator_key"],
            "creator_name": creators[0]["name"],
            "creator_followers": 999999999,
            "creator_avg_views": 999999999,
            "creator_name": "Forged creator name",
                "campaign_id": camp.json()["id"],
            "offer_amount": "$1,500",
        },
        headers=headers,
    )
    assert collab.status_code == 201
    assert collab.json()["status"] == "invited"
    assert collab.json()["creator_followers"] == 1_100_000
    assert collab.json()["creator_avg_views"] == 120_000
    assert collab.json()["creator_name"] == "Opted In Creator"
    assert collab.json()["creator_metrics_status"] == "Unverified"

    discovery = client.get("/api/brand/campaigns/discover", headers=creator_headers)
    assert discovery.status_code == 200
    campaign_view = next(item for item in discovery.json() if item["id"] == camp.json()["id"])
    assert campaign_view["application_status"] == "invited"
    application = client.post(f"/api/brand/campaigns/{camp.json()['id']}/apply", json={"message": "Interested"}, headers=creator_headers)
    assert application.status_code == 409


def test_campaign_application_lifecycle_and_tenant_isolation(client, mint):
    seller = _onboard(client, mint, sub="campaign_owner", role="seller", name="Campaign Owner")
    other_seller = _onboard(client, mint, sub="campaign_other_owner", role="seller", name="Other Owner")
    creator = _onboard(client, mint, sub="campaign_applicant", role="creator", name="Applicant")
    for headers, title in ((seller, "Campaign Brand"), (other_seller, "Other Brand")):
        assert client.put("/api/brand/profile", headers=headers, json={
            "brand_name": title, "business_type": "fashion", "description": "Brand description",
            "target_audience": "Creators", "goals": "Launch", "budget": "$1,000",
        }).status_code == 200
    campaign = client.post("/api/brand/campaigns", headers=seller, json={
        "title": "Creator Launch", "min_followers": 100, "min_avg_views": 50,
    })
    assert campaign.status_code == 201
    campaign_id = campaign.json()["id"]
    denied = client.post(f"/api/brand/campaigns/{campaign_id}/apply", headers=creator, json={})
    assert denied.status_code == 403
    assert client.put("/api/brand/creator-profile", headers=creator, json={
        "open_to_deals": True, "self_reported_followers": 200, "self_reported_avg_views": 80,
    }).status_code == 200
    creator_id = client.get("/api/me", headers=creator).json()["id"]
    foreign_campaign_invite = client.post("/api/brand/collaborations", headers=other_seller, json={
        "creator_user_id": creator_id, "creator_key": f"user:{creator_id}", "creator_name": "spoof",
        "campaign_id": campaign_id,
    })
    assert foreign_campaign_invite.status_code == 404

    campaigns = client.get("/api/brand/campaigns/discover", headers=creator)
    assert campaigns.status_code == 200
    assert any(row["id"] == campaign_id and row["brand_name"] == "Campaign Brand" for row in campaigns.json())
    applied = client.post(f"/api/brand/campaigns/{campaign_id}/apply", headers=creator, json={"message": "Ready to collaborate"})
    assert applied.status_code == 201
    collab_id = applied.json()["id"]
    assert applied.json()["status"] == "applied"
    seller_view = client.get("/api/brand/collaborations", headers=seller)
    saved_application = next(row for row in seller_view.json() if row["id"] == collab_id)
    assert saved_application["creator_metrics_status"] == "Unverified"
    assert client.post(f"/api/brand/campaigns/{campaign_id}/apply", headers=creator, json={}).status_code == 409
    assert any(note["kind"] == "collaboration_application" for note in client.get("/api/notifications", headers=seller).json())
    assert client.patch(f"/api/brand/collaborations/{collab_id}", headers=other_seller, json={"status": "accepted"}).status_code == 403
    assert client.patch(f"/api/brand/collaborations/{collab_id}", headers=seller, json={"status": "accepted"}).status_code == 200
    assert client.patch(f"/api/brand/collaborations/{collab_id}", headers=creator, json={"status": "withdrawn"}).status_code == 409

    other_campaign = client.post("/api/brand/campaigns", headers=seller, json={"title": "Second Launch", "min_followers": 0, "min_avg_views": 0})
    second_app = client.post(f"/api/brand/campaigns/{other_campaign.json()['id']}/apply", headers=creator, json={})
    assert second_app.status_code == 201
    assert client.patch(f"/api/brand/collaborations/{second_app.json()['id']}", headers=creator, json={"status": "withdrawn"}).status_code == 200
    assert client.patch(f"/api/brand/collaborations/{second_app.json()['id']}", headers=seller, json={"status": "accepted"}).status_code == 409
    reapplication = client.post(f"/api/brand/campaigns/{other_campaign.json()['id']}/apply", headers=creator, json={"message": "Updated application"})
    assert reapplication.status_code == 201


def test_automation_rules_and_ai_chat(client, mint):
    headers = _onboard(client, mint, sub="creator_1", role="creator", name="Creator One")

    rule_res = client.post(
        "/api/automation/rules",
        json={
            "platform": "instagram",
            "rule_type": "comment_reply",
            "name": "Auto-reply Reel comments",
            "trigger_keywords": "price, link",
            "reply_template": "Sent you the link!",
            "ai_smart_reply": True,
        },
        headers=headers,
    )
    assert rule_res.status_code == 201
    rule_id = rule_res.json()["id"]

    # LinkedIn should not be allowed in social comment/reel automation
    li_res = client.post(
        "/api/automation/rules",
        json={"platform": "linkedin", "rule_type": "comment_reply", "name": "Bad"},
        headers=headers,
    )
    assert li_res.status_code == 422

    patch_res = client.patch(f"/api/automation/rules/{rule_id}", json={"enabled": False}, headers=headers)
    assert patch_res.status_code == 200
    assert patch_res.json()["enabled"] is False

    chat_res = client.post(
        "/api/ai/chat",
        json={"message": "How do I auto-edit a trending reel?", "context_page": "video-editor"},
        headers=headers,
    )
    assert chat_res.status_code == 200
    assert len(chat_res.json()["reply"]) > 10
