"""Settings read from environment variables (or the .env file in the project root). No secrets live in code.
Sign-in is handled by Clerk. The backend only needs Clerk's PUBLIC publishable key to know where to find Clerk's public keys."""
import base64
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def _clean_env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip().strip('"').strip("'")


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
    api_public_url: str            # how the internet (and Google or Meta) reaches this API; used for redirect addresses
    token_encryption_key: str      # encrypts social tokens in the database
    google_client_id: str
    google_client_secret: str
    google_auth_url: str           # the next four are Google's real addresses; only tests change them
    google_token_url: str
    google_revoke_url: str
    google_api_base: str
    instagram_app_id: str
    instagram_app_secret: str
    instagram_login_config_id: str
    facebook_app_id: str
    facebook_app_secret: str
    facebook_api_version: str
    tiktok_client_key: str
    tiktok_client_secret: str
    linkedin_client_id: str
    linkedin_client_secret: str
    gemini_api_key: str
    gemini_model: str
    gemini_api_base: str
    hey_os_groq_api_key: str
    google_cloud_project_id: str
    google_cloud_location: str
    google_cloud_service_account_json: str
    mongodb_url: str
    mongodb_database: str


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
        api_public_url=os.getenv("API_PUBLIC_URL", "http://localhost:8000").rstrip("/"),
        token_encryption_key=_clean_env("TOKEN_ENCRYPTION_KEY"),
        google_client_id=_clean_env("GOOGLE_CLIENT_ID"),
        google_client_secret=_clean_env("GOOGLE_CLIENT_SECRET"),
        google_auth_url=os.getenv("GOOGLE_AUTH_URL", "https://accounts.google.com/o/oauth2/v2/auth"),
        google_token_url=os.getenv("GOOGLE_TOKEN_URL", "https://oauth2.googleapis.com/token"),
        google_revoke_url=os.getenv("GOOGLE_REVOKE_URL", "https://oauth2.googleapis.com/revoke"),
        google_api_base=os.getenv("GOOGLE_API_BASE", "https://www.googleapis.com").rstrip("/"),
        instagram_app_id=_clean_env("INSTAGRAM_APP_ID"),
        instagram_app_secret=_clean_env("INSTAGRAM_APP_SECRET"),
        instagram_login_config_id=_clean_env("INSTAGRAM_LOGIN_CONFIG_ID"),
        facebook_app_id=_clean_env("FACEBOOK_APP_ID"),
        facebook_app_secret=_clean_env("FACEBOOK_APP_SECRET"),
        facebook_api_version=os.getenv("FACEBOOK_API_VERSION", "v26.0"),
        tiktok_client_key=_clean_env("TIKTOK_CLIENT_KEY"),
        tiktok_client_secret=_clean_env("TIKTOK_CLIENT_SECRET"),
        linkedin_client_id=_clean_env("LINKEDIN_CLIENT_ID"),
        linkedin_client_secret=_clean_env("LINKEDIN_CLIENT_SECRET"),
        gemini_api_key=_clean_env("GEMINI_API_KEY"),
        gemini_model=_clean_env("GEMINI_MODEL", "gemini-2.5-flash-lite") or "gemini-2.5-flash-lite",
        gemini_api_base=os.getenv("GEMINI_API_BASE", "https://generativelanguage.googleapis.com").rstrip("/"),
        hey_os_groq_api_key=_clean_env("HEY_OS_GROQ_API_KEY"),
        google_cloud_project_id=_clean_env("GOOGLE_CLOUD_PROJECT_ID"),
        google_cloud_location=_clean_env("GOOGLE_CLOUD_LOCATION", "us-central1") or "us-central1",
        google_cloud_service_account_json=_clean_env("GOOGLE_CLOUD_SERVICE_ACCOUNT_JSON"),
        mongodb_url=(_clean_env("MONGODB_URL") or _clean_env("MONGODB_URI")),
        mongodb_database=_clean_env("MONGODB_DATABASE", "creatoros") or "creatoros",
    )


settings = load_settings()
