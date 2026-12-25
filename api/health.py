from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

logger = logging.getLogger(__name__)

HEALTH_API_BASE = "https://health.googleapis.com/v4"
HTTP_TIMEOUT_SECONDS = 15.0


@dataclass
class BiometricsResult:
    date_str: str
    bedtime: str | None = None
    wake_time: str | None = None
    hours_slept: float | None = None
    hrv_ms: float | None = None
    sleep_autofilled: bool = False
    hrv_autofilled: bool = False
    warnings: list[str] = field(default_factory=list)


def get_local_date(
    tz_name: str | None = None,
    target_date: date | None = None,
) -> tuple[date, ZoneInfo]:
    name = tz_name if tz_name is not None else os.getenv("TIMEZONE", "America/Los_Angeles")
    tz = ZoneInfo(name or "America/Los_Angeles")
    if target_date is not None:
        return target_date, tz
    return datetime.now(tz).date(), tz


def _parse_iso_to_local_hhmm(iso_str: str, tz: ZoneInfo) -> str | None:
    if not iso_str or not isinstance(iso_str, str):
        return None
    normalized = iso_str[:-1] + "+00:00" if iso_str.endswith("Z") else iso_str
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.strftime("%H:%M")
    return dt.astimezone(tz).strftime("%H:%M")


def _parse_iso_sort_key(iso_str: str) -> datetime:
    if not iso_str or not isinstance(iso_str, str):
        return datetime.min
    normalized = iso_str[:-1] + "+00:00" if iso_str.endswith("Z") else iso_str
    try:
        dt = datetime.fromisoformat(normalized)
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return datetime.min


async def fetch_sleep(
    access_token: str,
    today: date,
    tz: ZoneInfo,
    client: httpx.AsyncClient,
) -> tuple[dict[str, Any] | None, str | None]:
    tomorrow = today + timedelta(days=1)
    url = f"{HEALTH_API_BASE}/users/me/dataTypes/sleep/dataPoints"
    sleep_filter = (
        f'sleep.interval.civil_end_time >= "{today.isoformat()}T00:00:00" '
        f'AND sleep.interval.civil_end_time < "{tomorrow.isoformat()}T00:00:00"'
    )
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }
    params = {
        "filter": sleep_filter,
        "pageSize": 25,
    }

    try:
        resp = await client.get(url, headers=headers, params=params)
    except httpx.HTTPError as exc:
        logger.warning("Sleep API request failed: %s", exc)
        return None, "Could not reach Google Health for sleep data. Please enter it manually."

    if resp.status_code != 200:
        logger.warning("Sleep API returned status %s: %s", resp.status_code, resp.text[:2000])
        return (
            None,
            f"Google Health sleep lookup failed (HTTP {resp.status_code}). Please enter it manually.",
        )

    try:
        payload = resp.json()
    except ValueError:
        return None, "Received an invalid response for sleep data. Please enter it manually."

    data_points = payload.get("dataPoints") or []
    main_sleeps: list[dict[str, Any]] = []
    for dp in data_points:
        if not isinstance(dp, dict):
            continue
        sleep_obj = dp.get("sleep") if isinstance(dp.get("sleep"), dict) else dp
        metadata = sleep_obj.get("metadata") or {}
        if metadata.get("mainSleep") is True:
            main_sleeps.append(sleep_obj)

    if not main_sleeps:
        return None, "No main sleep record found for today yet. You can enter it manually."

    main_sleeps.sort(
        key=lambda s: _parse_iso_sort_key((s.get("interval") or {}).get("endTime", "")),
        reverse=True,
    )
    chosen = main_sleeps[0]
    interval = chosen.get("interval") or {}
    summary = chosen.get("summary") or {}

    bedtime = _parse_iso_to_local_hhmm(interval.get("startTime", ""), tz)
    wake_time = _parse_iso_to_local_hhmm(interval.get("endTime", ""), tz)

    hours_slept: float | None = None
    minutes_asleep = summary.get("minutesAsleep")
    if minutes_asleep is not None:
        try:
            hours_slept = round(float(minutes_asleep) / 60.0, 2)
        except (TypeError, ValueError):
            hours_slept = None

    if bedtime is None and wake_time is None and hours_slept is None:
        return None, "Sleep record was incomplete. Please enter sleep values manually."

    return (
        {
            "bedtime": bedtime,
            "wake_time": wake_time,
            "hours_slept": hours_slept,
        },
        None,
    )


async def fetch_hrv(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
) -> tuple[float | None, str | None]:
    tomorrow = today + timedelta(days=1)
    url = f"{HEALTH_API_BASE}/users/me/dataTypes/daily-heart-rate-variability/dataPoints"
    hrv_filter = (
        f'daily_heart_rate_variability.date >= "{today.isoformat()}" '
        f'AND daily_heart_rate_variability.date < "{tomorrow.isoformat()}"'
    )
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }
    params = {"filter": hrv_filter}

    try:
        resp = await client.get(url, headers=headers, params=params)
    except httpx.HTTPError as exc:
        logger.warning("HRV API request failed: %s", exc)
        return None, "Could not reach Google Health for HRV data. Please enter it manually."

    if resp.status_code != 200:
        logger.warning("HRV API returned status %s: %s", resp.status_code, resp.text[:2000])
        return (
            None,
            f"Google Health HRV lookup failed (HTTP {resp.status_code}). Please enter it manually.",
        )

    try:
        payload = resp.json()
    except ValueError:
        return None, "Received an invalid response for HRV data. Please enter it manually."

    data_points = payload.get("dataPoints") or []
    for dp in data_points:
        if not isinstance(dp, dict):
            continue
        hrv_obj = (
            dp.get("dailyHeartRateVariability")
            if isinstance(dp.get("dailyHeartRateVariability"), dict)
            else dp
        )
        raw_val = hrv_obj.get("averageHeartRateVariabilityMilliseconds")
        if raw_val is not None:
            try:
                return round(float(raw_val), 1), None
            except (TypeError, ValueError):
                continue

    return None, "No HRV record found for today yet. You can enter it manually."


async def fetch_biometrics(
    access_token: str,
    tz_name: str | None = None,
    target_date: date | None = None,
    client: httpx.AsyncClient | None = None,
) -> BiometricsResult:
    today, tz = get_local_date(tz_name=tz_name, target_date=target_date)
    result = BiometricsResult(date_str=today.isoformat())

    async def _run(http_client: httpx.AsyncClient) -> None:
        (sleep_data, sleep_warning), (hrv_val, hrv_warning) = await asyncio.gather(
            fetch_sleep(access_token, today, tz, http_client),
            fetch_hrv(access_token, today, http_client),
        )
        if sleep_data:
            result.bedtime = sleep_data.get("bedtime")
            result.wake_time = sleep_data.get("wake_time")
            result.hours_slept = sleep_data.get("hours_slept")
            result.sleep_autofilled = True
        elif sleep_warning:
            result.warnings.append(sleep_warning)

        if hrv_val is not None:
            result.hrv_ms = hrv_val
            result.hrv_autofilled = True
        elif hrv_warning:
            result.warnings.append(hrv_warning)

    if client is not None:
        await _run(client)
    else:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as owned_client:
            await _run(owned_client)

    return result
