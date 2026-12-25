from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlparse

import httpx

from api import forms

SAMPLE_MAP = {
    "date_year": "entry.1000000_year",
    "date_month": "entry.1000000_month",
    "date_day": "entry.1000000_day",
    "bedtime_hour": "entry.111_hour",
    "bedtime_minute": "entry.111_minute",
    "wake_hour": "entry.222_hour",
    "wake_minute": "entry.222_minute",
    "hours_slept": "entry.333",
    "hrv_ms": "entry.444",
    "anxiety": "entry.1000005",
    "sensitivity": "entry.1000006",
    "outlook": "entry.1000007",
    "mental_speed": "entry.1000004",
    "symptoms": "entry.1641528335",
    "medication_change": "entry.469233710",
    "notes": "entry.555",
}

SAMPLE_SUBMISSION = {
    "date": "2026-12-24",
    "bedtime": "23:15",
    "wake_time": "07:05",
    "hours_slept": "7.58",
    "hrv_ms": "45.7",
    "anxiety": "2",
    "sensitivity": "1",
    "outlook": "7",
    "mental_speed": "8",
    "symptoms": ["Fatigue", "Headache"],
    "symptoms_other": "Dry eyes",
    "medication_change": "None",
    "notes": "Good energy today overall",
}


def test_build_form_items_includes_scales_checkboxes_and_other():
    items = forms.build_form_items(SAMPLE_SUBMISSION, SAMPLE_MAP)
    assert ("entry.111_hour", "23") in items
    assert ("entry.111_minute", "15") in items
    assert ("entry.222_hour", "07") in items
    assert ("entry.222_minute", "05") in items
    assert ("entry.1000005", "2") in items
    assert ("entry.1000006", "1") in items
    assert ("entry.1000007", "7") in items
    assert ("entry.1000004", "8") in items
    assert ("entry.1641528335", "Fatigue") in items
    assert ("entry.1641528335", "Headache") in items
    assert ("entry.1641528335", "__other_option__") in items
    assert ("entry.1641528335.other_option_response", "Dry eyes") in items
    assert ("entry.469233710", "None") in items


def test_build_prefill_url_combines_parts_and_preserves_repeated_checkboxes():
    items = forms.build_form_items(SAMPLE_SUBMISSION, SAMPLE_MAP)
    url = forms.build_prefill_url("FORM123", items)
    parsed = urlparse(url)
    assert parsed.path == "/forms/d/e/FORM123/viewform"
    params = parse_qs(parsed.query)
    assert params["usp"] == ["pp_url"]
    assert params["entry.1000000"] == ["2026-12-24"]
    assert params["entry.111"] == ["23:15"]
    assert params["entry.222"] == ["07:05"]
    assert params["entry.333"] == ["7.58"]
    assert params["entry.444"] == ["45.7"]
    assert params["entry.1000005"] == ["2"]
    assert params["entry.1641528335"] == ["Fatigue", "Headache", "__other_option__"]
    assert params["entry.1641528335.other_option_response"] == ["Dry eyes"]
    assert params["entry.555"] == ["Good energy today overall"]


def test_submit_doctor_form_direct_post_200():
    captured_body = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_body
        assert request.method == "POST"
        assert request.url.path == "/forms/d/e/FORM123/formResponse"
        captured_body = request.content.decode("utf-8")
        return httpx.Response(200, text="Your response has been recorded.")

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await forms.submit_doctor_form(
                SAMPLE_SUBMISSION,
                form_id="FORM123",
                mode="direct_post",
                field_map=SAMPLE_MAP,
                client=client,
            )

    result = asyncio.run(_run())
    assert result.submitted is True
    assert result.status_code == 200
    assert result.prefill_url is None
    parsed = parse_qs(captured_body)
    assert parsed["entry.1641528335"] == ["Fatigue", "Headache", "__other_option__"]
    assert parsed["entry.1641528335.other_option_response"] == ["Dry eyes"]


def test_submit_doctor_form_direct_post_302_falls_back_to_prefill():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"location": "https://accounts.google.com/ServiceLogin"},
        )

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await forms.submit_doctor_form(
                SAMPLE_SUBMISSION,
                form_id="FORM123",
                mode="direct_post",
                field_map=SAMPLE_MAP,
                client=client,
            )

    result = asyncio.run(_run())
    assert result.submitted is False
    assert result.status_code == 302
    assert result.prefill_url is not None
    assert "usp=pp_url" in result.prefill_url
    assert result.error is not None


def test_submit_doctor_form_prefill_link_mode_skips_post():
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200)

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await forms.submit_doctor_form(
                SAMPLE_SUBMISSION,
                form_id="FORM123",
                mode="prefill_link",
                field_map=SAMPLE_MAP,
                client=client,
            )

    result = asyncio.run(_run())
    assert called is False
    assert result.mode == "prefill_link"
    assert result.submitted is False
    assert result.prefill_url is not None
    assert "FORM123/viewform?usp=pp_url" in result.prefill_url


def test_submit_doctor_form_timeout_falls_back_to_prefill_url():
    import time

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1.0)
        return httpx.Response(200)

    transport = httpx.MockTransport(slow_handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await forms.submit_doctor_form(
                SAMPLE_SUBMISSION,
                form_id="FORM123",
                mode="direct_post",
                field_map=SAMPLE_MAP,
                client=client,
                timeout=0.05,
            )

    t0 = time.monotonic()
    result = asyncio.run(_run())
    elapsed = time.monotonic() - t0
    assert elapsed < 0.5
    assert result.submitted is False
    assert result.prefill_url is not None
    assert "FORM123/viewform?usp=pp_url" in result.prefill_url
    assert result.error is not None


def test_submit_doctor_form_direct_post_200_skips_prefill_url_build(monkeypatch):
    def fail_prefill(*args, **kwargs):
        raise AssertionError("build_prefill_url should not be called on 200 direct_post")

    monkeypatch.setattr(forms, "build_prefill_url", fail_prefill)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="Recorded")

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await forms.submit_doctor_form(
                SAMPLE_SUBMISSION,
                form_id="FORM123",
                mode="direct_post",
                field_map=SAMPLE_MAP,
                client=client,
            )

    result = asyncio.run(_run())
    assert result.submitted is True
    assert result.prefill_url is None


def test_parse_field_map_caches_respects_env_changes_and_returns_copy(monkeypatch):
    monkeypatch.setenv("DOCTOR_FORM_FIELD_MAP", '{"notes":"entry.1"}')
    first = forms.parse_field_map()
    assert first == {"notes": "entry.1"}
    first["notes"] = "mutated"
    assert forms.parse_field_map() == {"notes": "entry.1"}

    monkeypatch.setenv("DOCTOR_FORM_FIELD_MAP", '{"notes":"entry.2","hrv_ms":"entry.3"}')
    assert forms.parse_field_map() == {"notes": "entry.2", "hrv_ms": "entry.3"}
