from __future__ import annotations

import logging
import os
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

if TYPE_CHECKING:
    import httpx

from api import http_client

logger = logging.getLogger(__name__)

SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
HTTP_TIMEOUT_SECONDS = 15.0
_UPDATED_ROW1_RE = re.compile(r"![A-Za-z]+1(?::[A-Za-z]+1)?$")

_ROW_COUNT_HINT_TTL_SECONDS = 300.0
_ROW_COUNT_HINT_MAX_ENTRIES = 64
_BOUNDED_READ_MIN_ROWS = 120
_CHECK_TAIL_MIN_ROWS = 80
_CHECK_TAIL_WINDOW = 30
_READ_TAIL_BUFFER = 10

_ROW_COUNT_HINTS: dict[tuple[str, str], tuple[int, float]] = {}
_A1_ROW_NUM_RE = re.compile(r"[A-Za-z]+(\d+)")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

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
    "Sleep Light (min)",
    "Active Zone Minutes",
    "Exercises",
    "HR Min (bpm)",
    "HR Avg (bpm)",
    "HR Max (bpm)",
]


def _col_index_to_letter(col_index: int) -> str:
    letters: list[str] = []
    n = col_index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(ord("A") + rem))
    return "".join(reversed(letters))


SHEET_END_COL: str = _col_index_to_letter(len(SHEET_HEADERS))
SHEET_FULL_RANGE: str = f"A:{SHEET_END_COL}"
SHEET_HEADER_RANGE: str = f"A1:{SHEET_END_COL}1"
SECONDARY_BIOMETRIC_START_COL: int = 14

SHEET_HEADER_NOTES: list[str] = [
    "Local reflection date (YYYY-MM-DD).",
    "Bedtime from main sleep session (24-hour HH:MM local time). Sent to doctor form.",
    "Wake time from main sleep session (24-hour HH:MM local time). Sent to doctor form.",
    "Total time asleep from main sleep session (hours, excluding awake time). Sent to doctor form.",
    "Overnight heart rate variability (RMSSD, ms) from main sleep. Sent to doctor form.",
    "Self-rated anxiety level (0 = Worry Free to 5 = Severe). Sent to doctor form.",
    "Self-rated emotional sensitivity (0 = Unaffected by Others to 5 = Extreme). Sent to doctor form.",
    "Self-rated daily outlook (0 = Pessimistic to 10 = Optimistic). Sent to doctor form.",
    "Self-rated mental speed and decisiveness (0 = Slow to 10 = Fast). Sent to doctor form.",
    "Comma-separated symptoms checked today (plus optional Other text). Sent to doctor form.",
    "Any medication or dosage change logged today. Sent to doctor form.",
    "Free-text daily reflection notes. Sent to doctor form.",
    "Whether the doctor's Google Form was submitted automatically (Yes) or left for pre-filled fallback (No).",
    "ISO 8601 timestamp when this reflection row was submitted.",
    "Daily resting heart rate in beats per minute (private sheet only).",
    "Total deep sleep stage duration from main sleep in minutes (private sheet only).",
    "Total REM sleep stage duration from main sleep in minutes (private sheet only).",
    "Total awake time during the main sleep period in minutes (private sheet only).",
    "Percentage of time in bed spent asleep: minutesAsleep / minutesInSleepPeriod × 100 (private sheet only).",
    "Nightly wrist skin temperature deviation from personal baseline in °C (private sheet only).",
    "Average sleeping respiratory rate in breaths per minute (private sheet only).",
    "Average sleeping blood oxygen saturation percentage (private sheet only).",
    "Total daily step count for the local calendar day (private sheet only).",
    "Total light sleep stage duration from main sleep in minutes (private sheet only).",
    "Total daily Active Zone Minutes (Fat Burn + Cardio + Peak; OAuth Google Health API only, private sheet only).",
    "Chronological summary of logged workouts and durations for the day, capped at 200 chars (private sheet only).",
    "Lowest daily heart rate recorded in beats per minute (private sheet only).",
    "Average daily heart rate recorded in beats per minute (private sheet only).",
    "Peak daily heart rate recorded in beats per minute (private sheet only).",
]


def _group_contiguous_indices(indices: list[int]) -> list[tuple[int, int]]:
    """Group 0-based column indices into sorted contiguous (start, end_exclusive) spans."""
    if not indices:
        return []
    ordered = sorted(set(indices))
    spans: list[tuple[int, int]] = []
    start = prev = ordered[0]
    for idx in ordered[1:]:
        if idx == prev + 1:
            prev = idx
            continue
        spans.append((start, prev + 1))
        start = prev = idx
    spans.append((start, prev + 1))
    return spans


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


def _is_grid_limit_error(resp: httpx.Response) -> bool:
    return resp.status_code == 400 and "exceeds grid limits" in resp.text.lower()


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
    range_ref = _format_range(name, SHEET_HEADER_RANGE)
    values_url = f"{SHEETS_API_BASE}/{sid}/values/{range_ref}"

    async def _ensure_min_columns(
        http_client_inst: httpx.AsyncClient,
        min_cols: int,
    ) -> tuple[bool, str | None]:
        meta_url = f"{SHEETS_API_BASE}/{sid}"
        meta_resp = await http_client_inst.get(
            meta_url,
            headers={"Authorization": headers["Authorization"]},
            params={"fields": "sheets(properties(sheetId,title,gridProperties(columnCount)))"},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if meta_resp.status_code != 200:
            logger.warning(
                "Sheets metadata GET (columns) returned status %s: %s",
                meta_resp.status_code,
                meta_resp.text[:2000],
            )
            return False, _extract_error_message(meta_resp)

        try:
            sheets_list = meta_resp.json().get("sheets") or []
        except ValueError:
            return False, "Invalid response while reading Google Sheets metadata."

        sheet_id: int | None = None
        current_cols = 0
        for entry in sheets_list:
            props = entry.get("properties") or {}
            if props.get("title") == name and props.get("sheetId") is not None:
                sheet_id = props["sheetId"]
                current_cols = int((props.get("gridProperties") or {}).get("columnCount") or 0)
                break

        if sheet_id is None:
            return False, f"Could not find tab '{name}' in Google Sheets."
        if current_cols >= min_cols:
            return True, None

        batch_url = f"{SHEETS_API_BASE}/{sid}:batchUpdate"
        batch_body = {
            "requests": [
                {
                    "appendDimension": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "length": min_cols - current_cols,
                    }
                }
            ]
        }
        batch_resp = await http_client_inst.post(
            batch_url,
            headers=headers,
            json=batch_body,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if not (200 <= batch_resp.status_code < 300):
            logger.warning(
                "Sheets appendDimension COLUMNS returned status %s: %s",
                batch_resp.status_code,
                batch_resp.text[:2000],
            )
            return False, _extract_error_message(batch_resp)
        return True, None

    async def _write_header_columns(
        http_client_inst: httpx.AsyncClient,
        col_indices: list[int],
    ) -> tuple[bool, str | None]:
        spans = _group_contiguous_indices(col_indices)
        if not spans:
            return True, None

        async def _send() -> httpx.Response:
            if len(spans) == 1:
                start, end = spans[0]
                start_col = _col_index_to_letter(start + 1)
                end_col = _col_index_to_letter(end)
                span_ref = _format_range(name, f"{start_col}1:{end_col}1")
                return await http_client_inst.put(
                    f"{SHEETS_API_BASE}/{sid}/values/{span_ref}",
                    headers=headers,
                    params={"valueInputOption": "USER_ENTERED"},
                    json={"values": [SHEET_HEADERS[start:end]]},
                    timeout=HTTP_TIMEOUT_SECONDS,
                )
            data = [
                {
                    "range": _format_a1_range(
                        name,
                        f"{_col_index_to_letter(s + 1)}1:{_col_index_to_letter(e)}1",
                    ),
                    "values": [SHEET_HEADERS[s:e]],
                }
                for s, e in spans
            ]
            return await http_client_inst.post(
                f"{SHEETS_API_BASE}/{sid}/values:batchUpdate",
                headers=headers,
                json={"valueInputOption": "USER_ENTERED", "data": data},
                timeout=HTTP_TIMEOUT_SECONDS,
            )

        resp = await _send()
        if _is_grid_limit_error(resp):
            exp_ok, exp_err = await _ensure_min_columns(http_client_inst, len(SHEET_HEADERS))
            if not exp_ok:
                return False, exp_err
            resp = await _send()
        if 200 <= resp.status_code < 300:
            return True, None
        logger.warning(
            "Sheets header write returned status %s: %s", resp.status_code, resp.text[:2000]
        )
        return False, _extract_error_message(resp)

    async def _run(http_client_inst: httpx.AsyncClient) -> tuple[bool, str | None]:
        resp = await http_client_inst.get(
            values_url,
            headers={"Authorization": headers["Authorization"]},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if _is_grid_limit_error(resp):
            exp_ok, exp_err = await _ensure_min_columns(http_client_inst, len(SHEET_HEADERS))
            if not exp_ok:
                return False, exp_err
            resp = await http_client_inst.get(
                values_url,
                headers={"Authorization": headers["Authorization"]},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        if resp.status_code != 200:
            logger.warning("Sheets header GET returned status %s: %s", resp.status_code, resp.text[:2000])
            return False, _extract_error_message(resp)

        try:
            payload = resp.json()
        except ValueError:
            return False, "Invalid response while reading Google Sheets headers."

        values = payload.get("values") or []
        first_row = values[0] if values else []
        trimmed = [str(c).strip() for c in first_row]

        # Case B: Empty row 1 -> write all headers
        if not first_row or all(c == "" for c in trimmed):
            return await _write_header_columns(http_client_inst, list(range(len(SHEET_HEADERS))))

        # Case A & C: Existing header row starting with "Date" -> fill only missing/blank columns
        if trimmed[0].lower() == "date":
            missing = [
                idx
                for idx in range(len(SHEET_HEADERS))
                if idx >= len(trimmed) or trimmed[idx] == ""
            ]
            if not missing:
                return True, None
            return await _write_header_columns(http_client_inst, missing)

        # Case D: Row 1 has data; insert a blank row above it first
        meta_url = f"{SHEETS_API_BASE}/{sid}"
        meta_resp = await http_client_inst.get(
            meta_url,
            headers={"Authorization": headers["Authorization"]},
            params={"fields": "sheets(properties(sheetId,title))"},
            timeout=HTTP_TIMEOUT_SECONDS,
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
        batch_resp = await http_client_inst.post(
            batch_url,
            headers=headers,
            json=batch_body,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if not (200 <= batch_resp.status_code < 300):
            logger.warning(
                "Sheets batchUpdate returned status %s: %s",
                batch_resp.status_code,
                batch_resp.text[:2000],
            )
            return False, _extract_error_message(batch_resp)

        return await _write_header_columns(http_client_inst, list(range(len(SHEET_HEADERS))))

    import httpx

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        return await _run(http_cli)
    except httpx.HTTPError as exc:
        logger.warning("Sheets ensure_headers failed: %s", exc)
        return False, f"Network error updating Google Sheets headers: {exc}"


async def apply_header_notes(
    access_token: str,
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
    notes: list[str] | None = None,
    *,
    overwrite_existing: bool = False,
    dry_run: bool = False,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, list[int], str | None]:
    """Ensure Row 1 header cells have hover notes, returning (ok, updated_col_indices, error)."""
    sid, name = _get_sheet_config(spreadsheet_id, sheet_name)
    if not sid:
        return False, [], "Google Sheets SPREADSHEET_ID is not configured."

    target_notes = notes if notes is not None else SHEET_HEADER_NOTES
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }

    async def _run(http_cli: httpx.AsyncClient) -> tuple[bool, list[int], str | None]:
        # Use "1:1" so reading Row 1 notes never fails with "exceeds grid limits" on 26-col sheets.
        meta_resp = await http_cli.get(
            f"{SHEETS_API_BASE}/{sid}",
            headers={"Authorization": headers["Authorization"]},
            params=[
                ("ranges", _format_a1_range(name, "1:1")),
                (
                    "fields",
                    "sheets(properties(sheetId,title,gridProperties(columnCount)),data(rowData(values(note))))",
                ),
            ],
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if meta_resp.status_code != 200:
            logger.warning(
                "Sheets header notes GET returned status %s: %s",
                meta_resp.status_code,
                meta_resp.text[:2000],
            )
            return False, [], _extract_error_message(meta_resp)

        try:
            sheets_list = meta_resp.json().get("sheets") or []
        except ValueError:
            return False, [], "Invalid response while reading Google Sheets metadata."

        sheet_id: int | None = None
        current_cols = 0
        existing_values: list[Any] = []
        for entry in sheets_list:
            props = entry.get("properties") or {}
            if props.get("title") == name and props.get("sheetId") is not None:
                sheet_id = props["sheetId"]
                current_cols = int((props.get("gridProperties") or {}).get("columnCount") or 0)
                data_list = entry.get("data") or []
                row_data = (data_list[0].get("rowData") or []) if data_list else []
                existing_values = (row_data[0].get("values") or []) if row_data else []
                break

        if sheet_id is None:
            return False, [], f"Could not find tab '{name}' in Google Sheets."

        cols_to_update: list[int] = []
        for idx, note in enumerate(target_notes):
            if not note:
                continue
            existing_note = ""
            if idx < len(existing_values) and isinstance(existing_values[idx], dict):
                existing_note = str(existing_values[idx].get("note") or "")
            if (overwrite_existing or not existing_note.strip()) and existing_note != note:
                cols_to_update.append(idx)

        if dry_run or not cols_to_update:
            return True, cols_to_update, None

        requests: list[dict[str, Any]] = []
        if current_cols < len(target_notes):
            requests.append(
                {
                    "appendDimension": {
                        "sheetId": sheet_id,
                        "dimension": "COLUMNS",
                        "length": len(target_notes) - current_cols,
                    }
                }
            )
        for start_col, end_col in _group_contiguous_indices(cols_to_update):
            requests.append(
                {
                    "updateCells": {
                        "range": {
                            "sheetId": sheet_id,
                            "startRowIndex": 0,
                            "endRowIndex": 1,
                            "startColumnIndex": start_col,
                            "endColumnIndex": end_col,
                        },
                        "rows": [
                            {
                                "values": [
                                    {"note": target_notes[c]} for c in range(start_col, end_col)
                                ]
                            }
                        ],
                        "fields": "note",
                    }
                }
            )

        batch_resp = await http_cli.post(
            f"{SHEETS_API_BASE}/{sid}:batchUpdate",
            headers=headers,
            json={"requests": requests},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if not (200 <= batch_resp.status_code < 300):
            logger.warning(
                "Sheets header notes batchUpdate returned status %s: %s",
                batch_resp.status_code,
                batch_resp.text[:2000],
            )
            return False, [], _extract_error_message(batch_resp)

        return True, cols_to_update, None

    import httpx

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        return await _run(http_cli)
    except httpx.HTTPError as exc:
        logger.warning("Sheets apply_header_notes failed: %s", exc)
        return False, [], f"Network error updating Google Sheets header notes: {exc}"


def clear_row_count_hints() -> None:
    _ROW_COUNT_HINTS.clear()


def _record_row_count_hint(sid: str, name: str, row_count: int) -> None:
    if row_count < 1:
        return
    key = (sid, name)
    if key not in _ROW_COUNT_HINTS and len(_ROW_COUNT_HINTS) >= _ROW_COUNT_HINT_MAX_ENTRIES:
        oldest_key = min(_ROW_COUNT_HINTS, key=lambda k: _ROW_COUNT_HINTS[k][1])
        _ROW_COUNT_HINTS.pop(oldest_key, None)
    _ROW_COUNT_HINTS[key] = (row_count, time.monotonic())


def _clear_row_count_hint(sid: str, name: str) -> None:
    _ROW_COUNT_HINTS.pop((sid, name), None)


def _get_row_count_hint(sid: str, name: str) -> int | None:
    entry = _ROW_COUNT_HINTS.get((sid, name))
    if entry is None:
        return None
    count, recorded_at = entry
    if time.monotonic() - recorded_at > _ROW_COUNT_HINT_TTL_SECONDS:
        _ROW_COUNT_HINTS.pop((sid, name), None)
        return None
    return count


def _parse_end_row_from_a1_range(a1_range: Any) -> int | None:
    if not isinstance(a1_range, str) or not a1_range:
        return None
    cell_part = a1_range.rsplit("!", 1)[-1]
    matches = _A1_ROW_NUM_RE.findall(cell_part)
    if not matches:
        return None
    return max(int(num) for num in matches)


def _get_sheet_config(
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
) -> tuple[str, str]:
    sid = spreadsheet_id if spreadsheet_id is not None else os.getenv("SPREADSHEET_ID", "")
    name = sheet_name if sheet_name is not None else os.getenv("SHEET_NAME", "Reflections")
    return sid.strip(), (name.strip() or "Reflections")


def _format_a1_range(sheet_name: str, a1_cells: str) -> str:
    escaped = sheet_name.replace("'", "''")
    return f"'{escaped}'!{a1_cells}"


def _format_range(sheet_name: str, a1_cells: str) -> str:
    return quote(_format_a1_range(sheet_name, a1_cells), safe="!")


def _raw_json_lacks_iso_date(raw: bytes, target: str) -> bool:
    if not _ISO_DATE_RE.match(target):
        return False
    if not (raw[:32].lstrip().startswith(b"{") and raw[-32:].rstrip().endswith(b"}")):
        return False
    return target.encode("ascii") not in raw


def _scan_column_for_target(values: list[Any], target: str) -> bool:
    for row in reversed(values):
        if row and str(row[0]).strip() == target:
            return True
    return False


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

    headers = {"Authorization": f"Bearer {access_token}"}
    target = today_str.strip()

    import httpx

    async def _run(http_cli: httpx.AsyncClient) -> tuple[bool, str | None]:
        hint = _get_row_count_hint(sid, name)
        if hint is not None and hint > _CHECK_TAIL_MIN_ROWS and _ISO_DATE_RE.match(target):
            tail_start = max(2, hint - _CHECK_TAIL_WINDOW)
            tail_ref = _format_range(name, f"A{tail_start}:A")
            tail_resp = await http_cli.get(
                f"{SHEETS_API_BASE}/{sid}/values/{tail_ref}",
                headers=headers,
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if tail_resp.status_code == 200:
                try:
                    tail_payload = tail_resp.json()
                except ValueError:
                    return False, "Invalid response while checking Google Sheets."
                tail_values = tail_payload.get("values") or []
                if tail_values:
                    _record_row_count_hint(sid, name, tail_start - 1 + len(tail_values))
                    if _scan_column_for_target(tail_values, target):
                        return True, None
                    first_iso: str | None = None
                    for row in tail_values:
                        if row:
                            cell = str(row[0]).strip()
                            if _ISO_DATE_RE.match(cell):
                                first_iso = cell
                                break
                    if first_iso is not None and first_iso < target:
                        return False, None
            elif tail_resp.status_code == 400:
                _clear_row_count_hint(sid, name)
            else:
                logger.warning(
                    "Sheets GET returned status %s: %s",
                    tail_resp.status_code,
                    tail_resp.text[:2000],
                )
                return False, f"Could not check Google Sheets (HTTP {tail_resp.status_code})."

        range_ref = _format_range(name, "A:A")
        url = f"{SHEETS_API_BASE}/{sid}/values/{range_ref}"
        resp = await http_cli.get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
        if resp.status_code != 200:
            logger.warning("Sheets GET returned status %s: %s", resp.status_code, resp.text[:2000])
            return False, f"Could not check Google Sheets (HTTP {resp.status_code})."

        if _raw_json_lacks_iso_date(resp.content, target):
            return False, None

        try:
            payload = resp.json()
        except ValueError:
            return False, "Invalid response while checking Google Sheets."

        values = payload.get("values") or []
        if values:
            _record_row_count_hint(sid, name, len(values))
        return _scan_column_for_target(values, target), None

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        return await _run(http_cli)
    except httpx.HTTPError as exc:
        logger.warning("Sheets duplicate check failed: %s", exc)
        return False, "Could not verify whether today is already logged in Google Sheets."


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

    range_ref = _format_range(name, SHEET_FULL_RANGE)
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

    import httpx

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        resp = await http_cli.post(
            url,
            headers=headers,
            params=params,
            json=body,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        logger.warning("Sheets append failed: %s", exc)
        return False, f"Network error saving to Google Sheets: {exc}"

    if 200 <= resp.status_code < 300:
        try:
            updated_range = (resp.json().get("updates") or {}).get("updatedRange")
        except ValueError:
            updated_range = None
        end_row = _parse_end_row_from_a1_range(updated_range)
        if end_row is not None:
            _record_row_count_hint(sid, name, end_row)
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

    import httpx

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        resp = await http_cli.post(
            url,
            json=payload,
            follow_redirects=True,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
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
        "header_notes": SHEET_HEADER_NOTES,
        "row": row_values,
    }
    _data, err = await _post_webhook(payload, webhook_url=webhook_url, client=client)
    if err:
        return False, err
    return True, None


def _slice_and_stringify_rows(
    header_raw: list[Any],
    data_raw: list[list[Any]],
    limit: int,
) -> list[list[str]]:
    header_row = [str(c) for c in header_raw]
    if limit > 0 and len(data_raw) > limit:
        data_raw = data_raw[-limit:]
    data_rows = [[str(c) for c in row] for row in data_raw]
    return [header_row, *data_rows]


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

    headers = {"Authorization": f"Bearer {access_token}"}

    import httpx

    async def _fetch_full(http_cli: httpx.AsyncClient) -> tuple[list[list[str]], str | None]:
        range_ref = _format_range(name, SHEET_FULL_RANGE)
        url = f"{SHEETS_API_BASE}/{sid}/values/{range_ref}"
        resp = await http_cli.get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
        if _is_grid_limit_error(resp):
            escaped = name.replace("'", "''")
            fallback_ref = quote(f"'{escaped}'", safe="")
            resp = await http_cli.get(
                f"{SHEETS_API_BASE}/{sid}/values/{fallback_ref}",
                headers=headers,
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        if resp.status_code != 200:
            logger.warning("Sheets read returned status %s: %s", resp.status_code, resp.text[:2000])
            return [], _extract_error_message(resp)

        try:
            values = resp.json().get("values") or []
        except ValueError:
            return [], "Invalid response while reading Google Sheets."

        if not values:
            return [], None
        _record_row_count_hint(sid, name, len(values))
        return _slice_and_stringify_rows(values[0], values[1:], limit), None

    async def _fetch_grid_row_count(http_cli: httpx.AsyncClient) -> int | None:
        meta_resp = await http_cli.get(
            f"{SHEETS_API_BASE}/{sid}",
            headers=headers,
            params={"fields": "sheets(properties(title,gridProperties.rowCount))"},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if meta_resp.status_code != 200:
            return None
        try:
            sheets_list = meta_resp.json().get("sheets") or []
        except ValueError:
            return None
        for entry in sheets_list:
            props = entry.get("properties") or {}
            if props.get("title") == name:
                grid = props.get("gridProperties") or {}
                row_count = grid.get("rowCount")
                if isinstance(row_count, int) and row_count > 0:
                    return row_count
        return None

    async def _fetch_bounded_tail(
        http_cli: httpx.AsyncClient,
        est_rows: int,
    ) -> tuple[list[list[str]] | None, str | None]:
        fetch_window = limit + _READ_TAIL_BUFFER
        start = max(2, est_rows - fetch_window + 1)
        batch_resp = await http_cli.get(
            f"{SHEETS_API_BASE}/{sid}/values:batchGet",
            headers=headers,
            params=[
                ("ranges", _format_a1_range(name, SHEET_HEADER_RANGE)),
                ("ranges", _format_a1_range(name, f"A{start}:{SHEET_END_COL}")),
            ],
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if batch_resp.status_code in {400, 404}:
            _clear_row_count_hint(sid, name)
            return None, None
        if batch_resp.status_code != 200:
            logger.warning(
                "Sheets batchGet returned status %s: %s",
                batch_resp.status_code,
                batch_resp.text[:2000],
            )
            return [], _extract_error_message(batch_resp)

        try:
            value_ranges = batch_resp.json().get("valueRanges") or []
        except ValueError:
            return [], "Invalid response while reading Google Sheets."

        if len(value_ranges) < 2:
            return None, None

        hdr_vals = value_ranges[0].get("values") or []
        if not hdr_vals:
            return [], None
        header_raw = hdr_vals[0]
        tail_rows = value_ranges[1].get("values") or []

        if len(tail_rows) >= limit or start == 2:
            _record_row_count_hint(sid, name, start - 1 + len(tail_rows))
            return _slice_and_stringify_rows(header_raw, tail_rows, limit), None

        if tail_rows:
            actual_end = start - 1 + len(tail_rows)
            _record_row_count_hint(sid, name, actual_end)
            prefix_start = max(2, actual_end - fetch_window + 1)
            prefix_end = start - 1
            prefix_ref = _format_range(name, f"A{prefix_start}:{SHEET_END_COL}{prefix_end}")
            prefix_resp = await http_cli.get(
                f"{SHEETS_API_BASE}/{sid}/values/{prefix_ref}",
                headers=headers,
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if prefix_resp.status_code == 200:
                try:
                    prefix_rows = prefix_resp.json().get("values") or []
                except ValueError:
                    return [], "Invalid response while reading Google Sheets."
                combined = prefix_rows + tail_rows
                if len(combined) >= limit or prefix_start == 2:
                    return _slice_and_stringify_rows(header_raw, combined, limit), None
            return None, None

        # Tail landed in trailing blank rows (e.g., default 1000-row grid or pre-allocated rows).
        # Probe column A (1 column instead of all columns) to locate the actual last populated row.
        col_a_ref = _format_range(name, "A:A")
        col_a_resp = await http_cli.get(
            f"{SHEETS_API_BASE}/{sid}/values/{col_a_ref}",
            headers=headers,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if col_a_resp.status_code != 200:
            return None, None
        try:
            col_a_vals = col_a_resp.json().get("values") or []
        except ValueError:
            return None, None

        actual_end = len(col_a_vals)
        if actual_end <= 1:
            _record_row_count_hint(sid, name, max(1, actual_end))
            return [[str(c) for c in header_raw]], None

        _record_row_count_hint(sid, name, actual_end)
        tail2_start = max(2, actual_end - fetch_window + 1)
        tail2_ref = _format_range(name, f"A{tail2_start}:{SHEET_END_COL}{actual_end}")
        tail2_resp = await http_cli.get(
            f"{SHEETS_API_BASE}/{sid}/values/{tail2_ref}",
            headers=headers,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if tail2_resp.status_code != 200:
            return None, None
        try:
            tail2_rows = tail2_resp.json().get("values") or []
        except ValueError:
            return [], "Invalid response while reading Google Sheets."
        return _slice_and_stringify_rows(header_raw, tail2_rows, limit), None

    async def _run(http_cli: httpx.AsyncClient) -> tuple[list[list[str]], str | None]:
        if limit <= 0:
            return await _fetch_full(http_cli)

        threshold = max(limit + 20, _BOUNDED_READ_MIN_ROWS)
        hint = _get_row_count_hint(sid, name)
        if hint is not None:
            if hint > threshold:
                bounded_rows, bounded_err = await _fetch_bounded_tail(http_cli, hint)
                if bounded_rows is not None or bounded_err is not None:
                    return bounded_rows or [], bounded_err
            return await _fetch_full(http_cli)

        grid_rows = await _fetch_grid_row_count(http_cli)
        if grid_rows is not None and grid_rows > threshold:
            bounded_rows, bounded_err = await _fetch_bounded_tail(http_cli, grid_rows)
            if bounded_rows is not None or bounded_err is not None:
                return bounded_rows or [], bounded_err

        return await _fetch_full(http_cli)

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        return await _run(http_cli)
    except httpx.HTTPError as exc:
        logger.warning("Sheets read failed: %s", exc)
        return [], f"Network error reading Google Sheets: {exc}"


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

    async def _insert_digest_header_above_row1(http_cli: httpx.AsyncClient) -> None:
        meta = await http_cli.get(
            f"{SHEETS_API_BASE}/{sid}",
            headers={"Authorization": headers["Authorization"]},
            params={"fields": "sheets(properties(sheetId,title))"},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if meta.status_code != 200:
            return
        try:
            sheets_list = meta.json().get("sheets") or []
        except ValueError:
            return
        sheet_id: int | None = None
        for entry in sheets_list:
            props = entry.get("properties") or {}
            if props.get("title") == tab_name and props.get("sheetId") is not None:
                sheet_id = props["sheetId"]
                break
        if sheet_id is None:
            return
        batch_resp = await http_cli.post(
            f"{SHEETS_API_BASE}/{sid}:batchUpdate",
            headers=headers,
            json={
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
            },
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if not (200 <= batch_resp.status_code < 300):
            return
        hdr_range = _format_range(tab_name, "A1:F1")
        await http_cli.put(
            f"{SHEETS_API_BASE}/{sid}/values/{hdr_range}",
            headers=headers,
            params={"valueInputOption": "USER_ENTERED"},
            json={"values": [DIGEST_HEADERS]},
            timeout=HTTP_TIMEOUT_SECONDS,
        )

    async def _run(http_cli: httpx.AsyncClient) -> tuple[bool, str | None]:
        append_range = _format_range(tab_name, "A:F")
        append_url = f"{SHEETS_API_BASE}/{sid}/values/{append_range}:append"
        append_params = {"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"}

        # Optimistic 1-RTT append (common case: Digests tab + headers already exist)
        resp = await http_cli.post(
            append_url,
            headers=headers,
            params=append_params,
            json={"values": [row_values]},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if 200 <= resp.status_code < 300:
            try:
                updated_range = str((resp.json().get("updates") or {}).get("updatedRange") or "")
            except ValueError:
                updated_range = ""
            if updated_range and _UPDATED_ROW1_RE.search(updated_range):
                # Tab existed but was empty so row landed on row 1: safely insert header row above it
                await _insert_digest_header_above_row1(http_cli)
            return True, None

        # HTTP 400 usually indicates missing Digests tab; create it and write headers + row
        if resp.status_code == 400:
            add_resp = await http_cli.post(
                f"{SHEETS_API_BASE}/{sid}:batchUpdate",
                headers=headers,
                json={"requests": [{"addSheet": {"properties": {"title": tab_name}}}]},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if 200 <= add_resp.status_code < 300:
                retry_resp = await http_cli.post(
                    append_url,
                    headers=headers,
                    params=append_params,
                    json={"values": [DIGEST_HEADERS, row_values]},
                    timeout=HTTP_TIMEOUT_SECONDS,
                )
                if 200 <= retry_resp.status_code < 300:
                    return True, None
                return False, _extract_error_message(retry_resp)

        return False, _extract_error_message(resp)

    import httpx

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        return await _run(http_cli)
    except httpx.HTTPError as exc:
        logger.warning("Digest append failed: %s", exc)
        return False, f"Network error saving digest to Google Sheets: {exc}"


async def read_all_reflections(
    access_token: str,
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[list[str]], str | None]:
    """Read all rows from A:AC (without tail truncation) so row indices match sheet row numbers."""
    sid, name = _get_sheet_config(spreadsheet_id, sheet_name)
    if not sid:
        return [], "Google Sheets SPREADSHEET_ID is not configured."

    headers = {"Authorization": f"Bearer {access_token}"}

    import httpx

    async def _run(http_cli: httpx.AsyncClient) -> tuple[list[list[str]], str | None]:
        range_ref = _format_range(name, SHEET_FULL_RANGE)
        url = f"{SHEETS_API_BASE}/{sid}/values/{range_ref}"
        resp = await http_cli.get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
        if _is_grid_limit_error(resp):
            escaped = name.replace("'", "''")
            fallback_ref = quote(f"'{escaped}'", safe="")
            resp = await http_cli.get(
                f"{SHEETS_API_BASE}/{sid}/values/{fallback_ref}",
                headers=headers,
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        if resp.status_code != 200:
            logger.warning(
                "Sheets read_all_reflections returned status %s: %s",
                resp.status_code,
                resp.text[:2000],
            )
            return [], _extract_error_message(resp)
        try:
            values = resp.json().get("values") or []
        except ValueError:
            return [], "Invalid response while reading Google Sheets."
        return [[str(c) for c in row] for row in values], None

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        return await _run(http_cli)
    except httpx.HTTPError as exc:
        logger.warning("Sheets read_all_reflections failed: %s", exc)
        return [], f"Network error reading Google Sheets: {exc}"


async def batch_update_cells(
    access_token: str,
    updates: list[tuple[str, list[list[str]]]],
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
    client: httpx.AsyncClient | None = None,
    chunk_size: int = 200,
) -> tuple[bool, int, str | None]:
    """Write multiple cell spans using values:batchUpdate, returning (ok, updated_cells, error)."""
    if not updates:
        return True, 0, None

    sid, name = _get_sheet_config(spreadsheet_id, sheet_name)
    if not sid:
        return False, 0, "Google Sheets SPREADSHEET_ID is not configured."

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
    }
    step = max(1, chunk_size)

    import httpx

    async def _run(http_cli: httpx.AsyncClient) -> tuple[bool, int, str | None]:
        total_updated = 0
        for i in range(0, len(updates), step):
            chunk = updates[i : i + step]
            data = [
                {"range": _format_a1_range(name, a1_cells), "values": vals}
                for a1_cells, vals in chunk
            ]
            resp = await http_cli.post(
                f"{SHEETS_API_BASE}/{sid}/values:batchUpdate",
                headers=headers,
                json={"valueInputOption": "USER_ENTERED", "data": data},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if not (200 <= resp.status_code < 300):
                logger.warning(
                    "Sheets values:batchUpdate returned status %s: %s",
                    resp.status_code,
                    resp.text[:2000],
                )
                return False, total_updated, _extract_error_message(resp)
            fallback_count = sum(len(cell_row) for _rng, vals in chunk for cell_row in vals)
            try:
                resp_json = resp.json()
                raw_total = resp_json.get("totalUpdatedCells")
                total_updated += int(raw_total) if raw_total is not None else fallback_count
            except (ValueError, TypeError):
                total_updated += fallback_count
        return True, total_updated, None

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        return await _run(http_cli)
    except httpx.HTTPError as exc:
        logger.warning("Sheets batch_update_cells failed: %s", exc)
        return False, 0, f"Network error updating Google Sheets cells: {exc}"
