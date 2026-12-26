from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

if TYPE_CHECKING:
    import httpx

from api import http_client

logger = logging.getLogger(__name__)

GOOGLE_FORMS_BASE = "https://docs.google.com/forms/d/e"
HTTP_TIMEOUT_SECONDS = 15.0
DOCTOR_FORM_TIMEOUT_SECONDS = 4.0

_TIME_SUFFIX_RE = re.compile(r"^(entry\.\d+)_(hour|minute)$")
_DATE_SUFFIX_RE = re.compile(r"^(entry\.\d+)_(year|month|day)$")
_FORM_ALERT_RE = re.compile(r'role="alert"[^>]*>.*?<span[^>]*>([^<]+)</span>', re.S)
_FORM_HEADING_RE = re.compile(r'role="heading"[^>]*>(.*?)</div>', re.S)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


@dataclass
class DoctorFormResult:
    mode: str
    submitted: bool
    prefill_url: str | None
    status_code: int | None = None
    error: str | None = None


@lru_cache(maxsize=8)
def _parse_field_map_cached(raw: str) -> tuple[tuple[str, str], ...]:
    cleaned = raw.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
        cleaned = cleaned[1:-1].strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logger.warning("Invalid DOCTOR_FORM_FIELD_MAP JSON: %s", exc)
        return ()
    if not isinstance(parsed, dict):
        logger.warning("DOCTOR_FORM_FIELD_MAP must be a JSON object")
        return ()
    return tuple((str(k), str(v)) for k, v in parsed.items() if k and v)


def _extract_form_error_detail(body: str) -> str | None:
    if not body:
        return None
    field_errors: list[str] = []
    seen: set[str] = set()
    if 'role="listitem"' in body:
        for block in body.split('role="listitem"')[1:]:
            err_match = _FORM_ALERT_RE.search(block)
            if not err_match:
                continue
            err_text = " ".join(html.unescape(err_match.group(1)).split())
            if not err_text:
                continue
            heading_match = _FORM_HEADING_RE.search(block)
            if heading_match:
                raw_title = _HTML_TAG_RE.sub(" ", heading_match.group(1))
                title = " ".join(html.unescape(raw_title).split()).rstrip("*").strip()
            else:
                title = ""
            entry = f"{title}: {err_text}" if title else err_text
            if entry not in seen:
                seen.add(entry)
                field_errors.append(entry)
                if len(field_errors) >= 3:
                    break
    if field_errors:
        joined = "; ".join(field_errors)
        return joined[:240]

    title_match = _HTML_TITLE_RE.search(body)
    if title_match:
        page_title = " ".join(html.unescape(title_match.group(1)).split())
        if page_title and ("error" in page_title.lower() or "400" in page_title):
            return page_title[:160]
    return None


def parse_field_map(raw_json: str | None = None) -> dict[str, str]:
    raw = raw_json if raw_json is not None else os.getenv("DOCTOR_FORM_FIELD_MAP", "")
    if not raw or not raw.strip():
        return {}
    return dict(_parse_field_map_cached(raw))


def _split_time(value: Any) -> tuple[str | None, str | None]:
    if not value:
        return None, None
    text = str(value).strip()
    parts = text.split(":")
    if len(parts) < 2:
        return None, None
    hour, minute = parts[0].strip(), parts[1].strip()
    if not (hour.isdigit() and minute.isdigit()):
        return None, None
    return hour.zfill(2), minute.zfill(2)


def _split_date(value: Any) -> tuple[str | None, str | None, str | None]:
    if not value:
        return None, None, None
    text = str(value).strip()
    parts = text.split("-")
    if len(parts) != 3:
        return None, None, None
    year, month, day = (p.strip() for p in parts)
    if not (year.isdigit() and month.isdigit() and day.isdigit()):
        return None, None, None
    return year, month.zfill(2), day.zfill(2)


def build_form_items(
    submission: dict[str, Any],
    field_map: dict[str, str],
) -> list[tuple[str, str]]:
    bedtime_hour, bedtime_minute = _split_time(submission.get("bedtime"))
    wake_hour, wake_minute = _split_time(submission.get("wake_time"))
    date_year, date_month, date_day = _split_date(submission.get("date"))

    expanded: dict[str, Any] = {
        **submission,
        "bedtime_hour": bedtime_hour,
        "bedtime_minute": bedtime_minute,
        "wake_hour": wake_hour,
        "wake_minute": wake_minute,
        "date_year": date_year,
        "date_month": date_month,
        "date_day": date_day,
    }

    items: list[tuple[str, str]] = []
    for internal_key, entry_key in field_map.items():
        value = expanded.get(internal_key)
        if isinstance(value, (list, tuple)):
            for item in value:
                if item is None:
                    continue
                text = str(item)
                if text != "":
                    items.append((entry_key, text))
        elif value is not None:
            text = str(value)
            if text != "":
                items.append((entry_key, text))

        if internal_key == "symptoms":
            other = submission.get("symptoms_other")
            if other is not None and str(other).strip() != "":
                items.append((entry_key, "__other_option__"))
                items.append((f"{entry_key}.other_option_response", str(other).strip()))

    return items


def build_form_payload(
    submission: dict[str, Any],
    field_map: dict[str, str],
) -> dict[str, str]:
    payload: dict[str, str] = {}
    for key, value in build_form_items(submission, field_map):
        payload[key] = value
    return payload


def build_prefill_url(
    form_id: str,
    payload: dict[str, str] | list[tuple[str, str]],
) -> str:
    base_url = f"{GOOGLE_FORMS_BASE}/{form_id}/viewform?usp=pp_url"
    if not payload:
        return base_url

    raw_items: list[tuple[str, str]] = (
        list(payload.items()) if isinstance(payload, dict) else list(payload)
    )

    params: list[tuple[str, str]] = []
    time_parts: dict[str, dict[str, str]] = {}
    date_parts: dict[str, dict[str, str]] = {}

    for key, value in raw_items:
        time_match = _TIME_SUFFIX_RE.match(key)
        if time_match:
            base_entry, part = time_match.groups()
            time_parts.setdefault(base_entry, {})[part] = value
            continue
        date_match = _DATE_SUFFIX_RE.match(key)
        if date_match:
            base_entry, part = date_match.groups()
            date_parts.setdefault(base_entry, {})[part] = value
            continue
        params.append((key, value))

    for base_entry, parts in time_parts.items():
        if "hour" in parts and "minute" in parts:
            params.append((base_entry, f"{parts['hour'].zfill(2)}:{parts['minute'].zfill(2)}"))
        else:
            for part, val in parts.items():
                params.append((f"{base_entry}_{part}", val))

    for base_entry, parts in date_parts.items():
        if "year" in parts and "month" in parts and "day" in parts:
            params.append(
                (
                    base_entry,
                    f"{parts['year']}-{parts['month'].zfill(2)}-{parts['day'].zfill(2)}",
                )
            )
        else:
            for part, val in parts.items():
                params.append((f"{base_entry}_{part}", val))

    if not params:
        return base_url
    return f"{base_url}&{urlencode(params)}"


async def submit_doctor_form(
    submission: dict[str, Any],
    form_id: str | None = None,
    mode: str | None = None,
    field_map: dict[str, str] | None = None,
    client: httpx.AsyncClient | None = None,
    timeout: float | None = None,
) -> DoctorFormResult:
    fid = (form_id if form_id is not None else os.getenv("DOCTOR_FORM_ID", "")).strip()
    submit_mode = (
        mode if mode is not None else os.getenv("DOCTOR_FORM_SUBMIT_MODE", "direct_post")
    ).strip().lower()
    if submit_mode not in {"direct_post", "prefill_link"}:
        submit_mode = "direct_post"

    if not fid:
        return DoctorFormResult(
            mode=submit_mode,
            submitted=False,
            prefill_url=None,
            error="DOCTOR_FORM_ID is not configured.",
        )

    mapping = field_map if field_map is not None else parse_field_map()
    items = build_form_items(submission, mapping)

    if submit_mode == "prefill_link":
        return DoctorFormResult(
            mode="prefill_link",
            submitted=False,
            prefill_url=build_prefill_url(fid, items),
        )

    import httpx

    effective_timeout = DOCTOR_FORM_TIMEOUT_SECONDS if timeout is None else timeout
    response_url = f"{GOOGLE_FORMS_BASE}/{fid}/formResponse"
    encoded_body = urlencode(items).encode("utf-8")
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    try:
        if client is not None:
            resp = await asyncio.wait_for(
                client.post(
                    response_url,
                    content=encoded_body,
                    headers=headers,
                    follow_redirects=False,
                    timeout=effective_timeout,
                ),
                timeout=effective_timeout,
            )
        else:
            # Use an isolated cookie-free client (reusing cached SSLContext) so cookies
            # from other Google subdomains never leak into docs.google.com/forms.
            async with httpx.AsyncClient(
                timeout=effective_timeout,
                follow_redirects=False,
                verify=http_client.get_default_ssl_context(),
            ) as owned_client:
                resp = await asyncio.wait_for(
                    owned_client.post(
                        response_url,
                        content=encoded_body,
                        headers=headers,
                        follow_redirects=False,
                        timeout=effective_timeout,
                    ),
                    timeout=effective_timeout,
                )
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        detail = str(exc) or f"timed out after {effective_timeout:.1f}s"
        logger.warning("Doctor form POST failed: %s", detail)
        return DoctorFormResult(
            mode="direct_post",
            submitted=False,
            prefill_url=build_prefill_url(fid, items),
            error=f"Network error submitting to doctor's form: {detail}",
        )

    if resp.status_code == 200:
        return DoctorFormResult(
            mode="direct_post",
            submitted=True,
            prefill_url=None,
            status_code=200,
        )

    prefill_url = build_prefill_url(fid, items)
    if resp.status_code in {301, 302, 303, 307, 308}:
        location = resp.headers.get("location", "")
        logger.warning(
            "Doctor form POST redirected (HTTP %s -> %s); likely requires Google sign-in",
            resp.status_code,
            location,
        )
        return DoctorFormResult(
            mode="direct_post",
            submitted=False,
            prefill_url=prefill_url,
            status_code=resp.status_code,
            error="The doctor's form redirected (likely requires Google sign-in). Use the pre-filled link below.",
        )

    form_detail = _extract_form_error_detail(resp.text)
    if form_detail:
        logger.warning("Doctor form POST returned HTTP %s: %s", resp.status_code, form_detail)
        error_msg = f"Doctor's form returned HTTP {resp.status_code} ({form_detail}). Use the pre-filled link below."
    else:
        logger.warning("Doctor form POST returned HTTP %s", resp.status_code)
        error_msg = f"Doctor's form returned HTTP {resp.status_code}. Use the pre-filled link below."
    return DoctorFormResult(
        mode="direct_post",
        submitted=False,
        prefill_url=prefill_url,
        status_code=resp.status_code,
        error=error_msg,
    )
