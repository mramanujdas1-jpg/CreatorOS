"""Trend signal helper using the user's connected YouTube channel (no unofficial scrapers).
Returns an honest note explaining the exact source & region, or why trend data is unavailable."""
from sqlalchemy.orm import Session

from ..config import settings
from ..integrations.base import PlatformError
from ..integrations.registry import ADAPTERS
from ..models.user import User
from ..services import connection_service


def fetch_youtube_trends(db: Session, user: User, *, region_code: str = "US") -> tuple[list[str], str]:
    adapter = ADAPTERS.get("youtube")
    connection = connection_service.get_connection(db, user, "youtube") if adapter else None
    if not adapter or not connection or not adapter.configured():
        return [], "Trend data unavailable (connect YouTube to include channel & popular video signals)."

    try:
        token = connection_service.usable_token(db, connection, adapter)
        headers = {"Authorization": f"Bearer {token}"}
        data = adapter._request(
            "GET",
            f"{settings.google_api_base}/youtube/v3/videos",
            "Reading YouTube popular videos",
            params={"part": "snippet", "chart": "mostPopular", "regionCode": region_code, "maxResults": 5},
            headers=headers,
        )
        titles = [item["snippet"]["title"] for item in data.get("items", []) if item.get("snippet", {}).get("title")]
        if not titles:
            return [], f"Trend data unavailable (no YouTube popular videos returned for region {region_code})."
        return titles[:5], f"YouTube popular videos (region: {region_code})"
    except (PlatformError, Exception):
        return [], f"Trend data unavailable (YouTube API could not be reached for region {region_code})."
