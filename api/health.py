from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Awaitable, TypeVar
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    import httpx

from api import http_client

logger = logging.getLogger(__name__)

HEALTH_API_BASE = "https://health.googleapis.com/v4"
HTTP_TIMEOUT_SECONDS = 15.0
OPTIONAL_METRIC_TIMEOUT_SECONDS = 2.0
EXTRA_METRIC_TIMEOUT_SECONDS = 8.0
EXTRA_METRIC_RETRY_DELAY_SECONDS = 0.25
SPLIT_SLEEP_LOOKBACK_HOUR = 18
MAX_SPLIT_SLEEP_GAP_SECONDS = 4 * 3600

SECONDARY_BIOMETRIC_KEYS: tuple[str, ...] = (
    "resting_hr_bpm",
    "sleep_deep_min",
    "sleep_rem_min",
    "sleep_awake_min",
    "sleep_efficiency_pct",
    "skin_temp_delta_c",
    "respiratory_rate",
    "spo2_pct",
    "steps",
    "sleep_light_min",
    "active_zone_minutes",
    "exercises",
    "hr_min_bpm",
    "hr_avg_bpm",
    "hr_max_bpm",
)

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
    sleep_light_min: int | None = None
    sleep_awake_min: int | None = None
    sleep_efficiency_pct: float | None = None
    skin_temp_delta_c: float | None = None
    respiratory_rate: float | None = None
    spo2_pct: float | None = None
    steps: int | None = None
    active_zone_minutes: int | None = None
    exercises: str | None = None
    hr_min_bpm: int | None = None
    hr_avg_bpm: int | None = None
    hr_max_bpm: int | None = None
    sleep_autofilled: bool = False
    hrv_autofilled: bool = False
    warnings: list[str] = field(default_factory=list)


@dataclass
class ExtraBiometricsResult:
    date_str: str
    metrics: dict[str, str] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)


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


def _parse_sleep_record(sleep_obj: dict[str, Any], tz: ZoneInfo) -> dict[str, Any]:
    interval = sleep_obj.get("interval") or {}
    summary = sleep_obj.get("summary") or {}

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
    relevant_stage_types = (
        ("DEEP", "REM", "LIGHT", "AWAKE") if need_awake_stages else ("DEEP", "REM", "LIGHT")
    )
    deep_sec = 0.0
    rem_sec = 0.0
    light_sec = 0.0
    awake_sec = 0.0
    has_deep = False
    has_rem = False
    has_light = False
    has_awake_stage = False
    for stage in sleep_obj.get("stages") or []:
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
        elif stage_type == "LIGHT":
            light_sec += dur
            has_light = True
        elif stage_type == "AWAKE":
            awake_sec += dur
            has_awake_stage = True

    sleep_deep_min: int | None = int(round(deep_sec / 60.0)) if has_deep else None
    sleep_rem_min: int | None = int(round(rem_sec / 60.0)) if has_rem else None
    sleep_light_min: int | None = int(round(light_sec / 60.0)) if has_light else None
    sleep_awake_min: int | None = None
    if summary.get("minutesAwake") is not None:
        try:
            sleep_awake_min = int(round(float(summary["minutesAwake"])))
        except (TypeError, ValueError):
            sleep_awake_min = None
    elif has_awake_stage:
        sleep_awake_min = int(round(awake_sec / 60.0))

    if (
        sleep_deep_min is None
        or sleep_rem_min is None
        or sleep_light_min is None
        or sleep_awake_min is None
    ):
        stages_summary = summary.get("stagesSummary")
        if isinstance(stages_summary, list):
            summary_mins: dict[str, int] = {}
            for item in stages_summary:
                if not isinstance(item, dict):
                    continue
                s_type = item.get("type")
                raw_mins = item.get("minutes")
                if not s_type or raw_mins is None:
                    continue
                key_type = s_type.upper() if isinstance(s_type, str) else str(s_type).upper()
                try:
                    summary_mins[key_type] = int(round(float(raw_mins)))
                except (TypeError, ValueError):
                    continue
            if sleep_deep_min is None and "DEEP" in summary_mins:
                sleep_deep_min = summary_mins["DEEP"]
            if sleep_rem_min is None and "REM" in summary_mins:
                sleep_rem_min = summary_mins["REM"]
            if sleep_light_min is None and "LIGHT" in summary_mins:
                sleep_light_min = summary_mins["LIGHT"]
            if sleep_awake_min is None and "AWAKE" in summary_mins:
                sleep_awake_min = summary_mins["AWAKE"]

    return {
        "bedtime": bedtime,
        "wake_time": wake_time,
        "hours_slept": hours_slept,
        "sleep_deep_min": sleep_deep_min,
        "sleep_rem_min": sleep_rem_min,
        "sleep_light_min": sleep_light_min,
        "sleep_awake_min": sleep_awake_min,
        "sleep_efficiency_pct": sleep_efficiency_pct,
    }


def _parse_iso_utc(iso_str: str) -> datetime | None:
    if not iso_str or not isinstance(iso_str, str):
        return None
    normalized = iso_str[:-1] + "+00:00" if iso_str.endswith("Z") else iso_str
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_local_dt(dt_utc: datetime, raw_offset: Any, tz: ZoneInfo) -> datetime:
    offset_sec = _parse_utc_offset_seconds(raw_offset)
    if offset_sec is not None:
        return dt_utc + timedelta(seconds=offset_sec)
    return dt_utc.astimezone(tz)


def _is_overnight_nap_candidate(
    c_start: datetime,
    c_end: datetime,
    *,
    is_preceding: bool,
    raw_offset: Any,
    tz: ZoneInfo,
) -> bool:
    if is_preceding:
        local_end = _to_local_dt(c_end, raw_offset, tz)
        return local_end.hour >= 20 or local_end.hour < 10
    local_start = _to_local_dt(c_start, raw_offset, tz)
    return local_start.hour < 9 or local_start.hour >= 20


def _select_overnight_sleep_records(
    all_sleeps: list[dict[str, Any]],
    target_day_str: str,
    tz: ZoneInfo,
    *,
    allow_missing_end_date: bool = False,
) -> list[dict[str, Any]]:
    main_sleeps: list[dict[str, Any]] = []
    for s in all_sleeps:
        metadata = s.get("metadata") or {}
        if metadata.get("mainSleep") is not True:
            continue
        interval = s.get("interval") or {}
        end_day = _interval_time_to_local_date(
            interval.get("endTime", ""),
            interval.get("endUtcOffset"),
            tz,
        )
        if end_day == target_day_str or (allow_missing_end_date and end_day is None):
            main_sleeps.append(s)

    if not main_sleeps:
        return []

    epoch_min = datetime.min.replace(tzinfo=timezone.utc)
    anchor = (
        main_sleeps[0]
        if len(main_sleeps) == 1
        else max(
            main_sleeps,
            key=lambda s: _parse_iso_utc((s.get("interval") or {}).get("endTime", ""))
            or epoch_min,
        )
    )

    if len(all_sleeps) == 1:
        return [anchor]

    anchor_interval = anchor.get("interval") or {}
    anchor_start = _parse_iso_utc(anchor_interval.get("startTime", ""))
    anchor_end = _parse_iso_utc(anchor_interval.get("endTime", ""))
    if anchor_start is None or anchor_end is None or anchor_end <= anchor_start:
        return [anchor]

    candidates: list[tuple[datetime, datetime, bool, Any, dict[str, Any]]] = []
    for s in all_sleeps:
        if s is anchor:
            continue
        metadata = s.get("metadata") or {}
        is_nap = metadata.get("nap") is True
        interval = s.get("interval") or {}
        if metadata.get("mainSleep") is True:
            end_day = _interval_time_to_local_date(
                interval.get("endTime", ""),
                interval.get("endUtcOffset"),
                tz,
            )
            if end_day == target_day_str:
                continue
        s_start = _parse_iso_utc(interval.get("startTime", ""))
        s_end = _parse_iso_utc(interval.get("endTime", ""))
        if s_start is None or s_end is None or s_end <= s_start:
            continue
        candidates.append((s_start, s_end, is_nap, interval.get("endUtcOffset"), s))

    cluster: list[tuple[datetime, datetime, dict[str, Any]]] = [
        (anchor_start, anchor_end, anchor)
    ]
    cluster_start = anchor_start
    cluster_end = anchor_end

    while candidates:
        best_idx = -1
        best_key: tuple[float, float] | None = None
        for idx, (c_start, c_end, is_nap, end_utc_offset, _c_rec) in enumerate(candidates):
            if not all(c_end <= seg_s or c_start >= seg_e for seg_s, seg_e, _ in cluster):
                continue
            gap_sec: float | None = None
            is_prec = False
            if c_end <= cluster_start:
                diff = (cluster_start - c_end).total_seconds()
                if 0.0 <= diff <= MAX_SPLIT_SLEEP_GAP_SECONDS:
                    gap_sec = diff
                    is_prec = True
            elif c_start >= cluster_end:
                diff = (c_start - cluster_end).total_seconds()
                if 0.0 <= diff <= MAX_SPLIT_SLEEP_GAP_SECONDS:
                    gap_sec = diff
            if gap_sec is None:
                continue
            if is_nap and not _is_overnight_nap_candidate(
                c_start,
                c_end,
                is_preceding=is_prec,
                raw_offset=end_utc_offset,
                tz=tz,
            ):
                continue
            dur_sec = (c_end - c_start).total_seconds()
            cand_key = (gap_sec, -dur_sec)
            if best_key is None or cand_key < best_key:
                best_key = cand_key
                best_idx = idx
        if best_idx < 0:
            break
        picked = candidates.pop(best_idx)
        cluster.append((picked[0], picked[1], picked[4]))
        if picked[0] < cluster_start:
            cluster_start = picked[0]
        if picked[1] > cluster_end:
            cluster_end = picked[1]

    cluster.sort(key=lambda item: item[0])
    return [rec for _, _, rec in cluster]


def _merge_sleep_records(records: list[dict[str, Any]], tz: ZoneInfo) -> dict[str, Any]:
    if len(records) == 1:
        return _parse_sleep_record(records[0], tz)

    parsed_list = [_parse_sleep_record(rec, tz) for rec in records]
    first_interval = records[0].get("interval") or {}
    last_interval = records[-1].get("interval") or {}

    bedtime = _parse_iso_to_local_hhmm(first_interval.get("startTime", ""), tz)
    if bedtime is None:
        bedtime = next((p["bedtime"] for p in parsed_list if p["bedtime"] is not None), None)

    wake_time = _parse_iso_to_local_hhmm(last_interval.get("endTime", ""), tz)
    if wake_time is None:
        wake_time = next(
            (p["wake_time"] for p in reversed(parsed_list) if p["wake_time"] is not None),
            None,
        )

    asleep_vals: list[float] = []
    period_vals: list[float] = []
    for rec in records:
        summary = rec.get("summary") or {}
        raw_asleep = summary.get("minutesAsleep")
        if raw_asleep is not None:
            try:
                asleep_vals.append(float(raw_asleep))
            except (TypeError, ValueError):
                pass
        raw_period = summary.get("minutesInSleepPeriod")
        if raw_period is not None:
            try:
                period_vals.append(float(raw_period))
            except (TypeError, ValueError):
                pass

    total_asleep_min: float | None = sum(asleep_vals) if asleep_vals else None
    hours_slept: float | None = (
        round(total_asleep_min / 60.0, 2) if total_asleep_min is not None else None
    )

    def _sum_optional_int(key: str) -> int | None:
        vals = [p[key] for p in parsed_list if p[key] is not None]
        return sum(vals) if vals else None

    sleep_deep_min = _sum_optional_int("sleep_deep_min")
    sleep_rem_min = _sum_optional_int("sleep_rem_min")
    sleep_light_min = _sum_optional_int("sleep_light_min")

    total_gap_min = 0.0
    for i in range(len(records) - 1):
        end_i = _parse_iso_utc((records[i].get("interval") or {}).get("endTime", ""))
        start_next = _parse_iso_utc((records[i + 1].get("interval") or {}).get("startTime", ""))
        if end_i is not None and start_next is not None and start_next > end_i:
            total_gap_min += (start_next - end_i).total_seconds() / 60.0

    awake_vals = [p["sleep_awake_min"] for p in parsed_list if p["sleep_awake_min"] is not None]
    sleep_awake_min: int | None = (
        int(round(sum(awake_vals) + total_gap_min))
        if (awake_vals or total_gap_min > 0.0)
        else None
    )

    earliest_start_utc = _parse_iso_utc(first_interval.get("startTime", ""))
    latest_end_utc = _parse_iso_utc(last_interval.get("endTime", ""))
    if (
        earliest_start_utc is not None
        and latest_end_utc is not None
        and latest_end_utc > earliest_start_utc
    ):
        span_min = (latest_end_utc - earliest_start_utc).total_seconds() / 60.0
    elif period_vals:
        span_min = sum(period_vals) + total_gap_min
    else:
        span_min = 0.0

    sleep_efficiency_pct: float | None = (
        round(total_asleep_min / span_min * 100.0, 1)
        if (total_asleep_min is not None and span_min > 0.0)
        else None
    )

    return {
        "bedtime": bedtime,
        "wake_time": wake_time,
        "hours_slept": hours_slept,
        "sleep_deep_min": sleep_deep_min,
        "sleep_rem_min": sleep_rem_min,
        "sleep_light_min": sleep_light_min,
        "sleep_awake_min": sleep_awake_min,
        "sleep_efficiency_pct": sleep_efficiency_pct,
    }


async def fetch_sleep(
    access_token: str,
    today: date,
    tz: ZoneInfo,
    client: httpx.AsyncClient,
) -> tuple[dict[str, Any] | None, str | None]:
    lookback_day = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)
    url = f"{HEALTH_API_BASE}/users/me/dataTypes/sleep/dataPoints"
    sleep_filter = (
        f'sleep.interval.civil_end_time >= "{lookback_day.isoformat()}T{SPLIT_SLEEP_LOOKBACK_HOUR:02d}:00:00" '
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

    all_sleeps: list[dict[str, Any]] = []
    page_token: str | None = None
    seen_tokens: set[str] = set()
    for page_idx in range(4):
        req_params: dict[str, Any] = dict(params)
        if page_token:
            req_params["pageToken"] = page_token
        try:
            resp = await client.get(
                url,
                headers=headers,
                params=req_params,
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            logger.warning("Sleep API request failed: %s", exc)
            if page_idx == 0:
                return (
                    None,
                    "Could not reach Google Health for sleep data. Please enter it manually.",
                )
            break

        if resp.status_code != 200:
            logger.warning("Sleep API returned status %s: %s", resp.status_code, resp.text[:2000])
            if page_idx == 0:
                return (
                    None,
                    f"Google Health sleep lookup failed (HTTP {resp.status_code}). Please enter it manually.",
                )
            break

        try:
            payload = resp.json()
        except ValueError:
            if page_idx == 0:
                return (
                    None,
                    "Received an invalid response for sleep data. Please enter it manually.",
                )
            break

        data_points = payload.get("dataPoints") or []
        for dp in data_points:
            if not isinstance(dp, dict):
                continue
            sleep_obj = dp.get("sleep") if isinstance(dp.get("sleep"), dict) else dp
            all_sleeps.append(sleep_obj)

        next_token = payload.get("nextPageToken")
        if not next_token or not isinstance(next_token, str) or next_token in seen_tokens:
            break
        seen_tokens.add(next_token)
        page_token = next_token

    selected = _select_overnight_sleep_records(
        all_sleeps,
        today.isoformat(),
        tz,
        allow_missing_end_date=True,
    )
    sleep_summaries = [
        "[%s..%s mainSleep=%s nap=%s asleep=%s]"
        % (
            (s.get("interval") or {}).get("startTime", ""),
            (s.get("interval") or {}).get("endTime", ""),
            (s.get("metadata") or {}).get("mainSleep"),
            (s.get("metadata") or {}).get("nap"),
            (s.get("summary") or {}).get("minutesAsleep"),
        )
        for s in all_sleeps
    ]
    logger.info(
        "Sleep fetch %s: fetched=%d selected=%d records=%s",
        today.isoformat(),
        len(all_sleeps),
        len(selected),
        " ".join(sleep_summaries),
    )
    if not selected:
        return None, "No main sleep record found for today yet. You can enter it manually."

    parsed = _merge_sleep_records(selected, tz)
    if (
        parsed["bedtime"] is None
        and parsed["wake_time"] is None
        and parsed["hours_slept"] is None
    ):
        return None, "Sleep record was incomplete. Please enter sleep values manually."

    return parsed, None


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


async def _fetch_daily_metric_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    data_type: str,
    filter_prefix: str,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[list[Any], bool]:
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
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        logger.warning("%s API request failed: %s", data_type, exc)
        return [], False
    if resp.status_code != 200:
        logger.warning("%s API returned status %s: %s", data_type, resp.status_code, resp.text[:500])
        return [], False
    try:
        points = resp.json().get("dataPoints")
    except ValueError:
        return [], False
    return (points if isinstance(points, list) else []), True


async def _fetch_daily_metric(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    data_type: str,
    filter_prefix: str,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> list[Any]:
    points, _ok = await _fetch_daily_metric_status(
        access_token, today, client, data_type, filter_prefix, timeout=timeout
    )
    return points


async def _fetch_daily_rollup_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    data_type: str,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[list[Any], bool]:
    tomorrow = today + timedelta(days=1)
    url = f"{HEALTH_API_BASE}/users/me/dataTypes/{data_type}/dataPoints:dailyRollUp"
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
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        logger.warning("%s dailyRollUp request failed: %s", data_type, exc)
        return [], False
    if resp.status_code != 200:
        logger.warning(
            "%s dailyRollUp returned status %s: %s", data_type, resp.status_code, resp.text[:500]
        )
        return [], False
    try:
        points = resp.json().get("rollupDataPoints")
    except ValueError:
        return [], False
    return (points if isinstance(points, list) else []), True


async def _run_with_retry(
    coro_factory: Any,
    metric_label: str,
    *,
    timeout: float,
    retries: int = 1,
) -> tuple[Any, bool]:
    import asyncio

    attempts = max(1, retries + 1)
    for attempt in range(attempts):
        try:
            val, ok = await asyncio.wait_for(coro_factory(), timeout=timeout)
            if ok:
                return val, True
        except asyncio.TimeoutError:
            logger.warning(
                "%s timed out after %.1fs (attempt %d/%d)",
                metric_label,
                timeout,
                attempt + 1,
                attempts,
            )
        if attempt + 1 < attempts and retries > 0 and EXTRA_METRIC_RETRY_DELAY_SECONDS > 0:
            await asyncio.sleep(EXTRA_METRIC_RETRY_DELAY_SECONDS)
    logger.warning("%s failed after %d attempt(s)", metric_label, attempts)
    return None, False


async def _fetch_resting_hr_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[int | None, bool]:
    points, ok = await _fetch_daily_metric_status(
        access_token,
        today,
        client,
        "daily-resting-heart-rate",
        "daily_resting_heart_rate",
        timeout=timeout,
    )
    if not ok:
        return None, False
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
                return int(round(float(raw))), True
            except (TypeError, ValueError):
                continue
    return None, True


async def fetch_resting_hr(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> int | None:
    val, _ok = await _fetch_resting_hr_status(access_token, today, client, timeout=timeout)
    return val


async def _fetch_skin_temp_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[float | None, bool]:
    points, ok = await _fetch_daily_metric_status(
        access_token,
        today,
        client,
        "daily-sleep-temperature-derivations",
        "daily_sleep_temperature_derivations",
        timeout=timeout,
    )
    if not ok:
        return None, False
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
                return round(float(nightly) - float(baseline), 2), True
            except (TypeError, ValueError):
                continue
    return None, True


async def fetch_skin_temp(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> float | None:
    val, _ok = await _fetch_skin_temp_status(access_token, today, client, timeout=timeout)
    return val


async def _fetch_respiratory_rate_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[float | None, bool]:
    points, ok = await _fetch_daily_metric_status(
        access_token,
        today,
        client,
        "daily-respiratory-rate",
        "daily_respiratory_rate",
        timeout=timeout,
    )
    if not ok:
        return None, False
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
                return round(float(raw), 1), True
            except (TypeError, ValueError):
                continue
    return None, True


async def fetch_respiratory_rate(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> float | None:
    val, _ok = await _fetch_respiratory_rate_status(access_token, today, client, timeout=timeout)
    return val


async def _fetch_spo2_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[float | None, bool]:
    points, ok = await _fetch_daily_metric_status(
        access_token,
        today,
        client,
        "daily-oxygen-saturation",
        "daily_oxygen_saturation",
        timeout=timeout,
    )
    if not ok:
        return None, False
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
                return round(float(raw), 1), True
            except (TypeError, ValueError):
                continue
    return None, True


async def fetch_spo2(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> float | None:
    val, _ok = await _fetch_spo2_status(access_token, today, client, timeout=timeout)
    return val


async def _fetch_steps_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[int | None, bool]:
    points, ok = await _fetch_daily_rollup_status(
        access_token, today, client, "steps", timeout=timeout
    )
    if not ok:
        return None, False
    for dp in points:
        if not isinstance(dp, dict):
            continue
        raw = (dp.get("steps") or {}).get("countSum")
        if raw is not None:
            try:
                return int(raw), True
            except (TypeError, ValueError):
                continue
    return None, True


async def fetch_steps(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> int | None:
    val, _ok = await _fetch_steps_status(access_token, today, client, timeout=timeout)
    return val


async def _fetch_active_zone_minutes_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[int | None, bool]:
    points, ok = await _fetch_daily_rollup_status(
        access_token, today, client, "active-zone-minutes", timeout=timeout
    )
    if not ok:
        return None, False
    for dp in points:
        if not isinstance(dp, dict):
            continue
        azm = dp.get("activeZoneMinutes")
        if not isinstance(azm, dict):
            continue
        total = 0
        found = False
        for field_name in (
            "sumInFatBurnHeartZone",
            "sumInCardioHeartZone",
            "sumInPeakHeartZone",
        ):
            raw = azm.get(field_name)
            if raw is None:
                continue
            try:
                total += int(round(float(raw)))
                found = True
            except (TypeError, ValueError):
                continue
        if found:
            return total, True
    return None, True


async def fetch_active_zone_minutes(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> int | None:
    val, _ok = await _fetch_active_zone_minutes_status(access_token, today, client, timeout=timeout)
    return val


async def _fetch_heart_rate_summary_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[tuple[int | None, int | None, int | None] | None, bool]:
    points, ok = await _fetch_daily_rollup_status(
        access_token, today, client, "heart-rate", timeout=timeout
    )
    if not ok:
        return None, False

    def _pos_bpm(raw: Any) -> int | None:
        if raw is None:
            return None
        try:
            val = int(round(float(raw)))
            return val if val > 0 else None
        except (TypeError, ValueError):
            return None

    for dp in points:
        if not isinstance(dp, dict):
            continue
        hr = dp.get("heartRate")
        if not isinstance(hr, dict):
            continue
        hr_min = _pos_bpm(hr.get("beatsPerMinuteMin"))
        hr_avg = _pos_bpm(hr.get("beatsPerMinuteAvg"))
        hr_max = _pos_bpm(hr.get("beatsPerMinuteMax"))
        if hr_min is not None or hr_avg is not None or hr_max is not None:
            return (hr_min, hr_avg, hr_max), True
    return None, True


async def fetch_heart_rate_summary(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[int | None, int | None, int | None]:
    val, _ok = await _fetch_heart_rate_summary_status(access_token, today, client, timeout=timeout)
    return val if val is not None else (None, None, None)


def _parse_exercise_duration_minutes(exercise_obj: dict[str, Any]) -> int | None:
    raw_dur = exercise_obj.get("activeDuration")
    if isinstance(raw_dur, str) and raw_dur.endswith("s"):
        try:
            return int(round(float(raw_dur[:-1]) / 60.0))
        except ValueError:
            pass
    interval = exercise_obj.get("interval") or {}
    st_raw = interval.get("startTime", "")
    et_raw = interval.get("endTime", "")
    if isinstance(st_raw, str) and isinstance(et_raw, str) and st_raw and et_raw:
        try:
            st_norm = st_raw[:-1] + "+00:00" if st_raw.endswith("Z") else st_raw
            et_norm = et_raw[:-1] + "+00:00" if et_raw.endswith("Z") else et_raw
            st_dt = datetime.fromisoformat(st_norm)
            et_dt = datetime.fromisoformat(et_norm)
            if (st_dt.tzinfo is None) == (et_dt.tzinfo is None) and et_dt > st_dt:
                return int(round((et_dt - st_dt).total_seconds() / 60.0))
        except ValueError:
            pass
    return None


def _format_exercises(exercise_objs: list[dict[str, Any]]) -> str | None:
    parsed: list[tuple[datetime, str]] = []
    for ex in exercise_objs:
        if not isinstance(ex, dict):
            continue
        display_name = ex.get("displayName")
        ex_type = ex.get("exerciseType")
        if isinstance(display_name, str) and display_name.strip():
            label = display_name.strip()
        elif isinstance(ex_type, str) and ex_type.strip():
            label = ex_type.strip().replace("_", " ").title()
        else:
            label = "Workout"
        mins = _parse_exercise_duration_minutes(ex)
        entry = f"{label} {mins}m" if mins and mins > 0 else label
        sort_key = _parse_iso_sort_key((ex.get("interval") or {}).get("startTime", ""))
        parsed.append((sort_key, entry))

    if not parsed:
        return None
    parsed.sort(key=lambda item: item[0])
    summary = ", ".join(entry for _key, entry in parsed)
    if len(summary) > 200:
        summary = summary[:199].rstrip() + "…"
    return summary


async def _fetch_exercises_status(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> tuple[str | None, bool]:
    tomorrow = today + timedelta(days=1)
    url = f"{HEALTH_API_BASE}/users/me/dataTypes/exercise/dataPoints"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }
    params = {
        "filter": (
            f'exercise.interval.civil_start_time >= "{today.isoformat()}T00:00:00" '
            f'AND exercise.interval.civil_start_time < "{tomorrow.isoformat()}T00:00:00"'
        ),
        "pageSize": 25,
    }
    import httpx

    try:
        resp = await client.get(
            url,
            headers=headers,
            params=params,
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        logger.warning("exercise API request failed: %s", exc)
        return None, False
    if resp.status_code != 200:
        logger.warning("exercise API returned status %s: %s", resp.status_code, resp.text[:500])
        return None, False
    try:
        points = resp.json().get("dataPoints")
    except ValueError:
        return None, False
    if not isinstance(points, list) or not points:
        return None, True

    exercises = [
        dp.get("exercise") if isinstance(dp.get("exercise"), dict) else dp
        for dp in points
        if isinstance(dp, dict)
    ]
    return _format_exercises(exercises), True


async def fetch_exercises(
    access_token: str,
    today: date,
    client: httpx.AsyncClient,
    *,
    timeout: float = OPTIONAL_METRIC_TIMEOUT_SECONDS,
) -> str | None:
    val, _ok = await _fetch_exercises_status(access_token, today, client, timeout=timeout)
    return val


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


def _apply_sleep_and_hrv(
    result: BiometricsResult,
    sleep_data: dict[str, Any] | None,
    sleep_warning: str | None,
    hrv_val: float | None,
    hrv_warning: str | None,
) -> None:
    if sleep_data:
        result.bedtime = sleep_data.get("bedtime")
        result.wake_time = sleep_data.get("wake_time")
        result.hours_slept = sleep_data.get("hours_slept")
        result.sleep_deep_min = sleep_data.get("sleep_deep_min")
        result.sleep_rem_min = sleep_data.get("sleep_rem_min")
        result.sleep_light_min = sleep_data.get("sleep_light_min")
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


async def fetch_core_biometrics(
    access_token: str,
    tz_name: str | None = None,
    target_date: date | None = None,
    client: httpx.AsyncClient | None = None,
) -> BiometricsResult:
    import asyncio

    today, tz = get_local_date(tz_name=tz_name, target_date=target_date)
    result = BiometricsResult(date_str=today.isoformat())
    http_cli = client if client is not None else http_client.get_shared_client()
    (sleep_data, sleep_warning), (hrv_val, hrv_warning) = await asyncio.gather(
        fetch_sleep(access_token, today, tz, http_cli),
        fetch_hrv(access_token, today, http_cli),
    )
    _apply_sleep_and_hrv(result, sleep_data, sleep_warning, hrv_val, hrv_warning)
    return result


async def fetch_extra_biometrics(
    access_token: str,
    tz_name: str | None = None,
    target_date: date | None = None,
    client: httpx.AsyncClient | None = None,
    *,
    timeout: float | None = None,
    retries: int = 1,
) -> ExtraBiometricsResult:
    import asyncio

    eff_timeout = EXTRA_METRIC_TIMEOUT_SECONDS if timeout is None else timeout
    today, _tz = get_local_date(tz_name=tz_name, target_date=target_date)
    http_cli = client if client is not None else http_client.get_shared_client()

    (
        (rhr_val, rhr_ok),
        (skin_val, skin_ok),
        (resp_val, resp_ok),
        (spo2_val, spo2_ok),
        (steps_val, steps_ok),
        (azm_val, azm_ok),
        (hr_val, hr_ok),
        (ex_val, ex_ok),
    ) = await asyncio.gather(
        _run_with_retry(
            lambda: _fetch_resting_hr_status(access_token, today, http_cli, timeout=eff_timeout),
            "Resting HR",
            timeout=eff_timeout,
            retries=retries,
        ),
        _run_with_retry(
            lambda: _fetch_skin_temp_status(access_token, today, http_cli, timeout=eff_timeout),
            "Skin Temp",
            timeout=eff_timeout,
            retries=retries,
        ),
        _run_with_retry(
            lambda: _fetch_respiratory_rate_status(
                access_token, today, http_cli, timeout=eff_timeout
            ),
            "Respiratory Rate",
            timeout=eff_timeout,
            retries=retries,
        ),
        _run_with_retry(
            lambda: _fetch_spo2_status(access_token, today, http_cli, timeout=eff_timeout),
            "SpO2",
            timeout=eff_timeout,
            retries=retries,
        ),
        _run_with_retry(
            lambda: _fetch_steps_status(access_token, today, http_cli, timeout=eff_timeout),
            "Steps",
            timeout=eff_timeout,
            retries=retries,
        ),
        _run_with_retry(
            lambda: _fetch_active_zone_minutes_status(
                access_token, today, http_cli, timeout=eff_timeout
            ),
            "Active Zone Minutes",
            timeout=eff_timeout,
            retries=retries,
        ),
        _run_with_retry(
            lambda: _fetch_heart_rate_summary_status(
                access_token, today, http_cli, timeout=eff_timeout
            ),
            "Heart Rate",
            timeout=eff_timeout,
            retries=retries,
        ),
        _run_with_retry(
            lambda: _fetch_exercises_status(access_token, today, http_cli, timeout=eff_timeout),
            "Exercises",
            timeout=eff_timeout,
            retries=retries,
        ),
    )

    metrics: dict[str, str] = {}
    failed: list[str] = []

    if not rhr_ok:
        failed.append("Resting HR")
    elif rhr_val is not None:
        metrics["resting_hr_bpm"] = str(rhr_val)

    if not skin_ok:
        failed.append("Skin Temp")
    elif skin_val is not None:
        metrics["skin_temp_delta_c"] = f"{skin_val:.2f}"

    if not resp_ok:
        failed.append("Respiratory Rate")
    elif resp_val is not None:
        metrics["respiratory_rate"] = f"{resp_val:.1f}"

    if not spo2_ok:
        failed.append("SpO2")
    elif spo2_val is not None:
        metrics["spo2_pct"] = f"{spo2_val:.1f}"

    if not steps_ok:
        failed.append("Steps")
    elif steps_val is not None:
        metrics["steps"] = str(steps_val)

    if not azm_ok:
        failed.append("Active Zone Minutes")
    elif azm_val is not None:
        metrics["active_zone_minutes"] = str(azm_val)

    if not hr_ok:
        failed.append("Heart Rate")
    elif hr_val is not None:
        hr_min, hr_avg, hr_max = hr_val
        if hr_min is not None:
            metrics["hr_min_bpm"] = str(hr_min)
        if hr_avg is not None:
            metrics["hr_avg_bpm"] = str(hr_avg)
        if hr_max is not None:
            metrics["hr_max_bpm"] = str(hr_max)

    if not ex_ok:
        failed.append("Exercises")
    elif ex_val is not None:
        metrics["exercises"] = ex_val

    return ExtraBiometricsResult(
        date_str=today.isoformat(),
        metrics=metrics,
        failed=failed,
    )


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
        azm_val,
        hr_summary,
        exercises_val,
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
        _with_optional_timeout(
            fetch_active_zone_minutes(access_token, today, http_cli), "active_zone_minutes"
        ),
        _with_optional_timeout(
            fetch_heart_rate_summary(access_token, today, http_cli), "heart_rate_summary"
        ),
        _with_optional_timeout(fetch_exercises(access_token, today, http_cli), "exercises"),
    )
    _apply_sleep_and_hrv(result, sleep_data, sleep_warning, hrv_val, hrv_warning)

    result.resting_hr_bpm = rhr_val
    result.skin_temp_delta_c = skin_temp_val
    result.respiratory_rate = resp_rate_val
    result.spo2_pct = spo2_val
    result.steps = steps_val
    result.active_zone_minutes = azm_val
    if hr_summary is not None:
        result.hr_min_bpm, result.hr_avg_bpm, result.hr_max_bpm = hr_summary
    result.exercises = exercises_val

    return result


_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def _parse_google_date(raw: Any) -> str | None:
    if isinstance(raw, str):
        text = raw.strip()[:10]
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return None
    if isinstance(raw, dict):
        try:
            y = int(raw["year"])
            m = int(raw["month"])
            d = int(raw["day"])
            return date(y, m, d).isoformat()
        except (KeyError, TypeError, ValueError):
            return None
    return None


def _parse_utc_offset_seconds(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(round(raw))
    if isinstance(raw, str):
        text = raw.strip()
        if text.endswith("s"):
            text = text[:-1]
        try:
            return int(round(float(text)))
        except ValueError:
            return None
    return None


def _interval_time_to_local_date(
    iso_str: str,
    raw_offset: Any,
    fallback_tz: ZoneInfo,
) -> str | None:
    from datetime import timezone

    if not iso_str or not isinstance(iso_str, str):
        return None
    normalized = iso_str[:-1] + "+00:00" if iso_str.endswith("Z") else iso_str
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        offset_sec = _parse_utc_offset_seconds(raw_offset)
        if offset_sec is not None:
            return (dt.astimezone(timezone.utc) + timedelta(seconds=offset_sec)).date().isoformat()
        return dt.astimezone(fallback_tz).date().isoformat()
    return dt.date().isoformat()


def _build_date_chunks(dates: list[date], max_span_days: int) -> list[tuple[date, date]]:
    """Cluster dates into closed-open [start, end) spans each at most max_span_days wide."""
    if not dates:
        return []
    span = max(1, max_span_days)
    ordered = sorted(set(dates))
    chunks: list[tuple[date, date]] = []
    chunk_start = ordered[0]
    chunk_end = chunk_start + timedelta(days=1)
    for d in ordered[1:]:
        candidate_end = d + timedelta(days=1)
        if (candidate_end - chunk_start).days <= span:
            chunk_end = candidate_end
        else:
            chunks.append((chunk_start, chunk_end))
            chunk_start = d
            chunk_end = candidate_end
    chunks.append((chunk_start, chunk_end))
    return chunks


def _civil_midnight(d: date) -> dict[str, Any]:
    return {
        "date": {"year": d.year, "month": d.month, "day": d.day},
        "time": {"hours": 0, "minutes": 0, "seconds": 0, "nanos": 0},
    }


async def fetch_secondary_biometrics_for_dates(
    access_token: str,
    dates: list[date],
    *,
    needed_keys: set[str] | None = None,
    tz_name: str | None = None,
    client: httpx.AsyncClient | None = None,
    timeout: float = 30.0,
    max_retries: int = 3,
    retry_base_delay: float = 0.5,
) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Fetch historical secondary biometrics (O:AC) in chunked date ranges with pagination and backoff."""
    import asyncio
    import httpx

    active_keys = (
        set(SECONDARY_BIOMETRIC_KEYS)
        if needed_keys is None
        else (set(needed_keys) & set(SECONDARY_BIOMETRIC_KEYS))
    )
    if not dates or not active_keys:
        return {}, []

    _today, tz = get_local_date(tz_name=tz_name)
    target_strs = {d.isoformat() for d in dates}
    by_date: dict[str, dict[str, str]] = {}
    warnings: list[str] = []
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }

    def _store(day_str: str | None, key: str, value: str) -> None:
        if not day_str or day_str not in target_strs or key not in active_keys or value == "":
            return
        by_date.setdefault(day_str, {})[key] = value

    http_cli = client if client is not None else http_client.get_shared_client()

    async def _request_with_backoff(
        method: str,
        url: str,
        label: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        attempts = max(1, max_retries + 1)
        last_err = ""
        for attempt in range(attempts):
            retry_delay: float | None = None
            try:
                resp = await http_cli.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    timeout=timeout,
                )
            except httpx.HTTPError as exc:
                last_err = f"{label} request failed: {exc}"
                if attempt + 1 < attempts:
                    retry_delay = retry_base_delay * (2**attempt)
            else:
                if resp.status_code == 200:
                    try:
                        payload = resp.json()
                    except ValueError:
                        return None, f"{label} returned invalid JSON."
                    return (payload if isinstance(payload, dict) else {}), None
                last_err = f"{label} returned HTTP {resp.status_code}"
                if resp.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
                    raw_retry = resp.headers.get("Retry-After", "").strip()
                    try:
                        retry_delay = min(30.0, max(0.0, float(raw_retry)))
                    except ValueError:
                        retry_delay = retry_base_delay * (2**attempt)
                else:
                    return None, last_err

            if retry_delay is not None and retry_delay > 0:
                await asyncio.sleep(retry_delay)
        return None, last_err or f"{label} failed after {attempts} attempts."

    async def _fetch_paginated_list(
        data_type: str,
        filter_expr: str,
        page_size: int,
        label: str,
    ) -> list[dict[str, Any]]:
        url = f"{HEALTH_API_BASE}/users/me/dataTypes/{data_type}/dataPoints"
        collected: list[dict[str, Any]] = []
        page_token: str | None = None
        seen_tokens: set[str] = set()
        while True:
            params: dict[str, Any] = {"filter": filter_expr, "pageSize": page_size}
            if page_token:
                params["pageToken"] = page_token
            payload, err = await _request_with_backoff("GET", url, label, params=params)
            if err or payload is None:
                warnings.append(err or f"{label} lookup failed.")
                break
            points = payload.get("dataPoints")
            if isinstance(points, list):
                collected.extend(dp for dp in points if isinstance(dp, dict))
            next_token = payload.get("nextPageToken")
            if not next_token or not isinstance(next_token, str) or next_token in seen_tokens:
                break
            seen_tokens.add(next_token)
            page_token = next_token
        return collected

    async def _fetch_paginated_daily_rollup(
        data_type: str,
        chunk_start: date,
        chunk_end: date,
        page_size: int,
        label: str,
    ) -> list[dict[str, Any]]:
        url = f"{HEALTH_API_BASE}/users/me/dataTypes/{data_type}/dataPoints:dailyRollUp"
        collected: list[dict[str, Any]] = []
        page_token: str | None = None
        seen_tokens: set[str] = set()
        while True:
            body: dict[str, Any] = {
                "range": {
                    "start": _civil_midnight(chunk_start),
                    "end": _civil_midnight(chunk_end),
                },
                "windowSizeDays": 1,
                "pageSize": page_size,
            }
            if page_token:
                body["pageToken"] = page_token
            payload, err = await _request_with_backoff("POST", url, label, json_body=body)
            if err or payload is None:
                warnings.append(err or f"{label} dailyRollUp failed.")
                break
            points = payload.get("rollupDataPoints")
            if isinstance(points, list):
                collected.extend(dp for dp in points if isinstance(dp, dict))
            next_token = payload.get("nextPageToken")
            if not next_token or not isinstance(next_token, str) or next_token in seen_tokens:
                break
            seen_tokens.add(next_token)
            page_token = next_token
        return collected

    chunks_90 = _build_date_chunks(dates, 90)
    sleep_keys = {
        "sleep_deep_min",
        "sleep_rem_min",
        "sleep_light_min",
        "sleep_awake_min",
        "sleep_efficiency_pct",
    }
    if active_keys & sleep_keys:
        chunks_sleep = _build_date_chunks(dates, 89)
        all_sleeps: list[dict[str, Any]] = []
        seen_sleep_keys: set[tuple[str, str, str, bool]] = set()
        for c_start, c_end in chunks_sleep:
            lookback_start = c_start - timedelta(days=1)
            filt = (
                f'sleep.interval.civil_end_time >= "{lookback_start.isoformat()}T{SPLIT_SLEEP_LOOKBACK_HOUR:02d}:00:00" '
                f'AND sleep.interval.civil_end_time < "{c_end.isoformat()}T00:00:00"'
            )
            pts = await _fetch_paginated_list("sleep", filt, 25, f"sleep [{c_start}..{c_end})")
            for dp in pts:
                s_obj = dp.get("sleep") if isinstance(dp.get("sleep"), dict) else dp
                interval = s_obj.get("interval") or {}
                metadata = s_obj.get("metadata") or {}
                dedup_key = (
                    str(dp.get("name") or ""),
                    str(interval.get("startTime") or ""),
                    str(interval.get("endTime") or ""),
                    bool(metadata.get("mainSleep")),
                )
                if dedup_key in seen_sleep_keys:
                    continue
                seen_sleep_keys.add(dedup_key)
                all_sleeps.append(s_obj)

        for day_str in sorted(target_strs):
            selected = _select_overnight_sleep_records(all_sleeps, day_str, tz)
            if not selected:
                continue
            parsed = _merge_sleep_records(selected, tz)
            for int_key in ("sleep_deep_min", "sleep_rem_min", "sleep_light_min", "sleep_awake_min"):
                if parsed[int_key] is not None:
                    _store(day_str, int_key, str(parsed[int_key]))
            if parsed["sleep_efficiency_pct"] is not None:
                _store(day_str, "sleep_efficiency_pct", f"{parsed['sleep_efficiency_pct']:.1f}")

    if "resting_hr_bpm" in active_keys:
        for c_start, c_end in chunks_90:
            filt = (
                f'daily_resting_heart_rate.date >= "{c_start.isoformat()}" '
                f'AND daily_resting_heart_rate.date < "{c_end.isoformat()}"'
            )
            pts = await _fetch_paginated_list(
                "daily-resting-heart-rate",
                filt,
                1000,
                f"daily-resting-heart-rate [{c_start}..{c_end})",
            )
            for dp in pts:
                obj = (
                    dp.get("dailyRestingHeartRate")
                    if isinstance(dp.get("dailyRestingHeartRate"), dict)
                    else dp
                )
                day_str = _parse_google_date(obj.get("date") or dp.get("date"))
                raw = obj.get("beatsPerMinute")
                if day_str and raw is not None:
                    try:
                        _store(day_str, "resting_hr_bpm", str(int(round(float(raw)))))
                    except (TypeError, ValueError):
                        continue

    if "skin_temp_delta_c" in active_keys:
        for c_start, c_end in chunks_90:
            filt = (
                f'daily_sleep_temperature_derivations.date >= "{c_start.isoformat()}" '
                f'AND daily_sleep_temperature_derivations.date < "{c_end.isoformat()}"'
            )
            pts = await _fetch_paginated_list(
                "daily-sleep-temperature-derivations",
                filt,
                1000,
                f"daily-sleep-temperature-derivations [{c_start}..{c_end})",
            )
            for dp in pts:
                obj = (
                    dp.get("dailySleepTemperatureDerivations")
                    if isinstance(dp.get("dailySleepTemperatureDerivations"), dict)
                    else dp
                )
                day_str = _parse_google_date(obj.get("date") or dp.get("date"))
                nightly = obj.get("nightlyTemperatureCelsius")
                baseline = obj.get("baselineTemperatureCelsius")
                if day_str and nightly is not None and baseline is not None:
                    try:
                        delta = round(float(nightly) - float(baseline), 2)
                        _store(day_str, "skin_temp_delta_c", f"{delta:.2f}")
                    except (TypeError, ValueError):
                        continue

    if "respiratory_rate" in active_keys:
        for c_start, c_end in chunks_90:
            filt = (
                f'daily_respiratory_rate.date >= "{c_start.isoformat()}" '
                f'AND daily_respiratory_rate.date < "{c_end.isoformat()}"'
            )
            pts = await _fetch_paginated_list(
                "daily-respiratory-rate",
                filt,
                1000,
                f"daily-respiratory-rate [{c_start}..{c_end})",
            )
            for dp in pts:
                obj = (
                    dp.get("dailyRespiratoryRate")
                    if isinstance(dp.get("dailyRespiratoryRate"), dict)
                    else dp
                )
                day_str = _parse_google_date(obj.get("date") or dp.get("date"))
                raw = obj.get("breathsPerMinute")
                if day_str and raw is not None:
                    try:
                        _store(day_str, "respiratory_rate", f"{round(float(raw), 1):.1f}")
                    except (TypeError, ValueError):
                        continue

    if "spo2_pct" in active_keys:
        for c_start, c_end in chunks_90:
            filt = (
                f'daily_oxygen_saturation.date >= "{c_start.isoformat()}" '
                f'AND daily_oxygen_saturation.date < "{c_end.isoformat()}"'
            )
            pts = await _fetch_paginated_list(
                "daily-oxygen-saturation",
                filt,
                1000,
                f"daily-oxygen-saturation [{c_start}..{c_end})",
            )
            for dp in pts:
                obj = (
                    dp.get("dailyOxygenSaturation")
                    if isinstance(dp.get("dailyOxygenSaturation"), dict)
                    else dp
                )
                day_str = _parse_google_date(obj.get("date") or dp.get("date"))
                raw = obj.get("averagePercentage")
                if day_str and raw is not None:
                    try:
                        _store(day_str, "spo2_pct", f"{round(float(raw), 1):.1f}")
                    except (TypeError, ValueError):
                        continue

    if "steps" in active_keys:
        for c_start, c_end in chunks_90:
            pts = await _fetch_paginated_daily_rollup(
                "steps", c_start, c_end, 90, f"steps [{c_start}..{c_end})"
            )
            for dp in pts:
                day_str = _parse_google_date((dp.get("civilStartTime") or {}).get("date"))
                raw = (dp.get("steps") or {}).get("countSum")
                if day_str and raw is not None:
                    try:
                        _store(day_str, "steps", str(int(raw)))
                    except (TypeError, ValueError):
                        continue

    if "active_zone_minutes" in active_keys:
        for c_start, c_end in chunks_90:
            pts = await _fetch_paginated_daily_rollup(
                "active-zone-minutes",
                c_start,
                c_end,
                90,
                f"active-zone-minutes [{c_start}..{c_end})",
            )
            for dp in pts:
                day_str = _parse_google_date((dp.get("civilStartTime") or {}).get("date"))
                azm = dp.get("activeZoneMinutes")
                if not day_str or not isinstance(azm, dict):
                    continue
                total = 0
                found = False
                for field_name in (
                    "sumInFatBurnHeartZone",
                    "sumInCardioHeartZone",
                    "sumInPeakHeartZone",
                ):
                    raw = azm.get(field_name)
                    if raw is None:
                        continue
                    try:
                        total += int(round(float(raw)))
                        found = True
                    except (TypeError, ValueError):
                        continue
                if found:
                    _store(day_str, "active_zone_minutes", str(total))

    if active_keys & {"hr_min_bpm", "hr_avg_bpm", "hr_max_bpm"}:
        # Google Health API enforces a strict 14-day max range and pageSize=14 for heart-rate.
        def _pos_bpm(raw: Any) -> int | None:
            if raw is None:
                return None
            try:
                val = int(round(float(raw)))
                return val if val > 0 else None
            except (TypeError, ValueError):
                return None

        for c_start, c_end in _build_date_chunks(dates, 14):
            pts = await _fetch_paginated_daily_rollup(
                "heart-rate",
                c_start,
                c_end,
                14,
                f"heart-rate [{c_start}..{c_end})",
            )
            for dp in pts:
                day_str = _parse_google_date((dp.get("civilStartTime") or {}).get("date"))
                hr = dp.get("heartRate")
                if not day_str or not isinstance(hr, dict):
                    continue
                hr_min = _pos_bpm(hr.get("beatsPerMinuteMin"))
                hr_avg = _pos_bpm(hr.get("beatsPerMinuteAvg"))
                hr_max = _pos_bpm(hr.get("beatsPerMinuteMax"))
                if hr_min is not None:
                    _store(day_str, "hr_min_bpm", str(hr_min))
                if hr_avg is not None:
                    _store(day_str, "hr_avg_bpm", str(hr_avg))
                if hr_max is not None:
                    _store(day_str, "hr_max_bpm", str(hr_max))

    if "exercises" in active_keys:
        ex_by_date: dict[str, list[dict[str, Any]]] = {}
        for c_start, c_end in chunks_90:
            filt = (
                f'exercise.interval.civil_start_time >= "{c_start.isoformat()}T00:00:00" '
                f'AND exercise.interval.civil_start_time < "{c_end.isoformat()}T00:00:00"'
            )
            pts = await _fetch_paginated_list(
                "exercise", filt, 25, f"exercise [{c_start}..{c_end})"
            )
            for dp in pts:
                ex = dp.get("exercise") if isinstance(dp.get("exercise"), dict) else dp
                interval = ex.get("interval") or {}
                day_str = _interval_time_to_local_date(
                    interval.get("startTime", ""),
                    interval.get("startUtcOffset"),
                    tz,
                )
                if day_str in target_strs:
                    ex_by_date.setdefault(day_str, []).append(ex)

        for day_str, ex_list in ex_by_date.items():
            formatted = _format_exercises(ex_list)
            if formatted:
                _store(day_str, "exercises", formatted)

    return by_date, warnings
