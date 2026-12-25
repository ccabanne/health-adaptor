from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Awaitable, TypeVar
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    import httpx

from api import http_client

logger = logging.getLogger(__name__)

HEALTH_API_BASE = "https://health.googleapis.com/v4"
HTTP_TIMEOUT_SECONDS = 15.0
OPTIONAL_METRIC_TIMEOUT_SECONDS = 2.0

_T = TypeVar("_T")


@dataclass
class BiometricsResult:
    date_str: str
    bedtime: str | None = None
    wake_time: str | None = None
    hours_slept: float | None = None
    hrv_ms: float | None = None
    resting_hr_bpm: int | None = None
    sleep_deep_min: int | None = None
    sleep_rem_min: int | None = None
    sleep_awake_min: int | None = None
    sleep_efficiency_pct: float | None = None
    skin_temp_delta_c: float | None = None
    respiratory_rate: float | None = None
    spo2_pct: float | None = None
    steps: int | None = None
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
    try:
        if iso_str.endswith("Z"):
            return datetime.fromisoformat(iso_str[:-1])
        dt = datetime.fromisoformat(iso_str)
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

    import httpx

    try:
        resp = await client.get(
            url,
            headers=headers,
            params=params,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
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

    chosen = (
        main_sleeps[0]
        if len(main_sleeps) == 1
        else max(
            main_sleeps,
            key=lambda s: _parse_iso_sort_key((s.get("interval") or {}).get("endTime", "")),
        )
    )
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

    sleep_efficiency_pct: float | None = None
    minutes_in_period = summary.get("minutesInSleepPeriod")
    if minutes_asleep is not None and minutes_in_period is not None:
        try:
            period_f = float(minutes_in_period)
            if period_f > 0:
                sleep_efficiency_pct = round(float(minutes_asleep) / period_f * 100.0, 1)
        except (TypeError, ValueError):
            sleep_efficiency_pct = None

    need_awake_stages = summary.get("minutesAwake") is None
    relevant_stage_types = ("DEEP", "REM", "AWAKE") if need_awake_stages else ("DEEP", "REM")
    deep_sec = 0.0
    rem_sec = 0.0
    awake_sec = 0.0
    has_deep = False
    has_rem = False
    has_awake_stage = False
    for stage in chosen.get("stages") or []:
        if not isinstance(stage, dict):
            continue
        raw_type = stage.get("type")
        if not raw_type:
            continue
        stage_type = raw_type.upper() if isinstance(raw_type, str) else str(raw_type).upper()
        if stage_type not in relevant_stage_types:
            continue
        st = _parse_iso_sort_key(stage.get("startTime", ""))
        if st == datetime.min:
            continue
        et = _parse_iso_sort_key(stage.get("endTime", ""))
        if et == datetime.min or et <= st:
            continue
        dur = (et - st).total_seconds()
        if stage_type == "DEEP":
            deep_sec += dur
            has_deep = True
        elif stage_type == "REM":
            rem_sec += dur
            has_rem = True
        elif stage_type == "AWAKE":
            awake_sec += dur
            has_awake_stage = True

    sleep_deep_min: int | None = int(round(deep_sec / 60.0)) if has_deep else None
    sleep_rem_min: int | None = int(round(rem_sec / 60.0)) if has_rem else None
    sleep_awake_min: int | None = None
    if summary.get("minutesAwake") is not None:
        try:
            sleep_awake_min = int(round(float(summary["minutesAwake"])))
        except (TypeError, ValueError):
            sleep_awake_min = None
    elif has_awake_stage:
        sleep_awake_min = int(round(awake_sec / 60.0))

    if bedtime is None and wake_time is None and hours_slept is None:
        return None, "Sleep record was incomplete. Please enter sleep values manually."

    return (
        {
            "bedtime": bedtime,
            "wake_time": wake_time,
            "hours_slept": hours_slept,
            "sleep_deep_min": sleep_deep_min,
            "sleep_rem_min": sleep_rem_min,
            "sleep_awake_min": sleep_awake_min,
            "sleep_efficiency_pct": sleep_efficiency_pct,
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

    import httpx

    try:
        resp = await client.get(
            url,
            headers=headers,
            params=params,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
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


async def _fetch_daily_metric(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    data_type: str,
    filter_prefix: str,
) -> list[Any]:
    tomorrow = today + timedelta(days=1)
    url = f"{HEALTH_API_BASE}/users/me/dataTypes/{data_type}/dataPoints"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }
    params = {
        "filter": (
            f'{filter_prefix}.date >= "{today.isoformat()}" '
            f'AND {filter_prefix}.date < "{tomorrow.isoformat()}"'
        )
    }
    import httpx

    try:
        resp = await client.get(
            url,
            headers=headers,
            params=params,
            timeout=OPTIONAL_METRIC_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        logger.warning("%s API request failed: %s", data_type, exc)
        return []
    if resp.status_code != 200:
        logger.warning("%s API returned status %s: %s", data_type, resp.status_code, resp.text[:500])
        return []
    try:
        points = resp.json().get("dataPoints")
    except ValueError:
        return []
    return points if isinstance(points, list) else []


async def fetch_resting_hr(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
) -> int | None:
    points = await _fetch_daily_metric(
        access_token, today, client, "daily-resting-heart-rate", "daily_resting_heart_rate"
    )
    for dp in points:
        if not isinstance(dp, dict):
            continue
        obj = (
            dp.get("dailyRestingHeartRate")
            if isinstance(dp.get("dailyRestingHeartRate"), dict)
            else dp
        )
        raw = obj.get("beatsPerMinute")
        if raw is not None:
            try:
                return int(round(float(raw)))
            except (TypeError, ValueError):
                continue
    return None


async def fetch_skin_temp(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
) -> float | None:
    points = await _fetch_daily_metric(
        access_token,
        today,
        client,
        "daily-sleep-temperature-derivations",
        "daily_sleep_temperature_derivations",
    )
    for dp in points:
        if not isinstance(dp, dict):
            continue
        obj = (
            dp.get("dailySleepTemperatureDerivations")
            if isinstance(dp.get("dailySleepTemperatureDerivations"), dict)
            else dp
        )
        nightly = obj.get("nightlyTemperatureCelsius")
        baseline = obj.get("baselineTemperatureCelsius")
        if nightly is not None and baseline is not None:
            try:
                return round(float(nightly) - float(baseline), 2)
            except (TypeError, ValueError):
                continue
    return None


async def fetch_respiratory_rate(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
) -> float | None:
    points = await _fetch_daily_metric(
        access_token, today, client, "daily-respiratory-rate", "daily_respiratory_rate"
    )
    for dp in points:
        if not isinstance(dp, dict):
            continue
        obj = (
            dp.get("dailyRespiratoryRate")
            if isinstance(dp.get("dailyRespiratoryRate"), dict)
            else dp
        )
        raw = obj.get("breathsPerMinute")
        if raw is not None:
            try:
                return round(float(raw), 1)
            except (TypeError, ValueError):
                continue
    return None


async def fetch_spo2(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
) -> float | None:
    points = await _fetch_daily_metric(
        access_token, today, client, "daily-oxygen-saturation", "daily_oxygen_saturation"
    )
    for dp in points:
        if not isinstance(dp, dict):
            continue
        obj = (
            dp.get("dailyOxygenSaturation")
            if isinstance(dp.get("dailyOxygenSaturation"), dict)
            else dp
        )
        raw = obj.get("averagePercentage")
        if raw is not None:
            try:
                return round(float(raw), 1)
            except (TypeError, ValueError):
                continue
    return None


async def fetch_steps(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
) -> int | None:
    tomorrow = today + timedelta(days=1)
    url = f"{HEALTH_API_BASE}/users/me/dataTypes/steps/dataPoints:dailyRollUp"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }
    body = {
        "range": {
            "start": {
                "date": {"year": today.year, "month": today.month, "day": today.day},
                "time": {"hours": 0, "minutes": 0, "seconds": 0, "nanos": 0},
            },
            "end": {
                "date": {"year": tomorrow.year, "month": tomorrow.month, "day": tomorrow.day},
                "time": {"hours": 0, "minutes": 0, "seconds": 0, "nanos": 0},
            },
        },
        "windowSizeDays": 1,
    }
    import httpx

    try:
        resp = await client.post(
            url,
            headers=headers,
            json=body,
            timeout=OPTIONAL_METRIC_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        logger.warning("steps dailyRollUp request failed: %s", exc)
        return None
    if resp.status_code != 200:
        logger.warning("steps dailyRollUp returned status %s: %s", resp.status_code, resp.text[:500])
        return None
    try:
        points = resp.json().get("rollupDataPoints") or []
    except ValueError:
        return None
    for dp in points:
        if not isinstance(dp, dict):
            continue
        raw = (dp.get("steps") or {}).get("countSum")
        if raw is not None:
            try:
                return int(raw)
            except (TypeError, ValueError):
                continue
    return None


async def _with_optional_timeout(
    coro: Awaitable[_T | None],
    metric_name: str,
) -> _T | None:
    import asyncio

    try:
        return await asyncio.wait_for(coro, timeout=OPTIONAL_METRIC_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        logger.warning("%s timed out after %.1fs", metric_name, OPTIONAL_METRIC_TIMEOUT_SECONDS)
        return None


async def fetch_biometrics(
    access_token: str,
    tz_name: str | None = None,
    target_date: date | None = None,
    client: httpx.AsyncClient | None = None,
) -> BiometricsResult:
    import asyncio

    today, tz = get_local_date(tz_name=tz_name, target_date=target_date)
    result = BiometricsResult(date_str=today.isoformat())

    http_cli = client if client is not None else http_client.get_shared_client()
    (
        (sleep_data, sleep_warning),
        (hrv_val, hrv_warning),
        rhr_val,
        skin_temp_val,
        resp_rate_val,
        spo2_val,
        steps_val,
    ) = await asyncio.gather(
        fetch_sleep(access_token, today, tz, http_cli),
        fetch_hrv(access_token, today, http_cli),
        _with_optional_timeout(fetch_resting_hr(access_token, today, http_cli), "resting_hr_bpm"),
        _with_optional_timeout(fetch_skin_temp(access_token, today, http_cli), "skin_temp_delta_c"),
        _with_optional_timeout(
            fetch_respiratory_rate(access_token, today, http_cli), "respiratory_rate"
        ),
        _with_optional_timeout(fetch_spo2(access_token, today, http_cli), "spo2_pct"),
        _with_optional_timeout(fetch_steps(access_token, today, http_cli), "steps"),
    )
    if sleep_data:
        result.bedtime = sleep_data.get("bedtime")
        result.wake_time = sleep_data.get("wake_time")
        result.hours_slept = sleep_data.get("hours_slept")
        result.sleep_deep_min = sleep_data.get("sleep_deep_min")
        result.sleep_rem_min = sleep_data.get("sleep_rem_min")
        result.sleep_awake_min = sleep_data.get("sleep_awake_min")
        result.sleep_efficiency_pct = sleep_data.get("sleep_efficiency_pct")
        result.sleep_autofilled = True
    elif sleep_warning:
        result.warnings.append(sleep_warning)

    if hrv_val is not None:
        result.hrv_ms = hrv_val
        result.hrv_autofilled = True
    elif hrv_warning:
        result.warnings.append(hrv_warning)

    result.resting_hr_bpm = rhr_val
    result.skin_temp_delta_c = skin_temp_val
    result.respiratory_rate = resp_rate_val
    result.spo2_pct = spo2_val
    result.steps = steps_val

    return result
