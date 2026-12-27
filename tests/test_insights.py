from __future__ import annotations

import asyncio
import json
import time
from datetime import date

import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api import auth, index, insights, sheets

SAMPLE_ROWS = [
    sheets.SHEET_HEADERS,
    [
        "2026-12-01",
        "23:30",
        "07:00",
        "7.0",
        "42.0",
        "3",
        "2",
        "5",
        "6",
        "Fatigue, Headache",
        "Started 10mg",
        "Tired morning",
        "Yes",
        "2026-12-01T20:10:00-08:00",
        "60",
        "65",
        "80",
        "20",
        "92.0",
        "0.30",
        "15.0",
        "97.0",
        "6200",
    ],
    [
        "2026-12-23",
        "23:30",
        "07:00",
        "7.5",
        "48.0",
        "2",
        "1",
        "7",
        "7",
        "Fatigue",
        "None",
        "Good walk outside",
        "Yes",
        "2026-12-23T20:10:00-08:00",
        "57",
        "75",
        "95",
        "10",
        "96.5",
        "-0.05",
        "14.1",
        "97.8",
        "9100",
    ],
    # Duplicate date on 2026-12-24; second row should win
    [
        "2026-12-24",
        "00:30",
        "08:00",
        "6.0",
        "40.0",
        "4",
        "3",
        "4",
        "5",
        "Headache",
        "",
        "Old row",
        "No",
        "2026-12-24T19:00:00-08:00",
        "", "", "", "", "", "", "", "", "",
    ],
    [
        "2026-12-24",
        "00:30",
        "08:00",
        "8.0",
        "50.0",
        "1",
        "1",
        "8",
        "8",
        "Fatigue",
        "None",
        "Rested after holiday",
        "Yes",
        "2026-12-24T20:10:00-08:00",
        "55",
        "85",
        "105",
        "8",
        "98.0",
        "-0.10",
        "13.8",
        "98.0",
        "10200",
    ],
]


def _setup_env(monkeypatch) -> tuple[TestClient, str]:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "owner@gmail.com")
    monkeypatch.setenv("TIMEZONE", "America/Los_Angeles")
    monkeypatch.setenv("SHEETS_WEBHOOK_URL", "https://script.google.com/macros/s/TEST/exec")
    monkeypatch.setenv("SHEETS_WEBHOOK_SECRET", "wh-secret")
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_MODEL", "gemini-4-neon")
    monkeypatch.setenv("LLM_API_KEY", "test-gemini-key")
    monkeypatch.setenv("DIGEST_CRON_SECRET", "cron-secret-xyz")

    session = {
        "mode": "bridge",
        "email": "owner@gmail.com",
        "expires_at": int(time.time()) + 3600,
        "bridge_biometrics": {"date": "2026-12-24"},
    }
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))
    csrf = auth.generate_csrf_token("owner@gmail.com")
    return client, csrf


def test_parse_and_compute_trend_stats_with_circular_time():
    entries = insights.parse_sheet_rows(SAMPLE_ROWS)
    # Deduplicated to 3 dates
    assert [e["date"] for e in entries] == ["2026-12-01", "2026-12-23", "2026-12-24"]
    assert entries[-1]["notes"] == "Rested after holiday"

    stats = insights.compute_trend_stats(entries, today=date(2026, 12, 24))
    assert stats.entries_7d == 2
    assert stats.entries_30d == 3
    # Circular mean of 23:30 and 00:30 is 00:00
    assert stats.avg_bedtime_7d == "00:00"
    assert stats.symptoms_7d == [("Fatigue", 2)]
    assert stats.symptoms_30d[0] == ("Fatigue", 3)
    assert stats.med_changes == [{"date": "2026-12-01", "change": "Started 10mg"}]

    metrics_by_key = {m.key: m for m in stats.metrics}
    assert metrics_by_key["hours_slept"].avg_7d == 7.75
    assert metrics_by_key["hours_slept"].avg_30d == 7.5
    assert metrics_by_key["hours_slept"].delta == 0.25


def test_generate_llm_summary_gemini_anthropic_openai():
    seen: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.url.path, dict(request.headers)))
        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "Internal reasoning step", "thought": True},
                                    {"text": "## Summary\n- Gemini OK"},
                                ]
                            }
                        }
                    ]
                },
            )
        if request.url.host == "api.anthropic.com":
            return httpx.Response(
                200,
                json={"content": [{"type": "text", "text": "Claude OK"}]},
            )
        if request.url.host == "api.openai.com":
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "OpenAI OK"}}]},
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            g = await insights.generate_llm_summary("sys", "usr", provider="gemini", api_key="gk", model="gemini-4-neon", client=client)
            a = await insights.generate_llm_summary("sys", "usr", provider="anthropic", api_key="ak", client=client)
            o = await insights.generate_llm_summary("sys", "usr", provider="openai", api_key="ok", client=client)
            return g, a, o

    g, a, o = asyncio.run(_run())
    assert g.text == "## Summary\n- Gemini OK"
    assert g.error is None
    assert "gemini-4-neon:generateContent" in seen[0][1]
    assert seen[0][2]["x-goog-api-key"] == "gk"
    assert a.text == "Claude OK"
    assert o.text == "OpenAI OK"


def test_render_markdown_to_html_escapes_script_tags():
    rendered = insights.render_markdown_to_html(
        "## Heading\n- **Bold** item <script>alert(1)</script>\n\nPlain paragraph."
    )
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "<h3>Heading</h3>" in rendered
    assert "<li><strong>Bold</strong>" in rendered
    assert "<p>Plain paragraph.</p>" in rendered


def test_insights_get_and_generate_routes(monkeypatch):
    client, csrf = _setup_env(monkeypatch)
    saved_digests: list[list] = []

    async def fake_read(limit=60, **kwargs):
        return SAMPLE_ROWS, None

    async def fake_llm(sys_prompt, usr_prompt, **kwargs):
        return insights.LLMResult(
            text="## 7-Day Snapshot vs. 30-Day Baseline\n- Sleep averaged 7.75h.",
            provider="gemini",
            model="gemini-4-neon",
        )

    async def fake_append_digest(row_values, **kwargs):
        saved_digests.append(row_values)
        return True, None

    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fake_read)
    monkeypatch.setattr(index.insights, "generate_llm_summary", fake_llm)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", fake_append_digest)

    r_get = client.get("/insights")
    assert r_get.status_code == 200
    assert "7-Day vs. 30-Day Averages" in r_get.text
    assert "30d Trend" in r_get.text
    assert "<svg" in r_get.text
    assert "Medication change date" in r_get.text
    assert "gemini-4-neon" in r_get.text

    # Bad CSRF rejected
    r_bad = client.post("/insights/generate", data={"csrf_token": "wrong"})
    assert r_bad.status_code == 403

    r_post = client.post(
        "/insights/generate",
        data={"csrf_token": csrf, "save_to_sheet": "1"},
    )
    assert r_post.status_code == 200
    assert "Sleep averaged 7.75h." in r_post.text
    assert "Digests" in r_post.text
    assert len(saved_digests) == 1
    assert saved_digests[0][1] == "on_demand"
    assert saved_digests[0][2] == "gemini/gemini-4-neon"


def test_weekly_digest_auth_and_happy_path(monkeypatch):
    client, _csrf = _setup_env(monkeypatch)
    emails_sent: list[dict] = []
    digests_saved: list[list] = []

    async def fake_read(limit=60, **kwargs):
        return SAMPLE_ROWS, None

    async def fake_llm(sys_prompt, usr_prompt, **kwargs):
        return insights.LLMResult(
            text="## 7-Day Snapshot vs. 30-Day Baseline\n- Steady week.",
            provider="gemini",
            model="gemini-4-neon",
        )

    async def fake_send_email(to_email, subject, body_text, body_html="", **kwargs):
        emails_sent.append({"to": to_email, "subject": subject, "html": body_html})
        return True, None

    async def fake_append_digest(row_values, **kwargs):
        digests_saved.append(row_values)
        return True, None

    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fake_read)
    monkeypatch.setattr(index.insights, "generate_llm_summary", fake_llm)
    monkeypatch.setattr(index.sheets, "send_digest_email_via_webhook", fake_send_email)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", fake_append_digest)

    # Unauthenticated cron rejected
    r_unauth = client.post("/api/digest/weekly")
    assert r_unauth.status_code == 401

    r_ok = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer cron-secret-xyz"},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["ok"] is True
    assert body["email_sent"] is True
    assert body["digest_archived"] is True
    assert body["model"] == "gemini/gemini-4-neon"
    assert emails_sent[0]["to"] == "owner@gmail.com"
    assert "Weekly Digest" in emails_sent[0]["subject"]
    assert len(digests_saved) == 1
    assert digests_saved[0][1] == "weekly_sunday"


def test_build_sparkline_svg_and_edge_cases():
    start = date(2026, 11, 25)
    end = date(2026, 12, 24)
    svg = insights.build_sparkline_svg(
        series=[(date(2026, 12, 1), 7.0), (date(2026, 12, 24), 8.0)],
        start_date=start,
        end_date=end,
        med_dates={date(2026, 12, 1)},
        label="Sleep Hrs",
    )
    assert "<svg" in svg
    assert "<polyline" in svg
    assert "<circle" in svg
    assert "Medication change: 2026-12-01" in svg

    # Flat single-point series does not divide by zero
    single = insights.build_sparkline_svg(
        series=[(date(2026, 12, 24), 7.0)],
        start_date=start,
        end_date=end,
        med_dates=set(),
        label="Sleep Hrs",
    )
    assert "<svg" in single
    assert "<circle" in single
    assert "<polyline" not in single

    assert insights.build_sparkline_svg([], start, end, set(), "Empty") == ""


def test_parse_sheet_rows_window_skips_out_of_range_rows_before_parsing():
    class _BoomCell:
        def __str__(self) -> str:
            raise AssertionError("Out-of-window row column should never be parsed")

    raw_rows = [
        sheets.SHEET_HEADERS,
        ["2025-01-01", *[_BoomCell() for _ in range(22)]],
        ["2026-11-24", *[_BoomCell() for _ in range(22)]],
        SAMPLE_ROWS[1],  # 2026-12-01
        SAMPLE_ROWS[2],  # 2026-12-23
        SAMPLE_ROWS[4],  # 2026-12-24
        ["2026-12-25", *[_BoomCell() for _ in range(22)]],
    ]
    parsed = insights.parse_sheet_rows(raw_rows, min_date="2026-11-25", max_date="2026-12-24")
    assert [e["date"] for e in parsed] == ["2026-12-01", "2026-12-23", "2026-12-24"]
    assert parsed[-1]["notes"] == "Rested after holiday"


def test_compute_trend_stats_skip_sparklines_and_prompt_reuses_30d_rows():
    entries = insights.parse_sheet_rows(SAMPLE_ROWS)
    stats_svg = insights.compute_trend_stats(entries, today=date(2026, 12, 24), include_sparklines=True)
    stats_no_svg = insights.compute_trend_stats(entries, today=date(2026, 12, 24), include_sparklines=False)

    assert all(m.sparkline_svg.startswith("<svg") for m in stats_svg.metrics)
    assert all(m.sparkline_svg == "" for m in stats_no_svg.metrics)
    assert stats_svg.to_snapshot_dict() == stats_no_svg.to_snapshot_dict()
    assert stats_svg.notable_days == stats_no_svg.notable_days
    assert len(stats_no_svg.entries_30d_rows) == 3

    # Prompt reuses cached 30d rows even if full entries list isn't passed again
    sys_a, usr_a = insights.build_insights_prompt(stats_svg, entries)
    sys_b, usr_b = insights.build_insights_prompt(stats_no_svg, [])
    assert sys_a == sys_b
    assert usr_a == usr_b

    # Manually constructed TrendStats without entries_30d_rows still falls back to scanning entries
    manual_stats = insights.TrendStats(as_of_date="2026-12-24", entries_7d=2, entries_30d=3)
    _sys_m, usr_m = insights.build_insights_prompt(manual_stats, entries)
    assert "2026-12-24" in usr_m
    assert "2026-12-01" in usr_m


def test_insights_cache_avoids_double_fetch_invalidates_on_submit_and_never_caches_errors(monkeypatch):
    index.clear_recent_rows_cache()
    client, csrf = _setup_env(monkeypatch)
    read_calls = 0
    should_fail = False

    async def fake_read(limit=60, **kwargs):
        nonlocal read_calls
        read_calls += 1
        if should_fail:
            return [], "Temporary webhook error"
        return SAMPLE_ROWS, None

    async def fake_llm(sys_prompt, usr_prompt, **kwargs):
        return insights.LLMResult(
            text="## 7-Day Snapshot vs. 30-Day Baseline\n- Cached OK.",
            provider="gemini",
            model="gemini-4-neon",
        )

    async def fake_doctor(submission, **kwargs):
        from api import forms

        return forms.DoctorFormResult(mode="direct_post", submitted=True, prefill_url=None, status_code=200)

    async def fake_append_webhook(row_values, **kwargs):
        return True, None

    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fake_read)
    monkeypatch.setattr(index.insights, "generate_llm_summary", fake_llm)
    monkeypatch.setattr(index.forms, "submit_doctor_form", fake_doctor)
    monkeypatch.setattr(index.sheets, "append_reflection_via_webhook", fake_append_webhook)

    # 1. GET /insights -> POST /insights/generate hits cache (only 1 read call!)
    assert client.get("/insights").status_code == 200
    assert read_calls == 1
    assert client.post("/insights/generate", data={"csrf_token": csrf}).status_code == 200
    assert read_calls == 1

    # 2. POST /submit invalidates cache -> next GET /insights re-fetches
    resp_sub = client.post(
        "/submit",
        data={
            "csrf_token": csrf,
            "date": "2026-12-24",
            "bedtime": "23:00",
            "wake_time": "07:00",
            "hours_slept": "8.00",
            "hrv_ms": "50.0",
            "anxiety": "1",
            "sensitivity": "1",
            "outlook": "8",
            "mental_speed": "8",
            "notes": "Fresh submission invalidates cache",
        },
    )
    assert resp_sub.status_code == 200
    assert client.get("/insights").status_code == 200
    assert read_calls == 2

    # 3. Errors are never cached
    index.clear_recent_rows_cache()
    should_fail = True
    r_err = client.get("/insights")
    assert r_err.status_code == 200
    assert "Temporary webhook error" in r_err.text
    assert read_calls == 3

    should_fail = False
    r_ok = client.get("/insights")
    assert r_ok.status_code == 200
    assert "Temporary webhook error" not in r_ok.text
    assert read_calls == 4


def test_weekly_digest_skips_sparklines_on_large_history(monkeypatch):
    client, _csrf = _setup_env(monkeypatch)
    seen_include_sparklines: list[bool] = []
    orig_compute = insights.compute_trend_stats

    def spy_compute(entries, today=None, include_sparklines=True):
        seen_include_sparklines.append(include_sparklines)
        return orig_compute(entries, today=today, include_sparklines=include_sparklines)

    async def fake_read(limit=60, **kwargs):
        return SAMPLE_ROWS, None

    async def fake_llm(sys_prompt, usr_prompt, **kwargs):
        return insights.LLMResult(
            text="## 7-Day Snapshot vs. 30-Day Baseline\n- Digest OK.",
            provider="gemini",
            model="gemini-4-neon",
        )

    async def fake_send_email(*args, **kwargs):
        return True, None

    async def fake_append_digest(*args, **kwargs):
        return True, None

    monkeypatch.setattr(index.insights, "compute_trend_stats", spy_compute)
    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fake_read)
    monkeypatch.setattr(index.insights, "generate_llm_summary", fake_llm)
    monkeypatch.setattr(index.sheets, "send_digest_email_via_webhook", fake_send_email)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", fake_append_digest)

    r_ok = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer cron-secret-xyz"},
    )
    assert r_ok.status_code == 200
    assert seen_include_sparklines == [False]


def test_weekly_digest_push_pull_mode_skips_all_webhooks(monkeypatch):
    client, _csrf = _setup_env(monkeypatch)
    # Push-pull mode with inline rows + local_delivery should work even without SHEETS_WEBHOOK_URL!
    monkeypatch.delenv("SHEETS_WEBHOOK_URL", raising=False)

    async def fail_webhook(*args, **kwargs):
        raise AssertionError("Webhook should not be called in push-pull local_delivery mode")

    async def fake_llm(sys_prompt, usr_prompt, **kwargs):
        return insights.LLMResult(
            text="## 7-Day Snapshot vs. 30-Day Baseline\n- Push-pull digest OK.",
            provider="gemini",
            model="gemini-4-neon",
        )

    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fail_webhook)
    monkeypatch.setattr(index.sheets, "send_digest_email_via_webhook", fail_webhook)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", fail_webhook)
    monkeypatch.setattr(index.insights, "generate_llm_summary", fake_llm)

    resp = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer cron-secret-xyz"},
        json={"rows": SAMPLE_ROWS, "local_delivery": True},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["status"] == "ok"
    assert body["local_delivery"] is True
    assert body["to"] == "owner@gmail.com"
    assert "Weekly Digest" in body["subject"]
    assert "Push-pull digest OK." in body["body_text"]
    assert "Push-pull digest OK." in body["body_html"]
    assert body["digest_sheet_name"] == "Digests"
    assert body["digest_headers"] == sheets.DIGEST_HEADERS
    assert len(body["digest_row"]) == len(sheets.DIGEST_HEADERS)
    assert body["digest_row"][1] == "weekly_sunday"
    assert body["digest_row"][2] == "gemini/gemini-4-neon"
    assert body["model"] == "gemini/gemini-4-neon"


def test_weekly_digest_inline_rows_without_local_delivery_skips_read_boomerang(monkeypatch):
    client, _csrf = _setup_env(monkeypatch)
    emails_sent: list[dict] = []
    digests_saved: list[list] = []

    async def fail_read(*args, **kwargs):
        raise AssertionError("read_reflections_via_webhook should be skipped when rows are inline")

    async def fake_llm(sys_prompt, usr_prompt, **kwargs):
        return insights.LLMResult(
            text="## 7-Day Snapshot vs. 30-Day Baseline\n- Inline rows OK.",
            provider="gemini",
            model="gemini-4-neon",
        )

    async def fake_email(to_email, subject, body_text, body_html="", **kwargs):
        emails_sent.append({"to": to_email, "subject": subject})
        return True, None

    async def fake_archive(row_values, **kwargs):
        digests_saved.append(row_values)
        return True, None

    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fail_read)
    monkeypatch.setattr(index.insights, "generate_llm_summary", fake_llm)
    monkeypatch.setattr(index.sheets, "send_digest_email_via_webhook", fake_email)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", fake_archive)

    resp = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer cron-secret-xyz"},
        json={"rows": SAMPLE_ROWS},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["email_sent"] is True
    assert body["digest_archived"] is True
    assert len(emails_sent) == 1
    assert len(digests_saved) == 1


def test_weekly_digest_legacy_parallel_and_failure_isolation(monkeypatch):
    client, _csrf = _setup_env(monkeypatch)

    async def fake_read(limit=60, **kwargs):
        return SAMPLE_ROWS, None

    async def fake_llm(sys_prompt, usr_prompt, **kwargs):
        return insights.LLMResult(
            text="## 7-Day Snapshot vs. 30-Day Baseline\n- Parallel test.",
            provider="gemini",
            model="gemini-4-neon",
        )

    # 1. Verify email + archive execute concurrently (both enter before either finishes)
    entered: list[str] = []
    state: dict = {"event": None}

    async def _barrier(label: str) -> None:
        if state["event"] is None:
            state["event"] = asyncio.Event()
        entered.append(label)
        if len(entered) == 2:
            state["event"].set()
        await asyncio.wait_for(state["event"].wait(), timeout=2.0)

    async def concurrent_email(to_email, subject, body_text, body_html="", **kwargs):
        await _barrier("email")
        return True, None

    async def concurrent_archive(row_values, **kwargs):
        await _barrier("archive")
        return True, None

    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fake_read)
    monkeypatch.setattr(index.insights, "generate_llm_summary", fake_llm)
    monkeypatch.setattr(index.sheets, "send_digest_email_via_webhook", concurrent_email)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", concurrent_archive)

    r_par = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer cron-secret-xyz"},
        json={},
    )
    assert r_par.status_code == 200
    assert set(entered) == {"email", "archive"}

    # 2. Email raises unexpected exception -> archive STILL succeeds (HTTP 207)
    archived_rows: list[list] = []

    async def crashing_email(*args, **kwargs):
        raise RuntimeError("Simulated connection reset")

    async def ok_archive(row_values, **kwargs):
        archived_rows.append(row_values)
        return True, None

    monkeypatch.setattr(index.sheets, "send_digest_email_via_webhook", crashing_email)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", ok_archive)

    r_iso = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer cron-secret-xyz"},
    )
    assert r_iso.status_code == 207
    iso_body = r_iso.json()
    assert iso_body["ok"] is True
    assert iso_body["email_sent"] is False
    assert "Simulated connection reset" in (iso_body["email_error"] or "")
    assert iso_body["digest_archived"] is True
    assert iso_body["digest_error"] is None
    assert len(archived_rows) == 1

    # 3. Archive returns failure -> email STILL succeeds (HTTP 207)
    async def ok_email(*args, **kwargs):
        return True, None

    async def failing_archive(*args, **kwargs):
        return False, "Sheets quota exceeded"

    monkeypatch.setattr(index.sheets, "send_digest_email_via_webhook", ok_email)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", failing_archive)

    r_rev = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer cron-secret-xyz"},
    )
    assert r_rev.status_code == 207
    rev_body = r_rev.json()
    assert rev_body["ok"] is True
    assert rev_body["email_sent"] is True
    assert rev_body["digest_archived"] is False
    assert rev_body["digest_error"] == "Sheets quota exceeded"


def test_weekly_digest_auth_and_payload_validation(monkeypatch):
    client, _csrf = _setup_env(monkeypatch)
    llm_called = False

    async def fail_llm(*args, **kwargs):
        nonlocal llm_called
        llm_called = True
        raise AssertionError("LLM should not run on unauthorized or invalid payloads")

    monkeypatch.setattr(index.insights, "generate_llm_summary", fail_llm)

    # Unauthorized even with inline push-pull body
    r_unauth = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer wrong-secret"},
        json={"rows": SAMPLE_ROWS, "local_delivery": True},
    )
    assert r_unauth.status_code == 401
    assert llm_called is False

    # Invalid JSON body
    r_bad_json = client.post(
        "/api/digest/weekly",
        headers={
            "Authorization": "Bearer cron-secret-xyz",
            "Content-Type": "application/json",
        },
        content="{not-json",
    )
    assert r_bad_json.status_code == 400

    # Non-object JSON body
    r_list = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer cron-secret-xyz"},
        json=[1, 2, 3],
    )
    assert r_list.status_code == 400

    # Non-list rows field
    r_bad_rows = client.post(
        "/api/digest/weekly",
        headers={"Authorization": "Bearer cron-secret-xyz"},
        json={"rows": "not-a-list", "local_delivery": True},
    )
    assert r_bad_rows.status_code == 400
    assert llm_called is False


def test_insights_oauth_prefers_direct_sheets_api_over_webhook(monkeypatch):
    index.clear_recent_rows_cache()
    _client, csrf = _setup_env(monkeypatch)
    now = int(time.time())
    oauth_session = {
        "email": "owner@gmail.com",
        "health_access_token": "h-tok",
        "health_refresh_token": "h-ref",
        "health_expires_at": now + 3600,
        "sheets_access_token": "s-tok",
        "sheets_refresh_token": "s-ref",
        "sheets_expires_at": now + 3600,
    }
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(oauth_session))

    direct_reads = 0
    direct_digests = 0

    async def fake_direct_read(access_token, limit=60, **kwargs):
        nonlocal direct_reads
        assert access_token == "s-tok"
        direct_reads += 1
        return SAMPLE_ROWS, None

    async def fail_webhook_read(*args, **kwargs):
        raise AssertionError("OAuth session should prefer direct Sheets API over webhook")

    async def fake_llm(sys_prompt, usr_prompt, **kwargs):
        return insights.LLMResult(
            text="## 7-Day Snapshot vs. 30-Day Baseline\n- Direct Sheets OK.",
            provider="gemini",
            model="gemini-4-neon",
        )

    async def fake_direct_digest(access_token, row_values, **kwargs):
        nonlocal direct_digests
        assert access_token == "s-tok"
        direct_digests += 1
        return True, None

    async def fail_webhook_digest(*args, **kwargs):
        raise AssertionError("OAuth session should prefer direct append_digest over webhook")

    monkeypatch.setattr(index.sheets, "read_reflections", fake_direct_read)
    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fail_webhook_read)
    monkeypatch.setattr(index.insights, "generate_llm_summary", fake_llm)
    monkeypatch.setattr(index.sheets, "append_digest", fake_direct_digest)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", fail_webhook_digest)

    r_get = client.get("/insights")
    assert r_get.status_code == 200
    assert direct_reads == 1

    r_post = client.post(
        "/insights/generate",
        data={"csrf_token": csrf, "save_to_sheet": "1"},
    )
    assert r_post.status_code == 200
    assert "Direct Sheets OK." in r_post.text
    assert direct_reads == 1
    assert direct_digests == 1


def test_insights_generate_falls_back_to_webhook_when_direct_fails_and_vice_versa(monkeypatch):
    index.clear_recent_rows_cache()
    _client, csrf = _setup_env(monkeypatch)
    now = int(time.time())
    oauth_session = {
        "email": "owner@gmail.com",
        "health_access_token": "h-tok",
        "health_refresh_token": "h-ref",
        "health_expires_at": now + 3600,
        "sheets_access_token": "s-tok",
        "sheets_refresh_token": "s-ref",
        "sheets_expires_at": now + 3600,
    }
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(oauth_session))

    webhook_digest_calls = 0

    async def failing_direct_read(access_token, limit=60, **kwargs):
        return [], "Google Sheets SPREADSHEET_ID is not configured."

    async def working_webhook_read(limit=60, **kwargs):
        return SAMPLE_ROWS, None

    async def fake_llm(sys_prompt, usr_prompt, **kwargs):
        return insights.LLMResult(
            text="## 7-Day Snapshot vs. 30-Day Baseline\n- Fallback OK.",
            provider="gemini",
            model="gemini-4-neon",
        )

    async def failing_direct_digest(access_token, row_values, **kwargs):
        return False, "Google Sheets SPREADSHEET_ID is not configured."

    async def working_webhook_digest(row_values, **kwargs):
        nonlocal webhook_digest_calls
        webhook_digest_calls += 1
        return True, None

    monkeypatch.setattr(index.sheets, "read_reflections", failing_direct_read)
    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", working_webhook_read)
    monkeypatch.setattr(index.insights, "generate_llm_summary", fake_llm)
    monkeypatch.setattr(index.sheets, "append_digest", failing_direct_digest)
    monkeypatch.setattr(index.sheets, "append_digest_via_webhook", working_webhook_digest)

    resp = client.post(
        "/insights/generate",
        data={"csrf_token": csrf, "save_to_sheet": "1"},
    )
    assert resp.status_code == 200
    assert "Fallback OK." in resp.text
    assert webhook_digest_calls == 1


def test_sparkline_svg_is_compact_constant_dom_and_valid_xml():
    import re
    import xml.etree.ElementTree as ET
    from datetime import timedelta

    start = date(2026, 11, 26)
    end = date(2026, 12, 25)
    series = [(start + timedelta(days=i), 6.0 + (i % 5) * 0.5) for i in range(30)]
    med_dates = {
        date(2026, 11, 20),  # out of window (excluded)
        date(2026, 12, 1),
        date(2026, 12, 10),
        date(2026, 12, 20),
    }

    svg = insights.build_sparkline_svg(
        series=series,
        start_date=start,
        end_date=end,
        med_dates=med_dates,
        label='Sleep & "HRV"',
        width=128,
        height=30,
    )
    root = ET.fromstring(svg)
    assert root.tag == "svg"
    all_elems = list(root.iter())
    # Compact O(1) DOM: <svg>, <title>, single <path> for all med ticks, <polyline>, single terminal <circle>
    assert len(all_elems) == 5
    assert len(root.findall("title")) == 1
    assert len(root.findall("circle")) == 1
    assert len(root.findall("polyline")) == 1
    paths = root.findall("path")
    assert len(paths) == 1

    title_text = root.findtext("title") or ""
    assert 'Sleep & "HRV"' in title_text
    assert "6–8" in title_text
    assert "2026-12-01" in title_text
    assert "2026-12-10" in title_text
    assert "2026-12-20" in title_text
    assert "2026-11-20" not in title_text

    # Every M<x> coordinate in the combined med-change path stays within [0, width]
    d_attr = paths[0].attrib["d"]
    xs = [float(x) for x in re.findall(r"M([0-9.]+)", d_attr)]
    assert len(xs) == 3
    assert all(0.0 <= x <= 128.0 for x in xs)


def test_insights_page_places_styles_in_head_not_body(monkeypatch):
    client, _csrf = _setup_env(monkeypatch)

    async def fake_read(limit=60, **kwargs):
        return SAMPLE_ROWS, None

    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fake_read)

    resp = client.get("/insights")
    assert resp.status_code == 200
    head_html, sep, body_html = resp.text.partition("</head>")
    assert sep == "</head>"
    assert ".stats-table" in head_html
    assert ".sparkline" in head_html
    assert "<style" not in body_html


def test_insights_includes_new_biometric_metrics_and_workouts(monkeypatch):
    rows_29 = [
        sheets.SHEET_HEADERS,
        [
            "2026-12-01", "23:30", "07:00", "7.0", "42.0", "3", "2", "5", "6",
            "Fatigue", "None", "Morning jog", "Yes", "2026-12-01T20:10:00-08:00",
            "60", "65", "80", "20", "92.0", "0.30", "15.0", "97.0", "6200",
            "210", "25", "Run 30m", "50", "68", "150",
        ],
        [
            "2026-12-23", "23:30", "07:00", "7.5", "48.0", "2", "1", "7", "7",
            "", "None", "Strength day", "Yes", "2026-12-23T20:10:00-08:00",
            "57", "75", "95", "10", "96.5", "-0.05", "14.1", "97.8", "9100",
            "240", "45", "Weights 45m, Walk 20m", "47", "65", "140",
        ],
        [
            "2026-12-24", "00:00", "08:00", "8.0", "50.0", "1", "1", "8", "8",
            "", "None", "Rest day", "Yes", "2026-12-24T20:10:00-08:00",
            "55", "85", "105", "8", "98.0", "-0.10", "13.8", "98.0", "10200",
            "270", "35", "", "45", "61", "128",
        ],
    ]
    entries = insights.parse_sheet_rows(rows_29)
    stats = insights.compute_trend_stats(entries, today=date(2026, 12, 24), include_sparklines=True)
    by_key = {m.key: m for m in stats.metrics}

    assert by_key["sleep_light_min"].avg_7d == 255
    assert by_key["sleep_light_min"].avg_30d == 240
    assert by_key["sleep_light_min"].sparkline_svg.startswith("<svg")
    assert by_key["active_zone_minutes"].avg_7d == 40
    assert by_key["active_zone_minutes"].avg_30d == 35
    assert by_key["hr_min_bpm"].avg_7d == 46
    assert by_key["hr_min_bpm"].avg_30d == 47
    assert by_key["hr_avg_bpm"].avg_7d == 63
    assert by_key["hr_avg_bpm"].avg_30d == 65
    assert by_key["hr_max_bpm"].avg_7d == 134
    assert by_key["hr_max_bpm"].avg_30d == 139

    expected_exercises = [
        {"date": "2026-12-01", "exercises": "Run 30m"},
        {"date": "2026-12-23", "exercises": "Weights 45m, Walk 20m"},
    ]
    assert stats.exercises_30d == expected_exercises
    snapshot = stats.to_snapshot_dict()
    assert snapshot["exercises_30d"] == expected_exercises
    for key in ("sleep_light_min", "active_zone_minutes", "hr_min_bpm", "hr_avg_bpm", "hr_max_bpm"):
        assert key in snapshot["metrics"]

    _sys_p, usr_p = insights.build_insights_prompt(stats, entries)
    assert "azm=45" in usr_p
    assert "ex=[Weights 45m, Walk 20m]" in usr_p
    assert "azm=35" in usr_p
    assert "2026-12-24 | " in usr_p

    client, _csrf = _setup_env(monkeypatch)
    index.clear_recent_rows_cache()

    async def fake_read(limit=60, **kwargs):
        return rows_29, None

    monkeypatch.setattr(index.sheets, "read_reflections_via_webhook", fake_read)
    resp = client.get("/insights")
    assert resp.status_code == 200
    assert "Workouts (30d)" in resp.text
    assert "Weights 45m, Walk 20m" in resp.text
    assert "Run 30m" in resp.text
    assert "Light Sleep" in resp.text
    assert "Active Zone Min" in resp.text
    assert "HR Min" in resp.text
    assert "HR Avg" in resp.text
    assert "HR Max" in resp.text
    index.clear_recent_rows_cache()
