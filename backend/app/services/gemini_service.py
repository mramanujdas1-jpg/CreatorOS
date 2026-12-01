"""Google Gemini REST API client (free-tier compatible) for content drafting and photo tagging.
The API key stays strictly on the server and is sent via x-goog-api-key header, never in URLs or logs."""
import base64
import json
import threading
import time

import httpx

from ..config import settings

MAX_INLINE_IMAGE_BYTES = 15 * 1024 * 1024  # keeps base64 + prompt under Gemini's 20 MB inline limit
RATE_LIMIT_COUNT = 10
RATE_LIMIT_WINDOW_SECONDS = 60


class AIError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


class GeminiClient:
    def __init__(self) -> None:
        self.http = httpx.Client(timeout=20.0)
        self._sleep = time.sleep
        self._lock = threading.Lock()
        self._calls: dict[int, list[float]] = {}

    def reset_rate_limits(self) -> None:
        with self._lock:
            self._calls.clear()

    def check_rate_limit(self, user_id: int) -> None:
        now = time.monotonic()
        with self._lock:
            recent = [t for t in self._calls.get(user_id, []) if now - t < RATE_LIMIT_WINDOW_SECONDS]
            if len(recent) >= RATE_LIMIT_COUNT:
                self._calls[user_id] = recent
                raise AIError("Too many AI requests. Please wait a minute and try again.", 429)
            recent.append(now)
            self._calls[user_id] = recent

    def _call(self, parts: list[dict], *, json_mode: bool = False) -> str:
        if not settings.gemini_api_key:
            raise AIError("AI features are not set up on the server yet. Add GEMINI_API_KEY to .env.", 503)

        url = f"{settings.gemini_api_base}/v1beta/models/{settings.gemini_model}:generateContent"
        payload: dict = {"contents": [{"parts": parts}]}
        if json_mode:
            payload["generationConfig"] = {"responseMimeType": "application/json", "temperature": 0.7}

        headers = {"Content-Type": "application/json", "x-goog-api-key": settings.gemini_api_key}
        backoffs = (0.5, 1.5)
        last_error: AIError | None = None

        for attempt in range(len(backoffs) + 1):
            try:
                resp = self.http.post(url, headers=headers, json=payload)
            except httpx.TimeoutException:
                last_error = AIError("The AI service timed out. Please try again.", 504)
            except httpx.HTTPError:
                last_error = AIError("Could not reach the AI service. Please try again.", 502)
            else:
                if resp.status_code == 429:
                    last_error = AIError("Gemini free-tier quota limit reached. Please wait a moment and try again.", 429)
                elif resp.status_code in (500, 502, 503, 504):
                    last_error = AIError("The AI service is temporarily busy. Please try again.", 503)
                elif resp.status_code >= 400:
                    raise AIError("The AI request could not be completed. Check your input or API key.", 502)
                else:
                    data = resp.json()
                    try:
                        return data["candidates"][0]["content"]["parts"][0]["text"]
                    except (KeyError, IndexError, TypeError):
                        raise AIError("The AI service returned an unexpected response.", 502)

            if attempt < len(backoffs):
                self._sleep(backoffs[attempt])

        raise last_error or AIError("The AI service failed.", 502)

    def generate_draft(self, *, topic: str, platform: str, tone: str, language: str, audience: str) -> dict:
        prompt = (
            "You are a social media writing assistant for creators. "
            "Return valid JSON only with keys: title (string), hooks (array of 3 short strings), "
            "script (string), caption (string), hashtags (array of 5 to 8 strings without spaces). "
            f"Platform: {platform}. Tone: {tone}. Language: {language}. "
            f"Audience: {audience or 'general followers'}. "
            f"Topic: {topic}"
        )
        raw = self._call([{"text": prompt}], json_mode=True).strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.startswith("json"):
                raw = raw[4:].strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {
                "title": topic[:120],
                "hooks": [],
                "script": "",
                "caption": raw[:2000],
                "hashtags": [],
            }
        return {
            "title": str(parsed.get("title") or topic)[:150],
            "hooks": [str(h)[:180] for h in (parsed.get("hooks") or [])[:5]],
            "script": str(parsed.get("script") or "")[:3000],
            "caption": str(parsed.get("caption") or "")[:2000],
            "hashtags": [str(t).lstrip("#").strip()[:40] for t in (parsed.get("hashtags") or [])[:12] if str(t).strip()],
        }

    def generate_brand_content_ideas(
        self,
        *,
        brand_name: str,
        business_type: str,
        products: str,
        target_audience: str,
        goals: str,
    ) -> dict:
        prompt = (
            "You are a brand content strategist helping a product seller or business plan creator campaigns. "
            "Return valid JSON only with keys: "
            "summary (string, 1-2 sentences), "
            "ideas (array of 4 objects, each with keys: title (string), format (string, e.g. '30s Reel' or 'YouTube Demo'), "
            "platform (string, e.g. 'Instagram' or 'YouTube'), hook (string), brief (string)). "
            f"Brand: {brand_name}. Business type: {business_type}. "
            f"Products/Services: {products or 'general products'}. "
            f"Target audience: {target_audience or 'general consumers'}. "
            f"Goals: {goals or 'brand awareness and sales'}."
        )
        raw = self._call([{"text": prompt}], json_mode=True).strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.startswith("json"):
                raw = raw[4:].strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {"summary": raw[:300], "ideas": []}
        ideas = []
        for item in (parsed.get("ideas") or [])[:5]:
            if isinstance(item, dict):
                ideas.append({
                    "title": str(item.get("title") or "")[:140],
                    "format": str(item.get("format") or "")[:60],
                    "platform": str(item.get("platform") or "")[:40],
                    "hook": str(item.get("hook") or "")[:200],
                    "brief": str(item.get("brief") or "")[:400],
                })
        return {
            "summary": str(parsed.get("summary") or "")[:400],
            "ideas": ideas,
        }

    def suggest_tags(self, *, image_bytes: bytes, mime_type: str) -> list[str]:
        if len(image_bytes) > MAX_INLINE_IMAGE_BYTES:
            raise AIError("This photo is too large for AI tagging (max 15 MB).", 413)
        encoded = base64.b64encode(image_bytes).decode("ascii")
        prompt = (
            "List 5 to 8 short, lowercase, comma-separated descriptive tags for this photo "
            "(subjects, setting, mood, style). Return only the comma-separated tags."
        )
        raw = self._call([
            {"inline_data": {"mime_type": mime_type, "data": encoded}},
            {"text": prompt},
        ])
        seen: list[str] = []
        for part in raw.replace("\n", ",").split(","):
            tag = part.strip().strip("#.\"'").lower()[:30]
            if tag and tag not in seen:
                seen.append(tag)
        return seen[:12]

    def analyze_channel_content(self, *, channel_title: str, videos: list[dict]) -> dict:
        """Analyze recent YouTube videos (metadata + stats only) and return niche, top performers, patterns, and topic ideas."""
        compact = [
            {
                "title": str(v.get("title") or "")[:120],
                "description": str(v.get("description") or "")[:280],
                "tags": (v.get("tags") or [])[:10],
                "views": v.get("views"),
                "likes": v.get("likes"),
                "comments": v.get("comments"),
                "published_at": v.get("published_at"),
            }
            for v in videos[:15]
        ]
        prompt = (
            "You are a YouTube channel strategist. Based ONLY on the following public video metadata and statistics, "
            "return valid JSON only with keys: "
            "niche (string describing the channel's niche/content type), "
            "top_performers (array of 2 to 4 short strings naming best-performing videos and why), "
            "patterns (array of 2 to 4 short strings describing common patterns), "
            "suggested_topics (array of 3 to 5 concrete next video topic ideas). "
            f"Channel: {channel_title}. Videos: {json.dumps(compact)}"
        )
        raw = self._call([{"text": prompt}], json_mode=True).strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.startswith("json"):
                raw = raw[4:].strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {
                "niche": raw[:400] or "Not available",
                "top_performers": [],
                "patterns": [],
                "suggested_topics": [],
            }
        return {
            "niche": str(parsed.get("niche") or "Not available")[:500],
            "top_performers": [str(x)[:220] for x in (parsed.get("top_performers") or [])[:5]],
            "patterns": [str(x)[:220] for x in (parsed.get("patterns") or [])[:5]],
            "suggested_topics": [str(x)[:220] for x in (parsed.get("suggested_topics") or [])[:6]],
        }

    def plan_video_edit(self, *, instruction: str, media_items: list[dict], aspect_ratio: str | None = None) -> dict:
        """Generate an editable multi-track timeline plan from natural language and user media metadata."""
        catalog = [
            {
                "id": item["id"],
                "name": str(item.get("name") or "")[:80],
                "kind": item.get("kind"),
                "duration_sec": item.get("duration_sec"),
                "tags": str(item.get("tags") or "")[:120],
                "suggested_tags": str(item.get("suggested_tags") or "")[:120],
            }
            for item in media_items[:40]
        ]
        prompt = (
            "You are an expert AI video editor assistant (like CapCut's AI planner). "
            "Use ONLY media IDs from the provided Media Library catalog. Never invent media IDs. "
            "Return valid JSON only with keys: "
            "title (string), "
            "aspect_ratio (one of '9:16', '1:1', '16:9'), "
            "target_duration_sec (number between 3 and 180), "
            "summary (short 1-2 sentence edit plan explanation), "
            "clips (array of objects: {media_id (int), track ('main_video'|'images'|'overlay'), start_sec (number>=0), end_sec (number>start_sec), speed (0.5..2.0), volume (0..1.5), transition ('none'|'fade'), reason (short string)}), "
            "audio_tracks (array of objects: {media_id (int from audio kind if available), volume (0..1.0), fade_in (number>=0), fade_out (number>=0), reason (short string)}), "
            "text_overlays (array of objects: {text (string), start_sec (number>=0), end_sec (number>start_sec), position ('top'|'center'|'bottom'), font_size (int 24..72), color (hex string like '#FFFFFF')}), "
            "subtitles (array of objects: {text (string), start_sec (number>=0), end_sec (number>start_sec)}). "
            f"Preferred aspect ratio: {aspect_ratio or 'choose best for instruction'}. "
            f"User instruction: {instruction[:500]}. "
            f"Available Media Library: {json.dumps(catalog)}"
        )
        raw = self._call([{"text": prompt}], json_mode=True).strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.startswith("json"):
                raw = raw[4:].strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            raise AIError("The AI planner returned an unreadable timeline format. Please try again.", 502)

        valid_ids = {item["id"] for item in catalog}
        clips = []
        for c in (parsed.get("clips") or [])[:12]:
            mid = c.get("media_id")
            if mid not in valid_ids:
                continue
            s = max(0.0, float(c.get("start_sec") or 0.0))
            e = max(s + 1.0, float(c.get("end_sec") or s + 5.0))
            clips.append({
                "media_id": int(mid),
                "track": c.get("track") if c.get("track") in ("main_video", "images", "overlay") else "main_video",
                "start_sec": round(s, 2),
                "end_sec": round(e, 2),
                "speed": min(2.0, max(0.5, float(c.get("speed") or 1.0))),
                "volume": min(1.5, max(0.0, float(c.get("volume") if c.get("volume") is not None else 1.0))),
                "transition": "fade" if c.get("transition") == "fade" else "none",
                "reason": str(c.get("reason") or "")[:140],
            })

        audio_tracks = []
        for a in (parsed.get("audio_tracks") or [])[:3]:
            mid = a.get("media_id")
            if mid not in valid_ids:
                continue
            audio_tracks.append({
                "media_id": int(mid),
                "volume": min(1.5, max(0.0, float(a.get("volume") if a.get("volume") is not None else 0.35))),
                "fade_in": min(10.0, max(0.0, float(a.get("fade_in") or 0.5))),
                "fade_out": min(10.0, max(0.0, float(a.get("fade_out") or 1.0))),
                "reason": str(a.get("reason") or "")[:140],
            })

        texts = []
        for t in (parsed.get("text_overlays") or [])[:10]:
            txt = str(t.get("text") or "").strip()[:120]
            if not txt:
                continue
            s = max(0.0, float(t.get("start_sec") or 0.0))
            e = max(s + 0.5, float(t.get("end_sec") or s + 3.0))
            texts.append({
                "text": txt,
                "start_sec": round(s, 2),
                "end_sec": round(e, 2),
                "position": t.get("position") if t.get("position") in ("top", "center", "bottom") else "top",
                "font_size": min(72, max(20, int(t.get("font_size") or 42))),
                "color": str(t.get("color") or "#FFFFFF")[:16],
            })

        subs = []
        for sub in (parsed.get("subtitles") or [])[:25]:
            txt = str(sub.get("text") or "").strip()[:140]
            if not txt:
                continue
            s = max(0.0, float(sub.get("start_sec") or 0.0))
            e = max(s + 0.5, float(sub.get("end_sec") or s + 2.5))
            subs.append({"text": txt, "start_sec": round(s, 2), "end_sec": round(e, 2)})

        ratio = parsed.get("aspect_ratio")
        if ratio not in ("9:16", "1:1", "16:9"):
            ratio = aspect_ratio if aspect_ratio in ("9:16", "1:1", "16:9") else "9:16"

        return {
            "title": str(parsed.get("title") or "AI Edit Plan")[:120],
            "aspect_ratio": ratio,
            "target_duration_sec": min(180.0, max(3.0, float(parsed.get("target_duration_sec") or 30.0))),
            "summary": str(parsed.get("summary") or "AI-generated editable timeline.")[:400],
            "clips": clips,
            "audio_tracks": audio_tracks,
            "text_overlays": texts,
            "subtitles": subs,
        }

    def transcribe_audio_subtitles(self, *, audio_bytes: bytes, mime_type: str = "audio/mp3", language: str = "English") -> list[dict]:
        """Transcribe extracted speech audio into timestamped subtitle segments using Gemini multimodal."""
        if len(audio_bytes) > MAX_INLINE_IMAGE_BYTES:
            raise AIError("Extracted audio is too large for Gemini transcription (max 15 MB).", 413)
        encoded = base64.b64encode(audio_bytes).decode("ascii")
        prompt = (
            f"Transcribe the spoken audio accurately in {language} and return valid JSON only: "
            "an array of subtitle objects with keys start_sec (number), end_sec (number), text (short 1-line caption string). "
            "Keep each subtitle concise (under 10 words). If there is no speech, return []."
        )
        raw = self._call(
            [{"inline_data": {"mime_type": mime_type, "data": encoded}}, {"text": prompt}],
            json_mode=True,
        ).strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.startswith("json"):
                raw = raw[4:].strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if not isinstance(parsed, list):
            parsed = parsed.get("subtitles", []) if isinstance(parsed, dict) else []
        out = []
        for item in parsed[:80]:
            if not isinstance(item, dict):
                continue
            txt = str(item.get("text") or "").strip()[:160]
            if not txt:
                continue
            s = max(0.0, float(item.get("start_sec") or 0.0))
            e = max(s + 0.4, float(item.get("end_sec") or s + 2.0))
            out.append({"start_sec": round(s, 2), "end_sec": round(e, 2), "text": txt})
        return out


gemini = GeminiClient()
