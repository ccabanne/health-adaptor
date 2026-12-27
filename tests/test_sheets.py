from __future__ import annotations

import asyncio
import json

import httpx

from api import sheets


def test_check_already_logged_found_and_absent():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "%27Reflections%27!A%3AA" in request.url.raw_path.decode("utf-8")
        return httpx.Response(
            200,
            json={"values": [["Date"], ["2026-12-23"], ["2026-12-24"]]},
        )

    transport = httpx.MockTransport(handler)

    async def _run(target: str):
        async with httpx.AsyncClient(transport=transport) as client:
            return await sheets.check_already_logged(
                "tok",
                target,
                spreadsheet_id="sheet123",
                sheet_name="Reflections",
                client=client,
            )

    found, warn = asyncio.run(_run("2026-12-24"))
    assert found is True
    assert warn is None

    found2, warn2 = asyncio.run(_run("2026-12-25"))
    assert found2 is False
    assert warn2 is None


def test_check_already_logged_handles_api_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Forbidden")

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await sheets.check_already_logged(
                "tok",
                "2026-12-24",
                spreadsheet_id="sheet123",
                sheet_name="Reflections",
                client=client,
            )

    found, warn = asyncio.run(_run())
    assert found is False
    assert warn is not None
    assert "403" in warn


def test_append_reflection_success():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"updates": {"updatedRows": 1}})

    transport = httpx.MockTransport(handler)
    row = [
        "2026-12-24",
        "23:15",
        "07:00",
        "7.58",
        "45.7",
        "2",
        "1",
        "7",
        "8",
        "Fatigue, Headache",
        "None",
        "Felt rested today",
        "Yes",
        "2026-12-24T20:10:00-08:00",
    ]

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await sheets.append_reflection(
                "tok",
                row,
                spreadsheet_id="sheet123",
                sheet_name="Reflections",
                client=client,
            )

    saved, err = asyncio.run(_run())
    assert saved is True
    assert err is None
    req = captured[0]
    assert req.method == "POST"
    assert f"%27Reflections%27!A%3A{sheets.SHEET_END_COL}:append" in req.url.raw_path.decode("utf-8")
    assert req.url.params["valueInputOption"] == "USER_ENTERED"
    assert json.loads(req.content) == {"values": [row]}


def test_check_already_logged_quotes_hyphenated_sheet_name():
    captured_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_paths.append(request.url.raw_path.decode("utf-8"))
        return httpx.Response(200, json={"values": [["Date"]]})

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await sheets.check_already_logged(
                "tok",
                "2026-12-24",
                spreadsheet_id="sheet123",
                sheet_name="daily-reflection-sheet",
                client=client,
            )

    found, warn = asyncio.run(_run())
    assert found is False
    assert warn is None
    assert "%27daily-reflection-sheet%27!A%3AA" in captured_paths[0]


def test_ensure_headers_empty_sheet_writes_headers():
    requests_seen: list[tuple[str, str]] = []
    written_body: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append((request.method, request.url.raw_path.decode("utf-8")))
        if request.method == "GET":
            return httpx.Response(200, json={})
        if request.method == "PUT":
            nonlocal written_body
            written_body = json.loads(request.content)
            return httpx.Response(200, json={"updatedRows": 1})
        return httpx.Response(500)

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await sheets.ensure_headers(
                "tok",
                spreadsheet_id="sheet123",
                sheet_name="Sheet1",
                client=client,
            )

    ok, err = asyncio.run(_run())
    assert ok is True
    assert err is None
    assert [m for m, _ in requests_seen] == ["GET", "PUT"]
    assert written_body == {"values": [sheets.SHEET_HEADERS]}


def test_ensure_headers_noop_when_already_present():
    requests_seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request.method)
        return httpx.Response(200, json={"values": [sheets.SHEET_HEADERS]})

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await sheets.ensure_headers(
                "tok",
                spreadsheet_id="sheet123",
                sheet_name="Sheet1",
                client=client,
            )

    ok, err = asyncio.run(_run())
    assert ok is True
    assert err is None
    assert requests_seen == ["GET"]


def test_ensure_headers_updates_partial_header_in_place():
    requests_seen: list[tuple[str, str]] = []
    written_body: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append((request.method, request.url.raw_path.decode("utf-8")))
        if request.method == "GET":
            return httpx.Response(200, json={"values": [["Date", "Bedtime", "Wake Time"]]})
        if request.method == "PUT":
            nonlocal written_body
            written_body = json.loads(request.content)
            return httpx.Response(200, json={"updatedRows": 1})
        return httpx.Response(500)

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await sheets.ensure_headers(
                "tok",
                spreadsheet_id="sheet123",
                sheet_name="Sheet1",
                client=client,
            )

    ok, err = asyncio.run(_run())
    assert ok is True
    assert err is None
    assert [m for m, _ in requests_seen] == ["GET", "PUT"]
    assert f"D1%3A{sheets.SHEET_END_COL}1" in requests_seen[1][1]
    assert written_body == {"values": [sheets.SHEET_HEADERS[3:]]}


def test_ensure_headers_inserts_row_above_existing_data():
    calls: list[tuple[str, str]] = []
    batch_body: dict = {}
    written_body: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.raw_path.decode("utf-8")))
        if request.method == "GET" and f"A1%3A{sheets.SHEET_END_COL}1" in request.url.raw_path.decode("utf-8"):
            return httpx.Response(200, json={"values": [["2026-12-24", "23:00", "07:00"]]})
        if request.method == "GET":
            return httpx.Response(
                200,
                json={"sheets": [{"properties": {"sheetId": 0, "title": "Sheet1"}}]},
            )
        if request.method == "POST":
            nonlocal batch_body
            batch_body = json.loads(request.content)
            return httpx.Response(200, json={})
        if request.method == "PUT":
            nonlocal written_body
            written_body = json.loads(request.content)
            return httpx.Response(200, json={"updatedRows": 1})
        return httpx.Response(500)

    transport = httpx.MockTransport(handler)

    async def _run():
        async with httpx.AsyncClient(transport=transport) as client:
            return await sheets.ensure_headers(
                "tok",
                spreadsheet_id="sheet123",
                sheet_name="Sheet1",
                client=client,
            )

    ok, err = asyncio.run(_run())
    assert ok is True
    assert err is None
    assert [m for m, _ in calls] == ["GET", "GET", "POST", "PUT"]
    assert batch_body == {
        "requests": [
            {
                "insertDimension": {
                    "range": {
                        "sheetId": 0,
                        "dimension": "ROWS",
                        "startIndex": 0,
                        "endIndex": 1,
                    },
                    "inheritFromBefore": False,
                }
            }
        ]
    }
    assert written_body == {"values": [sheets.SHEET_HEADERS]}


def _make_sample_sheet_rows(count: int) -> list[list[str]]:
    from datetime import date, timedelta

    start = date(2026, 12, 24) - timedelta(days=count - 1)
    pad = len(sheets.SHEET_HEADERS) - 5
    rows: list[list[str]] = [list(sheets.SHEET_HEADERS)]
    for i in range(count):
        d_str = (start + timedelta(days=i)).isoformat()
        rows.append([d_str, "23:00", "07:00", "7.5", "45.0"] + [""] * pad)
    return rows


def test_read_reflections_bounded_tail_large_sheet_cold_and_warm():
    sheets.clear_row_count_hints()
    all_rows = _make_sample_sheet_rows(500)
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        seen_paths.append(path)
        if "/values" not in path:
            return httpx.Response(
                200,
                json={
                    "sheets": [
                        {
                            "properties": {
                                "title": "Reflections",
                                "gridProperties": {"rowCount": len(all_rows)},
                            }
                        }
                    ]
                },
            )
        if "/values:batchGet" in path:
            ranges = request.url.params.get_list("ranges")
            assert ranges == [
                f"'Reflections'!A1:{sheets.SHEET_END_COL}1",
                f"'Reflections'!A432:{sheets.SHEET_END_COL}",
            ]
            return httpx.Response(
                200,
                json={
                    "valueRanges": [
                        {"values": [all_rows[0]]},
                        {"values": all_rows[431:]},
                    ]
                },
            )
        raise AssertionError(f"Unexpected full-sheet request: {path}")

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            rows1, err1 = await sheets.read_reflections(
                "tok", limit=60, spreadsheet_id="sid_large", sheet_name="Reflections", client=client
            )
            rows2, err2 = await sheets.read_reflections(
                "tok", limit=60, spreadsheet_id="sid_large", sheet_name="Reflections", client=client
            )
            return rows1, err1, rows2, err2

    rows1, err1, rows2, err2 = asyncio.run(_run())
    assert err1 is None and err2 is None
    assert len(rows1) == 61 and len(rows2) == 61
    assert rows1[0] == sheets.SHEET_HEADERS
    assert rows1[1][0] == all_rows[-60][0]
    assert rows1[-1][0] == all_rows[-1][0]
    assert rows1 == rows2
    # Cold call: metadata + batchGet (2 reqs); Warm call: batchGet only (1 req) -> total 3
    assert len(seen_paths) == 3
    assert "/values:batchGet" in seen_paths[1]
    assert "/values:batchGet" in seen_paths[2]


def test_read_reflections_uses_append_updated_range_hint_for_zero_metadata_read():
    sheets.clear_row_count_hints()
    all_rows = _make_sample_sheet_rows(500)
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        seen_paths.append(f"{request.method} {path}")
        if request.method == "POST" and ":append" in path:
            return httpx.Response(
                200,
                json={"updates": {"updatedRows": 1, "updatedRange": f"'Reflections'!A501:{sheets.SHEET_END_COL}501"}},
            )
        if "/values:batchGet" in path:
            return httpx.Response(
                200,
                json={
                    "valueRanges": [
                        {"values": [all_rows[0]]},
                        {"values": all_rows[431:]},
                    ]
                },
            )
        raise AssertionError(f"Unexpected request (metadata should be skipped): {path}")

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            ok, err = await sheets.append_reflection(
                "tok", all_rows[-1], spreadsheet_id="sid_append_hint", sheet_name="Reflections", client=client
            )
            assert ok is True and err is None
            return await sheets.read_reflections(
                "tok", limit=60, spreadsheet_id="sid_append_hint", sheet_name="Reflections", client=client
            )

    rows, err = asyncio.run(_run())
    assert err is None
    assert len(rows) == 61
    assert len(seen_paths) == 2
    assert ":append" in seen_paths[0]
    assert "/values:batchGet" in seen_paths[1]


def test_read_reflections_trailing_blank_rows_probes_col_a_and_learns_true_row_count():
    sheets.clear_row_count_hints()
    all_rows = _make_sample_sheet_rows(15)  # 16 total rows including header in a 1000-row grid
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        seen_paths.append(path)
        if "/values" not in path:
            return httpx.Response(
                200,
                json={
                    "sheets": [
                        {"properties": {"title": "Reflections", "gridProperties": {"rowCount": 1000}}}
                    ]
                },
            )
        if "/values:batchGet" in path:
            # Rows 931..1000 are empty
            return httpx.Response(
                200,
                json={"valueRanges": [{"values": [all_rows[0]]}, {}]},
            )
        if f"A2%3A{sheets.SHEET_END_COL}16" in path:
            return httpx.Response(200, json={"values": all_rows[1:]})
        if f"A%3A{sheets.SHEET_END_COL}" in path:
            return httpx.Response(200, json={"values": all_rows})
        if "A%3AA" in path:
            return httpx.Response(200, json={"values": [[r[0]] for r in all_rows]})
        return httpx.Response(404)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            r1, e1 = await sheets.read_reflections(
                "tok", limit=60, spreadsheet_id="sid_blanks", sheet_name="Reflections", client=client
            )
            r2, e2 = await sheets.read_reflections(
                "tok", limit=60, spreadsheet_id="sid_blanks", sheet_name="Reflections", client=client
            )
            return r1, e1, r2, e2

    r1, e1, r2, e2 = asyncio.run(_run())
    assert e1 is None and e2 is None
    assert len(r1) == 16 and r1 == all_rows
    assert r2 == all_rows
    # Second call learned hint=16 <= threshold so it goes straight to A:AC in 1 RTT
    assert f"A%3A{sheets.SHEET_END_COL}" in seen_paths[-1]


def test_read_reflections_partial_tail_widens_window_and_external_append_advances_hint():
    sheets.clear_row_count_hints()
    all_rows = _make_sample_sheet_rows(470)  # 471 rows total, grid says 500
    pad = len(sheets.SHEET_HEADERS) - 5

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        if "/values" not in path:
            return httpx.Response(
                200,
                json={
                    "sheets": [
                        {"properties": {"title": "Reflections", "gridProperties": {"rowCount": 500}}}
                    ]
                },
            )
        if "/values:batchGet" in path:
            ranges = request.url.params.get_list("ranges")
            start_row = int(ranges[1].split("!A", 1)[1].split(":", 1)[0])
            return httpx.Response(
                200,
                json={
                    "valueRanges": [
                        {"values": [all_rows[0]]},
                        {"values": all_rows[start_row - 1 :]},
                    ]
                },
            )
        if f"A402%3A{sheets.SHEET_END_COL}430" in path:
            return httpx.Response(200, json={"values": all_rows[401:430]})
        return httpx.Response(404)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            r1, e1 = await sheets.read_reflections(
                "tok", limit=60, spreadsheet_id="sid_partial", sheet_name="Reflections", client=client
            )
            # Simulate 3 externally appended rows
            all_rows.extend(
                [
                    ["2026-12-25", "23:00", "07:00", "7.8", "46.0"] + [""] * pad,
                    ["2026-12-26", "23:00", "07:00", "7.9", "47.0"] + [""] * pad,
                    ["2026-12-27", "23:00", "07:00", "8.0", "48.0"] + [""] * pad,
                ]
            )
            r2, e2 = await sheets.read_reflections(
                "tok", limit=60, spreadsheet_id="sid_partial", sheet_name="Reflections", client=client
            )
            return r1, e1, r2, e2

    r1, e1, r2, e2 = asyncio.run(_run())
    assert e1 is None and e2 is None
    assert len(r1) == 61
    assert r1[-1][0] == "2026-12-24"
    assert len(r2) == 61
    assert r2[-1][0] == "2026-12-27"
    assert sheets._get_row_count_hint("sid_partial", "Reflections") == 474


def test_read_reflections_slices_before_stringifying_and_handles_stale_400_fallback():
    sheets.clear_row_count_hints()

    class _NeverStringify:
        def __str__(self) -> str:
            raise AssertionError("Row outside [-limit:] must never be stringified")

    header = ["Date", "Notes"]
    data = [[_NeverStringify(), _NeverStringify()] for _ in range(100)] + [
        ["2026-12-23", "ok1"],
        ["2026-12-24", "ok2"],
    ]
    sliced = sheets._slice_and_stringify_rows(header, data, limit=2)
    assert sliced == [["Date", "Notes"], ["2026-12-23", "ok1"], ["2026-12-24", "ok2"]]

    # Simulate stale hint > actual grid rows causing 400 on batchGet -> falls back cleanly to A:AC
    sheets._record_row_count_hint("sid_stale", "Reflections", 9999)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        calls.append(path)
        if "/values:batchGet" in path:
            return httpx.Response(400, json={"error": {"message": "Range exceeds grid limits"}})
        if f"A%3A{sheets.SHEET_END_COL}" in path:
            return httpx.Response(
                200,
                json={"values": [header, ["2026-12-23", "ok1"], ["2026-12-24", "ok2"]]},
            )
        return httpx.Response(404)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await sheets.read_reflections(
                "tok", limit=60, spreadsheet_id="sid_stale", sheet_name="Reflections", client=client
            )

    rows, err = asyncio.run(_run())
    assert err is None
    assert rows == [header, ["2026-12-23", "ok1"], ["2026-12-24", "ok2"]]
    assert any("/values:batchGet" in p for p in calls)
    assert any(f"A%3A{sheets.SHEET_END_COL}" in p for p in calls)


def test_check_already_logged_bounded_tail_and_historical_fallback():
    sheets.clear_row_count_hints()
    all_rows = _make_sample_sheet_rows(300)
    sheets._record_row_count_hint("sid_chk", "Reflections", len(all_rows))
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        seen_paths.append(path)
        if "A%3AA" in path:
            return httpx.Response(200, json={"values": [[r[0]] for r in all_rows]})
        if "!A" in path:
            start_row = int(path.split("!A", 1)[1].split("%3AA", 1)[0])
            return httpx.Response(200, json={"values": [[r[0]] for r in all_rows[start_row - 1 :]]})
        return httpx.Response(404)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            hit_today = await sheets.check_already_logged(
                "tok", "2026-12-24", spreadsheet_id="sid_chk", sheet_name="Reflections", client=client
            )
            miss_tomorrow = await sheets.check_already_logged(
                "tok", "2026-12-25", spreadsheet_id="sid_chk", sheet_name="Reflections", client=client
            )
            old_date = all_rows[10][0]
            hit_old = await sheets.check_already_logged(
                "tok", old_date, spreadsheet_id="sid_chk", sheet_name="Reflections", client=client
            )
            return hit_today, miss_tomorrow, hit_old

    hit_today, miss_tomorrow, hit_old = asyncio.run(_run())
    assert hit_today == (True, None)
    assert miss_tomorrow == (False, None)
    assert hit_old == (True, None)
    # First two checks used bounded tail only (never A:A); historical date fell back to A:A
    assert "A%3AA" not in seen_paths[0]
    assert "A%3AA" not in seen_paths[1]
    assert "A%3AA" in seen_paths[-1]


def test_check_already_logged_corrupt_non_json_and_network_errors():
    sheets.clear_row_count_hints()

    async def _run_corrupt():
        transport = httpx.MockTransport(lambda req: httpx.Response(200, text="<html>Proxy Error</html>"))
        async with httpx.AsyncClient(transport=transport) as client:
            return await sheets.check_already_logged(
                "tok", "2026-12-24", spreadsheet_id="sid_bad", client=client
            )

    found, err = asyncio.run(_run_corrupt())
    assert found is False
    assert err == "Invalid response while checking Google Sheets."

    async def _run_timeout():
        def timeout_handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("Timed out", request=req)

        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as client:
            r1 = await sheets.read_reflections("tok", limit=60, spreadsheet_id="sid_to", client=client)
            r2 = await sheets.check_already_logged("tok", "2026-12-24", spreadsheet_id="sid_to", client=client)
            return r1, r2

    (rows, read_err), (chk_found, chk_err) = asyncio.run(_run_timeout())
    assert rows == [] and read_err is not None and "Network error" in read_err
    assert chk_found is False and chk_err is not None


def test_append_digest_optimistic_single_rtt_when_tab_exists():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.raw_path.decode("utf-8")))
        return httpx.Response(
            200,
            json={"updates": {"updatedRows": 1, "updatedRange": "'Digests'!A2:F2"}},
        )

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await sheets.append_digest(
                "tok",
                ["2026-12-24", "on_demand", "gemini/flash", "7 / 30", "Summary", "{}"],
                digest_sheet_name="Digests",
                spreadsheet_id="sheet123",
                client=client,
            )

    ok, err = asyncio.run(_run())
    assert ok is True
    assert err is None
    assert len(calls) == 1
    assert calls[0][0] == "POST"
    assert ":append" in calls[0][1]


def test_append_digest_creates_missing_tab_and_headers_on_http_400():
    calls: list[tuple[str, str]] = []
    appended_payloads: list[dict] = []
    append_attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal append_attempts
        path = request.url.raw_path.decode("utf-8")
        calls.append((request.method, path))
        if ":append" in path:
            append_attempts += 1
            appended_payloads.append(json.loads(request.content))
            if append_attempts == 1:
                return httpx.Response(
                    400,
                    json={"error": {"message": "Unable to parse range: 'Digests'!A:F"}},
                )
            return httpx.Response(
                200,
                json={"updates": {"updatedRows": 2, "updatedRange": "'Digests'!A1:F2"}},
            )
        if ":batchUpdate" in path:
            body = json.loads(request.content)
            assert body == {"requests": [{"addSheet": {"properties": {"title": "Digests"}}}]}
            return httpx.Response(200, json={})
        return httpx.Response(500)

    row = ["2026-12-24", "on_demand", "gemini/flash", "7 / 30", "Summary", "{}"]

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await sheets.append_digest(
                "tok",
                row,
                digest_sheet_name="Digests",
                spreadsheet_id="sheet123",
                client=client,
            )

    ok, err = asyncio.run(_run())
    assert ok is True
    assert err is None
    assert [m for m, _ in calls] == ["POST", "POST", "POST"]
    assert appended_payloads[0] == {"values": [row]}
    assert appended_payloads[1] == {"values": [sheets.DIGEST_HEADERS, row]}


def test_append_digest_inserts_header_row_when_written_to_empty_tab_row1():
    sequence: list[str] = []
    written_headers: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        if request.method == "POST" and ":append" in path:
            sequence.append("APPEND")
            return httpx.Response(
                200,
                json={"updates": {"updatedRows": 1, "updatedRange": "'Digests'!A1:F1"}},
            )
        if request.method == "GET":
            sequence.append("GET_META")
            return httpx.Response(
                200,
                json={"sheets": [{"properties": {"sheetId": 7, "title": "Digests"}}]},
            )
        if request.method == "POST" and ":batchUpdate" in path:
            sequence.append("INSERT_ROW")
            body = json.loads(request.content)
            assert body["requests"][0]["insertDimension"]["range"]["sheetId"] == 7
            return httpx.Response(200, json={})
        if request.method == "PUT":
            nonlocal written_headers
            sequence.append("PUT_HEADERS")
            written_headers = json.loads(request.content)
            return httpx.Response(200, json={"updatedRows": 1})
        return httpx.Response(500)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await sheets.append_digest(
                "tok",
                ["2026-12-24", "on_demand", "gemini/flash", "7 / 30", "Summary", "{}"],
                digest_sheet_name="Digests",
                spreadsheet_id="sheet123",
                client=client,
            )

    ok, err = asyncio.run(_run())
    assert ok is True
    assert err is None
    assert sequence == ["APPEND", "GET_META", "INSERT_ROW", "PUT_HEADERS"]
    assert written_headers == {"values": [sheets.DIGEST_HEADERS]}


def test_ensure_headers_expands_columns_past_26_on_grid_limit():
    sequence: list[str] = []
    expanded = False
    batch_body: dict = {}
    written_body: dict = {}
    put_path = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal expanded, batch_body, written_body, put_path
        path = request.url.raw_path.decode("utf-8")
        if request.method == "GET" and f"A1%3A{sheets.SHEET_END_COL}1" in path:
            if not expanded:
                sequence.append("GET_HEADER_400")
                return httpx.Response(
                    400,
                    json={
                        "error": {
                            "message": f"Range ('Sheet1'!A1:{sheets.SHEET_END_COL}1) exceeds grid limits. Max columns: 26"
                        }
                    },
                )
            sequence.append("GET_HEADER_RETRY")
            return httpx.Response(200, json={"values": [["Date", "To Bed (last night)"]]})
        if request.method == "GET":
            sequence.append("GET_META")
            return httpx.Response(
                200,
                json={
                    "sheets": [
                        {
                            "properties": {
                                "sheetId": 0,
                                "title": "Sheet1",
                                "gridProperties": {"columnCount": 26},
                            }
                        }
                    ]
                },
            )
        if request.method == "POST" and ":batchUpdate" in path:
            sequence.append("APPEND_COLUMNS")
            batch_body = json.loads(request.content)
            expanded = True
            return httpx.Response(200, json={})
        if request.method == "PUT":
            sequence.append("PUT_HEADERS")
            put_path = path
            written_body = json.loads(request.content)
            return httpx.Response(200, json={"updatedRows": 1})
        return httpx.Response(500)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await sheets.ensure_headers(
                "tok",
                spreadsheet_id="sheet123",
                sheet_name="Sheet1",
                client=client,
            )

    ok, err = asyncio.run(_run())
    assert ok is True
    assert err is None
    assert sequence == ["GET_HEADER_400", "GET_META", "APPEND_COLUMNS", "GET_HEADER_RETRY", "PUT_HEADERS"]
    assert batch_body == {
        "requests": [
            {
                "appendDimension": {
                    "sheetId": 0,
                    "dimension": "COLUMNS",
                    "length": len(sheets.SHEET_HEADERS) - 26,
                }
            }
        ]
    }
    assert f"C1%3A{sheets.SHEET_END_COL}1" in put_path
    assert written_body == {"values": [sheets.SHEET_HEADERS[2:]]}
    assert len(written_body["values"][0]) == 27


def test_read_reflections_full_falls_back_to_quoted_tab_on_grid_limit():
    sheets.clear_row_count_hints()
    seen_paths: list[str] = []
    expected_rows = [sheets.SHEET_HEADERS[:26], ["2026-12-24", "23:00"] + [""] * 24]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        seen_paths.append(path)
        if "/values" not in path:
            return httpx.Response(
                200,
                json={
                    "sheets": [
                        {"properties": {"title": "Reflections", "gridProperties": {"rowCount": 10}}}
                    ]
                },
            )
        if f"A%3A{sheets.SHEET_END_COL}" in path:
            return httpx.Response(
                400,
                json={"error": {"message": "Range ('Reflections'!A:AC) exceeds grid limits. Max columns: 26"}},
            )
        if path.endswith("/values/%27Reflections%27"):
            return httpx.Response(200, json={"values": expected_rows})
        return httpx.Response(404)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await sheets.read_reflections(
                "tok",
                limit=60,
                spreadsheet_id="sid_narrow",
                sheet_name="Reflections",
                client=client,
            )

    rows, err = asyncio.run(_run())
    assert err is None
    assert rows == expected_rows
    assert len(seen_paths) == 3
    assert "/values" not in seen_paths[0]
    assert f"A%3A{sheets.SHEET_END_COL}" in seen_paths[1]
    assert seen_paths[2].endswith("/values/%27Reflections%27")


def test_ensure_headers_preserves_custom_labels_and_fills_disjoint_missing_columns():
    # 1. All 29 cells populated with custom labels -> 1 GET, 0 writes
    custom_all = ["Date"] + [f"Custom {i}" for i in range(1, len(sheets.SHEET_HEADERS))]
    calls_1: list[str] = []

    def handler_full(request: httpx.Request) -> httpx.Response:
        calls_1.append(request.method)
        return httpx.Response(200, json={"values": [custom_all]})

    async def _run_full():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_full)) as client:
            return await sheets.ensure_headers("tok", spreadsheet_id="sid1", sheet_name="Sheet1", client=client)

    assert asyncio.run(_run_full()) == (True, None)
    assert calls_1 == ["GET"]

    # 2. First 23 cells populated with custom labels -> single PUT X1:AC1 with SHEET_HEADERS[23:]
    custom_23 = custom_all[:23]
    put_reqs: list[tuple[str, dict]] = []

    def handler_23(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"values": [custom_23]})
        if request.method == "PUT":
            put_reqs.append((request.url.raw_path.decode("utf-8"), json.loads(request.content)))
            return httpx.Response(200, json={"updatedRows": 1})
        return httpx.Response(500)

    async def _run_23():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_23)) as client:
            return await sheets.ensure_headers("tok", spreadsheet_id="sid2", sheet_name="Sheet1", client=client)

    assert asyncio.run(_run_23()) == (True, None)
    assert len(put_reqs) == 1
    assert f"X1%3A{sheets.SHEET_END_COL}1" in put_reqs[0][0]
    assert put_reqs[0][1] == {"values": [sheets.SHEET_HEADERS[23:]]}

    # 3. Disjoint blanks (col 14 empty + cols 23..28 empty) -> single values:batchUpdate
    disjoint = list(custom_23)
    disjoint[14] = ""
    batch_reqs: list[tuple[str, dict]] = []

    def handler_disjoint(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"values": [disjoint]})
        if request.method == "POST":
            batch_reqs.append((request.url.raw_path.decode("utf-8"), json.loads(request.content)))
            return httpx.Response(200, json={"totalUpdatedCells": 7})
        return httpx.Response(500)

    async def _run_disjoint():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler_disjoint)) as client:
            return await sheets.ensure_headers("tok", spreadsheet_id="sid3", sheet_name="Sheet1", client=client)

    assert asyncio.run(_run_disjoint()) == (True, None)
    assert len(batch_reqs) == 1
    assert "/values:batchUpdate" in batch_reqs[0][0]
    assert batch_reqs[0][1] == {
        "valueInputOption": "USER_ENTERED",
        "data": [
            {"range": "'Sheet1'!O1:O1", "values": [[sheets.SHEET_HEADERS[14]]]},
            {"range": f"'Sheet1'!X1:{sheets.SHEET_END_COL}1", "values": [sheets.SHEET_HEADERS[23:]]},
        ],
    }


def test_apply_header_notes_dry_run_preserves_existing_and_expands_columns():
    existing_values = [{"note": "My custom date note"}] + [{} for _ in range(25)]
    posts: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.params.get("ranges") == "'Sheet1'!1:1"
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
                            "data": [{"rowData": [{"values": existing_values}]}],
                        }
                    ]
                },
            )
        if request.method == "POST" and ":batchUpdate" in request.url.raw_path.decode("utf-8"):
            posts.append(json.loads(request.content))
            return httpx.Response(200, json={})
        return httpx.Response(500)

    async def _run_all():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            dry = await sheets.apply_header_notes(
                "tok", spreadsheet_id="sid", sheet_name="Sheet1", dry_run=True, client=client
            )
            applied = await sheets.apply_header_notes(
                "tok", spreadsheet_id="sid", sheet_name="Sheet1", dry_run=False, client=client
            )
            overwrite = await sheets.apply_header_notes(
                "tok",
                spreadsheet_id="sid",
                sheet_name="Sheet1",
                overwrite_existing=True,
                dry_run=False,
                client=client,
            )
            return dry, applied, overwrite

    dry, applied, overwrite = asyncio.run(_run_all())
    assert dry == (True, list(range(1, 29)), None)
    assert applied == (True, list(range(1, 29)), None)
    assert overwrite == (True, list(range(0, 29)), None)
    assert len(posts) == 2

    # First write (dry_run=False) expands 26->29 and preserves existing note at col 0
    reqs1 = posts[0]["requests"]
    assert reqs1[0] == {
        "appendDimension": {"sheetId": 0, "dimension": "COLUMNS", "length": 3}
    }
    assert reqs1[1]["updateCells"]["range"] == {
        "sheetId": 0,
        "startRowIndex": 0,
        "endRowIndex": 1,
        "startColumnIndex": 1,
        "endColumnIndex": 29,
    }
    assert reqs1[1]["updateCells"]["fields"] == "note"
    assert reqs1[1]["updateCells"]["rows"][0]["values"] == [
        {"note": n} for n in sheets.SHEET_HEADER_NOTES[1:]
    ]

    # Overwrite writes all 29 columns
    reqs2 = posts[1]["requests"]
    assert reqs2[1]["updateCells"]["range"]["startColumnIndex"] == 0
    assert reqs2[1]["updateCells"]["range"]["endColumnIndex"] == 29


def test_read_all_reflections_and_batch_update_cells():
    raw_rows = [[sheets.SHEET_HEADERS[0], "Note"]] + [
        [f"2026-10-{i:02d}", f"r{i}"] for i in range(1, 32)
    ]
    batch_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("utf-8")
        if request.method == "GET" and f"A%3A{sheets.SHEET_END_COL}" in path:
            return httpx.Response(
                400,
                json={"error": {"message": "Range ('Reflections'!A:AC) exceeds grid limits. Max columns: 26"}},
            )
        if request.method == "GET" and path.endswith("/values/%27Reflections%27"):
            return httpx.Response(200, json={"values": raw_rows})
        if request.method == "POST" and "/values:batchUpdate" in path:
            body = json.loads(request.content)
            batch_payloads.append(body)
            total = sum(len(r) for item in body["data"] for r in item["values"])
            return httpx.Response(200, json={"totalUpdatedCells": total})
        return httpx.Response(404)

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            all_rows, read_err = await sheets.read_all_reflections(
                "tok", spreadsheet_id="sid_all", sheet_name="Reflections", client=client
            )
            updates = [(f"O{i}:O{i}", [[str(50 + i)]]) for i in range(2, 7)]
            ok, updated, upd_err = await sheets.batch_update_cells(
                "tok",
                updates,
                spreadsheet_id="sid_all",
                sheet_name="Reflections",
                chunk_size=2,
                client=client,
            )
            return all_rows, read_err, ok, updated, upd_err

    all_rows, read_err, ok, updated, upd_err = asyncio.run(_run())
    assert read_err is None
    assert len(all_rows) == 32
    assert ok is True and upd_err is None
    assert updated == 5
    assert len(batch_payloads) == 3
    assert batch_payloads[0]["data"][0] == {"range": "'Reflections'!O2:O2", "values": [["52"]]}
