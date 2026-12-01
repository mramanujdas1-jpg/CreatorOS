import os
import time

# Settings are read when the app is imported, so these must be set first.
os.environ["CLERK_ISSUER"] = "https://test.clerk.accounts.dev"
os.environ["CLERK_JWKS_URL"] = "http://test.invalid/jwks.json"
os.environ["FRONTEND_ORIGIN"] = "http://localhost:5500"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["API_PUBLIC_URL"] = "http://localhost:8000"
os.environ["GOOGLE_CLIENT_ID"] = "test-google-id"
os.environ["GOOGLE_CLIENT_SECRET"] = "test-google-secret"
os.environ["INSTAGRAM_APP_ID"] = "test-ig-id"
os.environ["INSTAGRAM_APP_SECRET"] = "test-ig-secret"
os.environ["INSTAGRAM_LOGIN_CONFIG_ID"] = "test-ig-config-id"
os.environ["FACEBOOK_APP_ID"] = "test-fb-id"
os.environ["FACEBOOK_APP_SECRET"] = "test-fb-secret"
os.environ["LINKEDIN_CLIENT_ID"] = "test-li-id"
os.environ["LINKEDIN_CLIENT_SECRET"] = "test-li-secret"
os.environ["TIKTOK_CLIENT_KEY"] = "test-tiktok-key"
os.environ["TIKTOK_CLIENT_SECRET"] = "test-tiktok-secret"
from cryptography.fernet import Fernet as _Fernet  # noqa: E402
os.environ["TOKEN_ENCRYPTION_KEY"] = _Fernet.generate_key().decode()

import jwt  # noqa: E402
import pytest  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.database import Base, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.security import clerk  # noqa: E402


class _Key:
    def __init__(self, key):
        self.key = key


class _FakeJWKS:
    """Stands in for Clerk's key server so tests never touch the network."""
    def __init__(self, public_key):
        self.public_key = public_key

    def get_signing_key_from_jwt(self, token):
        return _Key(self.public_key)


@pytest.fixture(scope="session")
def private_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def mint(private_key, monkeypatch):
    monkeypatch.setattr(clerk, "_jwks", lambda: _FakeJWKS(private_key.public_key()))

    def make(sub="user_1", signing_key=None, **overrides):
        now = int(time.time())
        claims = {"sub": sub, "iss": "https://test.clerk.accounts.dev", "azp": "http://localhost:5500",
                  "iat": now, "nbf": now - 5, "exp": now + 300, **overrides}
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, signing_key or private_key, algorithm="RS256")
    return make


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def client(session_factory):
    def override():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def auth(token):
    return {"Authorization": f"Bearer {token}"}
