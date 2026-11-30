"""The contract every platform follows. Adding TikTok later means writing one more file like youtube.py."""
from dataclasses import dataclass

import httpx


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
            raise PlatformError(f"{action} failed. Please try again, or disconnect and connect again.")
        return data

    def _request(self, method: str, url: str, action: str, **kwargs) -> dict:
        try:
            return self._json(self.http.request(method, url, **kwargs), action)
        except httpx.HTTPError as error:
            raise PlatformError(f"{action} failed: the platform could not be reached.") from error
