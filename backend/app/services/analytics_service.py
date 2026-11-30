"""YouTube analytics, content analyzer data fetching, and regional popular charts.
Uses only the existing youtube.readonly connection (no new scopes, no scraping)."""
from sqlalchemy.orm import Session

from ..config import settings
from ..integrations.base import PlatformError
from ..integrations.registry import ADAPTERS
from ..integrations.youtube import _num
from ..models.user import User
from ..services import connection_service

FALLBACK_REGIONS = [
    {"code": "AU", "name": "Australia"},
    {"code": "BR", "name": "Brazil"},
    {"code": "CA", "name": "Canada"},
    {"code": "DE", "name": "Germany"},
    {"code": "ES", "name": "Spain"},
    {"code": "FR", "name": "France"},
    {"code": "GB", "name": "United Kingdom"},
    {"code": "IN", "name": "India"},
    {"code": "JP", "name": "Japan"},
    {"code": "KR", "name": "South Korea"},
    {"code": "MX", "name": "Mexico"},
    {"code": "US", "name": "United States"},
]


def _youtube_client(db: Session, user: User):
    adapter = ADAPTERS.get("youtube")
    connection = connection_service.get_connection(db, user, "youtube") if adapter else None
    if not adapter or not connection:
        return None, None
    if not adapter.configured():
        raise PlatformError("YouTube is not set up on the server yet.")
    token = connection_service.usable_token(db, connection, adapter)
    return adapter, {"Authorization": f"Bearer {token}"}


def _video_row(video: dict) -> dict:
    snippet = video.get("snippet", {})
    stats = video.get("statistics", {})
    return {
        "id": video.get("id"),
        "title": snippet.get("title") or "Untitled video",
        "description": (snippet.get("description") or "")[:400],
        "tags": list(snippet.get("tags") or [])[:15],
        "published_at": snippet.get("publishedAt"),
        "channel_title": snippet.get("channelTitle"),
        "views": _num(stats.get("viewCount")),
        "likes": _num(stats.get("likeCount")),
        "comments": _num(stats.get("commentCount")),
        "thumbnail": (snippet.get("thumbnails", {}).get("medium") or {}).get("url"),
    }


def fetch_channel_analytics(db: Session, user: User) -> dict:
    adapter, headers = _youtube_client(db, user)
    if not adapter:
        return {
            "connected": False,
            "channel": None,
            "videos": [],
            "trend_region": user.trend_region,
        }

    base = f"{settings.google_api_base}/youtube/v3"
    data = adapter._request(
        "GET",
        f"{base}/channels",
        "Reading your channel",
        headers=headers,
        params={"part": "snippet,statistics,contentDetails", "mine": "true"},
    )
    items = data.get("items") or []
    if not items:
        raise PlatformError("This Google account has no YouTube channel.", "no_channel")

    channel = items[0]
    stats = channel.get("statistics", {})
    channel_info = {
        "id": channel.get("id"),
        "title": channel.get("snippet", {}).get("title") or "YouTube channel",
        "subscribers": None if stats.get("hiddenSubscriberCount") else _num(stats.get("subscriberCount")),
        "views": _num(stats.get("viewCount")),
        "videos": _num(stats.get("videoCount")),
    }

    videos: list[dict] = []
    uploads = channel.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
    if uploads:
        playlist = adapter._request(
            "GET",
            f"{base}/playlistItems",
            "Reading your recent videos",
            headers=headers,
            params={"part": "contentDetails", "playlistId": uploads, "maxResults": 12},
        )
        ids = [item["contentDetails"]["videoId"] for item in playlist.get("items", []) if item.get("contentDetails", {}).get("videoId")]
        if ids:
            details = adapter._request(
                "GET",
                f"{base}/videos",
                "Reading video statistics",
                headers=headers,
                params={"part": "snippet,statistics", "id": ",".join(ids)},
            )
            videos = [_video_row(v) for v in details.get("items", [])]

    return {
        "connected": True,
        "channel": channel_info,
        "videos": videos,
        "trend_region": user.trend_region,
    }


def fetch_regions(db: Session, user: User) -> list[dict]:
    try:
        adapter, headers = _youtube_client(db, user)
        if not adapter:
            return FALLBACK_REGIONS
        data = adapter._request(
            "GET",
            f"{settings.google_api_base}/youtube/v3/i18nRegions",
            "Reading supported YouTube regions",
            headers=headers,
            params={"part": "snippet", "hl": "en_US"},
        )
        regions = [
            {"code": item["snippet"]["gl"], "name": item["snippet"]["name"]}
            for item in data.get("items", [])
            if item.get("snippet", {}).get("gl") and item.get("snippet", {}).get("name")
        ]
        if regions:
            return sorted(regions, key=lambda r: r["name"])
    except PlatformError:
        pass
    return FALLBACK_REGIONS


def fetch_regional_trends(db: Session, user: User) -> dict:
    region = user.trend_region
    base_payload = {
        "connected": False,
        "region": region,
        "chart_label": "General YouTube chart for the selected region (not niche-specific).",
        "other_platforms_note": "Instagram and TikTok trending audio: No official API is available.",
        "general": [],
        "music": [],
        "music_supported": False,
        "music_note": "",
    }
    if not region:
        base_payload["note"] = "Choose and save a region to load YouTube most-popular videos."
        return base_payload

    adapter, headers = _youtube_client(db, user)
    if not adapter:
        base_payload["note"] = "Connect YouTube to load regional popular charts."
        return base_payload

    base_payload["connected"] = True
    base = f"{settings.google_api_base}/youtube/v3"

    general_data = adapter._request(
        "GET",
        f"{base}/videos",
        "Reading YouTube popular videos",
        headers=headers,
        params={"part": "snippet,statistics", "chart": "mostPopular", "regionCode": region, "maxResults": 10},
    )
    base_payload["general"] = [_video_row(v) for v in general_data.get("items", [])]

    music_cat_id = None
    try:
        cats = adapter._request(
            "GET",
            f"{base}/videoCategories",
            "Reading YouTube video categories",
            headers=headers,
            params={"part": "snippet", "regionCode": region},
        )
        for item in cats.get("items", []):
            snippet = item.get("snippet", {})
            if (snippet.get("title") or "").strip().lower() == "music" and snippet.get("assignable", True):
                music_cat_id = item.get("id")
                break
    except PlatformError:
        music_cat_id = None

    if music_cat_id:
        try:
            music_data = adapter._request(
                "GET",
                f"{base}/videos",
                "Reading YouTube popular music videos",
                headers=headers,
                params={
                    "part": "snippet,statistics",
                    "chart": "mostPopular",
                    "regionCode": region,
                    "videoCategoryId": music_cat_id,
                    "maxResults": 10,
                },
            )
            music_items = [_video_row(v) for v in music_data.get("items", [])]
            base_payload["music"] = music_items
            base_payload["music_supported"] = len(music_items) > 0
            base_payload["music_note"] = (
                f"YouTube Music category chart (category ID {music_cat_id}, region: {region})."
                if music_items
                else f"Music category chart returned no items for region {region}."
            )
        except PlatformError:
            base_payload["music_supported"] = False
            base_payload["music_note"] = f"Music category chart is not available for region {region}."
    else:
        base_payload["music_supported"] = False
        base_payload["music_note"] = f"Music category is not available for region {region}."

    base_payload["note"] = f"General YouTube most-popular chart (region: {region})."
    return base_payload
