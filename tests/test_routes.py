from __future__ import annotations

import time

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api import auth, forms, health, index


def _authed_client(monkeypatch) -> tuple[TestClient, str]:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "owner@gmail.com")
    monkeypatch.setenv("TIMEZONE", "America/Los_Angeles")

    now = int(time.time())
    session_data = {
        "email": "owner@gmail.com",
        "health_access_token": "health-tok-123",
        "health_refresh_token": "health-ref-123",
        "health_expires_at": now + 3600,
        "sheets_access_token": "sheets-tok-123",
        "sheets_refresh_token": "sheets-ref-123",
        "sheets_expires_at": now + 3600,
    }
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session_data))
    csrf = auth.generate_csrf_token("owner@gmail.com")
    return client, csrf


def test_healthz():
    client = TestClient(index.app)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_index_renders_prefilled_biometrics_and_already_logged_banner(monkeypatch):
    client, _csrf = _authed_client(monkeypatch)

    async def fake_biometrics(access_token, tz_name=None, target_date=None, client=None):
        assert access_token == "health-tok-123"
        return health.BiometricsResult(
            date_str="2026-12-24",
            bedtime="23:15",
            wake_time="07:00",
            hours_slept=7.58,
            hrv_ms=45.7,
            sleep_autofilled=True,
            hrv_autofilled=True,
            warnings=[],
        )

    async def fake_ensure_headers(access_token, **kwargs):
        assert access_token == "sheets-tok-123"
        return True, None

    async def fake_check_logged(access_token, today_str, **kwargs):
        assert access_token == "sheets-tok-123"
        return True, None

    monkeypatch.setattr(index.health, "fetch_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "ensure_headers", fake_ensure_headers)
    monkeypatch.setattr(index.sheets, "check_already_logged", fake_check_logged)

    resp = client.get("/")
    assert resp.status_code == 200
    assert "23:15" in resp.text
    assert "07:00" in resp.text
    assert "7.58" in resp.text
    assert "45.7" in resp.text
    assert "Already logged" in resp.text
    assert "Sleep auto-filled" in resp.text
    assert "HRV auto-filled" in resp.text
    assert "WORRY FREE" in resp.text
    assert "UNAFFECTED BY OTHERS" in resp.text
    assert "PESSIMISTIC" in resp.text
    assert "SLOW" in resp.text
    assert "Mental Speed or Decisiveness" in resp.text
    assert "Temperature Dysregulation" in resp.text
    assert "manifest.webmanifest" in resp.text
    assert "dr_draft_" in resp.text


def test_submit_happy_path_direct_post(monkeypatch):
    client, csrf = _authed_client(monkeypatch)
    appended_rows: list[list[str]] = []

    async def fake_doctor(submission, **kwargs):
        return forms.DoctorFormResult(
            mode="direct_post",
            submitted=True,
            prefill_url=None,
            status_code=200,
        )

    async def fake_append(access_token, row_values, **kwargs):
        assert access_token == "sheets-tok-123"
        appended_rows.append(row_values)
        return True, None

    monkeypatch.setattr(index.forms, "submit_doctor_form", fake_doctor)
    monkeypatch.setattr(index.sheets, "append_reflection", fake_append)

    resp = client.post(
        "/submit",
        data={
            "csrf_token": csrf,
            "date": "2026-12-24",
            "bedtime": "23:15",
            "wake_time": "07:00",
            "hours_slept": "7.58",
            "hrv_ms": "45.7",
            "anxiety": "2",
            "sensitivity": "1",
            "outlook": "7",
            "mental_speed": "8",
            "symptoms": ["Fatigue", "Headache"],
            "symptoms_other": "Dry eyes",
            "medication_change": "None",
            "notes": "Steady day with good focus",
            "resting_hr_bpm": "58",
            "sleep_deep_min": "75",
            "sleep_rem_min": "90",
            "sleep_awake_min": "10",
            "sleep_efficiency_pct": "97.8",
            "skin_temp_delta_c": "0.25",
            "respiratory_rate": "14.2",
            "spo2_pct": "97.5",
            "steps": "8432",
        },
    )
    assert resp.status_code == 200
    assert "Saved to Google Sheets:" in resp.text
    assert "Yes" in resp.text
    assert "localStorage.removeItem('dr_draft_'" in resp.text
    assert len(appended_rows) == 1
    assert len(appended_rows[0]) == 23
    assert appended_rows[0][:13] == [
        "2026-12-24",
        "23:15",
        "07:00",
        "7.58",
        "45.7",
        "2",
        "1",
        "7",
        "8",
        "Fatigue, Headache, Other: Dry eyes",
        "None",
        "Steady day with good focus",
        "Yes",
    ]
    assert appended_rows[0][14:] == [
        "58",
        "75",
        "90",
        "10",
        "97.8",
        "0.25",
        "14.2",
        "97.5",
        "8432",
    ]


def test_submit_fallback_shows_prefill_button(monkeypatch):
    client, csrf = _authed_client(monkeypatch)
    appended_rows: list[list[str]] = []

    async def fake_doctor(submission, **kwargs):
        return forms.DoctorFormResult(
            mode="direct_post",
            submitted=False,
            prefill_url="https://docs.google.com/forms/d/e/ABC/viewform?usp=pp_url&entry.333=7.58",
            status_code=302,
            error="Form requires sign-in",
        )

    async def fake_append(access_token, row_values, **kwargs):
        assert access_token == "sheets-tok-123"
        appended_rows.append(row_values)
        return True, None

    monkeypatch.setattr(index.forms, "submit_doctor_form", fake_doctor)
    monkeypatch.setattr(index.sheets, "append_reflection", fake_append)

    resp = client.post(
        "/submit",
        data={
            "csrf_token": csrf,
            "date": "2026-12-24",
            "bedtime": "23:15",
            "wake_time": "07:00",
            "hours_slept": "7.58",
            "hrv_ms": "",
            "anxiety": "3",
            "sensitivity": "2",
            "outlook": "5",
            "mental_speed": "6",
            "notes": "Tired after long afternoon meeting",
        },
    )
    assert resp.status_code == 200
    assert "Open Pre-filled Doctor Form" in resp.text
    assert "https://docs.google.com/forms/d/e/ABC/viewform?usp=pp_url" in resp.text
    assert appended_rows[0][12] == "No"


def test_submit_validation_error_returns_422(monkeypatch):
    client, csrf = _authed_client(monkeypatch)
    resp = client.post(
        "/submit",
        data={
            "csrf_token": csrf,
            "date": "not-a-date",
            "bedtime": "25:99",
            "wake_time": "07:00",
            "hours_slept": "30",
            "hrv_ms": "abc",
            "anxiety": "9",
            "sensitivity": "",
            "outlook": "15",
            "mental_speed": "",
            "symptoms": ["Fatigue"],
            "notes": "",
        },
    )
    assert resp.status_code == 422
    assert "Please fix the following" in resp.text
    assert "Anxiety" in resp.text
    assert "Sensitivity" in resp.text
    assert "Outlook" in resp.text
    assert "Mental Speed" in resp.text
    assert "reflection notes" in resp.text


def test_submit_rejects_bad_csrf(monkeypatch):
    client, _csrf = _authed_client(monkeypatch)
    resp = client.post(
        "/submit",
        data={
            "csrf_token": "bad-token",
            "date": "2026-12-24",
            "bedtime": "23:15",
            "wake_time": "07:00",
            "hours_slept": "7.5",
        },
    )
    assert resp.status_code == 403


def test_logout_clears_cookie(monkeypatch):
    client, _csrf = _authed_client(monkeypatch)
    resp = client.post("/auth/logout")
    assert resp.status_code == 200
    assert "Signed Out" in resp.text
    assert "Max-Age=0" in resp.headers.get("set-cookie", "")


def test_pwa_manifest_and_icons():
    client = TestClient(index.app)
    r_manifest = client.get("/manifest.webmanifest")
    assert r_manifest.status_code == 200
    assert "application/manifest+json" in r_manifest.headers["content-type"]
    data = r_manifest.json()
    assert data["display"] == "standalone"
    assert data["theme_color"] == "#577023"

    r_svg = client.get("/icon.svg")
    assert r_svg.status_code == 200
    assert "<svg" in r_svg.text

    r_fav = client.get("/favicon.ico")
    assert r_fav.status_code == 200

    for icon_path in ("/icon-192.png", "/icon-512.png"):
        r_png = client.get(icon_path)
        assert r_png.status_code == 200
        assert r_png.headers["content-type"] == "image/png"
        assert r_png.content.startswith(b"\x89PNG\r\n\x1a\n")


def test_index_caches_verified_headers_per_spreadsheet_and_tab(monkeypatch):
    client, _csrf = _authed_client(monkeypatch)
    monkeypatch.setenv("SPREADSHEET_ID", "cache-test-sheet-1")
    monkeypatch.setenv("SHEET_NAME", "Reflections")
    index.clear_verified_sheet_headers_cache()

    ensure_calls = 0
    check_calls = 0

    async def fake_biometrics(access_token, tz_name=None, target_date=None, client=None):
        return health.BiometricsResult(date_str="2026-12-24")

    async def fake_ensure_headers(access_token, **kwargs):
        nonlocal ensure_calls
        ensure_calls += 1
        return True, None

    async def fake_check_logged(access_token, today_str, **kwargs):
        nonlocal check_calls
        check_calls += 1
        return False, None

    monkeypatch.setattr(index.health, "fetch_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "ensure_headers", fake_ensure_headers)
    monkeypatch.setattr(index.sheets, "check_already_logged", fake_check_logged)

    assert client.get("/").status_code == 200
    assert client.get("/").status_code == 200
    assert ensure_calls == 1
    assert check_calls == 2

    # Switching SHEET_NAME triggers a fresh verification
    monkeypatch.setenv("SHEET_NAME", "Reflections2")
    assert client.get("/").status_code == 200
    assert ensure_calls == 2
    assert check_calls == 3
    index.clear_verified_sheet_headers_cache()


def test_index_short_circuits_check_already_logged_when_ensure_headers_network_fails(monkeypatch):
    client, _csrf = _authed_client(monkeypatch)
    monkeypatch.setenv("SPREADSHEET_ID", "hang-test-sheet-1")
    monkeypatch.setenv("SHEET_NAME", "Reflections")
    index.clear_verified_sheet_headers_cache()

    check_called = False

    async def fake_biometrics(access_token, tz_name=None, target_date=None, client=None):
        return health.BiometricsResult(date_str="2026-12-24")

    async def failing_ensure_headers(access_token, **kwargs):
        return False, "Network error updating Google Sheets headers: timed out"

    async def fail_if_check_called(access_token, today_str, **kwargs):
        nonlocal check_called
        check_called = True
        raise AssertionError("check_already_logged should be short-circuited after network error")

    monkeypatch.setattr(index.health, "fetch_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "ensure_headers", failing_ensure_headers)
    monkeypatch.setattr(index.sheets, "check_already_logged", fail_if_check_called)

    resp = client.get("/")
    assert resp.status_code == 200
    assert check_called is False
    assert "Network error updating Google Sheets headers" in resp.text
    index.clear_verified_sheet_headers_cache()
