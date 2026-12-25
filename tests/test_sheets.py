from __future__ import annotations

import asyncio
import json

import httpx

from api import sheets


def test_check_already_logged_found_and_absent():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "Reflections!A:A" in request.url.path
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
    assert "Reflections!A:N:append" in req.url.path
    assert req.url.params["valueInputOption"] == "USER_ENTERED"
    assert json.loads(req.content) == {"values": [row]}
