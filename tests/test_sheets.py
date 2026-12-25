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
    assert "%27Reflections%27!A%3AW:append" in req.url.raw_path.decode("utf-8")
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
    requests_seen: list[str] = []
    written_body: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request.method)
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
    assert requests_seen == ["GET", "PUT"]
    assert written_body == {"values": [sheets.SHEET_HEADERS]}


def test_ensure_headers_inserts_row_above_existing_data():
    calls: list[tuple[str, str]] = []
    batch_body: dict = {}
    written_body: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.raw_path.decode("utf-8")))
        if request.method == "GET" and "A1%3AW1" in request.url.raw_path.decode("utf-8"):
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
