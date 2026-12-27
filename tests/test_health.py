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
                                    {
                                        "startTime": "2026-12-24T11:30:00Z",
                                        "endTime": "2026-12-24T14:50:00Z",
                                        "type": "LIGHT",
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
        if "active-zone-minutes/dataPoints:dailyRollUp" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "rollupDataPoints": [
                        {
                            "activeZoneMinutes": {
                                "sumInFatBurnHeartZone": "18",
                                "sumInCardioHeartZone": "12",
                                "sumInPeakHeartZone": "4",
                            }
                        }
                    ]
                },
            )
        if "heart-rate/dataPoints:dailyRollUp" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "rollupDataPoints": [
                        {
                            "heartRate": {
                                "beatsPerMinuteMin": 47.4,
                                "beatsPerMinuteAvg": 67.6,
                                "beatsPerMinuteMax": 148.2,
                            }
                        }
                    ]
                },
            )
        if "exercise/dataPoints" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "exercise": {
                                "exerciseType": "RUNNING",
                                "displayName": "Morning Run",
                                "activeDuration": "1800s",
                                "interval": {
                                    "startTime": "2026-12-24T16:00:00Z",
                                    "endTime": "2026-12-24T16:35:00Z",
                                },
                            }
                        }
                    ]
                },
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
    assert result.sleep_light_min == 200
    assert result.sleep_awake_min == 10
    assert result.sleep_efficiency_pct == 97.8
    assert result.resting_hr_bpm == 58
    assert result.skin_temp_delta_c == 0.25
    assert result.respiratory_rate == 14.2
    assert result.spo2_pct == 97.5
    assert result.steps == 8432
    assert result.active_zone_minutes == 34
    assert result.hr_min_bpm == 47
    assert result.hr_avg_bpm == 68
    assert result.hr_max_bpm == 148
    assert result.exercises == "Morning Run 30m"
    assert result.sleep_autofilled is True
    assert result.hrv_autofilled is True
    assert result.warnings == []

    sleep_req = next(r for r in captured_requests if "sleep/dataPoints" in r.url.path)
    assert (
        sleep_req.url.params["filter"]
        == 'sleep.interval.civil_end_time >= "2026-12-23T18:00:00" AND sleep.interval.civil_end_time < "2026-12-25T00:00:00"'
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
        {"startTime": "2026-12-24T09:45:00Z", "endTime": "2026-12-24T10:10:00Z", "type": "LIGHT"},
        {"startTime": "2026-12-24T10:10:00Z", "endTime": "2026-12-24T10:20:00Z", "type": "AWAKE"},
    ] + [
        {"startTime": "2026-12-24T11:00:00Z", "endTime": "2026-12-24T11:05:00Z", "type": "UNKNOWN"}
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
    assert data["sleep_light_min"] == 25
    assert data["sleep_awake_min"] == 10
    # Only DEEP + REM + LIGHT timestamps parsed (3 stages * 2 endpoints = 6); 500 UNKNOWN + 1 AWAKE skipped!
    assert parse_calls == 6


def test_fetch_core_biometrics_only_queries_sleep_and_hrv():
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if "sleep/dataPoints" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "sleep": {
                                "interval": {
                                    "startTime": "2026-12-24T07:00:00Z",
                                    "endTime": "2026-12-24T15:00:00Z",
                                },
                                "summary": {"minutesAsleep": "460", "minutesInSleepPeriod": "480"},
                                "stages": [
                                    {
                                        "startTime": "2026-12-24T08:00:00Z",
                                        "endTime": "2026-12-24T11:30:00Z",
                                        "type": "LIGHT",
                                    }
                                ],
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
                                "averageHeartRateVariabilityMilliseconds": 51.2
                            }
                        }
                    ]
                },
            )
        raise AssertionError(f"Unexpected endpoint queried by fetch_core_biometrics: {request.url.path}")

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await health.fetch_core_biometrics(
                "tok", tz_name="UTC", target_date=date(2026, 12, 24), client=client
            )

    res = asyncio.run(_run())
    assert len(seen_paths) == 2
    assert any("sleep/dataPoints" in p for p in seen_paths)
    assert any("daily-heart-rate-variability" in p for p in seen_paths)
    assert res.sleep_autofilled is True
    assert res.hrv_autofilled is True
    assert res.sleep_light_min == 210
    assert res.hrv_ms == 51.2


def test_fetch_extra_biometrics_parses_all_8_endpoints_and_truncates_exercises():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if "daily-resting-heart-rate" in path:
            return httpx.Response(200, json={"dataPoints": [{"dailyRestingHeartRate": {"beatsPerMinute": 54.6}}]})
        if "daily-sleep-temperature-derivations" in path:
            return httpx.Response(
                200,
                json={"dataPoints": [{"dailySleepTemperatureDerivations": {"nightlyTemperatureCelsius": 33.1, "baselineTemperatureCelsius": 33.25}}]},
            )
        if "daily-respiratory-rate" in path:
            return httpx.Response(200, json={"dataPoints": [{"dailyRespiratoryRate": {"breathsPerMinute": 13.84}}]})
        if "daily-oxygen-saturation" in path:
            return httpx.Response(200, json={"dataPoints": [{"dailyOxygenSaturation": {"averagePercentage": 98.12}}]})
        if "steps/dataPoints:dailyRollUp" in path:
            return httpx.Response(200, json={"rollupDataPoints": [{"steps": {"countSum": "10450"}}]})
        if "active-zone-minutes/dataPoints:dailyRollUp" in path:
            return httpx.Response(
                200,
                json={"rollupDataPoints": [{"activeZoneMinutes": {"sumInFatBurnHeartZone": "25", "sumInCardioHeartZone": "10"}}]},
            )
        if "heart-rate/dataPoints:dailyRollUp" in path:
            return httpx.Response(
                200,
                json={"rollupDataPoints": [{"heartRate": {"beatsPerMinuteMin": 45.2, "beatsPerMinuteAvg": 64.7, "beatsPerMinuteMax": 152.9}}]},
            )
        if "exercise/dataPoints" in path:
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "exercise": {
                                "exerciseType": "STRENGTH_TRAINING",
                                "interval": {
                                    "startTime": "2026-12-24T19:00:00Z",
                                    "endTime": "2026-12-24T19:45:00Z",
                                },
                            }
                        },
                        {
                            "exercise": {
                                "exerciseType": "WALKING",
                                "displayName": "Long Neighborhood Walk " + "X" * 160,
                                "activeDuration": "1800s",
                                "interval": {
                                    "startTime": "2026-12-24T14:00:00Z",
                                    "endTime": "2026-12-24T14:30:00Z",
                                },
                            }
                        },
                    ]
                },
            )
        return httpx.Response(404)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await health.fetch_extra_biometrics(
                "tok", tz_name="UTC", target_date=date(2026, 12, 24), client=client
            )

    res = asyncio.run(_run())
    assert res.date_str == "2026-12-24"
    assert res.failed == []
    assert res.metrics["resting_hr_bpm"] == "55"
    assert res.metrics["skin_temp_delta_c"] == "-0.15"
    assert res.metrics["respiratory_rate"] == "13.8"
    assert res.metrics["spo2_pct"] == "98.1"
    assert res.metrics["steps"] == "10450"
    assert res.metrics["active_zone_minutes"] == "35"
    assert res.metrics["hr_min_bpm"] == "45"
    assert res.metrics["hr_avg_bpm"] == "65"
    assert res.metrics["hr_max_bpm"] == "153"
    # Earlier walk sorted before later strength session and capped cleanly at 200 chars with ellipsis
    assert res.metrics["exercises"].startswith("Long Neighborhood Walk ")
    assert len(res.metrics["exercises"]) == 200
    assert res.metrics["exercises"].endswith("…")


def test_fetch_extra_biometrics_retries_transient_error_and_reports_persistent_failures(monkeypatch):
    monkeypatch.setattr(health, "EXTRA_METRIC_RETRY_DELAY_SECONDS", 0.0)
    attempts: dict[str, int] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        attempts[path] = attempts.get(path, 0) + 1
        # Transient 500 on first attempt for resting HR -> succeeds on retry
        if "daily-resting-heart-rate" in path:
            if attempts[path] == 1:
                return httpx.Response(500, text="Temporary glitch")
            return httpx.Response(200, json={"dataPoints": [{"dailyRestingHeartRate": {"beatsPerMinute": 56}}]})
        # Persistent 500 for steps -> listed in failed
        if "steps/dataPoints:dailyRollUp" in path:
            return httpx.Response(500, text="Still down")
        # Persistent timeout for exercises -> listed in failed
        if "exercise/dataPoints" in path:
            await asyncio.sleep(0.5)
            return httpx.Response(200, json={"dataPoints": []})
        # Clean empty 200 for all others -> NOT listed in failed
        return httpx.Response(200, json={"dataPoints": [], "rollupDataPoints": []})

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await health.fetch_extra_biometrics(
                "tok",
                tz_name="UTC",
                target_date=date(2026, 12, 24),
                client=client,
                timeout=0.05,
                retries=1,
            )

    res = asyncio.run(_run())
    assert res.metrics == {"resting_hr_bpm": "56"}
    assert "Resting HR" not in res.failed
    assert res.failed == ["Steps", "Exercises"]
    assert attempts["/v4/users/me/dataTypes/daily-resting-heart-rate/dataPoints"] == 2
    assert attempts["/v4/users/me/dataTypes/steps/dataPoints:dailyRollUp"] == 2


def test_fetch_sleep_merges_split_overnight_segments_and_excludes_naps():
    captured_filter: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_filter.append(request.url.params["filter"])
        return httpx.Response(
            200,
            json={
                "dataPoints": [
                    {
                        "sleep": {
                            # Segment 1: 2026-12-26 22:34 PST -> 2026-12-27 00:02 PST (88 min span, 85 asleep, 3 awake)
                            "interval": {
                                "startTime": "2026-12-27T06:34:00Z",
                                "endTime": "2026-12-27T08:02:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "85",
                                "minutesInSleepPeriod": "88",
                                "minutesAwake": "3",
                                "stagesSummary": [
                                    {"type": "DEEP", "minutes": "20"},
                                    {"type": "REM", "minutes": "15"},
                                    {"type": "LIGHT", "minutes": "50"},
                                    {"type": "AWAKE", "minutes": "3"},
                                ],
                            },
                            "metadata": {"mainSleep": False, "nap": False},
                        }
                    },
                    {
                        "sleep": {
                            # Segment 2 (anchor): 2026-12-27 02:07 PST -> 05:57 PST (230 min span, 209 asleep, 21 awake)
                            "interval": {
                                "startTime": "2026-12-27T10:07:00Z",
                                "endTime": "2026-12-27T13:57:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "209",
                                "minutesInSleepPeriod": "230",
                                "minutesAwake": "21",
                                "stagesSummary": [
                                    {"type": "DEEP", "minutes": "40"},
                                    {"type": "REM", "minutes": "55"},
                                    {"type": "LIGHT", "minutes": "114"},
                                    {"type": "AWAKE", "minutes": "21"},
                                ],
                            },
                            "metadata": {"mainSleep": True, "nap": False},
                        }
                    },
                ]
            },
        )

    async def _run():
        tz = health.get_local_date("America/Los_Angeles")[1]
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await health.fetch_sleep("tok", date(2026, 12, 27), tz, client)

    data, err = asyncio.run(_run())
    assert err is None
    assert data is not None
    assert captured_filter == [
        'sleep.interval.civil_end_time >= "2026-12-26T18:00:00" AND sleep.interval.civil_end_time < "2026-12-28T00:00:00"'
    ]
    assert data["bedtime"] == "22:34"
    assert data["wake_time"] == "05:57"
    assert data["hours_slept"] == 4.9
    assert data["sleep_deep_min"] == 60
    assert data["sleep_rem_min"] == 70
    assert data["sleep_light_min"] == 164
    # 3 + 21 + 125 min gap (00:02 -> 02:07) = 149 min awake
    assert data["sleep_awake_min"] == 149
    # 294 asleep / 443 total span (22:34 -> 05:57) = 66.4%
    assert data["sleep_efficiency_pct"] == 66.4


def test_fetch_sleep_merges_pre_midnight_and_post_anchor_segments():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "dataPoints": [
                    {
                        "sleep": {
                            # Pre-midnight segment ending 2026-12-26 23:50 PST
                            "interval": {
                                "startTime": "2026-12-27T06:34:00Z",
                                "endTime": "2026-12-27T07:50:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "70",
                                "minutesInSleepPeriod": "76",
                                "minutesAwake": "6",
                            },
                            "metadata": {"mainSleep": False},
                        }
                    },
                    {
                        "sleep": {
                            # Anchor segment: 2026-12-27 02:07 PST -> 05:57 PST
                            "interval": {
                                "startTime": "2026-12-27T10:07:00Z",
                                "endTime": "2026-12-27T13:57:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "209",
                                "minutesInSleepPeriod": "230",
                                "minutesAwake": "21",
                            },
                            "metadata": {"mainSleep": True},
                        }
                    },
                ]
            },
        )

    def post_anchor_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "dataPoints": [
                    {
                        "sleep": {
                            # Anchor: 2026-12-26 22:30 PST -> 2026-12-27 02:30 PST
                            "interval": {
                                "startTime": "2026-12-27T06:30:00Z",
                                "endTime": "2026-12-27T10:30:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "230",
                                "minutesInSleepPeriod": "240",
                                "minutesAwake": "10",
                            },
                            "metadata": {"mainSleep": True},
                        }
                    },
                    {
                        "sleep": {
                            # Post-anchor segment: 2026-12-27 04:30 PST -> 06:30 PST (2h gap)
                            "interval": {
                                "startTime": "2026-12-27T12:30:00Z",
                                "endTime": "2026-12-27T14:30:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "110",
                                "minutesInSleepPeriod": "120",
                                "minutesAwake": "10",
                            },
                            "metadata": {"mainSleep": False},
                        }
                    },
                ]
            },
        )

    async def _run(fn):
        tz = health.get_local_date("America/Los_Angeles")[1]
        async with httpx.AsyncClient(transport=httpx.MockTransport(fn)) as client:
            return await health.fetch_sleep("tok", date(2026, 12, 27), tz, client)

    pre_data, pre_err = asyncio.run(_run(handler))
    assert pre_err is None and pre_data is not None
    assert pre_data["bedtime"] == "22:34"
    assert pre_data["wake_time"] == "05:57"
    assert pre_data["hours_slept"] == round((70 + 209) / 60.0, 2)
    # 6 + 21 + 137 min gap (23:50 -> 02:07) = 164
    assert pre_data["sleep_awake_min"] == 164

    post_data, post_err = asyncio.run(_run(post_anchor_handler))
    assert post_err is None and post_data is not None
    assert post_data["bedtime"] == "22:30"
    assert post_data["wake_time"] == "06:30"
    assert post_data["hours_slept"] == round((230 + 110) / 60.0, 2)
    # 10 + 10 + 120 min gap = 140
    assert post_data["sleep_awake_min"] == 140


def test_fetch_sleep_excludes_naps_and_overlapping_duplicates():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "dataPoints": [
                    {
                        "sleep": {
                            # Anchor: 2026-12-27 00:00 PST -> 07:00 PST (420 min span)
                            "interval": {
                                "startTime": "2026-12-27T08:00:00Z",
                                "endTime": "2026-12-27T15:00:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "400",
                                "minutesInSleepPeriod": "420",
                                "minutesAwake": "20",
                            },
                            "metadata": {"mainSleep": True},
                        }
                    },
                    {
                        "sleep": {
                            # Competing overlapping same-day mainSleep duplicate -> ignored
                            "interval": {
                                "startTime": "2026-12-27T08:30:00Z",
                                "endTime": "2026-12-27T14:30:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {"minutesAsleep": "350"},
                            "metadata": {"mainSleep": True},
                        }
                    },
                    {
                        "sleep": {
                            # Explicit nap 2h after wake -> excluded
                            "interval": {
                                "startTime": "2026-12-27T17:00:00Z",
                                "endTime": "2026-12-27T17:45:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {"minutesAsleep": "40"},
                            "metadata": {"mainSleep": False, "nap": True},
                        }
                    },
                    {
                        "sleep": {
                            # Untagged afternoon nap >4h after wake (12:00 PST = 5h gap) -> excluded
                            "interval": {
                                "startTime": "2026-12-27T20:00:00Z",
                                "endTime": "2026-12-27T21:00:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {"minutesAsleep": "50"},
                            "metadata": {"mainSleep": False},
                        }
                    },
                ]
            },
        )

    async def _run():
        tz = health.get_local_date("America/Los_Angeles")[1]
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await health.fetch_sleep("tok", date(2026, 12, 27), tz, client)

    data, err = asyncio.run(_run())
    assert err is None and data is not None
    assert data["bedtime"] == "00:00"
    assert data["wake_time"] == "07:00"
    assert data["hours_slept"] == round(400 / 60.0, 2)
    assert data["sleep_awake_min"] == 20
    assert data["sleep_efficiency_pct"] == round(400 / 420 * 100.0, 1)


def test_fetch_sleep_merges_short_overnight_segment_flagged_as_nap_and_excludes_daytime_naps():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "dataPoints": [
                    {
                        "sleep": {
                            # Early-evening nap: 2026-12-26 18:30 -> 19:15 PST (gap 3h19m, ends before 20:00 -> excluded)
                            "interval": {
                                "startTime": "2026-12-27T02:30:00Z",
                                "endTime": "2026-12-27T03:15:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "40",
                                "minutesInSleepPeriod": "45",
                                "minutesAwake": "5",
                            },
                            "metadata": {"mainSleep": False, "nap": True},
                        }
                    },
                    {
                        "sleep": {
                            # Short overnight segment 1 flagged nap=True by Google Health (<3h, no stages):
                            # 2026-12-26 22:34 -> 2026-12-27 00:02 PST (88m span, 85 asleep, 3 awake)
                            "interval": {
                                "startTime": "2026-12-27T06:34:00Z",
                                "endTime": "2026-12-27T08:02:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "85",
                                "minutesInSleepPeriod": "88",
                                "minutesAwake": "3",
                            },
                            "metadata": {"mainSleep": False, "nap": True},
                        }
                    },
                    {
                        "sleep": {
                            # Anchor segment 2: 2026-12-27 02:07 -> 05:57 PST (230m span, 209 asleep, 21 awake)
                            "interval": {
                                "startTime": "2026-12-27T10:07:00Z",
                                "endTime": "2026-12-27T13:57:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "209",
                                "minutesInSleepPeriod": "230",
                                "minutesAwake": "21",
                            },
                            "metadata": {"mainSleep": True, "nap": False},
                        }
                    },
                    {
                        "sleep": {
                            # Mid-morning nap: 2026-12-27 09:00 -> 09:45 PST (gap 3h03m, starts at 09:00 -> excluded)
                            "interval": {
                                "startTime": "2026-12-27T17:00:00Z",
                                "endTime": "2026-12-27T17:45:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "40",
                                "minutesInSleepPeriod": "45",
                                "minutesAwake": "5",
                            },
                            "metadata": {"mainSleep": False, "nap": True},
                        }
                    },
                ]
            },
        )

    def post_anchor_nap_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "dataPoints": [
                    {
                        "sleep": {
                            # Anchor: 2026-12-26 22:30 -> 2026-12-27 02:30 PST
                            "interval": {
                                "startTime": "2026-12-27T06:30:00Z",
                                "endTime": "2026-12-27T10:30:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "230",
                                "minutesInSleepPeriod": "240",
                                "minutesAwake": "10",
                            },
                            "metadata": {"mainSleep": True, "nap": False},
                        }
                    },
                    {
                        "sleep": {
                            # Post-anchor short overnight segment flagged nap=True:
                            # 2026-12-27 04:30 -> 06:30 PST (starts < 09:00 -> merged)
                            "interval": {
                                "startTime": "2026-12-27T12:30:00Z",
                                "endTime": "2026-12-27T14:30:00Z",
                                "endUtcOffset": "-28800s",
                            },
                            "summary": {
                                "minutesAsleep": "110",
                                "minutesInSleepPeriod": "120",
                                "minutesAwake": "10",
                            },
                            "metadata": {"mainSleep": False, "nap": True},
                        }
                    },
                ]
            },
        )

    async def _run(fn):
        tz = health.get_local_date("America/Los_Angeles")[1]
        async with httpx.AsyncClient(transport=httpx.MockTransport(fn)) as client:
            return await health.fetch_sleep("tok", date(2026, 12, 27), tz, client)

    data, err = asyncio.run(_run(handler))
    assert err is None and data is not None
    assert data["bedtime"] == "22:34"
    assert data["wake_time"] == "05:57"
    assert data["hours_slept"] == 4.9
    # 3 + 21 + 125 min gap (00:02 -> 02:07) = 149
    assert data["sleep_awake_min"] == 149
    # 294 / 443 = 66.4%
    assert data["sleep_efficiency_pct"] == 66.4

    post_data, post_err = asyncio.run(_run(post_anchor_nap_handler))
    assert post_err is None and post_data is not None
    assert post_data["bedtime"] == "22:30"
    assert post_data["wake_time"] == "06:30"
    assert post_data["hours_slept"] == round((230 + 110) / 60.0, 2)
    assert post_data["sleep_awake_min"] == 140

