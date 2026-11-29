"""Settings read from environment variables (or the .env file in the project root). No secrets live in code.
Sign-in is handled by Clerk. The backend only needs Clerk's PUBLIC publishable key to know where to find Clerk's public keys."""
import base64
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def _clerk_domain(publishable_key: str) -> str:
    """A Clerk publishable key looks like pk_test_<base64 of 'your-domain.clerk.accounts.dev$'>."""
    try:
        raw = publishable_key.split("_", 2)[2]
        return base64.b64decode(raw + "=" * (-len(raw) % 4)).decode().rstrip("$")
    except Exception:
        return ""


@dataclass(frozen=True)
class Settings:
    database_url: str
    frontend_origin: str
    clerk_publishable_key: str
    clerk_issuer: str      # tokens must be issued by this address
    clerk_jwks_url: str    # where Clerk's public keys are published
    scheduler_enabled: bool


def load_settings() -> Settings:
    key = os.getenv("CLERK_PUBLISHABLE_KEY", "")
    domain = _clerk_domain(key)
    return Settings(
        database_url=os.getenv("DATABASE_URL", "sqlite:///./creatoros.db"),
        frontend_origin=os.getenv("FRONTEND_ORIGIN", "http://localhost:5500"),
        clerk_publishable_key=key,
        clerk_issuer=os.getenv("CLERK_ISSUER", f"https://{domain}" if domain else ""),
        clerk_jwks_url=os.getenv("CLERK_JWKS_URL", f"https://{domain}/.well-known/jwks.json" if domain else ""),
        scheduler_enabled=os.getenv("SCHEDULER_ENABLED", "true").lower() == "true",
    )


settings = load_settings()
