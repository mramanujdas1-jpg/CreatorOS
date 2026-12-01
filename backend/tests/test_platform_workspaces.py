from pathlib import Path

from conftest import auth


def _onboard(client, mint, sub: str, role: str, name: str):
    headers = auth(mint(sub))
    res = client.post("/api/me/onboard", json={"name": name, "role": role}, headers=headers)
    assert res.status_code in (201, 409)
    return headers


def test_linkedin_manual_contacts_role_and_ownership(client, mint):
    creator_a = _onboard(client, mint, sub="li_ca", role="creator", name="Creator A")
    creator_b = _onboard(client, mint, sub="li_cb", role="creator", name="Creator B")
    seller = _onboard(client, mint, sub="li_s", role="seller", name="Seller")

    # Seller gets 403
    assert client.get("/api/connections/linkedin/contacts", headers=seller).status_code == 403
    assert client.post(
        "/api/connections/linkedin/contacts",
        json={"kind": "contact", "name": "Jane"},
        headers=seller,
    ).status_code == 403

    # Whitespace name rejected
    assert client.post(
        "/api/connections/linkedin/contacts",
        json={"kind": "brand", "name": "   "},
        headers=creator_a,
    ).status_code == 422

    # Creator A creates a contact
    created = client.post(
        "/api/connections/linkedin/contacts",
        json={"kind": "brand", "name": "Nykaa", "organization": "Partnerships", "status": "Pitched"},
        headers=creator_a,
    )
    assert created.status_code == 201
    cid = created.json()["id"]

    # Creator B cannot see or delete Creator A's contact
    assert all(item["id"] != cid for item in client.get("/api/connections/linkedin/contacts", headers=creator_b).json())
    assert client.delete(f"/api/connections/linkedin/contacts/{cid}", headers=creator_b).status_code == 404

    # Creator A can delete their own contact
    assert client.delete(f"/api/connections/linkedin/contacts/{cid}", headers=creator_a).status_code == 204


def test_social_accounts_has_no_localstorage_or_fake_preview():
    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "social-accounts.js").read_text(encoding="utf-8")
    assert "localStorage" not in js
    assert "Not implemented in this phase" in js
