"""Groq planning client used only for Hey OS speech-transcript requests."""
import httpx

from ..config import settings
from .gemini_service import AIError

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
HEY_OS_GROQ_MODEL = "openai/gpt-oss-120b"
REQUEST_TIMEOUT_SECONDS = 25.0


def plan(prompt: str) -> str:
    """Return a JSON planning response without logging prompt or credentials."""
    api_key = settings.hey_os_groq_api_key
    if not api_key:
        raise AIError("Hey OS is not configured. Add HEY_OS_GROQ_API_KEY to the server environment.", 503)

    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = client.post(
                GROQ_CHAT_COMPLETIONS_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": HEY_OS_GROQ_MODEL,
                    "messages": [{"role": "system", "content": prompt}],
                    "response_format": {"type": "json_object"},
                    "temperature": 0.1,
                    "max_completion_tokens": 4096,
                },
            )
    except httpx.TimeoutException as error:
        raise AIError("Hey OS took too long to respond. Please try again.", 504) from error
    except httpx.RequestError as error:
        raise AIError("Hey OS could not reach its AI provider. Please try again.", 502) from error

    if response.status_code in (401, 403):
        raise AIError("Hey OS could not authenticate with Groq. Check HEY_OS_GROQ_API_KEY on the server.", 503)
    if response.status_code == 429:
        raise AIError("Hey OS is temporarily rate limited. Please wait and try again.", 429)
    if response.status_code >= 500:
        raise AIError("Hey OS's AI provider is temporarily unavailable. Please try again.", 502)
    if response.is_error:
        raise AIError("Hey OS could not process that request. Please try again.", 502)

    try:
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise AIError("Hey OS received an invalid response. Please try again.", 502) from error
    if not isinstance(content, str) or not content.strip():
        raise AIError("Hey OS received an empty response. Please try again.", 502)
    return content.strip()
