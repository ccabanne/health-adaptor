from __future__ import annotations

import asyncio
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
        "access_token": "acc-123",
        "refresh_token": "ref-456",
        "expires_at": int(time.time()) + 3600,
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


def test_login_redirects_with_offline_consent_and_state(monkeypatch):
    _setup_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)
    resp = client.get("/auth/login")
    assert resp.status_code == 302
    assert auth.OAUTH_STATE_COOKIE in resp.cookies

    parsed = urlparse(resp.headers["location"])
    params = parse_qs(parsed.query)
    assert params["access_type"] == ["offline"]
    assert params["prompt"] == ["consent"]
    assert params["state"][0] == resp.cookies[auth.OAUTH_STATE_COOKIE]
    scope = params["scope"][0]
    assert "spreadsheets" in scope
    assert "googlehealth.sleep.readonly" in scope
    assert "googlehealth.health_metrics_and_measurements.readonly" in scope


def test_callback_rejects_mismatched_state(monkeypatch):
    _setup_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.OAUTH_STATE_COOKIE, "expected-state")
    resp = client.get("/auth/callback?code=abc&state=wrong-state")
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
    client.cookies.set(auth.OAUTH_STATE_COOKIE, "s123")
    resp = client.get("/auth/callback?code=abc&state=s123")
    assert resp.status_code == 403
    assert auth.COOKIE_NAME not in resp.cookies


def test_callback_sets_encrypted_cookie_for_allowed_email(monkeypatch):
    _setup_env(monkeypatch)

    async def fake_exchange(code, client=None):
        return {"access_token": "acc-ok", "refresh_token": "ref-ok", "expires_in": 3600}

    async def fake_userinfo(access_token, client=None):
        return {"email": "owner@gmail.com"}

    monkeypatch.setattr(auth, "exchange_code_for_tokens", fake_exchange)
    monkeypatch.setattr(auth, "fetch_userinfo", fake_userinfo)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.OAUTH_STATE_COOKIE, "s123")
    resp = client.get("/auth/callback?code=abc&state=s123")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    cookie_val = resp.cookies.get(auth.COOKIE_NAME)
    assert cookie_val
    session = auth.decrypt_session(cookie_val.strip('"'))
    assert session is not None, f"Failed to decrypt cookie: {cookie_val!r}"
    assert session["email"] == "owner@gmail.com"
    assert session["access_token"] == "acc-ok"
    assert session["refresh_token"] == "ref-ok"


def test_missing_cookie_redirects_to_login(monkeypatch):
    _setup_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)
    resp = client.get("/")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/auth/login"


def test_expired_token_refreshes_and_persists_cookie_on_template_response(monkeypatch):
    _setup_env(monkeypatch)
    expiring_session = {
        "email": "owner@gmail.com",
        "access_token": "old-acc",
        "refresh_token": "valid-ref",
        "expires_at": int(time.time()) + 30,  # within 60s buffer
    }

    async def fake_refresh(refresh_token, client=None):
        assert refresh_token == "valid-ref"
        return {"access_token": "new-acc", "expires_in": 3600}

    async def fake_biometrics(access_token, tz_name=None, target_date=None, client=None):
        assert access_token == "new-acc"
        from api.health import BiometricsResult

        return BiometricsResult(date_str="2026-12-24")

    async def fake_check_logged(access_token, today_str, **kwargs):
        assert access_token == "new-acc"
        return False, None

    monkeypatch.setattr(auth, "refresh_access_token", fake_refresh)
    monkeypatch.setattr(index.health, "fetch_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "check_already_logged", fake_check_logged)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(expiring_session))
    resp = client.get("/")
    assert resp.status_code == 200
    assert auth.COOKIE_NAME in resp.cookies
    updated = auth.decrypt_session(resp.cookies[auth.COOKIE_NAME].strip('"'))
    assert updated is not None, f"Failed to decrypt refreshed cookie: {resp.cookies[auth.COOKIE_NAME]!r}"
    assert updated["access_token"] == "new-acc"
    assert updated["refresh_token"] == "valid-ref"


def test_failed_refresh_clears_cookie_and_redirects(monkeypatch):
    _setup_env(monkeypatch)
    expired_session = {
        "email": "owner@gmail.com",
        "access_token": "old-acc",
        "refresh_token": "dead-ref",
        "expires_at": int(time.time()) - 10,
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
