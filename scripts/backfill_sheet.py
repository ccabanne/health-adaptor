#!/usr/bin/env python3
"""Backfill blank private Sheet biometric columns (O:AC) and add Row 1 hover notes.

Uses the app's isolated dual Google OAuth flow (Health scopes and Sheets scope in separate
tokens) because Google Health API v4 rejects tokens that also carry the Sheets scope.

Examples:
    # Preview changes (default dry-run; makes zero writes to Google Sheets)
    .venv/bin/python scripts/backfill_sheet.py

    # Apply missing Row 1 headers, hover cell notes, and blank biometric cells
    .venv/bin/python scripts/backfill_sheet.py --apply

    # Only add missing Row 1 headers and hover notes (skips Google Health API)
    .venv/bin/python scripts/backfill_sheet.py --notes-only --apply
"""

from __future__ import annotations

import argparse
import asyncio
import html
import http.server
import json
import os
import re
import secrets
import sys
import time
import webbrowser
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    cwd_env = Path.cwd() / ".env"
    repo_env = REPO_ROOT / ".env"
    if cwd_env.is_file():
        load_dotenv(cwd_env)
    elif repo_env.is_file():
        load_dotenv(repo_env)


_load_env()

import httpx  # noqa: E402

from api import auth, health, sheets  # noqa: E402

DEFAULT_TOKEN_CACHE_PATH = Path.home() / ".cache" / "health-adaptor" / "backfill_tokens.json"
DEFAULT_LOCAL_REDIRECT_URI = "http://localhost:8000/auth/callback"
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class RowBackfillTarget:
    sheet_row: int
    date_str: str
    blank_col_indices: list[int]


def inspect_row1_plan(rows: list[list[str]]) -> dict[str, Any]:
    """Summarize what Row 1 needs without overwriting any existing non-empty header text."""
    total_cols = len(sheets.SHEET_HEADERS)
    if not rows or not rows[0]:
        missing_indices = list(range(total_cols))
        return {
            "mode": "empty",
            "existing_count": 0,
            "missing_indices": missing_indices,
            "missing_labels": [
                f"{sheets._col_index_to_letter(i + 1)}1={sheets.SHEET_HEADERS[i]}"
                for i in missing_indices
            ],
        }

    trimmed = [str(c).strip() for c in rows[0]]
    if all(c == "" for c in trimmed):
        missing_indices = list(range(total_cols))
        return {
            "mode": "empty",
            "existing_count": 0,
            "missing_indices": missing_indices,
            "missing_labels": [
                f"{sheets._col_index_to_letter(i + 1)}1={sheets.SHEET_HEADERS[i]}"
                for i in missing_indices
            ],
        }

    if trimmed[0].lower() == "date":
        existing_count = sum(1 for i in range(total_cols) if i < len(trimmed) and trimmed[i] != "")
        missing_indices = [
            i for i in range(total_cols) if i >= len(trimmed) or trimmed[i] == ""
        ]
        return {
            "mode": "header",
            "existing_count": existing_count,
            "missing_indices": missing_indices,
            "missing_labels": [
                f"{sheets._col_index_to_letter(i + 1)}1={sheets.SHEET_HEADERS[i]}"
                for i in missing_indices
            ],
        }

    missing_indices = list(range(total_cols))
    return {
        "mode": "data_row_needs_insert",
        "existing_count": 0,
        "missing_indices": missing_indices,
        "missing_labels": [
            f"{sheets._col_index_to_letter(i + 1)}1={sheets.SHEET_HEADERS[i]}"
            for i in missing_indices
        ],
    }


def collect_backfill_targets(
    rows: list[list[str]],
    *,
    since: date | None = None,
    until: date | None = None,
) -> tuple[list[RowBackfillTarget], list[date], set[str], int]:
    """Identify rows and blank secondary biometric columns (O:AC) eligible for backfill."""
    row1_plan = inspect_row1_plan(rows)
    if row1_plan["mode"] == "data_row_needs_insert":
        # ensure_headers will insert a header row above existing Row 1, shifting data down by 1.
        start_idx = 0
        row_offset = 2
    else:
        start_idx = 1
        row_offset = 1

    start_col = sheets.SECONDARY_BIOMETRIC_START_COL
    total_cols = len(sheets.SHEET_HEADERS)
    targets: list[RowBackfillTarget] = []
    unique_dates: set[date] = set()
    needed_keys: set[str] = set()
    skipped_bad_dates = 0

    for r_idx in range(start_idx, len(rows)):
        row = rows[r_idx]
        raw_date = str(row[0]).strip() if row else ""
        if not raw_date:
            continue
        if not _ISO_DATE_RE.match(raw_date):
            skipped_bad_dates += 1
            continue
        try:
            parsed_date = date.fromisoformat(raw_date)
        except ValueError:
            skipped_bad_dates += 1
            continue
        if since is not None and parsed_date < since:
            continue
        if until is not None and parsed_date > until:
            continue

        blank_cols = [
            col_idx
            for col_idx in range(start_col, total_cols)
            if col_idx >= len(row) or str(row[col_idx]).strip() == ""
        ]
        if not blank_cols:
            continue

        targets.append(
            RowBackfillTarget(
                sheet_row=r_idx + row_offset,
                date_str=parsed_date.isoformat(),
                blank_col_indices=blank_cols,
            )
        )
        unique_dates.add(parsed_date)
        for col_idx in blank_cols:
            needed_keys.add(health.SECONDARY_BIOMETRIC_KEYS[col_idx - start_col])

    return targets, sorted(unique_dates), needed_keys, skipped_bad_dates


def build_cell_updates(
    targets: list[RowBackfillTarget],
    metrics_by_date: dict[str, dict[str, str]],
) -> tuple[list[tuple[str, list[list[str]]]], list[dict[str, Any]], dict[str, int]]:
    """Build minimal contiguous A1 write spans covering only blank secondary cells."""
    start_col_base = sheets.SECONDARY_BIOMETRIC_START_COL
    updates: list[tuple[str, list[list[str]]]] = []
    row_diffs: list[dict[str, Any]] = []
    col_counts: dict[str, int] = {}

    for target in targets:
        day_metrics = metrics_by_date.get(target.date_str) or {}
        if not day_metrics:
            continue
        val_by_col: dict[int, str] = {}
        for col_idx in target.blank_col_indices:
            key = health.SECONDARY_BIOMETRIC_KEYS[col_idx - start_col_base]
            val = day_metrics.get(key, "")
            if val != "":
                val_by_col[col_idx] = str(val)
        if not val_by_col:
            continue

        diff_values: dict[str, str] = {}
        for span_start, span_end in sheets._group_contiguous_indices(list(val_by_col)):
            start_letter = sheets._col_index_to_letter(span_start + 1)
            end_letter = sheets._col_index_to_letter(span_end)
            a1_range = f"{start_letter}{target.sheet_row}:{end_letter}{target.sheet_row}"
            values_row = [val_by_col[c] for c in range(span_start, span_end)]
            updates.append((a1_range, [values_row]))
            for c in range(span_start, span_end):
                header_label = sheets.SHEET_HEADERS[c]
                diff_values[header_label] = val_by_col[c]
                col_counts[header_label] = col_counts.get(header_label, 0) + 1

        row_diffs.append(
            {
                "sheet_row": target.sheet_row,
                "date": target.date_str,
                "values": diff_values,
            }
        )

    return updates, row_diffs, col_counts


def _resolve_local_redirect_uri(override: str | None) -> str:
    if override and override.strip():
        return override.strip()
    env_uri = os.getenv("OAUTH_REDIRECT_URI", "").strip()
    if env_uri:
        parsed = urlparse(env_uri)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "http" and host in {"localhost", "127.0.0.1"}:
            return env_uri
        print(
            f"Note: OAUTH_REDIRECT_URI ({env_uri}) is not localhost; "
            f"using {DEFAULT_LOCAL_REDIRECT_URI} for local backfill sign-in."
        )
    return DEFAULT_LOCAL_REDIRECT_URI


def _load_token_cache(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_token_cache(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    tmp_path.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _run_local_oauth_flow(
    *,
    need_health: bool,
    need_sheets: bool,
    redirect_uri: str,
    login_hint: str | None = None,
) -> dict[str, Any]:
    parsed = urlparse(redirect_uri)
    host = parsed.hostname or "localhost"
    port = parsed.port or 8000
    callback_path = parsed.path or "/auth/callback"
    allowed_email = os.getenv("ALLOWED_EMAIL", "").strip()

    health_state = f"health:{secrets.token_urlsafe(24)}"
    sheets_state = f"sheets:{secrets.token_urlsafe(24)}"
    collected: dict[str, Any] = {}
    state_box: dict[str, Any] = {"done": False, "error": None, "email": login_hint or ""}

    async def _exchange_and_check(code: str, expected_purpose: str) -> tuple[dict[str, Any], str]:
        async with httpx.AsyncClient() as client:
            tokens = await auth.exchange_code_for_tokens(
                code,
                redirect_uri=redirect_uri,
                client=client,
            )
            access_token = tokens.get("access_token")
            if not access_token:
                raise RuntimeError(f"No access_token returned for {expected_purpose} OAuth.")
            email = auth.extract_email_from_id_token(tokens.get("id_token")) or ""
            if not email:
                userinfo = await auth.fetch_userinfo(access_token, client=client)
                email = str(userinfo.get("email") or "")
            if allowed_email and not auth.is_email_allowed(email, allowed_email=allowed_email):
                raise RuntimeError(
                    f"Signed-in account {email or '(unknown)'} does not match ALLOWED_EMAIL ({allowed_email})."
                )
            return tokens, email

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_html(self, status: int, title: str, body: str) -> None:
            raw = (
                f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title></head>"
                f"<body style='font-family:system-ui,sans-serif;padding:2rem;max-width:36rem;margin:auto;'>"
                f"<h1>{html.escape(title)}</h1><p>{html.escape(body)}</p></body></html>"
            ).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            req_url = urlparse(self.path)
            if req_url.path != callback_path:
                self._send_html(404, "Not Found", "Waiting for Google OAuth callback.")
                return
            qs = parse_qs(req_url.query)
            if qs.get("error"):
                msg = qs["error"][0]
                state_box["error"] = f"OAuth error: {msg}"
                state_box["done"] = True
                self._send_html(400, "Authentication Cancelled", state_box["error"])
                return

            code = (qs.get("code") or [""])[0]
            state = (qs.get("state") or [""])[0]
            if not code or not state:
                state_box["error"] = "Missing code or state parameter in OAuth callback."
                state_box["done"] = True
                self._send_html(400, "Invalid Callback", state_box["error"])
                return

            try:
                if need_health and "health_access_token" not in collected:
                    if state != health_state:
                        raise RuntimeError("Invalid OAuth state for Health authorization.")
                    tokens, email = asyncio.run(_exchange_and_check(code, "health"))
                    expires_in = int(tokens.get("expires_in", 3600))
                    collected["email"] = email
                    collected["health_access_token"] = tokens["access_token"]
                    collected["health_expires_at"] = int(time.time() + expires_in)
                    if tokens.get("refresh_token"):
                        collected["health_refresh_token"] = tokens["refresh_token"]
                    state_box["email"] = email

                    if need_sheets:
                        sheets_url = auth.build_google_auth_url(
                            state=sheets_state,
                            redirect_uri=redirect_uri,
                            scopes=auth.SHEETS_OAUTH_SCOPES,
                            login_hint=email or None,
                        )
                        self.send_response(302)
                        self.send_header("Location", sheets_url)
                        self.end_headers()
                        return

                    state_box["done"] = True
                    self._send_html(
                        200,
                        "Authorization Complete",
                        "You can close this tab and return to your terminal.",
                    )
                    return

                if need_sheets and "sheets_access_token" not in collected:
                    if state != sheets_state:
                        raise RuntimeError("Invalid OAuth state for Sheets authorization.")
                    tokens, email = asyncio.run(_exchange_and_check(code, "sheets"))
                    expires_in = int(tokens.get("expires_in", 3600))
                    collected["email"] = email or collected.get("email", "")
                    collected["sheets_access_token"] = tokens["access_token"]
                    collected["sheets_expires_at"] = int(time.time() + expires_in)
                    if tokens.get("refresh_token"):
                        collected["sheets_refresh_token"] = tokens["refresh_token"]
                    state_box["done"] = True
                    self._send_html(
                        200,
                        "Authorization Complete",
                        "Google Health and Sheets tokens captured. Return to your terminal.",
                    )
                    return
            except Exception as exc:
                state_box["error"] = str(exc)
                state_box["done"] = True
                self._send_html(400, "Authorization Failed", str(exc))

    initial_url = auth.build_google_auth_url(
        state=health_state if need_health else sheets_state,
        redirect_uri=redirect_uri,
        scopes=auth.HEALTH_OAUTH_SCOPES if need_health else auth.SHEETS_OAUTH_SCOPES,
        login_hint=login_hint or None,
    )

    with http.server.HTTPServer((host, port), _CallbackHandler) as server:
        server.timeout = 1.0
        step_desc = (
            "Health (step 1) and Sheets (step 2)"
            if (need_health and need_sheets)
            else ("Health" if need_health else "Sheets")
        )
        print(f"Opening browser for Google OAuth ({step_desc})...")
        print(f"If the browser does not open automatically, visit:\n{initial_url}\n")
        try:
            webbrowser.open(initial_url)
        except Exception:
            pass
        deadline = time.monotonic() + 300.0
        while not state_box["done"]:
            if time.monotonic() > deadline:
                raise TimeoutError("Timed out waiting for Google OAuth callback (5 minutes).")
            server.handle_request()

    if state_box["error"]:
        raise RuntimeError(state_box["error"])
    return collected


async def acquire_oauth_tokens(
    *,
    need_health: bool,
    need_sheets: bool = True,
    health_token_override: str | None = None,
    sheets_token_override: str | None = None,
    redirect_uri: str | None = None,
    token_cache_path: Path = DEFAULT_TOKEN_CACHE_PATH,
    no_token_cache: bool = False,
    reauth: bool = False,
) -> tuple[str | None, str | None]:
    """Return isolated (health_access_token, sheets_access_token) using cache, refresh, or loopback OAuth."""
    h_tok = (health_token_override or os.getenv("BACKFILL_HEALTH_TOKEN", "")).strip() or None
    s_tok = (sheets_token_override or os.getenv("BACKFILL_SHEETS_TOKEN", "")).strip() or None

    cached: dict[str, Any] = {}
    if not no_token_cache and not reauth:
        cached = _load_token_cache(token_cache_path)

    now = int(time.time())
    cache_dirty = False

    async with httpx.AsyncClient() as client:
        if need_health and not h_tok:
            cand = cached.get("health_access_token")
            exp = int(cached.get("health_expires_at") or 0)
            ref = cached.get("health_refresh_token")
            if cand and exp > now + auth.REFRESH_BUFFER_SECONDS:
                h_tok = str(cand)
            elif ref:
                try:
                    refreshed = await auth.refresh_access_token(str(ref), client=client)
                    if refreshed.get("access_token"):
                        h_tok = str(refreshed["access_token"])
                        cached["health_access_token"] = h_tok
                        cached["health_expires_at"] = int(
                            time.time() + int(refreshed.get("expires_in", 3600))
                        )
                        if refreshed.get("refresh_token"):
                            cached["health_refresh_token"] = str(refreshed["refresh_token"])
                        cache_dirty = True
                except Exception as exc:
                    print(f"Note: cached Health token refresh failed ({exc}); re-authorizing.")

        if need_sheets and not s_tok:
            cand = cached.get("sheets_access_token")
            exp = int(cached.get("sheets_expires_at") or 0)
            ref = cached.get("sheets_refresh_token")
            if cand and exp > now + auth.REFRESH_BUFFER_SECONDS:
                s_tok = str(cand)
            elif ref:
                try:
                    refreshed = await auth.refresh_access_token(str(ref), client=client)
                    if refreshed.get("access_token"):
                        s_tok = str(refreshed["access_token"])
                        cached["sheets_access_token"] = s_tok
                        cached["sheets_expires_at"] = int(
                            time.time() + int(refreshed.get("expires_in", 3600))
                        )
                        if refreshed.get("refresh_token"):
                            cached["sheets_refresh_token"] = str(refreshed["refresh_token"])
                        cache_dirty = True
                except Exception as exc:
                    print(f"Note: cached Sheets token refresh failed ({exc}); re-authorizing.")

    missing_health = need_health and not h_tok
    missing_sheets = need_sheets and not s_tok
    if missing_health or missing_sheets:
        if not os.getenv("GOOGLE_CLIENT_ID", "").strip() or not os.getenv(
            "GOOGLE_CLIENT_SECRET", ""
        ).strip():
            raise RuntimeError(
                "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET must be set in .env or environment "
                "(or pass --health-token / --sheets-token)."
            )
        local_redirect = _resolve_local_redirect_uri(redirect_uri)
        fresh = _run_local_oauth_flow(
            need_health=missing_health,
            need_sheets=missing_sheets,
            redirect_uri=local_redirect,
            login_hint=cached.get("email") or os.getenv("ALLOWED_EMAIL", "").strip() or None,
        )
        cached.update(fresh)
        cache_dirty = True
        if missing_health:
            h_tok = fresh.get("health_access_token")
        if missing_sheets:
            s_tok = fresh.get("sheets_access_token")

    if cache_dirty and not no_token_cache:
        _save_token_cache(token_cache_path, cached)

    return h_tok, s_tok


async def run_backfill(
    *,
    health_token: str | None = None,
    sheets_token: str,
    spreadsheet_id: str | None = None,
    sheet_name: str | None = None,
    apply: bool = False,
    notes_only: bool = False,
    skip_notes: bool = False,
    overwrite_notes: bool = False,
    since: date | None = None,
    until: date | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Plan (dry-run) or apply Row 1 missing headers, hover notes, and blank O:AC backfills."""
    sid, name = sheets._get_sheet_config(spreadsheet_id, sheet_name)
    if not sid:
        raise RuntimeError("SPREADSHEET_ID is not configured (set it in .env or pass --spreadsheet-id).")

    warnings: list[str] = []
    health_warnings: list[str] = []

    rows, read_err = await sheets.read_all_reflections(
        sheets_token,
        spreadsheet_id=sid,
        sheet_name=name,
        client=client,
    )
    if read_err:
        raise RuntimeError(f"Failed to read Google Sheet: {read_err}")

    row1_plan = inspect_row1_plan(rows)

    notes_to_update: list[int] = []
    if not skip_notes:
        notes_ok, notes_to_update, notes_err = await sheets.apply_header_notes(
            sheets_token,
            spreadsheet_id=sid,
            sheet_name=name,
            overwrite_existing=overwrite_notes,
            dry_run=True,
            client=client,
        )
        if not notes_ok:
            warnings.append(f"Row 1 notes inspection failed: {notes_err}")

    targets: list[RowBackfillTarget] = []
    unique_dates: list[date] = []
    needed_keys: set[str] = set()
    skipped_bad_dates = 0
    cell_updates: list[tuple[str, list[list[str]]]] = []
    row_diffs: list[dict[str, Any]] = []
    col_counts: dict[str, int] = {}

    if not notes_only:
        if not health_token:
            raise RuntimeError("health_token is required unless --notes-only is set.")
        targets, unique_dates, needed_keys, skipped_bad_dates = collect_backfill_targets(
            rows,
            since=since,
            until=until,
        )
        if unique_dates and needed_keys:
            metrics_by_date, health_warnings = await health.fetch_secondary_biometrics_for_dates(
                health_token,
                unique_dates,
                needed_keys=needed_keys,
                client=client,
            )
            cell_updates, row_diffs, col_counts = build_cell_updates(targets, metrics_by_date)

    headers_applied = False
    notes_updated: list[int] = []
    cells_updated = 0

    if apply:
        hdr_ok, hdr_err = await sheets.ensure_headers(
            sheets_token,
            spreadsheet_id=sid,
            sheet_name=name,
            client=client,
        )
        if not hdr_ok:
            raise RuntimeError(f"Failed to update Row 1 headers: {hdr_err}")
        headers_applied = True

        if not skip_notes:
            notes_ok, notes_updated, notes_err = await sheets.apply_header_notes(
                sheets_token,
                spreadsheet_id=sid,
                sheet_name=name,
                overwrite_existing=overwrite_notes,
                dry_run=False,
                client=client,
            )
            if not notes_ok:
                raise RuntimeError(f"Failed to apply Row 1 hover notes: {notes_err}")

        if cell_updates:
            upd_ok, cells_updated, upd_err = await sheets.batch_update_cells(
                sheets_token,
                cell_updates,
                spreadsheet_id=sid,
                sheet_name=name,
                client=client,
            )
            if not upd_ok:
                raise RuntimeError(f"Failed to write backfilled biometric cells: {upd_err}")

    rows_scanned = (
        len(rows)
        if row1_plan["mode"] == "data_row_needs_insert"
        else max(0, len(rows) - 1)
    )
    cells_planned = sum(col_counts.values())

    return {
        "applied": apply,
        "notes_only": notes_only,
        "skip_notes": skip_notes,
        "spreadsheet_id": sid,
        "sheet_name": name,
        "row1_plan": row1_plan,
        "headers_applied": headers_applied,
        "notes_to_update": notes_to_update,
        "notes_updated": notes_updated,
        "rows_scanned": rows_scanned,
        "dates_queried": [d.isoformat() for d in unique_dates],
        "skipped_bad_dates": skipped_bad_dates,
        "updates_count": len(cell_updates),
        "cells_planned": cells_planned,
        "cells_updated": cells_updated,
        "col_counts": col_counts,
        "row_diffs": row_diffs,
        "warnings": warnings,
        "health_warnings": health_warnings,
    }


def _parse_cli_date(raw: str | None, flag_name: str) -> date | None:
    if raw is None or not raw.strip():
        return None
    text = raw.strip()
    if not _ISO_DATE_RE.match(text):
        raise ValueError(f"{flag_name} must use YYYY-MM-DD format (got {text!r}).")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{flag_name} is not a valid calendar date: {text!r}.") from exc


def _print_summary(summary: dict[str, Any], preview_limit: int) -> None:
    mode_label = "APPLIED" if summary["applied"] else "DRY RUN (no changes written)"
    print(f"=== Health Adaptor Sheet Backfill [{mode_label}] ===")
    print(f"Spreadsheet: {summary['spreadsheet_id']} (tab: {summary['sheet_name']})")

    row1 = summary["row1_plan"]
    missing_labels = row1["missing_labels"]
    if row1["mode"] == "data_row_needs_insert":
        print(
            f"Row 1: contains data — will insert a new header row above Row 1 with all "
            f"{len(missing_labels)} headers."
        )
    elif missing_labels:
        preview = ", ".join(missing_labels[:8])
        extra = f" (+{len(missing_labels) - 8} more)" if len(missing_labels) > 8 else ""
        print(
            f"Row 1 headers: preserving {row1['existing_count']} existing cell(s), "
            f"adding {len(missing_labels)} missing: {preview}{extra}"
        )
    else:
        print(
            f"Row 1 headers: all {row1['existing_count']} column(s) already populated (0 changes)."
        )

    if summary["skip_notes"]:
        print("Row 1 hover notes: skipped (--skip-notes).")
    else:
        note_cols = summary["notes_updated"] if summary["applied"] else summary["notes_to_update"]
        verb = "updated" if summary["applied"] else "to add"
        print(f"Row 1 hover notes: {len(note_cols)} cell(s) {verb}.")

    if not summary["notes_only"]:
        print(
            f"Rows scanned: {summary['rows_scanned']} "
            f"(unique dates queried: {len(summary['dates_queried'])}, "
            f"skipped bad dates: {summary['skipped_bad_dates']})"
        )
        if summary["applied"]:
            print(
                f"Biometric cells written: {summary['cells_updated']} "
                f"across {len(summary['row_diffs'])} row(s) ({summary['updates_count']} batch spans)."
            )
        else:
            print(
                f"Biometric cells planned: {summary['cells_planned']} "
                f"across {len(summary['row_diffs'])} row(s) ({summary['updates_count']} batch spans)."
            )
        if summary["col_counts"]:
            print("Per-column cell counts:")
            for col_name, cnt in summary["col_counts"].items():
                print(f"  - {col_name}: {cnt}")
        if summary["row_diffs"] and preview_limit > 0:
            shown = summary["row_diffs"][:preview_limit]
            print(f"Sample row changes (showing {len(shown)} of {len(summary['row_diffs'])}):")
            for item in shown:
                pairs = ", ".join(f"{k}={v}" for k, v in item["values"].items())
                print(f"  Row {item['sheet_row']} ({item['date']}): {pairs}")

    for msg in (*summary["warnings"], *summary["health_warnings"]):
        print(f"Warning: {msg}", file=sys.stderr)

    if not summary["applied"]:
        print("\nRe-run with --apply to write these changes to Google Sheets.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Add missing Row 1 header columns (preserving existing text), add hover cell notes, "
            "and backfill blank secondary biometric cells (O:AC) from Google Health API v4."
        )
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write changes to Google Sheets (default is dry-run preview).",
    )
    parser.add_argument(
        "--notes-only",
        action="store_true",
        help="Only add missing Row 1 headers and hover notes; skip Google Health API backfill.",
    )
    parser.add_argument(
        "--skip-notes",
        action="store_true",
        help="Skip adding/updating Row 1 hover cell notes.",
    )
    parser.add_argument(
        "--overwrite-notes",
        action="store_true",
        help="Overwrite existing non-empty Row 1 hover cell notes with SHEET_HEADER_NOTES.",
    )
    parser.add_argument(
        "--since",
        default=None,
        help="Only backfill rows on or after YYYY-MM-DD.",
    )
    parser.add_argument(
        "--until",
        default=None,
        help="Only backfill rows on or before YYYY-MM-DD.",
    )
    parser.add_argument(
        "--spreadsheet-id",
        default=None,
        help="Override SPREADSHEET_ID from environment/.env.",
    )
    parser.add_argument(
        "--sheet-name",
        default=None,
        help="Override SHEET_NAME from environment/.env.",
    )
    parser.add_argument(
        "--redirect-uri",
        default=None,
        help="Local OAuth callback URI (defaults to localhost OAUTH_REDIRECT_URI or http://localhost:8000/auth/callback).",
    )
    parser.add_argument(
        "--token-cache",
        type=Path,
        default=DEFAULT_TOKEN_CACHE_PATH,
        help=f"Path to cached local OAuth tokens (default: {DEFAULT_TOKEN_CACHE_PATH}).",
    )
    parser.add_argument(
        "--no-token-cache",
        action="store_true",
        help="Do not read or write cached OAuth tokens on disk.",
    )
    parser.add_argument(
        "--reauth",
        action="store_true",
        help="Ignore cached tokens and run interactive Google OAuth again.",
    )
    parser.add_argument(
        "--health-token",
        default=None,
        help="Pre-acquired Google Health OAuth access token (or BACKFILL_HEALTH_TOKEN).",
    )
    parser.add_argument(
        "--sheets-token",
        default=None,
        help="Pre-acquired Google Sheets OAuth access token (or BACKFILL_SHEETS_TOKEN).",
    )
    parser.add_argument(
        "--preview-limit",
        type=int,
        default=15,
        help="Maximum number of row diffs to display in the summary (default: 15).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        since_date = _parse_cli_date(args.since, "--since")
        until_date = _parse_cli_date(args.until, "--until")
        if since_date and until_date and since_date > until_date:
            raise ValueError("--since must be on or before --until.")
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    try:
        health_tok, sheets_tok = asyncio.run(
            acquire_oauth_tokens(
                need_health=not args.notes_only,
                need_sheets=True,
                health_token_override=args.health_token,
                sheets_token_override=args.sheets_token,
                redirect_uri=args.redirect_uri,
                token_cache_path=args.token_cache,
                no_token_cache=args.no_token_cache,
                reauth=args.reauth,
            )
        )
        if not sheets_tok:
            raise RuntimeError("Could not obtain a Google Sheets access token.")

        summary = asyncio.run(
            run_backfill(
                health_token=health_tok,
                sheets_token=sheets_tok,
                spreadsheet_id=args.spreadsheet_id,
                sheet_name=args.sheet_name,
                apply=args.apply,
                notes_only=args.notes_only,
                skip_notes=args.skip_notes,
                overwrite_notes=args.overwrite_notes,
                since=since_date,
                until=until_date,
            )
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_summary(summary, max(0, args.preview_limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
