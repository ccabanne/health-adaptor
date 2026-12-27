from __future__ import annotations

import asyncio
import json
import time

import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api import auth, forms, index, sheets


def _setup_bridge_env(monkeypatch) -> str:
    key = Fernet.generate_key().decode()
    bridge_key = "test-bridge-secret-123"
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "owner@gmail.com")
    monkeypatch.setenv("BRIDGE_API_KEY", bridge_key)
    monkeypatch.setenv("SHEETS_WEBHOOK_URL", "https://script.google.com/macros/s/TEST/exec")
    monkeypatch.setenv("SHEETS_WEBHOOK_SECRET", "wh-secret-xyz")
    monkeypatch.setenv("TIMEZONE", "America/Los_Angeles")
    return bridge_key


def test_bridge_signature_valid_tampered_and_expired(monkeypatch):
    secret = _setup_bridge_env(monkeypatch)
    now_ts = str(int(time.time()))
    sig = auth.compute_bridge_signature(
        ts=now_ts,
        date_str="2026-12-24",
        bedtime="23:15",
        wake_time="07:00",
        hours_slept="7.58",
        hrv_ms="45.7",
        secret=secret,
    )
    assert auth.verify_bridge_signature(
        ts=now_ts,
        date_str="2026-12-24",
        bedtime="23:15",
        wake_time="07:00",
        hours_slept="7.58",
        hrv_ms="45.7",
        sig=sig,
    )
    # Tampered HRV
    assert not auth.verify_bridge_signature(
        ts=now_ts,
        date_str="2026-12-24",
        bedtime="23:15",
        wake_time="07:00",
        hours_slept="7.58",
        hrv_ms="99.9",
        sig=sig,
    )
    # Expired timestamp (> 5 minutes old)
    old_ts = str(int(time.time()) - 600)
    old_sig = auth.compute_bridge_signature(
        ts=old_ts,
        date_str="2026-12-24",
        bedtime="23:15",
        wake_time="07:00",
        hours_slept="7.58",
        hrv_ms="45.7",
        secret=secret,
    )
    assert not auth.verify_bridge_signature(
        ts=old_ts,
        date_str="2026-12-24",
        bedtime="23:15",
        wake_time="07:00",
        hours_slept="7.58",
        hrv_ms="45.7",
        sig=old_sig,
    )


def test_bridge_entry_sets_cookie_and_redirects_to_root(monkeypatch):
    _setup_bridge_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)

    # Bad signature returns 403
    bad = client.get("/bridge?ts=123&sig=bad")
    assert bad.status_code == 403

    ts = str(int(time.time()))
    sig = auth.compute_bridge_signature(
        ts=ts,
        date_str="2026-12-24",
        bedtime="23:10",
        wake_time="06:55",
        hours_slept="7.42",
        hrv_ms="48.3",
    )
    resp = client.get(
        f"/bridge?ts={ts}&date=2026-12-24&bedtime=23:10&wake_time=06:55&hours_slept=7.42&hrv_ms=48.3&sig={sig}"
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    cookie = resp.cookies.get(auth.COOKIE_NAME)
    assert cookie
    session = auth.decrypt_session(cookie)
    assert session["mode"] == "bridge"
    assert session["email"] == "owner@gmail.com"
    assert session["bridge_biometrics"]["hrv_ms"] == "48.3"


def test_bridge_index_skips_health_api_and_uses_webhook(monkeypatch):
    _setup_bridge_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)

    health_called = False

    async def fail_health(*args, **kwargs):
        nonlocal health_called
        health_called = True
        raise AssertionError("Health API should not be called in bridge mode")

    webhook_called_with: list[str] = []

    async def fake_check_webhook(today_str, **kwargs):
        webhook_called_with.append(today_str)
        return True, None

    monkeypatch.setattr(index.health, "fetch_core_biometrics", fail_health)
    monkeypatch.setattr(index.health, "fetch_extra_biometrics", fail_health)
    monkeypatch.setattr(index.sheets, "check_already_logged_via_webhook", fake_check_webhook)

    session = {
        "mode": "bridge",
        "email": "owner@gmail.com",
        "expires_at": int(time.time()) + 3600,
        "bridge_biometrics": {
            "date": "2026-12-24",
            "bedtime": "23:10",
            "wake_time": "06:55",
            "hours_slept": "7.42",
            "hrv_ms": "48.3",
        },
    }
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))

    resp = client.get("/")
    assert resp.status_code == 200
    assert health_called is False
    assert webhook_called_with == ["2026-12-24"]
    assert "23:10" in resp.text
    assert "06:55" in resp.text
    assert "7.42" in resp.text
    assert "48.3" in resp.text
    assert "Sleep auto-filled" in resp.text
    assert "HRV auto-filled" in resp.text
    assert "Already logged" in resp.text
    assert 'data-async-extra="0"' in resp.text


def test_bridge_submit_appends_via_webhook(monkeypatch):
    _setup_bridge_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)

    appended_rows: list[list[str]] = []

    async def fake_doctor(submission, **kwargs):
        return forms.DoctorFormResult(
            mode="direct_post",
            submitted=True,
            prefill_url=None,
            status_code=200,
        )

    async def fake_append_webhook(row_values, **kwargs):
        appended_rows.append(row_values)
        return True, None

    monkeypatch.setattr(index.forms, "submit_doctor_form", fake_doctor)
    monkeypatch.setattr(index.sheets, "append_reflection_via_webhook", fake_append_webhook)

    session = {
        "mode": "bridge",
        "email": "owner@gmail.com",
        "expires_at": int(time.time()) + 3600,
        "bridge_biometrics": {"date": "2026-12-24"},
    }
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))
    csrf = auth.generate_csrf_token("owner@gmail.com")

    resp = client.post(
        "/submit",
        data={
            "csrf_token": csrf,
            "date": "2026-12-24",
            "bedtime": "23:10",
            "wake_time": "06:55",
            "hours_slept": "7.42",
            "hrv_ms": "48.3",
            "anxiety": "1",
            "sensitivity": "1",
            "outlook": "8",
            "mental_speed": "7",
            "notes": "Calm and productive day",
        },
    )
    assert resp.status_code == 200
    assert "Saved to Google Sheets:" in resp.text
    assert "Yes" in resp.text
    assert len(appended_rows) == 1
    assert len(appended_rows[0]) == 29
    assert appended_rows[0][12] == "Yes"


def test_bridge_entry_with_extra_metrics_verifies_hmac(monkeypatch):
    _setup_bridge_env(monkeypatch)
    client = TestClient(index.app, follow_redirects=False)

    ts = str(int(time.time()))
    long_exercises = "Walk 30m, " * 30
    extra = json.dumps(
        {
            "resting_hr_bpm": "57",
            "steps": "9120",
            "sleep_light_min": "215",
            "hr_min_bpm": "49",
            "hr_avg_bpm": "68",
            "hr_max_bpm": "142",
            "exercises": long_exercises,
        },
        separators=(",", ":"),
    )
    sig = auth.compute_bridge_signature(
        ts=ts,
        date_str="2026-12-24",
        bedtime="23:10",
        wake_time="06:55",
        hours_slept="7.42",
        hrv_ms="48.3",
        extra=extra,
    )
    from urllib.parse import quote

    resp = client.get(
        f"/bridge?ts={ts}&date=2026-12-24&bedtime=23:10&wake_time=06:55&hours_slept=7.42&hrv_ms=48.3&extra={quote(extra)}&sig={sig}"
    )
    assert resp.status_code == 303
    session = auth.decrypt_session(resp.cookies.get(auth.COOKIE_NAME))
    assert session["bridge_biometrics"]["resting_hr_bpm"] == "57"
    assert session["bridge_biometrics"]["steps"] == "9120"
    assert session["bridge_biometrics"]["sleep_light_min"] == "215"
    assert session["bridge_biometrics"]["hr_min_bpm"] == "49"
    assert session["bridge_biometrics"]["hr_avg_bpm"] == "68"
    assert session["bridge_biometrics"]["hr_max_bpm"] == "142"
    assert len(session["bridge_biometrics"]["exercises"]) == 200


def test_sheets_webhook_follows_apps_script_302_redirect():
    captured_payload: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "script.google.com":
            nonlocal captured_payload
            captured_payload = json.loads(request.content)
            return httpx.Response(
                302,
                headers={"location": "https://script.googleusercontent.com/macros/echo?user_content_key=abc"},
            )
        if request.url.host == "script.googleusercontent.com":
            return httpx.Response(200, json={"ok": True, "already_logged": True})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            already, err = await sheets.check_already_logged_via_webhook(
                "2026-12-24",
                webhook_url="https://script.google.com/macros/s/TEST/exec",
                webhook_secret="wh-secret",
                sheet_name="Sheet1",
                client=client,
            )
            return already, err

    already, err = asyncio.run(_run())
    assert err is None
    assert already is True
    assert captured_payload["action"] == "check"
    assert captured_payload["secret"] == "wh-secret"
    assert captured_payload["date"] == "2026-12-24"
    assert captured_payload["headers"] == sheets.SHEET_HEADERS
