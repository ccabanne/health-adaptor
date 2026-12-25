from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
HTTP_TIMEOUT_SECONDS = 15.0


def _get_sheet_config(
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
) -> tuple[str, str]:
    sid = spreadsheet_id if spreadsheet_id is not None else os.getenv("SPREADSHEET_ID", "")
    name = sheet_name if sheet_name is not None else os.getenv("SHEET_NAME", "Reflections")
    return sid.strip(), (name.strip() or "Reflections")


async def check_already_logged(
    access_token: str,
    today_str: str,
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str | None]:
    sid, name = _get_sheet_config(spreadsheet_id, sheet_name)
    if not sid:
        return False, "Google Sheets SPREADSHEET_ID is not configured."

    range_ref = quote(f"{name}!A:A", safe="!")
    url = f"{SHEETS_API_BASE}/{sid}/values/{range_ref}"
    headers = {"Authorization": f"Bearer {access_token}"}

    try:
        if client is not None:
            resp = await client.get(url, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as owned_client:
                resp = await owned_client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        logger.warning("Sheets duplicate check failed: %s", exc)
        return False, "Could not verify whether today is already logged in Google Sheets."

    if resp.status_code != 200:
        logger.warning("Sheets GET returned status %s: %s", resp.status_code, resp.text[:200])
        return False, f"Could not check Google Sheets (HTTP {resp.status_code})."

    try:
        payload = resp.json()
    except ValueError:
        return False, "Invalid response while checking Google Sheets."

    values = payload.get("values") or []
    target = today_str.strip()
    for row in values:
        if row and str(row[0]).strip() == target:
            return True, None
    return False, None


async def append_reflection(
    access_token: str,
    row_values: list[Any],
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str | None]:
    sid, name = _get_sheet_config(spreadsheet_id, sheet_name)
    if not sid:
        return False, "Google Sheets SPREADSHEET_ID is not configured."

    range_ref = quote(f"{name}!A:N", safe="!")
    url = f"{SHEETS_API_BASE}/{sid}/values/{range_ref}:append"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    params = {
        "valueInputOption": "USER_ENTERED",
        "insertDataOption": "INSERT_ROWS",
    }
    body = {"values": [row_values]}

    try:
        if client is not None:
            resp = await client.post(url, headers=headers, params=params, json=body)
        else:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as owned_client:
                resp = await owned_client.post(url, headers=headers, params=params, json=body)
    except httpx.HTTPError as exc:
        logger.warning("Sheets append failed: %s", exc)
        return False, f"Network error saving to Google Sheets: {exc}"

    if 200 <= resp.status_code < 300:
        return True, None

    logger.warning("Sheets append returned status %s: %s", resp.status_code, resp.text[:200])
    return False, f"Google Sheets returned HTTP {resp.status_code}."
