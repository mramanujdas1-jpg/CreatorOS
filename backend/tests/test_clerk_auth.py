from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends

from app.main import app
from app.security.permissions import require_role
from conftest import auth


@app.get("/test/seller-only")
def _seller_only(user=Depends(require_role("seller"))):
    return {"ok": True}


def onboard(client, token, role="creator", name="Asha Verma"):
    return client.post("/api/me/onboard", json={"name": name, "role": role}, headers=auth(token))


def test_public_config_has_no_secrets(client):
    body = client.get("/api/config/public").json()
    assert set(body) == {"clerkPublishableKey"}


def test_missing_or_garbage_token_rejected(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers=auth("not-a-token")).status_code == 401


def test_valid_token_but_not_onboarded(client, mint):
    r = client.get("/api/me", headers=auth(mint()))
    assert r.status_code == 404 and r.json()["detail"] == "not_onboarded"


def test_onboarding_creates_user_once(client, mint):
    token = mint()
    r = onboard(client, token)
    assert r.status_code == 201 and r.json()["role"] == "creator"
    assert set(r.json()) == {"id", "name", "role"}  # no email, phone or token stored or returned
    assert client.get("/api/me", headers=auth(token)).json()["name"] == "Asha Verma"
    assert onboard(client, token, role="seller").status_code == 409  # role cannot be changed this way


def test_cannot_choose_admin_or_blank_name(client, mint):
    token = mint()
    assert onboard(client, token, role="admin").status_code == 422
    assert onboard(client, token, name="   ").status_code == 422


def test_bad_tokens_rejected(client, mint):
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert client.get("/api/me", headers=auth(mint(exp=1))).status_code == 401                       # expired
    assert client.get("/api/me", headers=auth(mint(iss="https://evil.example"))).status_code == 401  # wrong issuer
    assert client.get("/api/me", headers=auth(mint(azp="https://evil.example"))).status_code == 401  # wrong origin
    assert client.get("/api/me", headers=auth(mint(signing_key=other_key))).status_code == 401       # wrong signature
    assert client.get("/api/me", headers=auth(mint(sub=None))).status_code == 401                    # no subject


def test_role_protection(client, mint):
    creator, seller = mint(sub="user_c"), mint(sub="user_s")
    onboard(client, creator)
    onboard(client, seller, role="seller", name="Shop")
    assert client.get("/test/seller-only").status_code == 401
    assert client.get("/test/seller-only", headers=auth(creator)).status_code == 403
    assert client.get("/test/seller-only", headers=auth(seller)).status_code == 200
