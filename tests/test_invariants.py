from __future__ import annotations

import asyncio
import json
import time
import xml.etree.ElementTree as ET
from datetime import date
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api import auth, forms, health, index, insights, sheets


def _base_env(monkeypatch) -> str:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "owner@gmail.com")
    monkeypatch.setenv("BRIDGE_API_KEY", "bridge-secret-key")
    monkeypatch.setenv("TIMEZONE", "America/Los_Angeles")
    return key


# ---------------------------------------------------------------------------
# 1. Schema & Data-Boundary Invariants
# ---------------------------------------------------------------------------


def test_sheet_headers_and_insights_mapping_stay_in_sync():
    metadata_cols = {"doctor submitted", "submitted at"}
    for col in sheets.SHEET_HEADERS:
        lower = col.strip().lower()
        if lower in metadata_cols:
            continue
        assert lower in insights.HEADER_TO_KEY, (
            f"Sheet column {col!r} is missing from insights.HEADER_TO_KEY"
        )

    mapped_keys = set(insights.HEADER_TO_KEY.values())
    for key, _label, _unit, _decimals in insights.METRIC_DEFS:
        assert key in mapped_keys, f"Metric {key!r} has no header mapping in HEADER_TO_KEY"

    for extra_key in index.EXTRA_METRIC_KEYS:
        assert extra_key in mapped_keys, f"Extra metric {extra_key!r} missing from HEADER_TO_KEY"
        assert extra_key in index.EXTRA_METRIC_LABELS, (
            f"Extra metric {extra_key!r} missing display label in EXTRA_METRIC_LABELS"
        )

    assert len(sheets.SHEET_HEADER_NOTES) == len(sheets.SHEET_HEADERS)
    assert all(isinstance(note, str) and note.strip() for note in sheets.SHEET_HEADER_NOTES)
    assert (
        len(sheets.SHEET_HEADERS) - sheets.SECONDARY_BIOMETRIC_START_COL
        == len(index.EXTRA_METRIC_KEYS)
    )
    assert health.SECONDARY_BIOMETRIC_KEYS == index.EXTRA_METRIC_KEYS


def test_submit_row_round_trips_losslessly_through_insights_parser(monkeypatch):
    _base_env(monkeypatch)
    captured_rows: list[list[str]] = []

    async def fake_doctor(submission, **kwargs):
        return forms.DoctorFormResult(mode="direct_post", submitted=True, prefill_url=None, status_code=200)

    async def fake_append(access_token, row_values, **kwargs):
        captured_rows.append(row_values)
        return True, None

    monkeypatch.setattr(index.forms, "submit_doctor_form", fake_doctor)
    monkeypatch.setattr(index.sheets, "append_reflection", fake_append)

    now = int(time.time())
    session = {
        "email": "owner@gmail.com",
        "health_access_token": "h-tok",
        "health_refresh_token": "h-ref",
        "health_expires_at": now + 3600,
        "sheets_access_token": "s-tok",
        "sheets_refresh_token": "s-ref",
        "sheets_expires_at": now + 3600,
    }
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))
    csrf = auth.generate_csrf_token("owner@gmail.com")

    payload = {
        "csrf_token": csrf,
        "date": "2026-12-25",
        "bedtime": "23:15",
        "wake_time": "07:05",
        "hours_slept": "7.50",
        "hrv_ms": "46.2",
        "anxiety": "2",
        "sensitivity": "1",
        "outlook": "8",
        "mental_speed": "7",
        "symptoms": ["Fatigue", "Headache"],
        "symptoms_other": "Dry eyes",
        "medication_change": "None",
        "notes": "Steady day with good sleep",
        "resting_hr_bpm": "56",
        "sleep_deep_min": "80",
        "sleep_rem_min": "95",
        "sleep_awake_min": "12",
        "sleep_efficiency_pct": "97.4",
        "skin_temp_delta_c": "-0.15",
        "respiratory_rate": "14.1",
        "spo2_pct": "98.0",
        "steps": "9321",
        "sleep_light_min": "210",
        "active_zone_minutes": "38",
        "exercises": "Walk 30m, Strength 45m",
        "hr_min_bpm": "48",
        "hr_avg_bpm": "66",
        "hr_max_bpm": "145",
    }
    resp = client.post("/submit", data=payload)
    assert resp.status_code == 200
    assert len(captured_rows) == 1
    row = captured_rows[0]
    assert len(row) == len(sheets.SHEET_HEADERS)

    parsed = insights.parse_sheet_rows([sheets.SHEET_HEADERS, row])
    assert len(parsed) == 1
    entry = parsed[0]
    assert entry["date"] == "2026-12-25"
    assert entry["bedtime"] == "23:15"
    assert entry["wake_time"] == "07:05"
    assert entry["hours_slept"] == "7.50"
    assert entry["hrv_ms"] == "46.2"
    assert entry["anxiety"] == "2"
    assert entry["sensitivity"] == "1"
    assert entry["outlook"] == "8"
    assert entry["mental_speed"] == "7"
    assert entry["symptoms"] == "Fatigue, Headache, Other: Dry eyes"
    assert entry["medication_change"] == "None"
    assert entry["notes"] == "Steady day with good sleep"
    for extra_key in index.EXTRA_METRIC_KEYS:
        assert entry[extra_key] == payload[extra_key]


def test_private_extra_metrics_never_leak_to_doctor_form(monkeypatch):
    _base_env(monkeypatch)
    seen_doctor_submissions: list[dict] = []

    async def fake_doctor(submission, **kwargs):
        seen_doctor_submissions.append(dict(submission))
        return forms.DoctorFormResult(mode="direct_post", submitted=True, prefill_url=None, status_code=200)

    async def fake_append(access_token, row_values, **kwargs):
        return True, None

    monkeypatch.setattr(index.forms, "submit_doctor_form", fake_doctor)
    monkeypatch.setattr(index.sheets, "append_reflection", fake_append)

    now = int(time.time())
    session = {
        "email": "owner@gmail.com",
        "health_access_token": "h-tok",
        "health_refresh_token": "h-ref",
        "health_expires_at": now + 3600,
        "sheets_access_token": "s-tok",
        "sheets_refresh_token": "s-ref",
        "sheets_expires_at": now + 3600,
    }
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))
    csrf = auth.generate_csrf_token("owner@gmail.com")

    resp = client.post(
        "/submit",
        data={
            "csrf_token": csrf,
            "date": "2026-12-25",
            "bedtime": "23:00",
            "wake_time": "07:00",
            "hours_slept": "8.00",
            "anxiety": "1",
            "sensitivity": "1",
            "outlook": "8",
            "mental_speed": "7",
            "notes": "Private metrics stay private",
            **{k: "42" for k in index.EXTRA_METRIC_KEYS},
        },
    )
    assert resp.status_code == 200
    assert len(seen_doctor_submissions) == 1
    leaked = set(seen_doctor_submissions[0].keys()) & set(index.EXTRA_METRIC_KEYS)
    assert leaked == set(), f"Private extra metrics leaked to doctor form: {leaked}"

    # Even if an unmapped extra key were passed directly to build_form_items, it is ignored
    items = forms.build_form_items(
        {"notes": "ok", "resting_hr_bpm": "55"},
        {"notes": "entry.1000008"},
    )
    assert items == [("entry.1000008", "ok")]


# ---------------------------------------------------------------------------
# 2. Auth, OAuth Isolation & Security Invariants
# ---------------------------------------------------------------------------


def test_oauth_health_and_sheets_scopes_are_strictly_isolated(monkeypatch):
    _base_env(monkeypatch)
    # Google Health API v4 rejects tokens containing the spreadsheets scope ("wise")
    assert all("spreadsheets" not in s for s in auth.HEALTH_OAUTH_SCOPES)
    assert all("googlehealth." not in s for s in auth.SHEETS_OAUTH_SCOPES)

    for scope_list in (auth.HEALTH_OAUTH_SCOPES, auth.SHEETS_OAUTH_SCOPES):
        url = auth.build_google_auth_url(state="s", scopes=scope_list)
        params = parse_qs(urlparse(url).query)
        assert "include_granted_scopes" not in params


def test_single_user_email_lock_enforced_across_all_protected_routes_and_modes(monkeypatch):
    _base_env(monkeypatch)
    now = int(time.time())
    disallowed_sessions = [
        {
            "email": "other-user@gmail.com",
            "health_access_token": "h",
            "health_refresh_token": "hr",
            "health_expires_at": now + 3600,
            "sheets_access_token": "s",
            "sheets_refresh_token": "sr",
            "sheets_expires_at": now + 3600,
        },
        {
            "mode": "bridge",
            "email": "other-user@gmail.com",
            "expires_at": now + 3600,
            "bridge_biometrics": {},
        },
    ]

    for bad_session in disallowed_sessions:
        client = TestClient(index.app, follow_redirects=False)
        client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(bad_session))
        for method, path in (
            ("GET", "/"),
            ("POST", "/submit"),
            ("GET", "/insights"),
            ("POST", "/insights/generate"),
        ):
            resp = client.request(method, path)
            assert resp.status_code == 303, f"{method} {path} did not reject {bad_session}"
            assert resp.headers["location"] == "/auth/login"
            assert "Max-Age=0" in resp.headers.get("set-cookie", "")


def test_expired_bridge_session_is_rejected_and_cleared(monkeypatch):
    _base_env(monkeypatch)
    expired = {
        "mode": "bridge",
        "email": "owner@gmail.com",
        "expires_at": int(time.time()) - 1,
        "bridge_biometrics": {},
    }
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(expired))
    resp = client.get("/")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/auth/login"
    assert "Max-Age=0" in resp.headers.get("set-cookie", "")


def test_weekly_digest_fails_closed_without_secret_or_valid_bearer(monkeypatch):
    _base_env(monkeypatch)
    monkeypatch.delenv("DIGEST_CRON_SECRET", raising=False)
    side_effect_called = False

    async def fail_side_effect(*args, **kwargs):
        nonlocal side_effect_called
        side_effect_called = True
        raise AssertionError("Should not run side effects when unauthorized")

    monkeypatch.setattr(index.insights, "generate_llm_summary", fail_side_effect)
    monkeypatch.setattr(index.sheets, "send_digest_email_via_webhook", fail_side_effect)

    client = TestClient(index.app)
    assert client.post("/api/digest/weekly").status_code == 500
    assert side_effect_called is False

    monkeypatch.setenv("DIGEST_CRON_SECRET", "real-secret")
    assert client.post("/api/digest/weekly").status_code == 401
    assert (
        client.post("/api/digest/weekly", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )
    assert side_effect_called is False


def test_fernet_cookie_handles_simplecookie_quotes_and_stays_under_4kb(monkeypatch):
    _base_env(monkeypatch)
    realistic_session = {
        "email": "owner@gmail.com",
        "health_access_token": "ya29." + "a" * 240,
        "health_refresh_token": "1//" + "b" * 110,
        "health_expires_at": int(time.time()) + 3600,
        "sheets_access_token": "ya29." + "c" * 240,
        "sheets_refresh_token": "1//" + "d" * 110,
        "sheets_expires_at": int(time.time()) + 3600,
    }
    token = auth.encrypt_session(realistic_session)
    assert len(token) < 2500
    assert auth.decrypt_session(token) == realistic_session
    assert auth.decrypt_session(f'"{token}"') == realistic_session


def test_bridge_hmac_tamper_future_replay_and_extra_isolation(monkeypatch):
    _base_env(monkeypatch)
    now_ts = str(int(time.time()))
    sig_no_extra = auth.compute_bridge_signature(now_ts, "2026-12-25", "23:00", "07:00", "8.00", "45.0")

    # Injecting extra JSON into a signature computed without extra must fail
    assert not auth.verify_bridge_signature(
        now_ts, "2026-12-25", "23:00", "07:00", "8.00", "45.0", sig_no_extra, extra='{"steps":"99999"}'
    )
    # Tampering any canonical field must fail
    assert not auth.verify_bridge_signature(
        now_ts, "2026-12-26", "23:00", "07:00", "8.00", "45.0", sig_no_extra
    )
    assert not auth.verify_bridge_signature(
        now_ts, "2026-12-25", "22:59", "07:00", "8.00", "45.0", sig_no_extra
    )
    # Future timestamp beyond max_age_seconds must also fail
    future_ts = str(int(time.time()) + 600)
    future_sig = auth.compute_bridge_signature(future_ts, "2026-12-25", "23:00", "07:00", "8.00", "45.0")
    assert not auth.verify_bridge_signature(
        future_ts, "2026-12-25", "23:00", "07:00", "8.00", "45.0", future_sig
    )


# ---------------------------------------------------------------------------
# 3. Google Health API v4 Protocol Invariants
# ---------------------------------------------------------------------------


def test_health_filters_obey_v4_syntax_rules():
    requests_seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        return httpx.Response(200, json={"dataPoints": [], "rollupDataPoints": []})

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            await health.fetch_biometrics("tok", target_date=date(2026, 12, 25), client=client)

    asyncio.run(_run())

    sleep_req = next(r for r in requests_seen if "/sleep/dataPoints" in r.url.path)
    sleep_filter = sleep_req.url.params["filter"]
    assert "sleep.interval.civil_end_time >=" in sleep_filter
    assert "sleep.interval.civil_end_time <" in sleep_filter
    assert " AND " in sleep_filter
    assert "start_time" not in sleep_filter
    assert " OR " not in sleep_filter
    assert int(sleep_req.url.params["pageSize"]) <= 25

    exercise_req = next(r for r in requests_seen if "/exercise/dataPoints" in r.url.path)
    exercise_filter = exercise_req.url.params["filter"]
    assert "exercise.interval.civil_start_time >=" in exercise_filter
    assert "exercise.interval.civil_start_time <" in exercise_filter
    assert " AND " in exercise_filter
    assert " OR " not in exercise_filter
    assert int(exercise_req.url.params["pageSize"]) <= 25

    for req in requests_seen:
        if "filter" in req.url.params:
            prefix = req.url.params["filter"].split(".", 1)[0]
            assert "-" not in prefix, f"Hyphenated filter prefix breaks v4 AIP-160: {prefix}"


def test_sleep_picks_latest_main_sleep_and_coerces_string_or_int_protobufs():
    def _make_response(minutes_asleep, minutes_in_period):
        return httpx.Response(
            200,
            json={
                "dataPoints": [
                    {
                        "sleep": {
                            "interval": {
                                "startTime": "2026-12-25T20:00:00Z",
                                "endTime": "2026-12-25T21:00:00Z",
                            },
                            "summary": {"minutesAsleep": minutes_asleep},
                            "metadata": {"mainSleep": False},
                        }
                    },
                    {
                        "sleep": {
                            "interval": {
                                "startTime": "2026-12-25T06:00:00Z",
                                "endTime": "2026-12-25T13:00:00Z",
                            },
                            "summary": {"minutesAsleep": "300", "minutesInSleepPeriod": "320"},
                            "metadata": {"mainSleep": True},
                        }
                    },
                    {
                        "sleep": {
                            "interval": {
                                "startTime": "2026-12-25T07:00:00Z",
                                "endTime": "2026-12-25T15:00:00Z",
                            },
                            "summary": {
                                "minutesAsleep": minutes_asleep,
                                "minutesInSleepPeriod": minutes_in_period,
                            },
                            "metadata": {"mainSleep": True},
                        }
                    },
                ]
            },
        )

    async def _run(m_asleep, m_period):
        transport = httpx.MockTransport(lambda req: _make_response(m_asleep, m_period))
        async with httpx.AsyncClient(transport=transport) as client:
            return await health.fetch_sleep("tok", date(2026, 12, 25), health.get_local_date("UTC")[1], client)

    str_data, str_err = asyncio.run(_run("450", "480"))
    int_data, int_err = asyncio.run(_run(450, 480))
    assert str_err is None and int_err is None
    assert str_data == int_data
    assert str_data["hours_slept"] == 7.5
    assert str_data["sleep_efficiency_pct"] == 93.8
    assert str_data["wake_time"] == "15:00"


def test_secondary_biometrics_failures_never_pollute_warnings():
    def handler(request: httpx.Request) -> httpx.Response:
        if "/sleep/dataPoints" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "sleep": {
                                "interval": {
                                    "startTime": "2026-12-25T07:00:00Z",
                                    "endTime": "2026-12-25T15:00:00Z",
                                },
                                "summary": {"minutesAsleep": "450"},
                                "metadata": {"mainSleep": True},
                            }
                        }
                    ]
                },
            )
        if "daily-heart-rate-variability" in request.url.path:
            return httpx.Response(
                200,
                json={"dataPoints": [{"dailyHeartRateVariability": {"averageHeartRateVariabilityMilliseconds": 44.0}}]},
            )
        return httpx.Response(500, text="Boom")

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await health.fetch_biometrics("tok", target_date=date(2026, 12, 25), client=client)

    result = asyncio.run(_run())
    assert result.sleep_autofilled is True
    assert result.hrv_autofilled is True
    assert result.warnings == []


# ---------------------------------------------------------------------------
# 4. Google Sheets Safety Invariants
# ---------------------------------------------------------------------------


def test_format_range_quotes_special_characters_and_escapes_apostrophes():
    assert unquote(sheets._format_range("daily-reflection-sheet", "A:A")) == "'daily-reflection-sheet'!A:A"
    assert unquote(sheets._format_range("Chris's Sheet", "A1:W1")) == "'Chris''s Sheet'!A1:W1"


def test_ensure_headers_never_overwrites_existing_data_even_on_sheet_id_zero():
    sequence: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        if request.method == "GET" and f"A1%3A{sheets.SHEET_END_COL}1" in path:
            sequence.append("GET_ROW1")
            return httpx.Response(200, json={"values": [["2026-12-25", "23:00"]]})
        if request.method == "GET":
            sequence.append("GET_META")
            return httpx.Response(
                200,
                json={"sheets": [{"properties": {"sheetId": 0, "title": "Sheet1"}}]},
            )
        if request.method == "POST" and ":batchUpdate" in path:
            body = json.loads(request.content)
            assert body["requests"][0]["insertDimension"]["range"]["sheetId"] == 0
            sequence.append("INSERT_ROW")
            return httpx.Response(200, json={})
        if request.method == "PUT":
            sequence.append("PUT_HEADERS")
            return httpx.Response(200, json={"updatedRows": 1})
        return httpx.Response(500)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await sheets.ensure_headers("tok", spreadsheet_id="sid", sheet_name="Sheet1", client=client)

    ok, err = asyncio.run(_run())
    assert ok is True and err is None
    assert sequence == ["GET_ROW1", "GET_META", "INSERT_ROW", "PUT_HEADERS"]


# ---------------------------------------------------------------------------
# 5. Doctor Form & Input Validation Invariants
# ---------------------------------------------------------------------------


def test_form_split_and_prefill_url_round_trip_times_and_dates():
    items = forms.build_form_items(
        {"date": "2026-12-05", "bedtime": "9:05", "wake_time": "7:02"},
        {
            "date_year": "entry.1_year",
            "date_month": "entry.1_month",
            "date_day": "entry.1_day",
            "bedtime_hour": "entry.2_hour",
            "bedtime_minute": "entry.2_minute",
            "wake_hour": "entry.3_hour",
            "wake_minute": "entry.3_minute",
        },
    )
    url = forms.build_prefill_url("FID", items)
    params = parse_qs(urlparse(url).query)
    assert params["entry.1"] == ["2026-12-05"]
    assert params["entry.2"] == ["09:05"]
    assert params["entry.3"] == ["07:02"]


def test_symptoms_other_works_even_with_no_checkboxes_selected():
    items = forms.build_form_items(
        {"symptoms": [], "symptoms_other": "Ring ears"},
        {"symptoms": "entry.1641528335"},
    )
    assert items == [
        ("entry.1641528335", "__other_option__"),
        ("entry.1641528335.other_option_response", "Ring ears"),
    ]


def test_submission_validation_boundaries_and_symptom_allowlist():
    cleaned, errors = index._validate_submission(
        date_val="2026-12-25",
        bedtime="00:00",
        wake_time="23:59",
        hours_slept="0",
        hrv_ms="0",
        anxiety="0",
        sensitivity="5",
        outlook="0",
        mental_speed="10",
        symptoms=["Fatigue", "BOGUS_SYMPTOM", "Fatigue", "Headache"],
        symptoms_other="",
        medication_change="",
        notes="Boundary check",
    )
    assert errors == {}
    assert cleaned["symptoms"] == ["Fatigue", "Headache"]
    assert cleaned["hours_slept"] == "0.00"
    assert cleaned["hrv_ms"] == "0.0"

    _c2, upper_errors = index._validate_submission(
        date_val="2026-12-25",
        bedtime="23:00",
        wake_time="07:00",
        hours_slept="24",
        hrv_ms="500",
        anxiety="5",
        sensitivity="0",
        outlook="10",
        mental_speed="0",
        symptoms=[],
        symptoms_other="",
        medication_change="",
        notes="Upper bound check",
    )
    assert upper_errors == {}

    _c3, out_of_range = index._validate_submission(
        date_val="2026-12-25",
        bedtime="24:00",
        wake_time="07:60",
        hours_slept="24.01",
        hrv_ms="500.1",
        anxiety="6",
        sensitivity="-1",
        outlook="11",
        mental_speed="-1",
        symptoms=[],
        symptoms_other="",
        medication_change="",
        notes="   ",
    )
    assert set(out_of_range.keys()) == {
        "bedtime",
        "wake_time",
        "hours_slept",
        "hrv_ms",
        "anxiety",
        "sensitivity",
        "outlook",
        "mental_speed",
        "notes",
    }


# ---------------------------------------------------------------------------
# 6. Insights & Sparkline Mathematical/Security Invariants
# ---------------------------------------------------------------------------


def test_trend_window_boundaries_exclude_day_31_and_future_dates():
    today = date(2026, 12, 25)
    entries = [
        {"date": "2026-11-25", "hours_slept": "1.0"},  # today - 30 (excluded from 30d)
        {"date": "2026-11-26", "hours_slept": "6.0"},  # today - 29 (included in 30d)
        {"date": "2026-12-18", "hours_slept": "7.0"},  # today - 7  (30d only, not 7d)
        {"date": "2026-12-19", "hours_slept": "8.0"},  # today - 6  (included in 7d & 30d)
        {"date": "2026-12-25", "hours_slept": "9.0"},  # today      (included in 7d & 30d)
        {"date": "2026-12-26", "hours_slept": "12.0"}, # future     (excluded)
    ]
    stats = insights.compute_trend_stats(entries, today=today)
    assert stats.entries_7d == 2
    assert stats.entries_30d == 4
    sleep_stat = next(m for m in stats.metrics if m.key == "hours_slept")
    assert sleep_stat.avg_7d == 8.5
    assert sleep_stat.avg_30d == 7.5


def test_circular_time_average_across_midnight_and_daytime():
    assert insights._average_hhmm(["23:45", "00:15"]) == "00:00"
    assert insights._average_hhmm(["23:00", "01:00"]) == "00:00"
    assert insights._average_hhmm(["06:30", "07:30"]) == "07:00"
    assert insights._average_hhmm(["bad-time", ""]) is None


def test_metric_stat_delta_and_minmax_invariants():
    entries = [
        {"date": "2026-12-05", "hours_slept": "5.5", "hrv_ms": "38.0", "anxiety": "4", "outlook": "4"},
        {"date": "2026-12-20", "hours_slept": "7.2", "hrv_ms": "45.5", "anxiety": "2", "outlook": "7"},
        {"date": "2026-12-25", "hours_slept": "8.1", "hrv_ms": "51.0", "anxiety": "1", "outlook": "9"},
    ]
    stats = insights.compute_trend_stats(entries, today=date(2026, 12, 25))
    for m in stats.metrics:
        assert m.min_30d <= m.avg_30d <= m.max_30d
        if m.avg_7d is not None and m.avg_30d is not None:
            assert m.delta == round(m.avg_7d - m.avg_30d, m.decimals)


def test_sparkline_svg_is_well_formed_xml_and_coordinates_stay_in_bounds():
    start = date(2026, 11, 26)
    end = date(2026, 12, 25)
    width, height = 128, 30
    datasets = [
        [(date(2026, 11, 26), -1.5), (date(2026, 12, 10), 0.2), (date(2026, 12, 25), 0.8)],
        [(date(2026, 12, 20), 5.0), (date(2026, 12, 25), 5.0)],
        [(date(2026, 12, 25), 7.0)],
    ]
    for series in datasets:
        svg = insights.build_sparkline_svg(
            series=series,
            start_date=start,
            end_date=end,
            med_dates={date(2026, 12, 10)},
            label='Test "Metric"',
            width=width,
            height=height,
        )
        root = ET.fromstring(svg)
        assert root.tag == "svg"
        for elem in root.iter():
            for attr in ("cx", "x1", "x2"):
                if attr in elem.attrib:
                    assert 0.0 <= float(elem.attrib[attr]) <= width
            for attr in ("cy", "y1", "y2"):
                if attr in elem.attrib:
                    assert 0.0 <= float(elem.attrib[attr]) <= height


def test_markdown_and_email_html_escape_xss_payloads():
    malicious = '## <script>alert(1)</script>\n- <img src=x onerror="alert(2)">\n**safe**'
    rendered = insights.render_markdown_to_html(malicious)
    assert "<script>" not in rendered
    assert "<img " not in rendered
    assert "&lt;script&gt;" in rendered
    assert "<strong>safe</strong>" in rendered

    stats = insights.TrendStats(as_of_date="2026-12-25", entries_7d=1, entries_30d=1)
    _subj, _text, body_html = insights.build_digest_email(stats, malicious, 'gemini/<script>')
    assert "<script>" not in body_html
    assert "<img " not in body_html
