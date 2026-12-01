"""Google Gemini REST API client (free-tier compatible) for content drafting and photo tagging.
The API key stays strictly on the server and is sent via x-goog-api-key header, never in URLs or logs."""
import base64
import json
import math
import re
import threading
import time

import httpx

from ..config import settings

MAX_INLINE_IMAGE_BYTES = 15 * 1024 * 1024  # keeps base64 + prompt under Gemini's 20 MB inline limit
RATE_LIMIT_COUNT = 10
RATE_LIMIT_WINDOW_SECONDS = 60


def _finite_number(value, default: float) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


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

    @staticmethod
    def _provider_failure(status_code: int, body: object) -> AIError:
        error = body.get("error") if isinstance(body, dict) else None
        provider_status = str(error.get("status") or "").upper() if isinstance(error, dict) else ""
        message = str(error.get("message") or "").lower() if isinstance(error, dict) else ""
        if status_code in (400, 401, 403) and (
            provider_status in {"API_KEY_INVALID", "UNAUTHENTICATED"}
            or "api key not valid" in message
            or "invalid api key" in message
        ):
            return AIError("The Gemini API key configured on the server is invalid. Check the existing GEMINI_API_KEY setting.", 503)
        if status_code in (400, 401, 403) and provider_status in {"PERMISSION_DENIED", "SERVICE_DISABLED"}:
            return AIError("Gemini access is not enabled for the server's Google project or key.", 503)
        if status_code == 404 or provider_status == "NOT_FOUND":
            return AIError("The configured Gemini model is not available to this server project. Check GEMINI_MODEL access.", 503)
        if status_code == 429 or provider_status == "RESOURCE_EXHAUSTED":
            return AIError("Gemini quota limit reached. Please wait a moment and try again.", 429)
        if status_code >= 500:
            return AIError("The Gemini service is temporarily busy. Please try again.", 503)
        return AIError("Gemini rejected this request. Check the request format and configured model.", 502)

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
                try:
                    data = resp.json()
                except (ValueError, TypeError):
                    if resp.status_code >= 400:
                        data = {}
                    else:
                        raise AIError("Gemini returned an invalid response. Please try again.", 502)
                if resp.status_code >= 400:
                    failure = self._provider_failure(resp.status_code, data)
                    if resp.status_code == 429 or resp.status_code >= 500:
                        last_error = failure
                    else:
                        raise failure
                else:
                    try:
                        candidates = data.get("candidates")
                        parts_out = candidates[0]["content"]["parts"] if candidates else []
                        text = next((part.get("text") for part in parts_out if isinstance(part, dict) and isinstance(part.get("text"), str)), None)
                        if text:
                            return text
                        raise AIError("Gemini returned no usable text. The request may have been blocked or truncated.", 502)
                    except (KeyError, IndexError, TypeError, AttributeError):
                        raise AIError("Gemini returned an unexpected response. Please try again.", 502)

            if attempt < len(backoffs):
                self._sleep(backoffs[attempt])

        raise last_error or AIError("The Gemini service failed.", 502)

    @staticmethod
    def _parse_json_object(raw: str, operation: str) -> dict:
        text = raw.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AIError(f"Gemini returned malformed {operation} data. Please try again.", 502) from exc
        if not isinstance(parsed, dict):
            raise AIError(f"Gemini returned an unexpected {operation} format. Please try again.", 502)
        return parsed

    @staticmethod
    def _text_list(value: object, limit: int, length: int) -> list[str]:
        if not isinstance(value, list):
            return []
        return [item.strip()[:length] for item in value[:limit] if isinstance(item, str) and item.strip()]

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
        parsed = self._parse_json_object(raw, "content draft")
        hooks = self._text_list(parsed.get("hooks"), 5, 180)
        hashtags = [tag.lstrip("#").strip()[:40] for tag in self._text_list(parsed.get("hashtags"), 12, 40)]
        return {
            "title": (parsed.get("title") if isinstance(parsed.get("title"), str) else topic)[:150],
            "hooks": hooks,
            "script": (parsed.get("script") if isinstance(parsed.get("script"), str) else "")[:3000],
            "caption": (parsed.get("caption") if isinstance(parsed.get("caption"), str) else "")[:2000],
            "hashtags": [tag for tag in hashtags if tag],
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
        parsed = self._parse_json_object(raw, "brand ideas")
        ideas = []
        raw_ideas = parsed.get("ideas")
        for item in (raw_ideas if isinstance(raw_ideas, list) else [])[:5]:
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
        parsed = self._parse_json_object(raw, "channel analysis")
        return {
            "niche": str(parsed.get("niche") or "Not available")[:500],
            "top_performers": self._text_list(parsed.get("top_performers"), 5, 220),
            "patterns": self._text_list(parsed.get("patterns"), 5, 220),
            "suggested_topics": self._text_list(parsed.get("suggested_topics"), 6, 220),
        }

    def plan_video_edit(
        self, *, instruction: str, media_items: list[dict], aspect_ratio: str | None = None,
        visual_samples: list[dict] | None = None,
    ) -> dict:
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
            "aspect_ratio (one of '9:16', '1:1', '16:9', '4:5'), "
            "target_duration_sec (number between 3 and 180), "
            "summary (short 1-2 sentence edit plan explanation), "
            "clips (array of objects: {media_id (int), track ('main_video'|'images'|'overlay'), start_sec (number>=0), end_sec (number>start_sec), speed (0.5..2.0), volume (0..1.5), transition ('none'|'fade'), reason (short string)}), "
            "audio_tracks (array of objects: {media_id (int from audio kind if available), volume (0..1.0), fade_in (number>=0), fade_out (number>=0), reason (short string)}), "
            "text_overlays (array of objects: {text (string), start_sec (number>=0), end_sec (number>start_sec), position ('top'|'center'|'bottom'), font_size (int 24..72), color (hex string like '#FFFFFF')}), "
            "subtitles (array of objects: {text (string), start_sec (number>=0), end_sec (number>start_sec)}). "
            "scene_analysis (array of objects: {media_id, timestamp_sec, description, importance_score 0..1, importance_reason}). "
            "highlight_suggestions (array of objects: {media_id, start_sec, end_sec, reason, score 0..1}). "
            "Analyze only the attached representative frames and provided media metadata. Do not claim continuous video understanding. "
            f"Preferred aspect ratio: {aspect_ratio or 'choose best for instruction'}. "
            f"User instruction: {instruction[:500]}. "
            f"Available Media Library: {json.dumps(catalog)}"
        )
        parts = []
        sample_notes = []
        catalog_by_id = {item["id"]: item for item in catalog}
        valid_video_ids = {item["id"] for item in catalog if item.get("kind") == "video"}
        for sample in (visual_samples or [])[:12]:
            if not isinstance(sample, dict) or sample.get("media_id") not in valid_video_ids:
                continue
            encoded = sample.get("jpeg_base64")
            if not isinstance(encoded, str) or len(encoded) > 700_000:
                continue
            try:
                raw_frame = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError):
                continue
            if not raw_frame.startswith(b"\xff\xd8") or len(raw_frame) > 500_000:
                continue
            timestamp = _finite_number(sample.get("timestamp_sec"), 0.0)
            sample_notes.append(f"Media ID {sample['media_id']} at {timestamp:.2f} seconds")
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": encoded}})
        if sample_notes:
            prompt += "\nRepresentative sampled frames in attached-image order: " + "; ".join(sample_notes) + ". Use these frames only as visual hints; do not infer events between samples."
        parts.append({"text": prompt})
        raw = self._call(parts, json_mode=True).strip()
        if raw.startswith("```"):
            raw = raw.strip("`")
            if raw.startswith("json"):
                raw = raw[4:].strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            raise AIError("The AI planner returned an unreadable timeline format. Please try again.", 502)
        if not isinstance(parsed, dict):
            raise AIError("The AI planner returned an invalid timeline format. Please try again.", 502)

        catalog_by_id = {item["id"]: item for item in catalog}
        valid_ids = set(catalog_by_id)
        clips = []
        for c in (parsed.get("clips") if isinstance(parsed.get("clips"), list) else [])[:12]:
            if not isinstance(c, dict):
                continue
            mid = c.get("media_id")
            if type(mid) is not int or mid not in valid_ids:
                continue
            if catalog_by_id[mid].get("kind") not in ("video", "image"):
                continue
            s = max(0.0, _finite_number(c.get("start_sec"), 0.0))
            e = max(s + 1.0, _finite_number(c.get("end_sec"), s + 5.0))
            media_duration = catalog_by_id[mid].get("duration_sec")
            max_end = min(180.0, float(media_duration)) if media_duration else 180.0
            s = min(s, max(0.0, max_end - 0.5))
            e = min(max_end, max(s + 0.5, e))
            clips.append({
                "media_id": int(mid),
                "track": c.get("track") if c.get("track") in ("main_video", "images", "overlay") else "main_video",
                "start_sec": round(s, 2),
                "end_sec": round(e, 2),
                "speed": min(2.0, max(0.5, _finite_number(c.get("speed"), 1.0))),
                "volume": min(1.5, max(0.0, _finite_number(c.get("volume"), 1.0))),
                "transition": "fade" if c.get("transition") == "fade" else "none",
                "reason": str(c.get("reason") or "")[:140],
            })

        audio_tracks = []
        for a in (parsed.get("audio_tracks") if isinstance(parsed.get("audio_tracks"), list) else [])[:3]:
            if not isinstance(a, dict):
                continue
            mid = a.get("media_id")
            if type(mid) is not int or mid not in valid_ids or catalog_by_id[mid].get("kind") != "audio":
                continue
            audio_tracks.append({
                "media_id": int(mid),
                "volume": min(1.5, max(0.0, _finite_number(a.get("volume"), 0.35))),
                "fade_in": min(10.0, max(0.0, _finite_number(a.get("fade_in"), 0.5))),
                "fade_out": min(10.0, max(0.0, _finite_number(a.get("fade_out"), 1.0))),
                "reason": str(a.get("reason") or "")[:140],
            })

        texts = []
        for t in (parsed.get("text_overlays") if isinstance(parsed.get("text_overlays"), list) else [])[:10]:
            if not isinstance(t, dict):
                continue
            txt = str(t.get("text") or "").strip()[:120]
            if not txt:
                continue
            s = min(180.0, max(0.0, _finite_number(t.get("start_sec"), 0.0)))
            e = min(180.0, max(s + 0.5, _finite_number(t.get("end_sec"), s + 3.0)))
            texts.append({
                "text": txt,
                "start_sec": round(s, 2),
                "end_sec": round(e, 2),
                "position": t.get("position") if t.get("position") in ("top", "center", "bottom") else "top",
                "font_size": min(72, max(20, int(_finite_number(t.get("font_size"), 42)))),
                "color": str(t.get("color") or "#FFFFFF") if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(t.get("color") or "#FFFFFF")) else "#FFFFFF",
            })

        subs = []
        for sub in (parsed.get("subtitles") if isinstance(parsed.get("subtitles"), list) else [])[:25]:
            if not isinstance(sub, dict):
                continue
            txt = str(sub.get("text") or "").strip()[:140]
            if not txt:
                continue
            s = min(180.0, max(0.0, _finite_number(sub.get("start_sec"), 0.0)))
            e = min(180.0, max(s + 0.5, _finite_number(sub.get("end_sec"), s + 2.5)))
            subs.append({"text": txt, "start_sec": round(s, 2), "end_sec": round(e, 2)})

        sample_times = {}
        for sample in (visual_samples or [])[:12]:
            if isinstance(sample, dict) and sample.get("media_id") in valid_video_ids:
                timestamp = _finite_number(sample.get("timestamp_sec"), -1.0)
                if timestamp >= 0:
                    sample_times.setdefault(sample["media_id"], []).append(timestamp)
        scene_analysis = []
        for scene in (parsed.get("scene_analysis") if isinstance(parsed.get("scene_analysis"), list) else [])[:12]:
            if not isinstance(scene, dict):
                continue
            mid = scene.get("media_id")
            if type(mid) is not int or mid not in sample_times:
                continue
            timestamp = _finite_number(scene.get("timestamp_sec"), -1.0)
            matched = min(sample_times[mid], key=lambda item: abs(item - timestamp))
            if timestamp < 0 or abs(matched - timestamp) > 1.5:
                continue
            description = str(scene.get("description") or "").strip()[:300]
            if not description:
                continue
            score = min(1.0, max(0.0, _finite_number(scene.get("importance_score"), 0.0)))
            scene_analysis.append({
                "media_id": mid,
                "timestamp_sec": round(matched, 2),
                "description": description,
                "importance_score": round(score, 2),
                "importance_reason": str(scene.get("importance_reason") or "")[:240],
            })

        highlight_suggestions = []
        for highlight in (parsed.get("highlight_suggestions") if isinstance(parsed.get("highlight_suggestions"), list) else [])[:12]:
            if not isinstance(highlight, dict):
                continue
            mid = highlight.get("media_id")
            if type(mid) is not int or mid not in valid_video_ids:
                continue
            s = _finite_number(highlight.get("start_sec"), -1.0)
            e = _finite_number(highlight.get("end_sec"), -1.0)
            duration = _finite_number(catalog_by_id[mid].get("duration_sec"), 600.0)
            duration = min(600.0, duration) if duration > 0 else 600.0
            if s < 0 or e <= s:
                continue
            s = min(duration, max(0.0, s))
            e = min(duration, e)
            if e <= s:
                continue
            highlight_suggestions.append({
                "media_id": mid, "start_sec": round(s, 2), "end_sec": round(e, 2),
                "reason": str(highlight.get("reason") or "").strip()[:240],
                "score": round(min(1.0, max(0.0, _finite_number(highlight.get("score"), 0.0))), 2),
            })

        important_moments = [scene for scene in scene_analysis if scene["importance_score"] >= 0.65]

        ratio = parsed.get("aspect_ratio")
        if ratio not in ("9:16", "1:1", "16:9", "4:5"):
            ratio = aspect_ratio if aspect_ratio in ("9:16", "1:1", "16:9", "4:5") else "9:16"

        return {
            "title": str(parsed.get("title") or "AI Edit Plan")[:120],
            "aspect_ratio": ratio,
            "target_duration_sec": min(180.0, max(3.0, _finite_number(parsed.get("target_duration_sec"), 30.0))),
            "summary": str(parsed.get("summary") or "AI-generated editable timeline.")[:400],
            "clips": clips,
            "audio_tracks": audio_tracks,
            "text_overlays": texts,
            "subtitles": subs,
            "scene_analysis": scene_analysis,
            "important_moments": important_moments,
            "highlight_suggestions": highlight_suggestions,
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
            s = _finite_number(item.get("start_sec"), 0.0)
            e = _finite_number(item.get("end_sec"), s + 2.0)
            if not math.isfinite(s) or not math.isfinite(e):
                continue
            s = min(179.6, max(0.0, s))
            e = min(180.0, max(s + 0.4, e))
            out.append({"start_sec": round(s, 2), "end_sec": round(e, 2), "text": txt})
        return out


gemini = GeminiClient()
