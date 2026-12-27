from __future__ import annotations

import asyncio
import json
from datetime import date

import httpx

from api import health, sheets
from scripts import backfill_sheet


def test_build_date_chunks_respects_span_limits_and_skips_large_gaps():
    dates = [
        date(2026, 1, 1),
        date(2026, 1, 10),
        date(2026, 1, 20),
        date(2026, 1, 20),  # duplicate
        date(2026, 6, 1),
        date(2026, 6, 5),
    ]
    hr_chunks = health._build_date_chunks(dates, 14)
    assert hr_chunks == [
        (date(2026, 1, 1), date(2026, 1, 11)),
        (date(2026, 1, 20), date(2026, 1, 21)),
        (date(2026, 6, 1), date(2026, 6, 6)),
    ]
    for start, end in hr_chunks:
        assert (end - start).days <= 14

    chunks_90 = health._build_date_chunks(dates, 90)
    assert chunks_90 == [
        (date(2026, 1, 1), date(2026, 1, 21)),
        (date(2026, 6, 1), date(2026, 6, 6)),
    ]
    for start, end in chunks_90:
        assert (end - start).days <= 90


def test_fetch_secondary_biometrics_for_dates_all_15_metrics_pagination_and_429_retry():
    hr_spans: list[int] = []
    steps_attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal steps_attempts
        path = request.url.path
        params = request.url.params

        # Sleep: paginated across 2 pages; day 1 uses stages, day 2 uses stagesSummary fallback
        if path.endswith("/dataTypes/sleep/dataPoints"):
            assert int(params["pageSize"]) == 25
            if not params.get("pageToken"):
                return httpx.Response(
                    200,
                    json={
                        "dataPoints": [
                            {
                                "sleep": {
                                    "metadata": {"mainSleep": True},
                                    "interval": {
                                        "startTime": "2026-11-01T07:00:00Z",
                                        "endTime": "2026-11-01T14:30:00Z",
                                        "endUtcOffset": "-28800s",  # 2026-11-01 06:30 local
                                    },
                                    "summary": {
                                        "minutesAsleep": "400",
                                        "minutesInSleepPeriod": "450",
                                        "minutesAwake": "50",
                                    },
                                    "stages": [
                                        {"type": "LIGHT", "startTime": "2026-11-01T07:00:00Z", "endTime": "2026-11-01T10:30:00Z"},
                                        {"type": "DEEP", "startTime": "2026-11-01T10:30:00Z", "endTime": "2026-11-01T12:00:00Z"},
                                        {"type": "REM", "startTime": "2026-11-01T12:00:00Z", "endTime": "2026-11-01T13:40:00Z"},
                                    ],
                                }
                            },
                            {
                                "sleep": {
                                    "metadata": {"mainSleep": False},
                                    "interval": {
                                        "startTime": "2026-11-01T21:00:00Z",
                                        "endTime": "2026-11-01T22:00:00Z",
                                        "endUtcOffset": "-28800s",
                                    },
                                    "summary": {"minutesAsleep": "60"},
                                }
                            },
                        ],
                        "nextPageToken": "sleep-p2",
                    },
                )
            assert params.get("pageToken") == "sleep-p2"
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "sleep": {
                                "metadata": {"mainSleep": True},
                                "interval": {
                                    "startTime": "2026-11-20T07:00:00Z",
                                    "endTime": "2026-11-20T15:00:00Z",
                                    "endUtcOffset": "-28800s",  # 2026-11-20 07:00 local
                                },
                                "summary": {
                                    "minutesAsleep": "420",
                                    "minutesInSleepPeriod": "480",
                                    "stagesSummary": [
                                        {"type": "LIGHT", "minutes": "210"},
                                        {"type": "DEEP", "minutes": "105"},
                                        {"type": "REM", "minutes": "105"},
                                        {"type": "AWAKE", "minutes": "60"},
                                    ],
                                },
                            }
                        }
                    ]
                },
            )

        if path.endswith("/dataTypes/daily-resting-heart-rate/dataPoints"):
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {"dailyRestingHeartRate": {"date": {"year": 2026, "month": 11, "day": 1}, "beatsPerMinute": "55.4"}},
                        {"dailyRestingHeartRate": {"date": {"year": 2026, "month": 11, "day": 20}, "beatsPerMinute": 58}},
                    ]
                },
            )

        if path.endswith("/dataTypes/daily-sleep-temperature-derivations/dataPoints"):
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "dailySleepTemperatureDerivations": {
                                "date": {"year": 2026, "month": 11, "day": 1},
                                "nightlyTemperatureCelsius": 34.12,
                                "baselineTemperatureCelsius": 33.95,
                            }
                        }
                    ]
                },
            )

        if path.endswith("/dataTypes/daily-respiratory-rate/dataPoints"):
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "dailyRespiratoryRate": {
                                "date": {"year": 2026, "month": 11, "day": 1},
                                "breathsPerMinute": 14.34,
                            }
                        }
                    ]
                },
            )

        if path.endswith("/dataTypes/daily-oxygen-saturation/dataPoints"):
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "dailyOxygenSaturation": {
                                "date": {"year": 2026, "month": 11, "day": 1},
                                "averagePercentage": 97.6,
                            }
                        }
                    ]
                },
            )

        # Steps: first call returns 429, retry succeeds
        if path.endswith("/dataTypes/steps/dataPoints:dailyRollUp"):
            steps_attempts += 1
            body = json.loads(request.content)
            assert body["pageSize"] == 90
            if steps_attempts == 1:
                return httpx.Response(429, headers={"Retry-After": "0"}, text="Rate limited")
            return httpx.Response(
                200,
                json={
                    "rollupDataPoints": [
                        {
                            "civilStartTime": {"date": {"year": 2026, "month": 11, "day": 20}},
                            "steps": {"countSum": "10420"},
                        },
                        {
                            "civilStartTime": {"date": {"year": 2026, "month": 11, "day": 1}},
                            "steps": {"countSum": "8123"},
                        },
                    ]
                },
            )

        if path.endswith("/dataTypes/active-zone-minutes/dataPoints:dailyRollUp"):
            return httpx.Response(
                200,
                json={
                    "rollupDataPoints": [
                        {
                            "civilStartTime": {"date": {"year": 2026, "month": 11, "day": 1}},
                            "activeZoneMinutes": {
                                "sumInFatBurnHeartZone": "20",
                                "sumInCardioHeartZone": "12",
                                "sumInPeakHeartZone": "3",
                            },
                        }
                    ]
                },
            )

        # Heart rate: must be split into <= 14 day chunks and paginated
        if path.endswith("/dataTypes/heart-rate/dataPoints:dailyRollUp"):
            body = json.loads(request.content)
            assert body["pageSize"] == 14
            s_d = body["range"]["start"]["date"]
            e_d = body["range"]["end"]["date"]
            s_date = date(s_d["year"], s_d["month"], s_d["day"])
            e_date = date(e_d["year"], e_d["month"], e_d["day"])
            span = (e_date - s_date).days
            hr_spans.append(span)
            assert span <= 14
            if s_date == date(2026, 11, 1):
                if not body.get("pageToken"):
                    return httpx.Response(
                        200,
                        json={
                            "rollupDataPoints": [],
                            "nextPageToken": "hr-p2",
                        },
                    )
                return httpx.Response(
                    200,
                    json={
                        "rollupDataPoints": [
                            {
                                "civilStartTime": {"date": {"year": 2026, "month": 11, "day": 1}},
                                "heartRate": {
                                    "beatsPerMinuteMin": 47,
                                    "beatsPerMinuteAvg": 63.4,
                                    "beatsPerMinuteMax": 149,
                                },
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "rollupDataPoints": [
                        {
                            "civilStartTime": {"date": {"year": 2026, "month": 11, "day": 20}},
                            "heartRate": {
                                "beatsPerMinuteMin": 50,
                                "beatsPerMinuteAvg": 68,
                                "beatsPerMinuteMax": 162,
                            },
                        }
                    ]
                },
            )

        if path.endswith("/dataTypes/exercise/dataPoints"):
            assert int(params["pageSize"]) == 25
            if not params.get("pageToken"):
                return httpx.Response(
                    200,
                    json={
                        "dataPoints": [
                            {
                                "exercise": {
                                    "displayName": "Evening Yoga",
                                    "activeDuration": "1800s",
                                    "interval": {
                                        "startTime": "2026-11-02T02:00:00Z",
                                        "startUtcOffset": "-28800s",  # 2026-11-01 18:00 local
                                    },
                                }
                            }
                        ],
                        "nextPageToken": "ex-p2",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "exercise": {
                                "exerciseType": "RUNNING",
                                "activeDuration": "2400s",
                                "interval": {
                                    "startTime": "2026-11-01T15:00:00Z",
                                    "startUtcOffset": "-28800s",  # 2026-11-01 07:00 local
                                },
                            }
                        },
                        {
                            "exercise": {
                                "displayName": "A" * 240,
                                "activeDuration": "600s",
                                "interval": {
                                    "startTime": "2026-11-20T18:00:00Z",
                                    "startUtcOffset": "-28800s",
                                },
                            }
                        },
                    ]
                },
            )

        return httpx.Response(404)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await health.fetch_secondary_biometrics_for_dates(
                "health-tok",
                [date(2026, 11, 1), date(2026, 11, 20)],
                client=client,
                retry_base_delay=0.0,
            )

    by_date, warnings = asyncio.run(_run())
    assert warnings == []
    assert steps_attempts == 2
    assert hr_spans == [1, 1, 1]
    assert by_date["2026-11-01"] == {
        "sleep_light_min": "210",
        "sleep_deep_min": "90",
        "sleep_rem_min": "100",
        "sleep_awake_min": "50",
        "sleep_efficiency_pct": "88.9",
        "resting_hr_bpm": "55",
        "skin_temp_delta_c": "0.17",
        "respiratory_rate": "14.3",
        "spo2_pct": "97.6",
        "steps": "8123",
        "active_zone_minutes": "35",
        "hr_min_bpm": "47",
        "hr_avg_bpm": "63",
        "hr_max_bpm": "149",
        "exercises": "Running 40m, Evening Yoga 30m",
    }
    assert by_date["2026-11-20"]["sleep_light_min"] == "210"
    assert by_date["2026-11-20"]["sleep_awake_min"] == "60"
    assert by_date["2026-11-20"]["steps"] == "10420"
    assert by_date["2026-11-20"]["hr_max_bpm"] == "162"
    assert len(by_date["2026-11-20"]["exercises"]) == 200
    assert by_date["2026-11-20"]["exercises"].endswith("…")


def test_collect_targets_and_build_updates_only_touch_blank_cells_with_minimal_spans():
    header = list(sheets.SHEET_HEADERS)
    # Row 2: col O (14) blank, P (15) filled ("80"), Q (16) blank, R..AC filled except X..AC missing
    row2 = ["2026-12-01", "23:00", "07:00", "7.5", "45", "1", "1", "7", "7", "", "", "", "Yes", "ts"] + [
        "", "80", "", "15", "95.0", "0.10", "14.0", "98.0", "7000"
    ]
    # Duplicate date on Row 3 with only steps blank
    row3 = ["2026-12-01", "23:00", "07:00", "7.5", "45", "1", "1", "7", "7", "", "", "", "Yes", "ts"] + [
        "56", "80", "95", "15", "95.0", "0.10", "14.0", "98.0", "", "200", "30", "Walk 20m", "48", "64", "130"
    ]
    # Filtered out row
    row4 = ["2026-11-01"] + [""] * 13
    # Invalid date row
    row5 = ["not-a-date"] + [""] * 13

    targets, dates, needed_keys, skipped = backfill_sheet.collect_backfill_targets(
        [header, row2, row3, row4, row5],
        since=date(2026, 12, 1),
        until=date(2026, 12, 31),
    )
    assert skipped == 1
    assert dates == [date(2026, 12, 1)]
    assert [t.sheet_row for t in targets] == [2, 3]
    assert targets[0].blank_col_indices == [14, 16, 23, 24, 25, 26, 27, 28]
    assert targets[1].blank_col_indices == [22]
    assert "resting_hr_bpm" in needed_keys
    assert "steps" in needed_keys

    updates, diffs, counts = backfill_sheet.build_cell_updates(
        targets,
        {
            "2026-12-01": {
                "resting_hr_bpm": "54",
                "sleep_deep_min": "999",  # must NOT overwrite existing "80" in P2
                "sleep_rem_min": "92",
                "steps": "8500",
                "sleep_light_min": "205",
                "active_zone_minutes": "40",
            }
        },
    )
    assert updates == [
        ("O2:O2", [["54"]]),
        ("Q2:Q2", [["92"]]),
        ("X2:Y2", [["205", "40"]]),
        ("W3:W3", [["8500"]]),
    ]
    assert counts == {
        "Resting HR (bpm)": 1,
        "Sleep REM (min)": 1,
        "Sleep Light (min)": 1,
        "Active Zone Minutes": 1,
        "Steps": 1,
    }
    assert len(diffs) == 2

    # Headerless Row 1 shifts sheet_row by +1 to leave room for inserted header row
    headerless = [["2026-12-02", "23:00", "07:00", "7.0", "40"]]
    hl_targets, _, _, _ = backfill_sheet.collect_backfill_targets(headerless)
    assert hl_targets[0].sheet_row == 2


def test_run_backfill_dry_run_apply_and_notes_only(monkeypatch):
    monkeypatch.setenv("TIMEZONE", "America/Los_Angeles")
    custom_headers = ["Date", "Bedtime (Custom)"] + sheets.SHEET_HEADERS[2:23]
    row2 = [
        "2026-12-20", "23:00", "07:00", "7.5", "48", "1", "1", "8", "8",
        "", "", "Good day", "Yes", "2026-12-20T09:00:00-08:00",
        "55", "80", "90", "15", "96.0", "0.05", "14.2", "97.9", "",
    ]
    sheet_mutations: list[tuple[str, str]] = []
    header_put_info: list[tuple[str, dict]] = []
    notes_post_info: list[dict] = []
    cells_post_info: list[dict] = []
    health_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal health_calls
        host = request.url.host
        path = request.url.raw_path.decode("utf-8")

        if host == "health.googleapis.com":
            health_calls += 1
            if "daily-heart-rate" in path:
                return httpx.Response(200, json={"dataPoints": []})
            if "/sleep/" in path:
                return httpx.Response(
                    200,
                    json={
                        "dataPoints": [
                            {
                                "sleep": {
                                    "metadata": {"mainSleep": True},
                                    "interval": {
                                        "startTime": "2026-12-20T07:00:00Z",
                                        "endTime": "2026-12-20T15:00:00Z",
                                        "endUtcOffset": "-28800s",
                                    },
                                    "summary": {
                                        "minutesAsleep": "430",
                                        "minutesInSleepPeriod": "480",
                                        "stagesSummary": [{"type": "LIGHT", "minutes": "215"}],
                                    },
                                }
                            }
                        ]
                    },
                )
            if "/steps/" in path:
                return httpx.Response(
                    200,
                    json={
                        "rollupDataPoints": [
                            {
                                "civilStartTime": {"date": {"year": 2026, "month": 12, "day": 20}},
                                "steps": {"countSum": "9500"},
                            }
                        ]
                    },
                )
            if "/active-zone-minutes/" in path:
                return httpx.Response(
                    200,
                    json={
                        "rollupDataPoints": [
                            {
                                "civilStartTime": {"date": {"year": 2026, "month": 12, "day": 20}},
                                "activeZoneMinutes": {"sumInFatBurnHeartZone": "32"},
                            }
                        ]
                    },
                )
            if "/heart-rate/" in path:
                return httpx.Response(
                    200,
                    json={
                        "rollupDataPoints": [
                            {
                                "civilStartTime": {"date": {"year": 2026, "month": 12, "day": 20}},
                                "heartRate": {
                                    "beatsPerMinuteMin": 49,
                                    "beatsPerMinuteAvg": 65,
                                    "beatsPerMinuteMax": 144,
                                },
                            }
                        ]
                    },
                )
            if "/exercise/" in path:
                return httpx.Response(
                    200,
                    json={
                        "dataPoints": [
                            {
                                "exercise": {
                                    "displayName": "Hike",
                                    "activeDuration": "3600s",
                                    "interval": {
                                        "startTime": "2026-12-20T19:00:00Z",
                                        "startUtcOffset": "-28800s",
                                    },
                                }
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"dataPoints": []})

        # Google Sheets mock
        if request.method == "GET" and f"A%3A{sheets.SHEET_END_COL}" in path:
            return httpx.Response(
                400, json={"error": {"message": "Range exceeds grid limits. Max columns: 26"}}
            )
        if request.method == "GET" and path.endswith("/values/%27Sheet1%27"):
            return httpx.Response(200, json={"values": [custom_headers, row2]})
        if request.method == "GET" and f"A1%3A{sheets.SHEET_END_COL}1" in path:
            return httpx.Response(200, json={"values": [custom_headers]})
        if request.method == "GET" and "/values" not in path:
            return httpx.Response(
                200,
                json={
                    "sheets": [
                        {
                            "properties": {
                                "sheetId": 0,
                                "title": "Sheet1",
                                "gridProperties": {"columnCount": 26},
                            },
                            "data": [{"rowData": [{"values": [{"note": "Keep this note"}]}]}],
                        }
                    ]
                },
            )

        sheet_mutations.append((request.method, path))
        if request.method == "PUT":
            header_put_info.append((path, json.loads(request.content)))
            return httpx.Response(200, json={"updatedRows": 1})
        if request.method == "POST" and "/values:batchUpdate" in path:
            body = json.loads(request.content)
            cells_post_info.append(body)
            total = sum(len(r) for item in body["data"] for r in item["values"])
            return httpx.Response(200, json={"totalUpdatedCells": total})
        if request.method == "POST" and ":batchUpdate" in path:
            notes_post_info.append(json.loads(request.content))
            return httpx.Response(200, json={})
        return httpx.Response(500)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            dry = await backfill_sheet.run_backfill(
                health_token="h-tok",
                sheets_token="s-tok",
                spreadsheet_id="sid",
                sheet_name="Sheet1",
                apply=False,
                client=client,
            )
            dry_mutations = len(sheet_mutations)
            applied = await backfill_sheet.run_backfill(
                health_token="h-tok",
                sheets_token="s-tok",
                spreadsheet_id="sid",
                sheet_name="Sheet1",
                apply=True,
                client=client,
            )
            health_before_notes_only = health_calls
            notes_only = await backfill_sheet.run_backfill(
                health_token=None,
                sheets_token="s-tok",
                spreadsheet_id="sid",
                sheet_name="Sheet1",
                apply=True,
                notes_only=True,
                client=client,
            )
            return dry, dry_mutations, applied, notes_only, health_calls - health_before_notes_only

    dry, dry_mutations, applied, notes_only, health_during_notes_only = asyncio.run(_run())

    # Dry run made zero mutating Sheets requests
    assert dry_mutations == 0
    assert dry["row1_plan"]["missing_indices"] == [23, 24, 25, 26, 27, 28]
    assert dry["notes_to_update"] == list(range(1, 29))
    assert dry["cells_planned"] == 7

    # Apply wrote ONLY missing header columns X1:AC1 (preserving custom col 2), notes 1..28, and blank W2:AC2
    assert applied["cells_updated"] == 7
    assert f"X1%3A{sheets.SHEET_END_COL}1" in header_put_info[0][0]
    assert header_put_info[0][1] == {"values": [sheets.SHEET_HEADERS[23:]]}
    assert notes_post_info[0]["requests"][0]["appendDimension"]["length"] == 3
    assert notes_post_info[0]["requests"][1]["updateCells"]["range"]["startColumnIndex"] == 1
    assert cells_post_info[0]["data"] == [
        {
            "range": "'Sheet1'!W2:AC2",
            "values": [["9500", "215", "32", "Hike 60m", "49", "65", "144"]],
        }
    ]

    # Notes-only skipped Health API entirely
    assert notes_only["notes_only"] is True
    assert health_during_notes_only == 0


def test_fetch_secondary_biometrics_merges_split_sleep_and_dedups_chunk_overlap():
    sleep_filters: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/dataTypes/sleep/dataPoints"):
            sleep_filters.append(request.url.params["filter"])
            return httpx.Response(
                200,
                json={
                    "dataPoints": [
                        {
                            "name": "users/me/dataTypes/sleep/dataPoints/seg1",
                            "sleep": {
                                # Pre-midnight split segment: 2026-12-26 22:34 -> 23:50 PST
                                "interval": {
                                    "startTime": "2026-12-27T06:34:00Z",
                                    "endTime": "2026-12-27T07:50:00Z",
                                    "endUtcOffset": "-28800s",
                                },
                                "summary": {
                                    "minutesAsleep": "70",
                                    "minutesInSleepPeriod": "76",
                                    "minutesAwake": "6",
                                    "stagesSummary": [
                                        {"type": "DEEP", "minutes": "20"},
                                        {"type": "REM", "minutes": "10"},
                                        {"type": "LIGHT", "minutes": "40"},
                                        {"type": "AWAKE", "minutes": "6"},
                                    ],
                                },
                                "metadata": {"mainSleep": False, "nap": False},
                            },
                        },
                        {
                            "name": "users/me/dataTypes/sleep/dataPoints/seg2",
                            "sleep": {
                                # Anchor segment: 2026-12-27 02:07 -> 05:57 PST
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
                            },
                        },
                        {
                            "name": "users/me/dataTypes/sleep/dataPoints/nap1",
                            "sleep": {
                                # Explicit daytime nap -> excluded
                                "interval": {
                                    "startTime": "2026-12-27T21:00:00Z",
                                    "endTime": "2026-12-27T22:00:00Z",
                                    "endUtcOffset": "-28800s",
                                },
                                "summary": {
                                    "minutesAsleep": "55",
                                    "minutesInSleepPeriod": "60",
                                    "minutesAwake": "5",
                                    "stagesSummary": [{"type": "LIGHT", "minutes": "55"}],
                                },
                                "metadata": {"mainSleep": False, "nap": True},
                            },
                        },
                    ]
                },
            )
        return httpx.Response(200, json={"dataPoints": [], "rollupDataPoints": []})

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await health.fetch_secondary_biometrics_for_dates(
                "tok",
                [date(2026, 8, 1), date(2026, 12, 27)],
                needed_keys={
                    "sleep_deep_min",
                    "sleep_rem_min",
                    "sleep_light_min",
                    "sleep_awake_min",
                    "sleep_efficiency_pct",
                },
                tz_name="America/Los_Angeles",
                client=client,
            )

    by_date, warnings = asyncio.run(_run())
    assert warnings == []
    assert len(sleep_filters) == 2
    assert 'sleep.interval.civil_end_time >= "2026-12-26T18:00:00"' in sleep_filters[1]
    day = by_date["2026-12-27"]
    assert day["sleep_deep_min"] == "60"
    assert day["sleep_rem_min"] == "65"
    assert day["sleep_light_min"] == "154"
    # 6 + 21 + 137 min gap (23:50 -> 02:07) = 164
    assert day["sleep_awake_min"] == "164"
    assert day["sleep_efficiency_pct"] == f"{round(279 / 443 * 100.0, 1):.1f}"
