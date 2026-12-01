from fastapi import Request
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.models.security import ApiRateLimitBucket
from app.services import rate_limit_service


def _request(path="/api/ai/generate", token="caller-token"):
    headers = [(b"authorization", f"Bearer {token}".encode())] if token else []
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers,
        "client": ("203.0.113.10", 50000),
        "server": ("testserver", 80),
    })


def test_rate_limit_is_shared_by_database_sessions_and_resets_by_window(session_factory, monkeypatch):
    monkeypatch.setattr(rate_limit_service, "EXPENSIVE_LIMIT", 2)
    request = _request()

    with session_factory() as db:
        assert rate_limit_service.allow_request(db, request, now_epoch=120) == (True, 1)
    # A new session represents another request handler/process using the same database.
    with session_factory() as db:
        assert rate_limit_service.allow_request(db, request, now_epoch=121) == (True, 2)
    with session_factory() as db:
        assert rate_limit_service.allow_request(db, request, now_epoch=122) == (False, 3)
    with session_factory() as db:
        assert rate_limit_service.allow_request(db, request, now_epoch=180) == (True, 1)
        bucket = db.query(ApiRateLimitBucket).one()
        assert bucket.window_start == 180
        assert "caller-token" not in bucket.bucket_key


def test_api_dependency_returns_429_and_retry_after(client, monkeypatch):
    monkeypatch.setattr(rate_limit_service, "EXPENSIVE_LIMIT", 2)
    headers = {}  # Anonymous calls share an address bucket and fail auth normally until the limit.

    assert client.get("/api/agent/conversations", headers=headers).status_code == 401
    assert client.get("/api/agent/conversations", headers=headers).status_code == 401
    limited = client.get("/api/agent/conversations", headers=headers)
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "60"


def test_rate_limit_bucket_schema_compiles_for_postgresql():
    ddl = str(CreateTable(ApiRateLimitBucket.__table__).compile(dialect=postgresql.dialect()))
    assert "bucket_key VARCHAR(64) NOT NULL" in ddl
    assert "window_start INTEGER NOT NULL" in ddl
    assert "request_count INTEGER NOT NULL" in ddl


def test_authenticated_ai_allowance_is_shared_across_user_sessions(session_factory, monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setattr(rate_limit_service, "USER_AI_LIMIT", 2)
    with session_factory() as db:
        rate_limit_service.enforce_user_ai_limit(db, 42, now_epoch=300)
    with session_factory() as db:
        rate_limit_service.enforce_user_ai_limit(db, 42, now_epoch=301)
    with session_factory() as db:
        try:
            rate_limit_service.enforce_user_ai_limit(db, 42, now_epoch=302)
        except HTTPException as error:
            assert error.status_code == 429
            assert error.headers["Retry-After"] == "60"
        else:
            raise AssertionError("AI limit should be shared across database sessions")
    with session_factory() as db:
        rate_limit_service.enforce_user_ai_limit(db, 42, now_epoch=360)
