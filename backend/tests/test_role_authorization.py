from pathlib import Path
import re

from conftest import auth


def _onboard(client, mint, sub: str, role: str, name: str):
    headers = auth(mint(sub))
    res = client.post("/api/me/onboard", json={"name": name, "role": role}, headers=headers)
    assert res.status_code in (201, 409)
    return headers


def test_creator_only_routes_return_403_for_seller(client, mint):
    seller_headers = _onboard(client, mint, sub="seller_role_test", role="seller", name="Seller Co")

    creator_only_calls = [
        ("GET", "/api/automation/plans"),
        ("POST", "/api/automation/plans"),
        ("GET", "/api/drafts"),
        ("GET", "/api/automation/rules"),
        ("GET", "/api/connections"),
        ("POST", "/api/connections/youtube/start"),
        ("DELETE", "/api/connections/youtube"),
        ("GET", "/api/connections/youtube/overview"),
        ("GET", "/api/media"),
        ("GET", "/api/video/status"),
        ("GET", "/api/video/jobs"),
        ("GET", "/api/video/projects"),
        ("GET", "/api/analytics/overview"),
        ("GET", "/api/analytics/regions"),
        ("GET", "/api/analytics/trends"),
        ("POST", "/api/analytics/content-analyzer"),
        ("POST", "/api/ai/generate"),
    ]
    for method, path in creator_only_calls:
        res = client.request(method, path, headers=seller_headers, json={})
        assert res.status_code == 403, f"Expected 403 for seller on {method} {path}, got {res.status_code}"


def test_seller_only_routes_return_403_for_creator(client, mint):
    creator_headers = _onboard(client, mint, sub="creator_role_test", role="creator", name="Creator One")

    seller_only_calls = [
        ("GET", "/api/brand/profile"),
        ("PUT", "/api/brand/profile"),
        ("GET", "/api/brand/products"),
        ("POST", "/api/brand/products"),
        ("GET", "/api/brand/campaigns"),
        ("POST", "/api/brand/campaigns"),
        ("GET", "/api/brand/creators"),
        ("POST", "/api/brand/collaborations"),
    ]
    for method, path in seller_only_calls:
        res = client.request(method, path, headers=creator_headers, json={})
        assert res.status_code == 403, f"Expected 403 for creator on {method} {path}, got {res.status_code}"

    # Shared account endpoint still works for both
    assert client.get("/api/me", headers=creator_headers).status_code == 200


def test_role_navigation_is_separated():
    nav_js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "navigation.js").read_text(encoding="utf-8")
    seller_block = re.search(r"seller:\s*\[(.*?)\]", nav_js, re.DOTALL)
    assert seller_block is not None
    seller_text = seller_block.group(1)
    for forbidden in ("media-library", "automation", "social-accounts", "content-studio", "video-editor", "analytics"):
        assert forbidden not in seller_text, f"Seller nav should not include {forbidden}"
    assert "seller-dashboard.html" in seller_text
    assert "campaigns.html" in seller_text
    assert "collaborations.html" in seller_text


def test_collaboration_ownership_and_access_control(client, mint, session_factory):
    from app.models.brand import Collaboration

    seller_a = _onboard(client, mint, sub="seller_collab_a", role="seller", name="Seller A")
    seller_b = _onboard(client, mint, sub="seller_collab_b", role="seller", name="Seller B")
    creator_a = _onboard(client, mint, sub="creator_collab_a", role="creator", name="Creator A")
    creator_b = _onboard(client, mint, sub="creator_collab_b", role="creator", name="Creator B")

    for creator_headers in (creator_a, creator_b):
        assert client.put("/api/brand/creator-profile", json={"open_to_deals": True, "niche": "tech"}, headers=creator_headers).status_code == 200

    creator_a_id = client.get("/api/me", headers=creator_a).json()["id"]
    creator_b_id = client.get("/api/me", headers=creator_b).json()["id"]
    seller_a_id = client.get("/api/me", headers=seller_a).json()["id"]

    completed_profile = client.put(
        "/api/brand/profile",
        json={
            "brand_name": "Seller A Brand",
            "business_type": "ecommerce",
            "description": "A seller account used to test collaboration ownership.",
            "target_audience": "Online shoppers",
            "goals": "Test creator collaboration access.",
            "budget": "$1,000",
        },
        headers=seller_a,
    )
    assert completed_profile.status_code == 200

    # Unmapped creator without creator_user_id is rejected
    bad_create = client.post(
        "/api/brand/collaborations",
        json={"creator_key": "aarav-tech-1m", "creator_name": "Aarav", "offer_amount": "$500"},
        headers=seller_a,
    )
    assert bad_create.status_code == 400

    # Target user must be a creator (not a seller)
    wrong_role = client.post(
        "/api/brand/collaborations",
        json={"creator_user_id": seller_a_id, "creator_key": "s", "creator_name": "Seller A"},
        headers=seller_a,
    )
    assert wrong_role.status_code == 400

    # Seller A creates collaborations for Creator A and Creator B
    res_a = client.post(
        "/api/brand/collaborations",
        json={"creator_user_id": creator_a_id, "creator_key": "ca", "creator_name": "Creator A", "offer_amount": "$500"},
        headers=seller_a,
    )
    assert res_a.status_code == 201
    cid_a = res_a.json()["id"]
    assert res_a.json()["creator_followers"] is None
    assert res_a.json()["creator_avg_views"] is None
    assert res_a.json()["creator_metrics_status"] == "Not available"

    res_b = client.post(
        "/api/brand/collaborations",
        json={"creator_user_id": creator_b_id, "creator_key": "cb", "creator_name": "Creator B", "offer_amount": "$700"},
        headers=seller_a,
    )
    assert res_b.status_code == 201
    cid_b = res_b.json()["id"]

    # Insert legacy row with NULL creator_user_id
    db = session_factory()
    legacy = Collaboration(seller_user_id=seller_a_id, creator_user_id=None, creator_key="legacy", creator_name="Legacy")
    db.add(legacy)
    db.commit()
    legacy_id = legacy.id
    db.close()

    # 1 & 5: Creator A sees only their own collaboration (not B's, not NULL legacy)
    list_ca = client.get("/api/brand/collaborations", headers=creator_a)
    assert list_ca.status_code == 200
    ca_ids = [item["id"] for item in list_ca.json()]
    assert cid_a in ca_ids
    assert cid_b not in ca_ids
    assert legacy_id not in ca_ids

    # 6: Seller A sees their own collaborations; 4: Seller B sees none of Seller A's
    list_sa = client.get("/api/brand/collaborations", headers=seller_a)
    assert list_sa.status_code == 200 and cid_a in [i["id"] for i in list_sa.json()]
    list_sb = client.get("/api/brand/collaborations", headers=seller_b)
    assert list_sb.status_code == 200 and all(i["id"] not in (cid_a, cid_b) for i in list_sb.json())

    # 3: Creator A cannot update Creator B's collaboration or NULL legacy collaboration
    assert client.patch(f"/api/brand/collaborations/{cid_b}", json={"status": "accepted"}, headers=creator_a).status_code == 403
    assert client.patch(f"/api/brand/collaborations/{legacy_id}", json={"status": "accepted"}, headers=creator_a).status_code == 403

    # 5: Creator A can update their own collaboration
    assert client.patch(f"/api/brand/collaborations/{cid_a}", json={"status": "accepted"}, headers=creator_a).status_code == 200
    assert any(item["kind"] == "collaboration_invite" for item in client.get("/api/notifications", headers=creator_a).json())
    assert any(item["kind"] == "collaboration_response" for item in client.get("/api/notifications", headers=seller_a).json())
    # A participant can only perform the transition assigned to their role.
    assert client.patch(f"/api/brand/collaborations/{cid_a}", json={"status": "completed"}, headers=creator_a).status_code == 409
    assert client.patch(f"/api/brand/collaborations/{cid_a}", json={"status": "completed"}, headers=seller_a).status_code == 200
    assert any(item["kind"] == "collaboration_completed" for item in client.get("/api/notifications", headers=creator_a).json())
    assert client.patch(f"/api/brand/collaborations/{cid_a}", json={"status": "declined"}, headers=seller_a).status_code == 409

    # 4: Seller B cannot update Seller A's collaboration; 8: Nonexistent returns 404, unauthenticated returns 401
    assert client.patch(f"/api/brand/collaborations/{cid_a}", json={"status": "declined"}, headers=seller_b).status_code == 403
    assert client.patch("/api/brand/collaborations/999999", json={"status": "declined"}, headers=seller_a).status_code == 404
    assert client.get("/api/brand/collaborations").status_code == 401


def test_seller_can_read_only_their_own_collaboration_notifications(client, mint):
    seller = _onboard(client, mint, sub="seller_notif_owner", role="seller", name="Seller")
    other = _onboard(client, mint, sub="seller_notif_other", role="seller", name="Other Seller")
    assert client.get("/api/notifications", headers=seller).status_code == 200
    assert client.get("/api/notifications", headers=other).json() == []
    assert client.post("/api/notifications/read-all", headers=seller).status_code == 204
