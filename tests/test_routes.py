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

    monkeypatch.setattr(index.health, "fetch_core_biometrics", fake_biometrics)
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
    assert 'data-async-extra="1"' in resp.text
    assert "/api/biometrics/extra" in resp.text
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
            "sleep_light_min": "210",
            "active_zone_minutes": "42",
            "exercises": "Run 30m, Yoga 20m",
            "hr_min_bpm": "48",
            "hr_avg_bpm": "66",
            "hr_max_bpm": "152",
        },
    )
    assert resp.status_code == 200
    assert "Saved to Google Sheets:" in resp.text
    assert "Yes" in resp.text
    assert "localStorage.removeItem('dr_draft_'" in resp.text
    assert len(appended_rows) == 1
    assert len(appended_rows[0]) == 29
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
        "210",
        "42",
        "Run 30m, Yoga 20m",
        "48",
        "66",
        "152",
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

    monkeypatch.setattr(index.health, "fetch_core_biometrics", fake_biometrics)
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

    monkeypatch.setattr(index.health, "fetch_core_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "ensure_headers", failing_ensure_headers)
    monkeypatch.setattr(index.sheets, "check_already_logged", fail_if_check_called)

    resp = client.get("/")
    assert resp.status_code == 200
    assert check_called is False
    assert "Network error updating Google Sheets headers" in resp.text
    index.clear_verified_sheet_headers_cache()


def test_static_pwa_assets_preloaded_with_etag_and_304_not_modified():
    client = TestClient(index.app)
    for path in (
        "/manifest.webmanifest",
        "/icon.svg",
        "/favicon.ico",
        "/icon-192.png",
        "/icon-512.png",
    ):
        r1 = client.get(path)
        assert r1.status_code == 200, path
        etag = r1.headers.get("etag")
        assert etag and etag.startswith('"') and etag.endswith('"'), path
        assert r1.headers.get("cache-control") == "public, max-age=86400", path

        # Exact strong ETag -> 304 Not Modified with empty body
        r_exact = client.get(path, headers={"If-None-Match": etag})
        assert r_exact.status_code == 304, path
        assert r_exact.content == b""
        assert r_exact.headers.get("etag") == etag
        assert r_exact.headers.get("cache-control") == "public, max-age=86400"
        assert "content-encoding" not in r_exact.headers

        # Weak ETag comparison (RFC 9110 §13.1.2) -> 304
        r_weak = client.get(path, headers={"If-None-Match": f"W/{etag}"})
        assert r_weak.status_code == 304, path
        assert r_weak.content == b""

        # Multi-tag list -> 304
        r_list = client.get(path, headers={"If-None-Match": f'"other-tag", {etag}'})
        assert r_list.status_code == 304, path

        # Wildcard -> 304
        r_star = client.get(path, headers={"If-None-Match": "*"})
        assert r_star.status_code == 304, path

        # Stale ETag -> 200 full body
        r_stale = client.get(path, headers={"If-None-Match": '"stale-etag"'})
        assert r_stale.status_code == 200, path
        assert r_stale.content == r1.content


def test_gzip_compression_on_html_and_skips_small_responses(monkeypatch):
    client, _csrf = _authed_client(monkeypatch)

    async def fake_biometrics(access_token, tz_name=None, target_date=None, client=None):
        return health.BiometricsResult(date_str="2026-12-24")

    async def fake_ensure_headers(access_token, **kwargs):
        return True, None

    async def fake_check_logged(access_token, today_str, **kwargs):
        return False, None

    monkeypatch.setattr(index.health, "fetch_core_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "ensure_headers", fake_ensure_headers)
    monkeypatch.setattr(index.sheets, "check_already_logged", fake_check_logged)

    resp_html = client.get("/", headers={"Accept-Encoding": "gzip"})
    assert resp_html.status_code == 200
    assert resp_html.headers.get("content-encoding") == "gzip"
    assert "accept-encoding" in resp_html.headers.get("vary", "").lower()

    # Small /healthz JSON (< 500 bytes) should not be gzipped
    resp_small = client.get("/healthz", headers={"Accept-Encoding": "gzip"})
    assert resp_small.status_code == 200
    assert "content-encoding" not in resp_small.headers


def test_index_draft_autosave_debounces_and_flushes_on_lifecycle_events(monkeypatch):
    client, _csrf = _authed_client(monkeypatch)

    async def fake_biometrics(access_token, tz_name=None, target_date=None, client=None):
        return health.BiometricsResult(date_str="2026-12-24")

    async def fake_ensure_headers(access_token, **kwargs):
        return True, None

    async def fake_check_logged(access_token, today_str, **kwargs):
        return False, None

    monkeypatch.setattr(index.health, "fetch_core_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "ensure_headers", fake_ensure_headers)
    monkeypatch.setattr(index.sheets, "check_already_logged", fake_check_logged)

    resp = client.get("/")
    assert resp.status_code == 200
    html_text = resp.text
    assert "DRAFT_DEBOUNCE_MS" in html_text
    assert "scheduleDraftSave" in html_text
    assert "flushDraft" in html_text
    assert "visibilitychange" in html_text
    assert "pagehide" in html_text
    assert "lastSavedPayload" in html_text
    assert "lastStatusMsg" in html_text


def test_pure_asgi_session_middleware_replaces_base_http_and_works_with_gzip(monkeypatch):
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.middleware.gzip import GZipMiddleware

    middleware_classes = [m.cls for m in index.app.user_middleware]
    assert BaseHTTPMiddleware not in middleware_classes
    assert index.PersistRefreshedSessionMiddleware in middleware_classes
    assert GZipMiddleware in middleware_classes

    # Verify refreshed session Set-Cookie survives gzipped response end-to-end
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "owner@gmail.com")
    monkeypatch.setenv("TIMEZONE", "America/Los_Angeles")

    now = int(time.time())
    session = {
        "email": "owner@gmail.com",
        "health_access_token": "old-h",
        "health_refresh_token": "h-ref",
        "health_expires_at": now + 10,  # triggers refresh
        "sheets_access_token": "valid-s",
        "sheets_refresh_token": "s-ref",
        "sheets_expires_at": now + 3600,
    }

    async def fake_refresh(refresh_token, client=None):
        return {"access_token": "refreshed-h", "expires_in": 3600}

    async def fake_biometrics(access_token, tz_name=None, target_date=None, client=None):
        assert access_token == "refreshed-h"
        return health.BiometricsResult(date_str="2026-12-24")

    async def fake_ensure_headers(access_token, **kwargs):
        return True, None

    async def fake_check_logged(access_token, today_str, **kwargs):
        return False, None

    monkeypatch.setattr(auth, "refresh_access_token", fake_refresh)
    monkeypatch.setattr(index.health, "fetch_core_biometrics", fake_biometrics)
    monkeypatch.setattr(index.sheets, "ensure_headers", fake_ensure_headers)
    monkeypatch.setattr(index.sheets, "check_already_logged", fake_check_logged)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))
    resp = client.get("/", headers={"Accept-Encoding": "gzip"})
    assert resp.status_code == 200
    assert resp.headers.get("content-encoding") == "gzip"
    assert auth.COOKIE_NAME in resp.cookies
    updated = auth.decrypt_session(resp.cookies[auth.COOKIE_NAME])
    assert updated["health_access_token"] == "refreshed-h"
    assert updated["sheets_access_token"] == "valid-s"

    # Non-refreshed follow-up request does not emit Set-Cookie
    client2 = TestClient(index.app, follow_redirects=False)
    client2.cookies.set(auth.COOKIE_NAME, resp.cookies[auth.COOKIE_NAME])
    resp2 = client2.get("/", headers={"Accept-Encoding": "gzip"})
    assert resp2.status_code == 200
    assert "set-cookie" not in resp2.headers


def test_api_biometrics_extra_oauth_partial_failure_and_no_store(monkeypatch):
    client, _csrf = _authed_client(monkeypatch)

    async def fake_extra(access_token, target_date=None, client=None):
        assert access_token == "health-tok-123"
        assert target_date is not None and target_date.isoformat() == "2026-12-24"
        return health.ExtraBiometricsResult(
            date_str="2026-12-24",
            metrics={
                "resting_hr_bpm": "56",
                "active_zone_minutes": "42",
                "exercises": "Run 30m",
                "hr_min_bpm": "48",
                "hr_avg_bpm": "64",
                "hr_max_bpm": "148",
            },
            failed=["skin_temp_delta_c", "spo2_pct"],
        )

    monkeypatch.setattr(index.health, "fetch_extra_biometrics", fake_extra)

    resp = client.get("/api/biometrics/extra?target_date=2026-12-24")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.json() == {
        "date": "2026-12-24",
        "metrics": {
            "resting_hr_bpm": "56",
            "active_zone_minutes": "42",
            "exercises": "Run 30m",
            "hr_min_bpm": "48",
            "hr_avg_bpm": "64",
            "hr_max_bpm": "148",
        },
        "failed": ["skin_temp_delta_c", "spo2_pct"],
    }


def test_api_biometrics_extra_invalid_date_returns_400(monkeypatch):
    client, _csrf = _authed_client(monkeypatch)

    async def fail_if_called(*args, **kwargs):
        raise AssertionError("fetch_extra_biometrics must not run for invalid target_date")

    monkeypatch.setattr(index.health, "fetch_extra_biometrics", fail_if_called)

    r_fmt = client.get("/api/biometrics/extra?target_date=12/24/2026")
    assert r_fmt.status_code == 400
    assert "Invalid target_date format" in r_fmt.json()["error"]

    r_cal = client.get("/api/biometrics/extra?target_date=2026-02-30")
    assert r_cal.status_code == 400
    assert "Invalid calendar date" in r_cal.json()["error"]


def test_api_biometrics_extra_unauthenticated_and_disallowed_email_return_401_json(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "owner@gmail.com")

    unauth_client = TestClient(index.app, follow_redirects=False)
    r_unauth = unauth_client.get("/api/biometrics/extra")
    assert r_unauth.status_code == 401
    assert r_unauth.json() == {"error": "Authentication required"}
    assert "location" not in r_unauth.headers

    now = int(time.time())
    bad_session = {
        "email": "intruder@gmail.com",
        "health_access_token": "tok",
        "health_refresh_token": "ref",
        "health_expires_at": now + 3600,
    }
    bad_client = TestClient(index.app, follow_redirects=False)
    bad_client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(bad_session))
    r_bad = bad_client.get("/api/biometrics/extra")
    assert r_bad.status_code == 401
    assert r_bad.json() == {"error": "Authentication required"}
    assert "Max-Age=0" in r_bad.headers.get("set-cookie", "")


def test_api_biometrics_extra_bridge_mode_returns_cached_metrics_without_health_api(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "owner@gmail.com")
    monkeypatch.setenv("TIMEZONE", "America/Los_Angeles")

    async def fail_health(*args, **kwargs):
        raise AssertionError("Bridge mode must not call Google Health API")

    monkeypatch.setattr(index.health, "fetch_extra_biometrics", fail_health)

    session = {
        "mode": "bridge",
        "email": "owner@gmail.com",
        "expires_at": int(time.time()) + 3600,
        "bridge_biometrics": {
            "date": "2026-12-24",
            "sleep_light_min": "185",
            "hr_min_bpm": "49",
            "exercises": "Walk 40m",
            "steps": "7200",
            "active_zone_minutes": "",
        },
    }
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))

    resp = client.get("/api/biometrics/extra")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.json() == {
        "date": "2026-12-24",
        "metrics": {
            "sleep_light_min": "185",
            "hr_min_bpm": "49",
            "exercises": "Walk 40m",
            "steps": "7200",
        },
        "failed": [],
    }


def test_api_biometrics_extra_refreshes_expired_health_token(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "owner@gmail.com")
    monkeypatch.setenv("TIMEZONE", "America/Los_Angeles")

    now = int(time.time())
    session = {
        "email": "owner@gmail.com",
        "health_access_token": "expired-h",
        "health_refresh_token": "h-refresh",
        "health_expires_at": now + 5,
        "sheets_access_token": "valid-s",
        "sheets_refresh_token": "s-refresh",
        "sheets_expires_at": now + 3600,
    }

    async def fake_refresh(refresh_token, client=None):
        assert refresh_token == "h-refresh"
        return {"access_token": "fresh-h-token", "expires_in": 3600}

    async def fake_extra(access_token, target_date=None, client=None):
        assert access_token == "fresh-h-token"
        return health.ExtraBiometricsResult(
            date_str="2026-12-24",
            metrics={"steps": "9001"},
            failed=[],
        )

    monkeypatch.setattr(auth, "refresh_access_token", fake_refresh)
    monkeypatch.setattr(index.health, "fetch_extra_biometrics", fake_extra)

    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))
    resp = client.get("/api/biometrics/extra?target_date=2026-12-24")
    assert resp.status_code == 200
    assert resp.json() == {"date": "2026-12-24", "metrics": {"steps": "9001"}, "failed": []}
    assert auth.COOKIE_NAME in resp.cookies
    updated = auth.decrypt_session(resp.cookies[auth.COOKIE_NAME])
    assert updated["health_access_token"] == "fresh-h-token"
    assert updated["sheets_access_token"] == "valid-s"
