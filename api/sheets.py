from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
HTTP_TIMEOUT_SECONDS = 15.0

SHEET_HEADERS: list[str] = [
    "Date",
    "To Bed (last night)",
    "Out of Bed",
    "Sleep Hrs",
    "HRV",
    "Anxiety",
    "Sensitivity",
    "Outlook",
    "Mental Speed or Decisiveness",
    "Symptoms",
    "Medication Change Today",
    "Notes",
    "Doctor Submitted",
    "Submitted At",
    "Resting HR (bpm)",
    "Sleep Deep (min)",
    "Sleep REM (min)",
    "Sleep Awake (min)",
    "Sleep Efficiency (%)",
    "Skin Temp Delta (°C)",
    "Respiratory Rate",
    "SpO2 (%)",
    "Steps",
]

DIGEST_HEADERS: list[str] = [
    "Date",
    "Type",
    "Model",
    "Entries (7d / 30d)",
    "Summary",
    "Metrics Snapshot JSON",
]


def _extract_error_message(resp: httpx.Response) -> str:
    try:
        err = resp.json().get("error") or {}
        msg = err.get("message")
        if msg:
            return f"Google Sheets HTTP {resp.status_code}: {msg}"
    except ValueError:
        pass
    return f"Google Sheets returned HTTP {resp.status_code}."


async def ensure_headers(
    access_token: str,
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str | None]:
    sid, name = _get_sheet_config(spreadsheet_id, sheet_name)
    if not sid:
        return False, "Google Sheets SPREADSHEET_ID is not configured."

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    range_ref = _format_range(name, "A1:W1")
    values_url = f"{SHEETS_API_BASE}/{sid}/values/{range_ref}"

    async def _put_headers(http_client: httpx.AsyncClient) -> tuple[bool, str | None]:
        resp = await http_client.put(
            values_url,
            headers=headers,
            params={"valueInputOption": "USER_ENTERED"},
            json={"values": [SHEET_HEADERS]},
        )
        if 200 <= resp.status_code < 300:
            return True, None
        logger.warning("Sheets header PUT returned status %s: %s", resp.status_code, resp.text[:2000])
        return False, _extract_error_message(resp)

    async def _run(http_client: httpx.AsyncClient) -> tuple[bool, str | None]:
        resp = await http_client.get(values_url, headers={"Authorization": headers["Authorization"]})
        if resp.status_code != 200:
            logger.warning("Sheets header GET returned status %s: %s", resp.status_code, resp.text[:2000])
            return False, _extract_error_message(resp)

        try:
            payload = resp.json()
        except ValueError:
            return False, "Invalid response while reading Google Sheets headers."

        values = payload.get("values") or []
        first_row = values[0] if values else []

        # Case A: Already matches exact headers
        if [str(c).strip() for c in first_row] == SHEET_HEADERS:
            return True, None

        # Case B: Empty row 1 or Case C: Existing partial header starting with "Date"
        if (
            not first_row
            or all(str(c).strip() == "" for c in first_row)
            or str(first_row[0]).strip().lower() == "date"
        ):
            return await _put_headers(http_client)

        # Case D: Row 1 has data; insert a blank row above it first
        meta_url = f"{SHEETS_API_BASE}/{sid}"
        meta_resp = await http_client.get(
            meta_url,
            headers={"Authorization": headers["Authorization"]},
            params={"fields": "sheets(properties(sheetId,title))"},
        )
        if meta_resp.status_code != 200:
            logger.warning(
                "Sheets metadata GET returned status %s: %s",
                meta_resp.status_code,
                meta_resp.text[:2000],
            )
            return False, _extract_error_message(meta_resp)

        try:
            sheets_list = meta_resp.json().get("sheets") or []
        except ValueError:
            return False, "Invalid response while reading Google Sheets metadata."

        sheet_id: int | None = None
        for entry in sheets_list:
            props = entry.get("properties") or {}
            if props.get("title") == name and props.get("sheetId") is not None:
                sheet_id = props["sheetId"]
                break

        if sheet_id is None:
            return False, f"Could not find tab '{name}' in Google Sheets."

        batch_url = f"{SHEETS_API_BASE}/{sid}:batchUpdate"
        batch_body = {
            "requests": [
                {
                    "insertDimension": {
                        "range": {
                            "sheetId": sheet_id,
                            "dimension": "ROWS",
                            "startIndex": 0,
                            "endIndex": 1,
                        },
                        "inheritFromBefore": False,
                    }
                }
            ]
        }
        batch_resp = await http_client.post(batch_url, headers=headers, json=batch_body)
        if not (200 <= batch_resp.status_code < 300):
            logger.warning(
                "Sheets batchUpdate returned status %s: %s",
                batch_resp.status_code,
                batch_resp.text[:2000],
            )
            return False, _extract_error_message(batch_resp)

        return await _put_headers(http_client)

    try:
        if client is not None:
            return await _run(client)
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as owned_client:
            return await _run(owned_client)
    except httpx.HTTPError as exc:
        logger.warning("Sheets ensure_headers failed: %s", exc)
        return False, f"Network error updating Google Sheets headers: {exc}"


def _get_sheet_config(
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
) -> tuple[str, str]:
    sid = spreadsheet_id if spreadsheet_id is not None else os.getenv("SPREADSHEET_ID", "")
    name = sheet_name if sheet_name is not None else os.getenv("SHEET_NAME", "Reflections")
    return sid.strip(), (name.strip() or "Reflections")


def _format_range(sheet_name: str, a1_cells: str) -> str:
    escaped = sheet_name.replace("'", "''")
    return quote(f"'{escaped}'!{a1_cells}", safe="!")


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

    range_ref = _format_range(name, "A:A")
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
        logger.warning("Sheets GET returned status %s: %s", resp.status_code, resp.text[:2000])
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

    range_ref = _format_range(name, "A:W")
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

    logger.warning("Sheets append returned status %s: %s", resp.status_code, resp.text[:2000])
    return False, f"Google Sheets returned HTTP {resp.status_code}."


def is_webhook_configured(webhook_url: str | None = None) -> bool:
    url = webhook_url if webhook_url is not None else os.getenv("SHEETS_WEBHOOK_URL", "")
    return bool(url.strip())


async def _post_webhook(
    payload: dict[str, Any],
    webhook_url: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    url = (webhook_url if webhook_url is not None else os.getenv("SHEETS_WEBHOOK_URL", "")).strip()
    if not url:
        return None, "SHEETS_WEBHOOK_URL is not configured."

    try:
        if client is not None:
            resp = await client.post(url, json=payload, follow_redirects=True)
        else:
            async with httpx.AsyncClient(
                timeout=HTTP_TIMEOUT_SECONDS,
                follow_redirects=True,
            ) as owned_client:
                resp = await owned_client.post(url, json=payload)
    except httpx.HTTPError as exc:
        logger.warning("Sheets webhook request failed: %s", exc)
        return None, f"Network error calling Sheets webhook: {exc}"

    if not (200 <= resp.status_code < 300):
        logger.warning("Sheets webhook returned HTTP %s: %s", resp.status_code, resp.text[:2000])
        return None, f"Sheets webhook returned HTTP {resp.status_code}."

    try:
        data = resp.json()
    except ValueError:
        logger.warning("Sheets webhook returned non-JSON: %s", resp.text[:500])
        return None, "Sheets webhook returned an invalid response."

    if not isinstance(data, dict) or not data.get("ok"):
        err = data.get("error") if isinstance(data, dict) else "Unknown webhook error"
        return None, f"Sheets webhook error: {err}"

    return data, None


async def check_already_logged_via_webhook(
    today_str: str,
    webhook_url: str | None = None,
    webhook_secret: str | None = None,
    sheet_name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str | None]:
    _sid, name = _get_sheet_config(sheet_name=sheet_name)
    secret = (
        webhook_secret
        if webhook_secret is not None
        else os.getenv("SHEETS_WEBHOOK_SECRET", "")
    )
    payload = {
        "action": "check",
        "secret": secret,
        "sheet_name": name,
        "date": today_str.strip(),
        "headers": SHEET_HEADERS,
    }
    data, err = await _post_webhook(payload, webhook_url=webhook_url, client=client)
    if err or not data:
        return False, err or "Could not check Google Sheets via webhook."
    return bool(data.get("already_logged", False)), None


async def append_reflection_via_webhook(
    row_values: list[Any],
    webhook_url: str | None = None,
    webhook_secret: str | None = None,
    sheet_name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str | None]:
    _sid, name = _get_sheet_config(sheet_name=sheet_name)
    secret = (
        webhook_secret
        if webhook_secret is not None
        else os.getenv("SHEETS_WEBHOOK_SECRET", "")
    )
    payload = {
        "action": "append",
        "secret": secret,
        "sheet_name": name,
        "headers": SHEET_HEADERS,
        "row": row_values,
    }
    _data, err = await _post_webhook(payload, webhook_url=webhook_url, client=client)
    if err:
        return False, err
    return True, None


async def read_reflections(
    access_token: str,
    limit: int = 60,
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[list[str]], str | None]:
    sid, name = _get_sheet_config(spreadsheet_id, sheet_name)
    if not sid:
        return [], "Google Sheets SPREADSHEET_ID is not configured."

    range_ref = _format_range(name, "A:W")
    url = f"{SHEETS_API_BASE}/{sid}/values/{range_ref}"
    headers = {"Authorization": f"Bearer {access_token}"}

    try:
        if client is not None:
            resp = await client.get(url, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as owned_client:
                resp = await owned_client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        logger.warning("Sheets read failed: %s", exc)
        return [], f"Network error reading Google Sheets: {exc}"

    if resp.status_code != 200:
        logger.warning("Sheets read returned status %s: %s", resp.status_code, resp.text[:2000])
        return [], _extract_error_message(resp)

    try:
        values = resp.json().get("values") or []
    except ValueError:
        return [], "Invalid response while reading Google Sheets."

    if not values:
        return [], None
    header_row = [str(c) for c in values[0]]
    data_rows = [[str(c) for c in row] for row in values[1:]]
    if limit > 0 and len(data_rows) > limit:
        data_rows = data_rows[-limit:]
    return [header_row, *data_rows], None


async def read_reflections_via_webhook(
    limit: int = 60,
    webhook_url: str | None = None,
    webhook_secret: str | None = None,
    sheet_name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[list[str]], str | None]:
    _sid, name = _get_sheet_config(sheet_name=sheet_name)
    secret = (
        webhook_secret
        if webhook_secret is not None
        else os.getenv("SHEETS_WEBHOOK_SECRET", "")
    )
    payload = {
        "action": "read",
        "secret": secret,
        "sheet_name": name,
        "limit": limit,
        "headers": SHEET_HEADERS,
    }
    data, err = await _post_webhook(payload, webhook_url=webhook_url, client=client)
    if err or not data:
        return [], err or "Could not read reflections via webhook."
    headers_row = [str(c) for c in (data.get("headers") or [])]
    rows = [[str(c) for c in row] for row in (data.get("rows") or [])]
    if not headers_row:
        return [], None
    return [headers_row, *rows], None


async def send_digest_email_via_webhook(
    to_email: str,
    subject: str,
    body_text: str,
    body_html: str = "",
    webhook_url: str | None = None,
    webhook_secret: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str | None]:
    secret = (
        webhook_secret
        if webhook_secret is not None
        else os.getenv("SHEETS_WEBHOOK_SECRET", "")
    )
    payload = {
        "action": "send_email",
        "secret": secret,
        "to": to_email.strip(),
        "subject": subject,
        "body_text": body_text,
        "body_html": body_html,
    }
    _data, err = await _post_webhook(payload, webhook_url=webhook_url, client=client)
    if err:
        return False, err
    return True, None


async def append_digest_via_webhook(
    row_values: list[Any],
    digest_sheet_name: str | None = None,
    webhook_url: str | None = None,
    webhook_secret: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str | None]:
    tab_name = (
        digest_sheet_name
        if digest_sheet_name is not None
        else os.getenv("DIGEST_SHEET_NAME", "Digests")
    ).strip() or "Digests"
    secret = (
        webhook_secret
        if webhook_secret is not None
        else os.getenv("SHEETS_WEBHOOK_SECRET", "")
    )
    payload = {
        "action": "append_digest",
        "secret": secret,
        "digest_sheet_name": tab_name,
        "digest_headers": DIGEST_HEADERS,
        "row": row_values,
    }
    _data, err = await _post_webhook(payload, webhook_url=webhook_url, client=client)
    if err:
        return False, err
    return True, None


async def append_digest(
    access_token: str,
    row_values: list[Any],
    digest_sheet_name: str | None = None,
    spreadsheet_id: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str | None]:
    sid = (spreadsheet_id if spreadsheet_id is not None else os.getenv("SPREADSHEET_ID", "")).strip()
    if not sid:
        return False, "Google Sheets SPREADSHEET_ID is not configured."
    tab_name = (
        digest_sheet_name
        if digest_sheet_name is not None
        else os.getenv("DIGEST_SHEET_NAME", "Digests")
    ).strip() or "Digests"

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    async def _run(http_client: httpx.AsyncClient) -> tuple[bool, str | None]:
        # Create tab if missing
        meta = await http_client.get(
            f"{SHEETS_API_BASE}/{sid}",
            headers={"Authorization": headers["Authorization"]},
            params={"fields": "sheets(properties(sheetId,title))"},
        )
        if meta.status_code == 200:
            titles = {
                (s.get("properties") or {}).get("title")
                for s in (meta.json().get("sheets") or [])
            }
            if tab_name not in titles:
                await http_client.post(
                    f"{SHEETS_API_BASE}/{sid}:batchUpdate",
                    headers=headers,
                    json={"requests": [{"addSheet": {"properties": {"title": tab_name}}}]},
                )

        # Ensure header row on Digests tab
        hdr_range = _format_range(tab_name, "A1:F1")
        hdr_get = await http_client.get(
            f"{SHEETS_API_BASE}/{sid}/values/{hdr_range}",
            headers={"Authorization": headers["Authorization"]},
        )
        if hdr_get.status_code == 200:
            vals = hdr_get.json().get("values") or []
            if not vals or [str(c).strip() for c in vals[0]] != DIGEST_HEADERS:
                await http_client.put(
                    f"{SHEETS_API_BASE}/{sid}/values/{hdr_range}",
                    headers=headers,
                    params={"valueInputOption": "USER_ENTERED"},
                    json={"values": [DIGEST_HEADERS]},
                )

        append_range = _format_range(tab_name, "A:F")
        resp = await http_client.post(
            f"{SHEETS_API_BASE}/{sid}/values/{append_range}:append",
            headers=headers,
            params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
            json={"values": [row_values]},
        )
        if 200 <= resp.status_code < 300:
            return True, None
        return False, _extract_error_message(resp)

    try:
        if client is not None:
            return await _run(client)
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as owned_client:
            return await _run(owned_client)
    except httpx.HTTPError as exc:
        logger.warning("Digest append failed: %s", exc)
        return False, f"Network error saving digest to Google Sheets: {exc}"
