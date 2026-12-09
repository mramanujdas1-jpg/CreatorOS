import json

import httpx
import pytest

from app.config import load_settings
from app.services import hey_os_groq_service as groq_service
from app.services.gemini_service import AIError


def test_configuration_reads_the_hey_os_specific_key(monkeypatch):
    monkeypatch.setenv("HEY_OS_GROQ_API_KEY", "hey-os-test-key")
    monkeypatch.setenv("GROQ_API_KEY", "unrelated-groq-key")
    monkeypatch.setenv("GEMINI_API_KEY", "existing-gemini-key")
    settings = load_settings()
    assert settings.hey_os_groq_api_key == "hey-os-test-key"
    assert settings.gemini_api_key == "existing-gemini-key"


def test_groq_client_uses_only_server_key_and_selected_model(monkeypatch):
    calls = []

    class FakeClient:
        def __init__(self, *, timeout):
            assert timeout == groq_service.REQUEST_TIMEOUT_SECONDS

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url, *, headers, json):
            calls.append((url, headers, json))
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"understood":"ok","steps":[]}'}}]})

    monkeypatch.setattr(groq_service, "settings", type("Settings", (), {"hey_os_groq_api_key": "unit-test-key"})())
    monkeypatch.setattr(groq_service.httpx, "Client", FakeClient)
    result = groq_service.plan("server planning prompt")

    assert json.loads(result)["understood"] == "ok"
    url, headers, payload = calls[0]
    assert url == "https://api.groq.com/openai/v1/chat/completions"
    assert headers["Authorization"] == "Bearer unit-test-key"
    assert payload["model"] == "openai/gpt-oss-120b"
    assert payload["response_format"] == {"type": "json_object"}


def test_groq_auth_error_is_safe_and_does_not_echo_provider_body(monkeypatch):
    secret = "unit-test-key"

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            return httpx.Response(401, json={"error": {"message": f"bad key {secret}"}})

    monkeypatch.setattr(groq_service, "settings", type("Settings", (), {"hey_os_groq_api_key": secret})())
    monkeypatch.setattr(groq_service.httpx, "Client", FakeClient)
    with pytest.raises(AIError) as raised:
        groq_service.plan("a private transcript")
    assert raised.value.status_code == 503
    assert secret not in str(raised.value)
    assert "bad key" not in str(raised.value)


@pytest.mark.parametrize(
    ("status_code", "expected_status", "expected_text"),
    [
        (429, 429, "rate limited"),
        (502, 502, "temporarily unavailable"),
        (400, 502, "could not process"),
    ],
)
def test_groq_provider_statuses_map_to_safe_errors(monkeypatch, status_code, expected_status, expected_text):
    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            return httpx.Response(status_code, json={"error": {"message": "private provider detail"}})

    monkeypatch.setattr(groq_service, "settings", type("Settings", (), {"hey_os_groq_api_key": "unit-test-key"})())
    monkeypatch.setattr(groq_service.httpx, "Client", FakeClient)
    with pytest.raises(AIError) as raised:
        groq_service.plan("private prompt")
    assert raised.value.status_code == expected_status
    assert expected_text in str(raised.value)
    assert "private provider detail" not in str(raised.value)


def test_groq_timeout_is_reported_without_provider_details(monkeypatch):
    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            request = httpx.Request("POST", groq_service.GROQ_CHAT_COMPLETIONS_URL)
            raise httpx.ReadTimeout("private timeout detail", request=request)

    monkeypatch.setattr(groq_service, "settings", type("Settings", (), {"hey_os_groq_api_key": "unit-test-key"})())
    monkeypatch.setattr(groq_service.httpx, "Client", FakeClient)
    with pytest.raises(AIError) as raised:
        groq_service.plan("private prompt")
    assert raised.value.status_code == 504
    assert "too long" in str(raised.value)
    assert "private timeout detail" not in str(raised.value)
