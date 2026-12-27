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
    monkeypatch.setattr(index.health, "fetch_core_biometrics", fake_biometrics)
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


def _make_fake_id_token(claims: dict) -> str:
    import base64
    import json

    header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.sig"


def test_extract_email_from_id_token_validation(monkeypatch):
    _setup_env(monkeypatch)
    valid = _make_fake_id_token(
        {"email": "owner@gmail.com", "email_verified": True, "aud": "test-client-id"}
    )
    assert auth.extract_email_from_id_token(valid) == "owner@gmail.com"

    # Unverified email must be rejected
    unverified_bool = _make_fake_id_token(
        {"email": "owner@gmail.com", "email_verified": False, "aud": "test-client-id"}
    )
    assert auth.extract_email_from_id_token(unverified_bool) is None

    unverified_str = _make_fake_id_token(
        {"email": "owner@gmail.com", "email_verified": "false", "aud": "test-client-id"}
    )
    assert auth.extract_email_from_id_token(unverified_str) is None

    # Wrong audience must be rejected
    wrong_aud = _make_fake_id_token(
        {"email": "owner@gmail.com", "email_verified": True, "aud": "other-client"}
    )
    assert auth.extract_email_from_id_token(wrong_aud) is None

    # Malformed or missing tokens return None
    assert auth.extract_email_from_id_token(None) is None
    assert auth.extract_email_from_id_token("not-a-jwt") is None
    assert auth.extract_email_from_id_token("a.!!!.c") is None


def test_callback_uses_id_token_and_skips_fetch_userinfo(monkeypatch):
    _setup_env(monkeypatch)
    id_tok = _make_fake_id_token(
        {"email": "owner@gmail.com", "email_verified": True, "aud": "test-client-id"}
    )

    async def fake_exchange(code, client=None):
        return {
            "access_token": "h-acc",
            "refresh_token": "h-ref",
            "expires_in": 3600,
            "id_token": id_tok,
        }

    async def fail_userinfo(access_token, client=None):
        raise AssertionError("fetch_userinfo should be skipped when id_token has verified email")

    monkeypatch.setattr(auth, "exchange_code_for_tokens", fake_exchange)
    monkeypatch.setattr(auth, "fetch_userinfo", fail_userinfo)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.OAUTH_STATE_COOKIE, "health:st1")
    resp = client.get("/auth/callback?code=c1&state=health:st1")
    assert resp.status_code == 303
    partial = auth.decrypt_session(resp.cookies[auth.COOKIE_NAME])
    assert partial["email"] == "owner@gmail.com"


def test_dual_expired_tokens_refresh_in_parallel(monkeypatch):
    import asyncio

    _setup_env(monkeypatch)
    now = int(time.time())
    session = {
        "email": "owner@gmail.com",
        "health_access_token": "old-h",
        "health_refresh_token": "h-ref",
        "health_expires_at": now - 10,
        "sheets_access_token": "old-s",
        "sheets_refresh_token": "s-ref",
        "sheets_expires_at": now - 10,
    }

    async def slow_refresh(refresh_token, client=None):
        await asyncio.sleep(0.15)
        if refresh_token == "h-ref":
            return {"access_token": "new-h", "expires_in": 3600}
        return {"access_token": "new-s", "expires_in": 3600}

    async def fake_biometrics(access_token, tz_name=None, target_date=None, client=None):
        assert access_token == "new-h"
        from api.health import BiometricsResult

        return BiometricsResult(date_str="2026-12-24")

    async def fake_ensure_headers(access_token, **kwargs):
        assert access_token == "new-s"
        return True, None

    async def fake_check_logged(access_token, today_str, **kwargs):
        assert access_token == "new-s"
        return False, None

    monkeypatch.setattr(auth, "refresh_access_token", slow_refresh)
    monkeypatch.setattr(index.health, "fetch_core_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "ensure_headers", fake_ensure_headers)
    monkeypatch.setattr(index.sheets, "check_already_logged", fake_check_logged)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))
    t0 = time.monotonic()
    resp = client.get("/")
    elapsed = time.monotonic() - t0
    assert resp.status_code == 200
    # Parallel 0.15s + 0.15s should finish well under sequential 0.30s
    assert elapsed < 0.27
    updated = auth.decrypt_session(resp.cookies[auth.COOKIE_NAME])
    assert updated["health_access_token"] == "new-h"
    assert updated["sheets_access_token"] == "new-s"


def test_route_scoped_refresh_skips_expired_health_token_on_insights_and_submit(monkeypatch):
    _setup_env(monkeypatch)
    now = int(time.time())
    session = {
        "email": "owner@gmail.com",
        "health_access_token": "expired-h",
        "health_refresh_token": "h-ref",
        "health_expires_at": now - 600,  # expired!
        "sheets_access_token": "valid-s",
        "sheets_refresh_token": "s-ref",
        "sheets_expires_at": now + 3600,  # valid!
    }

    async def fail_refresh(refresh_token, client=None):
        raise AssertionError(f"Should not refresh token {refresh_token} on Sheets-only route")

    async def fake_read(access_token, limit=60, **kwargs):
        assert access_token == "valid-s"
        return [], None

    async def fake_doctor(submission, **kwargs):
        from api import forms

        return forms.DoctorFormResult(mode="direct_post", submitted=True, prefill_url=None, status_code=200)

    async def fake_append(access_token, row_values, **kwargs):
        assert access_token == "valid-s"
        return True, None

    monkeypatch.setattr(auth, "refresh_access_token", fail_refresh)
    monkeypatch.setattr(index.sheets, "read_reflections", fake_read)
    monkeypatch.setattr(index.forms, "submit_doctor_form", fake_doctor)
    monkeypatch.setattr(index.sheets, "append_reflection", fake_append)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))
    csrf = auth.generate_csrf_token("owner@gmail.com")

    r_ins = client.get("/insights")
    assert r_ins.status_code == 200

    r_sub = client.post(
        "/submit",
        data={
            "csrf_token": csrf,
            "date": "2026-12-24",
            "bedtime": "23:15",
            "wake_time": "07:00",
            "hours_slept": "7.50",
            "anxiety": "2",
            "sensitivity": "1",
            "outlook": "7",
            "mental_speed": "8",
            "notes": "No health refresh needed",
        },
    )
    assert r_sub.status_code == 200
