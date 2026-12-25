from __future__ import annotations

import asyncio
from datetime import date

import httpx

from api import health


def test_fetch_biometrics_filters_main_sleep_and_converts_timezone():
    captured_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        if "dataTypes/sleep/dataPoints" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "sleep": {
                                "interval": {
                                    "startTime": "2026-12-24T21:00:00Z",
                                    "endTime": "2026-12-24T22:00:00Z",
                                },
                                "summary": {"minutesAsleep": "45"},
                                "metadata": {"mainSleep": False, "nap": True},
                            }
                        },
                        {
                            "sleep": {
                                "interval": {
                                    # 2026-12-24T07:15Z -> 2026-12-23 23:15 PST (-08:00)
                                    "startTime": "2026-12-24T07:15:00Z",
                                    # 2026-12-24T15:00Z -> 2026-12-24 07:00 PST (-08:00)
                                    "endTime": "2026-12-24T15:00:00Z",
                                },
                                "stages": [
                                    {
                                        "startTime": "2026-12-24T08:00:00Z",
                                        "endTime": "2026-12-24T09:15:00Z",
                                        "type": "DEEP",
                                    },
                                    {
                                        "startTime": "2026-12-24T10:00:00Z",
                                        "endTime": "2026-12-24T11:30:00Z",
                                        "type": "REM",
                                    },
                                ],
                                # Protobuf int64 serialized as string
                                "summary": {
                                    "minutesAsleep": "455",
                                    "minutesInSleepPeriod": "465",
                                    "minutesAwake": "10",
                                },
                                "metadata": {"mainSleep": True, "nap": False},
                            }
                        },
                    ]
                },
            )
        if "daily-heart-rate-variability" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "dailyHeartRateVariability": {
                                "averageHeartRateVariabilityMilliseconds": 45.67
                            }
                        }
                    ]
                },
            )
        if "daily-resting-heart-rate" in request.url.path:
            return httpx.Response(
                200,
                json={"dataPoints": [{"dailyRestingHeartRate": {"beatsPerMinute": 58}}]},
            )
        if "daily-sleep-temperature-derivations" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "dailySleepTemperatureDerivations": {
                                "nightlyTemperatureCelsius": 33.4,
                                "baselineTemperatureCelsius": 33.15,
                            }
                        }
                    ]
                },
            )
        if "daily-respiratory-rate" in request.url.path:
            return httpx.Response(
                200,
                json={"dataPoints": [{"dailyRespiratoryRate": {"breathsPerMinute": 14.23}}]},
            )
        if "daily-oxygen-saturation" in request.url.path:
            return httpx.Response(
                200,
                json={"dataPoints": [{"dailyOxygenSaturation": {"averagePercentage": 97.46}}]},
            )
        if "steps/dataPoints:dailyRollUp" in request.url.path:
            return httpx.Response(
                200,
                json={"rollupDataPoints": [{"steps": {"countSum": "8432"}}]},
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await health.fetch_biometrics(
                access_token="tok",
                tz_name="America/Los_Angeles",
                target_date=date(2026, 12, 24),
                client=client,
            )

    result = asyncio.run(_run())
    assert result.date_str == "2026-12-24"
    assert result.bedtime == "23:15"
    assert result.wake_time == "07:00"
    assert result.hours_slept == 7.58
    assert result.hrv_ms == 45.7
    assert result.sleep_deep_min == 75
    assert result.sleep_rem_min == 90
    assert result.sleep_awake_min == 10
    assert result.sleep_efficiency_pct == 97.8
    assert result.resting_hr_bpm == 58
    assert result.skin_temp_delta_c == 0.25
    assert result.respiratory_rate == 14.2
    assert result.spo2_pct == 97.5
    assert result.steps == 8432
    assert result.sleep_autofilled is True
    assert result.hrv_autofilled is True
    assert result.warnings == []

    sleep_req = next(r for r in captured_requests if "sleep/dataPoints" in r.url.path)
    assert (
        sleep_req.url.params["filter"]
        == 'sleep.interval.civil_end_time >= "2026-12-24T00:00:00" AND sleep.interval.civil_end_time < "2026-12-25T00:00:00"'
    )
    hrv_req = next(r for r in captured_requests if "heart-rate-variability" in r.url.path)
    assert (
        hrv_req.url.params["filter"]
        == 'daily_heart_rate_variability.date >= "2026-12-24" AND daily_heart_rate_variability.date < "2026-12-25"'
    )


def test_fetch_biometrics_graceful_fallback_on_missing_and_error():
    def handler(request: httpx.Request) -> httpx.Response:
        if "sleep/dataPoints" in request.url.path:
            return httpx.Response(200, json={"dataPoints": []})
        return httpx.Response(500, text="Internal error")

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await health.fetch_biometrics(
                access_token="tok",
                tz_name="America/Los_Angeles",
                target_date=date(2026, 12, 24),
                client=client,
            )

    result = asyncio.run(_run())
    assert result.bedtime is None
    assert result.wake_time is None
    assert result.hours_slept is None
    assert result.hrv_ms is None
    assert result.resting_hr_bpm is None
    assert result.steps is None
    assert result.sleep_autofilled is False
    assert result.hrv_autofilled is False
    # Only the core Sleep + HRV warnings should appear (extra metrics fail silently)
    assert len(result.warnings) == 2


def test_fetch_biometrics_optional_metric_timeout_does_not_stall_or_add_warnings(monkeypatch):
    import time

    monkeypatch.setattr(health, "OPTIONAL_METRIC_TIMEOUT_SECONDS", 0.05)

    async def handler(request: httpx.Request) -> httpx.Response:
        if "sleep/dataPoints" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "sleep": {
                                "interval": {
                                    "startTime": "2026-12-24T07:15:00Z",
                                    "endTime": "2026-12-24T15:00:00Z",
                                },
                                "summary": {"minutesAsleep": "455"},
                                "metadata": {"mainSleep": True},
                            }
                        }
                    ]
                },
            )
        if "daily-heart-rate-variability" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "dailyHeartRateVariability": {
                                "averageHeartRateVariabilityMilliseconds": 46.0
                            }
                        }
                    ]
                },
            )
        if "daily-resting-heart-rate" in request.url.path:
            await asyncio.sleep(1.0)
            return httpx.Response(200, json={"dataPoints": []})
        return httpx.Response(200, json={"dataPoints": [], "rollupDataPoints": []})

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await health.fetch_biometrics(
                access_token="tok",
                tz_name="America/Los_Angeles",
                target_date=date(2026, 12, 24),
                client=client,
            )

    t0 = time.monotonic()
    result = asyncio.run(_run())
    elapsed = time.monotonic() - t0

    assert elapsed < 0.5
    assert result.sleep_autofilled is True
    assert result.hrv_autofilled is True
    assert result.resting_hr_bpm is None
    assert result.warnings == []


def test_fetch_sleep_filters_irrelevant_stage_types_before_timestamp_parsing(monkeypatch):
    parse_calls = 0
    orig_parse = health._parse_iso_sort_key

    def counting_parse(iso_str: str):
        nonlocal parse_calls
        parse_calls += 1
        return orig_parse(iso_str)

    monkeypatch.setattr(health, "_parse_iso_sort_key", counting_parse)

    stages = [
        {"startTime": "2026-12-24T08:00:00Z", "endTime": "2026-12-24T08:30:00Z", "type": "DEEP"},
        {"startTime": "2026-12-24T09:00:00Z", "endTime": "2026-12-24T09:45:00Z", "type": "REM"},
        {"startTime": "2026-12-24T10:00:00Z", "endTime": "2026-12-24T10:10:00Z", "type": "AWAKE"},
    ] + [
        {"startTime": "2026-12-24T11:00:00Z", "endTime": "2026-12-24T11:05:00Z", "type": "LIGHT"}
        for _ in range(500)
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "dataPoints": [
                    {
                        "sleep": {
                            "interval": {
                                "startTime": "2026-12-24T07:15:00Z",
                                "endTime": "2026-12-24T15:00:00Z",
                            },
                            "summary": {
                                "minutesAsleep": "450",
                                "minutesInSleepPeriod": "460",
                                "minutesAwake": "10",
                            },
                            "stages": stages,
                            "metadata": {"mainSleep": True},
                        }
                    }
                ]
            },
        )

    async def _run():
        tz = health.get_local_date("UTC")[1]
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await health.fetch_sleep("tok", date(2026, 12, 24), tz, client)

    data, err = asyncio.run(_run())
    assert err is None
    assert data is not None
    assert data["sleep_deep_min"] == 30
    assert data["sleep_rem_min"] == 45
    assert data["sleep_awake_min"] == 10
    # Only DEEP + REM timestamps parsed (2 stages * 2 endpoints = 4); 500 LIGHT + 1 AWAKE skipped!
    assert parse_calls == 4
