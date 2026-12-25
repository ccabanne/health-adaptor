from __future__ import annotations

import time
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api import auth, index


def _setup_env(monkeypatch) -> str:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "Owner@Gmail.com")
    return key


def test_encrypt_decrypt_round_trip(monkeypatch):
    _setup_env(monkeypatch)
    payload = {
        "email": "owner@gmail.com",
        "health_access_token": "health-acc-123",
        "health_refresh_token": "health-ref-456",
        "health_expires_at": int(time.time()) + 3600,
        "sheets_access_token": "sheets-acc-123",
        "sheets_refresh_token": "sheets-ref-456",
        "sheets_expires_at": int(time.time()) + 3600,
    }
    encrypted = auth.encrypt_session(payload)
    assert encrypted != str(payload)
    assert auth.decrypt_session(encrypted) == payload


def test_decrypt_invalid_token_returns_none(monkeypatch):
    _setup_env(monkeypatch)
    assert auth.decrypt_session("not-a-valid-token") is None
    other_key = Fernet.generate_key().decode()
    other_token = auth.encrypt_session({"email": "x@y.com"}, secret_key=other_key)
    assert auth.decrypt_session(other_token) is None


def test_is_secure_cookie():
    assert auth.is_secure_cookie("http://localhost:8000/auth/callback") is False
    assert auth.is_secure_cookie("http://127.0.0.1:8000/auth/callback") is False
    assert auth.is_secure_cookie("https://my-app.vercel.app/auth/callback") is True
    assert auth.is_secure_cookie("") is True


def test_is_email_allowed_case_insensitive(monkeypatch):
    _setup_env(monkeypatch)
    assert auth.is_email_allowed("owner@gmail.com") is True
    assert auth.is_email_allowed("OWNER@GMAIL.COM") is True
    assert auth.is_email_allowed("intruder@gmail.com") is False
    assert auth.is_email_allowed("") is False


def test_login_requests_health_scopes_only_without_include_granted_scopes(monkeypatch):
    _setup_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)
    resp = client.get("/auth/login")
    assert resp.status_code == 302
    assert auth.OAUTH_STATE_COOKIE in resp.cookies

    state = resp.cookies[auth.OAUTH_STATE_COOKIE]
    assert state.startswith("health:")

    parsed = urlparse(resp.headers["location"])
    params = parse_qs(parsed.query)
    assert params["access_type"] == ["offline"]
    assert params["prompt"] == ["consent"]
    assert "include_granted_scopes" not in params
    assert params["state"] == [state]

    scope = params["scope"][0]
    assert "googlehealth.sleep.readonly" in scope
    assert "googlehealth.health_metrics_and_measurements.readonly" in scope
    assert "spreadsheets" not in scope


def test_callback_rejects_mismatched_state(monkeypatch):
    _setup_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.OAUTH_STATE_COOKIE, "health:expected-state")
    resp = client.get("/auth/callback?code=abc&state=health:wrong-state")
    assert resp.status_code == 400


def test_callback_enforces_allowed_email_403(monkeypatch):
    _setup_env(monkeypatch)

    async def fake_exchange(code, client=None):
        return {"access_token": "acc", "refresh_token": "ref", "expires_in": 3600}

    async def fake_userinfo(access_token, client=None):
        return {"email": "attacker@gmail.com"}

    monkeypatch.setattr(auth, "exchange_code_for_tokens", fake_exchange)
    monkeypatch.setattr(auth, "fetch_userinfo", fake_userinfo)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.OAUTH_STATE_COOKIE, "health:s123")
    resp = client.get("/auth/callback?code=abc&state=health:s123")
    assert resp.status_code == 403
    assert auth.COOKIE_NAME not in resp.cookies


def test_callback_two_step_health_then_sheets_oauth(monkeypatch):
    _setup_env(monkeypatch)

    async def fake_exchange(code, client=None):
        if code == "health-code":
            return {"access_token": "h-acc", "refresh_token": "h-ref", "expires_in": 3600}
        return {"access_token": "s-acc", "refresh_token": "s-ref", "expires_in": 3600}

    async def fake_userinfo(access_token, client=None):
        return {"email": "owner@gmail.com"}

    monkeypatch.setattr(auth, "exchange_code_for_tokens", fake_exchange)
    monkeypatch.setattr(auth, "fetch_userinfo", fake_userinfo)

    client = TestClient(index.app, follow_redirects=False)

    # Step 1: Health callback saves partial session and redirects to Sheets OAuth
    client.cookies.set(auth.OAUTH_STATE_COOKIE, "health:step1")
    resp1 = client.get("/auth/callback?code=health-code&state=health:step1")
    assert resp1.status_code == 303
    parsed = urlparse(resp1.headers["location"])
    assert parsed.netloc == "accounts.google.com"
    params = parse_qs(parsed.query)
    assert "include_granted_scopes" not in params
    assert params["login_hint"] == ["owner@gmail.com"]
    assert "spreadsheets" in params["scope"][0]
    assert "googlehealth" not in params["scope"][0]
    sheets_state = params["state"][0]
    assert sheets_state.startswith("sheets:")

    partial_cookie = resp1.cookies.get(auth.COOKIE_NAME)
    assert partial_cookie
    partial = auth.decrypt_session(partial_cookie)
    assert partial["health_access_token"] == "h-acc"
    assert "sheets_access_token" not in partial

    # Step 2: Sheets callback merges Sheets tokens and redirects to /
    client.cookies.set(auth.COOKIE_NAME, partial_cookie)
    client.cookies.set(auth.OAUTH_STATE_COOKIE, sheets_state)
    resp2 = client.get(f"/auth/callback?code=sheets-code&state={sheets_state}")
    assert resp2.status_code == 303
    assert resp2.headers["location"] == "/"

    final_cookie = resp2.cookies.get(auth.COOKIE_NAME)
    assert final_cookie
    final = auth.decrypt_session(final_cookie)
    assert final["email"] == "owner@gmail.com"
    assert final["health_access_token"] == "h-acc"
    assert final["health_refresh_token"] == "h-ref"
    assert final["sheets_access_token"] == "s-acc"
    assert final["sheets_refresh_token"] == "s-ref"


def test_missing_cookie_redirects_to_login(monkeypatch):
    _setup_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)
    resp = client.get("/")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/auth/login"


def test_expired_tokens_refresh_independently_and_persist_cookie(monkeypatch):
    _setup_env(monkeypatch)
    now = int(time.time())
    session = {
        "email": "owner@gmail.com",
        "health_access_token": "old-h",
        "health_refresh_token": "h-ref",
        "health_expires_at": now + 30,  # within 60s buffer
        "sheets_access_token": "old-s",
        "sheets_refresh_token": "s-ref",
        "sheets_expires_at": now + 3600,  # still valid
    }

    refreshed_tokens: list[str] = []

    async def fake_refresh(refresh_token, client=None):
        refreshed_tokens.append(refresh_token)
        if refresh_token == "h-ref":
            return {"access_token": "new-h", "expires_in": 3600}
        return {"access_token": "new-s", "expires_in": 3600}

    async def fake_biometrics(access_token, tz_name=None, target_date=None, client=None):
        assert access_token == "new-h"
        from api.health import BiometricsResult

        return BiometricsResult(date_str="2026-12-24")

    async def fake_ensure_headers(access_token, **kwargs):
        assert access_token == "old-s"
        return True, None

    async def fake_check_logged(access_token, today_str, **kwargs):
        assert access_token == "old-s"
        return False, None

    monkeypatch.setattr(auth, "refresh_access_token", fake_refresh)
    monkeypatch.setattr(index.health, "fetch_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "ensure_headers", fake_ensure_headers)
    monkeypatch.setattr(index.sheets, "check_already_logged", fake_check_logged)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))
    resp = client.get("/")
    assert resp.status_code == 200
    assert refreshed_tokens == ["h-ref"]
    updated = auth.decrypt_session(resp.cookies[auth.COOKIE_NAME])
    assert updated["health_access_token"] == "new-h"
    assert updated["sheets_access_token"] == "old-s"


def test_failed_refresh_clears_cookie_and_redirects(monkeypatch):
    _setup_env(monkeypatch)
    now = int(time.time())
    expired_session = {
        "email": "owner@gmail.com",
        "health_access_token": "old-h",
        "health_refresh_token": "dead-h-ref",
        "health_expires_at": now - 10,
        "sheets_access_token": "old-s",
        "sheets_refresh_token": "s-ref",
        "sheets_expires_at": now + 3600,
    }

    async def fake_refresh(refresh_token, client=None):
        return None

    monkeypatch.setattr(auth, "refresh_access_token", fake_refresh)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(expired_session))
    resp = client.get("/")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/auth/login"
    assert "dr_session=" in resp.headers.get("set-cookie", "")
    assert "Max-Age=0" in resp.headers.get("set-cookie", "")
