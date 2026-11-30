"""The contract every platform follows. Adding TikTok later means writing one more file like youtube.py."""
import logging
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
        for key in ("type", "code", "error_subcode", "message"):
            if err.get(key) is not None:
                parts.append(f"{key}={err[key]}")
    elif err is not None:
        parts.append(f"error={err}")
    if data.get("error_description"):
        parts.append(f"description={data['error_description']}")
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


@dataclass
class AccountInfo:
    account_id: str
    display_name: str


class PlatformAdapter:
    name = ""
    label = ""
    refresh_uses_access_token = False  # Instagram refreshes the access token itself instead of using a refresh token

    def __init__(self):
        self.http = httpx.Client(timeout=15)  # tests replace this with a fake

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

    def overview(self, access_token: str) -> dict:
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

    def _request(self, method: str, url: str, action: str, **kwargs) -> dict:
        try:
            return self._json(self.http.request(method, url, **kwargs), action)
        except httpx.HTTPError as error:
            logger.warning("%s: '%s' could not reach the provider (%s)", self.name, action, type(error).__name__)
            raise PlatformError(f"{action} failed: the platform could not be reached.") from error