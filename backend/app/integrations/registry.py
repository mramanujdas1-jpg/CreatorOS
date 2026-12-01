from .facebook import FacebookAdapter
from .instagram import InstagramAdapter
from .linkedin import LinkedInAdapter
from .tiktok import TikTokAdapter
from .youtube import YouTubeAdapter

ADAPTERS = {
    adapter.name: adapter
    for adapter in (YouTubeAdapter(), InstagramAdapter(), FacebookAdapter(), LinkedInAdapter(), TikTokAdapter())
}
