"""The contract every platform follows. Adding TikTok later means writing one more file like youtube.py."""
import logging
import time
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)


def _safe_reason(data) -> str:
    """Pulls only the provider's short error description out of a failed response for our server log.
    Never logs the whole body, tokens or secrets."""
    if not isinstance(data, dict):
        return "no details"
    parts = []
    err = data.get("error")
    if isinstance(err, dict):
        for key in ("type", "code", "error_subcode", "status"):
            if err.get(key) is not None:
                parts.append(f"{key}={err[key]}")
    elif err is not None:
        parts.append(f"error={err}")
    return "; ".join(str(p) for p in parts)[:300] or "no details"


class PlatformError(Exception):
    """A problem talking to a platform. The message is safe to show to the user (it never contains secrets)."""
    def __init__(self, message: str, code: str = "provider_error"):
        super().__init__(message)
        self.code = code


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str | None = None
    expires_in: int | None = None   # seconds
    scope: str = ""
    refresh_expires_in: int | None = None


@dataclass
class AccountInfo:
    account_id: str
    display_name: str


class PlatformAdapter:
    name = ""
    label = ""
    refresh_uses_access_token = False  # Instagram refreshes the access token itself instead of using a refresh token
    revoke_uses_access_token = False

    def __init__(self):
        self.http = httpx.Client(timeout=15)  # tests replace this with a fake
        self._sleep = time.sleep

    def configured(self) -> bool:
        raise NotImplementedError

    def authorize_url(self, state: str, redirect_uri: str, code_challenge: str) -> str:
        raise NotImplementedError

    def exchange_code(self, code: str, redirect_uri: str, code_verifier: str) -> TokenSet:
        raise NotImplementedError

    def refresh(self, secret: str) -> TokenSet:
        raise PlatformError("This connection has expired. Disconnect and connect again.", "expired")

    def account_info(self, access_token: str) -> AccountInfo:
        raise NotImplementedError

    def revoke(self, token: str) -> None:
        return None

    def overview(self, access_token: str, cursor: str | None = None) -> dict:
        raise PlatformError("No data view is available for this platform yet.")

    def _json(self, response: httpx.Response, action: str) -> dict:
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code >= 400:
            logger.warning("%s: '%s' returned HTTP %s (%s)", self.name, action, response.status_code, _safe_reason(data))
            raise PlatformError(f"{action} failed. Please try again, or disconnect and connect again.")
        return data

    def _request(self, method: str, url: str, action: str, *, retryable: bool = False, **kwargs) -> dict:
        retries = 2 if retryable else 0
        for attempt in range(retries + 1):
            try:
                response = self.http.request(method, url, **kwargs)
            except httpx.HTTPError as error:
                if attempt < retries:
                    self._sleep((0.25, 0.75)[attempt])
                    continue
                logger.warning("%s: '%s' could not reach the provider (%s)", self.name, action, type(error).__name__)
                raise PlatformError(f"{action} failed: the platform could not be reached.", "temporary_error") from error
            if retryable and response.status_code in (429, 500, 502, 503, 504):
                if attempt < retries:
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        delay = min(1.0, max(0.0, float(retry_after)))
                    except ValueError:
                        delay = (0.25, 0.75)[attempt]
                    self._sleep(delay)
                    continue
                if response.status_code == 429:
                    logger.warning("%s: '%s' was rate limited after bounded retries", self.name, action)
                    raise PlatformError(f"{action} is temporarily rate limited. Please try again shortly.", "rate_limited")
                logger.warning("%s: '%s' failed after bounded retries (HTTP %s)", self.name, action, response.status_code)
                raise PlatformError(f"{action} is temporarily unavailable. Please try again shortly.", "temporary_error")
            return self._json(response, action)
        raise PlatformError(f"{action} is temporarily unavailable. Please try again shortly.", "temporary_error")
