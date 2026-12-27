from __future__ import annotations

import html
import logging
import math
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import httpx

from api import http_client

logger = logging.getLogger(__name__)

HTTP_TIMEOUT_SECONDS = 45.0

HEADER_TO_KEY: dict[str, str] = {
    "date": "date",
    "to bed (last night)": "bedtime",
    "bedtime": "bedtime",
    "out of bed": "wake_time",
    "wake time": "wake_time",
    "sleep hrs": "hours_slept",
    "hours slept": "hours_slept",
    "hrv": "hrv_ms",
    "hrv (ms)": "hrv_ms",
    "anxiety": "anxiety",
    "sensitivity": "sensitivity",
    "outlook": "outlook",
    "mental speed or decisiveness": "mental_speed",
    "mental speed": "mental_speed",
    "symptoms": "symptoms",
    "medication change today": "medication_change",
    "notes": "notes",
    "reflection notes": "notes",
    "resting hr (bpm)": "resting_hr_bpm",
    "sleep deep (min)": "sleep_deep_min",
    "sleep rem (min)": "sleep_rem_min",
    "sleep awake (min)": "sleep_awake_min",
    "sleep efficiency (%)": "sleep_efficiency_pct",
    "skin temp delta (°c)": "skin_temp_delta_c",
    "respiratory rate": "respiratory_rate",
    "spo2 (%)": "spo2_pct",
    "steps": "steps",
    "sleep light (min)": "sleep_light_min",
    "active zone minutes": "active_zone_minutes",
    "exercises": "exercises",
    "hr min (bpm)": "hr_min_bpm",
    "hr avg (bpm)": "hr_avg_bpm",
    "hr max (bpm)": "hr_max_bpm",
}

METRIC_DEFS: list[tuple[str, str, str, int]] = [
    ("hours_slept", "Sleep Hrs", "h", 2),
    ("sleep_efficiency_pct", "Sleep Efficiency", "%", 1),
    ("sleep_deep_min", "Deep Sleep", "min", 0),
    ("sleep_rem_min", "REM Sleep", "min", 0),
    ("sleep_light_min", "Light Sleep", "min", 0),
    ("sleep_awake_min", "Awake Time", "min", 0),
    ("hrv_ms", "HRV", "ms", 1),
    ("resting_hr_bpm", "Resting HR", "bpm", 1),
    ("hr_min_bpm", "HR Min", "bpm", 0),
    ("hr_avg_bpm", "HR Avg", "bpm", 0),
    ("hr_max_bpm", "HR Max", "bpm", 0),
    ("skin_temp_delta_c", "Skin Temp Δ", "°C", 2),
    ("respiratory_rate", "Respiratory Rate", "br/m", 1),
    ("spo2_pct", "SpO2", "%", 1),
    ("steps", "Steps", "", 0),
    ("active_zone_minutes", "Active Zone Min", "min", 0),
    ("anxiety", "Anxiety (0–5)", "", 2),
    ("sensitivity", "Sensitivity (0–5)", "", 2),
    ("outlook", "Outlook (0–10)", "", 2),
    ("mental_speed", "Mental Speed (0–10)", "", 2),
]

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-4-neon",
    "anthropic": "claude-sonnet-4-6",
    "openai": "gpt-5-mini",
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


@dataclass
class MetricStat:
    key: str
    label: str
    avg_7d: float | None
    avg_30d: float | None
    delta: float | None
    min_30d: float | None
    max_30d: float | None
    count_7d: int
    count_30d: int
    unit: str
    decimals: int
    sparkline_svg: str = ""


@dataclass
class TrendStats:
    as_of_date: str
    entries_7d: int
    entries_30d: int
    metrics: list[MetricStat] = field(default_factory=list)
    avg_bedtime_7d: str | None = None
    avg_bedtime_30d: str | None = None
    avg_wake_7d: str | None = None
    avg_wake_30d: str | None = None
    symptoms_7d: list[tuple[str, int]] = field(default_factory=list)
    symptoms_30d: list[tuple[str, int]] = field(default_factory=list)
    med_changes: list[dict[str, str]] = field(default_factory=list)
    exercises_30d: list[dict[str, str]] = field(default_factory=list)
    notable_days: list[str] = field(default_factory=list)
    entries_30d_rows: list[dict[str, str]] = field(default_factory=list, repr=False, compare=False)

    def to_snapshot_dict(self) -> dict[str, Any]:
        return {
            "as_of_date": self.as_of_date,
            "entries_7d": self.entries_7d,
            "entries_30d": self.entries_30d,
            "avg_bedtime_7d": self.avg_bedtime_7d,
            "avg_bedtime_30d": self.avg_bedtime_30d,
            "avg_wake_7d": self.avg_wake_7d,
            "avg_wake_30d": self.avg_wake_30d,
            "metrics": {
                m.key: {
                    "avg_7d": m.avg_7d,
                    "avg_30d": m.avg_30d,
                    "delta": m.delta,
                }
                for m in self.metrics
                if m.count_30d > 0
            },
            "symptoms_7d": dict(self.symptoms_7d),
            "symptoms_30d": dict(self.symptoms_30d),
            "med_changes": self.med_changes,
            "exercises_30d": self.exercises_30d,
        }


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    error: str | None = None


def parse_sheet_rows(
    raw_rows: list[list[Any]],
    min_date: str | None = None,
    max_date: str | None = None,
) -> list[dict[str, str]]:
    if not raw_rows or len(raw_rows) < 2:
        return []
    headers = [str(h).strip().lower() for h in raw_rows[0]]
    key_map: list[str | None] = [HEADER_TO_KEY.get(h) for h in headers]

    date_idx: int | None = None
    mapped_cols: list[tuple[int, str]] = []
    for idx, key in enumerate(key_map):
        if key is None:
            continue
        mapped_cols.append((idx, key))
        if key == "date":
            date_idx = idx
    if date_idx is None:
        return []

    by_date: dict[str, dict[str, str]] = {}
    date_match = _DATE_RE.match
    for row in raw_rows[1:]:
        row_len = len(row)
        if date_idx >= row_len:
            continue
        raw_date = row[date_idx]
        date_str = raw_date.strip() if isinstance(raw_date, str) else str(raw_date).strip()
        if len(date_str) != 10:
            continue
        if min_date is not None and date_str < min_date:
            continue
        if max_date is not None and date_str > max_date:
            continue
        if not date_match(date_str):
            continue

        entry: dict[str, str] = {}
        for idx, key in mapped_cols:
            if idx >= row_len:
                continue
            val = row[idx]
            entry[key] = val.strip() if isinstance(val, str) else str(val).strip()
        entry["date"] = date_str
        by_date[date_str] = entry

    return [by_date[d] for d in sorted(by_date)]


def _to_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    text = raw.strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _average_hhmm(values: list[str]) -> str | None:
    angles: list[float] = []
    for raw in values:
        m = _TIME_RE.match(raw.strip())
        if not m:
            continue
        hh, mm = int(m.group(1)), int(m.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            minutes = hh * 60 + mm
            angles.append(2.0 * math.pi * minutes / 1440.0)
    if not angles:
        return None
    avg_sin = sum(math.sin(a) for a in angles) / len(angles)
    avg_cos = sum(math.cos(a) for a in angles) / len(angles)
    avg_angle = math.atan2(avg_sin, avg_cos)
    if avg_angle < 0:
        avg_angle += 2.0 * math.pi
    total_minutes = int(round(avg_angle * 1440.0 / (2.0 * math.pi))) % 1440
    return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def _extract_symptoms(entries: list[dict[str, str]]) -> list[tuple[str, int]]:
    counter: Counter[str] = Counter()
    for e in entries:
        raw = e.get("symptoms", "")
        if not raw:
            continue
        for part in raw.split(","):
            name = part.strip()
            if name and name != "—":
                counter[name] += 1
    return counter.most_common()


def build_sparkline_svg(
    series: list[tuple[date, float]],
    start_date: date,
    end_date: date,
    med_dates: set[date],
    label: str,
    width: int = 128,
    height: int = 30,
) -> str:
    if not series:
        return ""

    pad_x = 4.0
    pad_y = 4.0
    usable_w = max(1.0, width - 2 * pad_x)
    usable_h = max(1.0, height - 2 * pad_y)
    span_days = max(1, (end_date - start_date).days)

    def _x(d: date) -> float:
        ratio = max(0.0, min(1.0, (d - start_date).days / span_days))
        return round(pad_x + ratio * usable_w, 1)

    vals = [v for _, v in series]
    min_v, max_v = min(vals), max(vals)
    val_span = max_v - min_v

    def _y(v: float) -> float:
        if val_span <= 0:
            return round(pad_y + usable_h / 2.0, 1)
        ratio = (v - min_v) / val_span
        return round(pad_y + (1.0 - ratio) * usable_h, 1)

    points = [(_x(d), _y(v), d, v) for d, v in sorted(series, key=lambda item: item[0])]
    in_window_meds = sorted(md for md in med_dates if start_date <= md <= end_date)
    latest_x, latest_y, latest_d, latest_v = points[-1]

    title_parts = [
        f"{label} 30-day trend: range {min_v:g}–{max_v:g}, latest {latest_v:g} ({latest_d.isoformat()})"
    ]
    if in_window_meds:
        title_parts.append(
            "Medication change: " + ", ".join(md.isoformat() for md in in_window_meds)
        )
    escaped_label = html.escape(label)
    escaped_title = html.escape("; ".join(title_parts))

    parts: list[str] = [
        f'<svg class="sparkline" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{escaped_label} 30-day trend">',
        f"<title>{escaped_title}</title>",
    ]

    if in_window_meds:
        med_path = "".join(f"M{_x(md)} 1V{height - 1}" for md in in_window_meds)
        parts.append(
            f'<path d="{med_path}" fill="none" stroke="#b36b00" '
            f'stroke-width="1.25" stroke-dasharray="2,2"/>'
        )

    if len(points) >= 2:
        poly = " ".join(f"{x},{y}" for x, y, _, _ in points)
        parts.append(
            f'<polyline points="{poly}" fill="none" stroke="var(--primary)" '
            f'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/>'
        )

    parts.append(
        f'<circle cx="{latest_x}" cy="{latest_y}" r="2.8" fill="var(--primary)"/>'
    )

    parts.append("</svg>")
    return "".join(parts)


_NOTABLE_SPEC: dict[str, tuple[str, str]] = {
    "anxiety": ("Highest Anxiety", "max"),
    "outlook": ("Lowest Outlook", "min"),
    "hours_slept": ("Shortest Sleep", "min"),
    "hrv_ms": ("Lowest HRV", "min"),
}
_NOTABLE_ORDER: tuple[str, ...] = ("anxiety", "outlook", "hours_slept", "hrv_ms")


def compute_trend_stats(
    entries: list[dict[str, str]],
    today: date | None = None,
    include_sparklines: bool = True,
) -> TrendStats:
    ref_date = today or date.today()
    cutoff_30 = ref_date - timedelta(days=29)
    cutoff_7 = ref_date - timedelta(days=6)
    cutoff_30_str = cutoff_30.isoformat()
    ref_date_str = ref_date.isoformat()

    parsed_30: list[tuple[date, dict[str, str], bool]] = []
    entries_30: list[dict[str, str]] = []
    entries_7: list[dict[str, str]] = []
    med_changes: list[dict[str, str]] = []
    med_date_set: set[date] = set()
    exercises_30d: list[dict[str, str]] = []

    for e in entries:
        d_str = e.get("date", "")
        if len(d_str) != 10 or d_str < cutoff_30_str or d_str > ref_date_str:
            continue
        try:
            d = date.fromisoformat(d_str)
        except ValueError:
            continue
        is_7d = d >= cutoff_7
        parsed_30.append((d, e, is_7d))
        entries_30.append(e)
        if is_7d:
            entries_7.append(e)
        med_val = e.get("medication_change", "")
        if med_val and med_val.strip().lower() not in {"", "none", "n/a", "no", "-"}:
            med_changes.append({"date": d_str, "change": med_val})
            med_date_set.add(d)
        ex_val = (e.get("exercises") or "").strip()
        if ex_val:
            exercises_30d.append({"date": d_str, "exercises": ex_val})

    metrics: list[MetricStat] = []
    notable_best: dict[str, tuple[float, dict[str, str]]] = {}

    for key, label, unit, decimals in METRIC_DEFS:
        vals_7: list[float] = []
        vals_30: list[float] = []
        series_30: list[tuple[date, float]] = []
        notable_cfg = _NOTABLE_SPEC.get(key)
        best_val: float | None = None
        best_entry: dict[str, str] | None = None
        find_max = notable_cfg is not None and notable_cfg[1] == "max"

        for d, e, is_7d in parsed_30:
            v = _to_float(e.get(key))
            if v is None:
                continue
            vals_30.append(v)
            if include_sparklines:
                series_30.append((d, v))
            if is_7d:
                vals_7.append(v)
            if notable_cfg is not None:
                if best_val is None or (v > best_val if find_max else v < best_val):
                    best_val = v
                    best_entry = e

        if best_val is not None and best_entry is not None:
            notable_best[key] = (best_val, best_entry)

        if not vals_30 and not vals_7:
            continue
        avg_7 = round(sum(vals_7) / len(vals_7), decimals) if vals_7 else None
        avg_30 = round(sum(vals_30) / len(vals_30), decimals) if vals_30 else None
        delta = (
            round(avg_7 - avg_30, decimals)
            if avg_7 is not None and avg_30 is not None
            else None
        )
        sparkline = (
            build_sparkline_svg(
                series=series_30,
                start_date=cutoff_30,
                end_date=ref_date,
                med_dates=med_date_set,
                label=label,
            )
            if include_sparklines
            else ""
        )
        metrics.append(
            MetricStat(
                key=key,
                label=label,
                avg_7d=avg_7,
                avg_30d=avg_30,
                delta=delta,
                min_30d=round(min(vals_30), decimals) if vals_30 else None,
                max_30d=round(max(vals_30), decimals) if vals_30 else None,
                count_7d=len(vals_7),
                count_30d=len(vals_30),
                unit=unit,
                decimals=decimals,
                sparkline_svg=sparkline,
            )
        )

    notable: list[str] = []
    for key in _NOTABLE_ORDER:
        found = notable_best.get(key)
        if found is None:
            continue
        chosen_val, chosen_entry = found
        label = _NOTABLE_SPEC[key][0]
        note_snip = (chosen_entry.get("notes") or "").replace("\n", " ")[:100]
        notable.append(
            f"{label}: {chosen_val:g} on {chosen_entry['date']}"
            + (f' — "{note_snip}"' if note_snip else "")
        )

    return TrendStats(
        as_of_date=ref_date_str,
        entries_7d=len(entries_7),
        entries_30d=len(entries_30),
        metrics=metrics,
        avg_bedtime_7d=_average_hhmm([e.get("bedtime", "") for e in entries_7]),
        avg_bedtime_30d=_average_hhmm([e.get("bedtime", "") for e in entries_30]),
        avg_wake_7d=_average_hhmm([e.get("wake_time", "") for e in entries_7]),
        avg_wake_30d=_average_hhmm([e.get("wake_time", "") for e in entries_30]),
        symptoms_7d=_extract_symptoms(entries_7),
        symptoms_30d=_extract_symptoms(entries_30),
        med_changes=med_changes,
        exercises_30d=exercises_30d,
        notable_days=notable,
        entries_30d_rows=entries_30,
    )


def build_insights_prompt(
    stats: TrendStats,
    entries: list[dict[str, str]],
) -> tuple[str, str]:
    system_prompt = (
        "You are a careful, concise personal health-log analyst summarizing a user's own "
        "daily reflection journal and wearable biometrics (last 7 days vs. last 30 days). "
        "Be strictly observational and non-diagnostic: do NOT prescribe medications or give "
        "medical advice. Ground every statement in the exact numbers and dates provided. "
        "Explicitly note when sample sizes are small (e.g., fewer than 5 entries). "
        "Write clear, scannable Markdown using these exact 4 section headings:\n"
        "## 7-Day Snapshot vs. 30-Day Baseline\n"
        "## Sleep, Biometrics & Mood Patterns\n"
        "## Symptoms & Medication Changes\n"
        "## Themes from Notes & Questions for Your Doctor"
    )

    lines = [
        f"As of: {stats.as_of_date}",
        f"Logged days: {stats.entries_7d} in last 7d, {stats.entries_30d} in last 30d.",
        f"Average Bedtime: 7d={stats.avg_bedtime_7d or 'N/A'}, 30d={stats.avg_bedtime_30d or 'N/A'}",
        f"Average Wake Time: 7d={stats.avg_wake_7d or 'N/A'}, 30d={stats.avg_wake_30d or 'N/A'}",
        "",
        "### Pre-computed Metric Averages (7d vs 30d)",
    ]
    for m in stats.metrics:
        lines.append(
            f"- {m.label}: 7d={m.avg_7d} ({m.count_7d}d), 30d={m.avg_30d} ({m.count_30d}d), "
            f"delta={m.delta}, range_30d=[{m.min_30d}, {m.max_30d}] {m.unit}".strip()
        )

    if stats.symptoms_30d:
        lines.append("")
        lines.append("### Symptom Counts")
        s7 = dict(stats.symptoms_7d)
        for name, cnt30 in stats.symptoms_30d:
            lines.append(f"- {name}: {s7.get(name, 0)} in 7d / {cnt30} in 30d")

    if stats.med_changes:
        lines.append("")
        lines.append("### Medication Changes (30d)")
        for mc in stats.med_changes:
            lines.append(f"- {mc['date']}: {mc['change']}")

    if stats.notable_days:
        lines.append("")
        lines.append("### Notable Days")
        for item in stats.notable_days:
            lines.append(f"- {item}")

    if stats.entries_30d_rows:
        recent_rows = stats.entries_30d_rows
    elif stats.entries_30d == 0:
        recent_rows = []
    else:
        ref_date = date.fromisoformat(stats.as_of_date)
        cutoff_30_str = (ref_date - timedelta(days=29)).isoformat()
        ref_date_str = stats.as_of_date
        recent_rows = []
        for e in entries:
            d_str = e.get("date", "")
            if len(d_str) == 10 and cutoff_30_str <= d_str <= ref_date_str and _DATE_RE.match(d_str):
                try:
                    date.fromisoformat(d_str)
                except ValueError:
                    continue
                recent_rows.append(e)
    lines.append("")
    lines.append("### Daily Log Entries (last 30d)")
    for e in recent_rows:
        parts = [
            f"{e.get('date')}",
            f"sleep={e.get('hours_slept', '')}h ({e.get('bedtime', '')}-{e.get('wake_time', '')})",
            f"hrv={e.get('hrv_ms', '')}",
            f"rhr={e.get('resting_hr_bpm', '')}",
            f"anx={e.get('anxiety', '')}",
            f"sens={e.get('sensitivity', '')}",
            f"out={e.get('outlook', '')}",
            f"spd={e.get('mental_speed', '')}",
        ]
        if e.get("active_zone_minutes"):
            parts.append(f"azm={e['active_zone_minutes']}")
        if e.get("exercises"):
            parts.append(f"ex=[{e['exercises']}]")
        if e.get("symptoms"):
            parts.append(f"sym=[{e['symptoms']}]")
        if e.get("medication_change"):
            parts.append(f"med={e['medication_change']}")
        if e.get("notes"):
            parts.append(f"notes=\"{e['notes']}\"")
        lines.append("- " + " | ".join(parts))

    return system_prompt, "\n".join(lines)


async def generate_llm_summary(
    system_prompt: str,
    user_prompt: str,
    provider: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> LLMResult:
    prov = (provider if provider is not None else os.getenv("LLM_PROVIDER", "gemini")).strip().lower()
    if prov not in DEFAULT_MODELS:
        return LLMResult(
            text="",
            provider=prov,
            model="",
            error=f"Unsupported LLM_PROVIDER '{prov}'. Use gemini, anthropic, or openai.",
        )

    key = (api_key if api_key is not None else os.getenv("LLM_API_KEY", "")).strip()
    if not key:
        return LLMResult(
            text="",
            provider=prov,
            model="",
            error="LLM_API_KEY is not configured.",
        )

    chosen_model = (
        model if model is not None else os.getenv("LLM_MODEL", "")
    ).strip() or DEFAULT_MODELS[prov]

    async def _call(http_cli: httpx.AsyncClient) -> LLMResult:
        if prov == "gemini":
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{chosen_model}:generateContent"
            resp = await http_cli.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": key,
                },
                json={
                    "system_instruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    "generationConfig": {"temperature": 0.3},
                },
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if resp.status_code != 200:
                logger.warning("Gemini API HTTP %s: %s", resp.status_code, resp.text[:1000])
                return LLMResult("", prov, chosen_model, f"Gemini API returned HTTP {resp.status_code}.")
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                return LLMResult("", prov, chosen_model, "Gemini returned no candidates.")
            parts = (candidates[0].get("content") or {}).get("parts") or []
            text = "".join(
                str(p.get("text", ""))
                for p in parts
                if isinstance(p, dict) and not p.get("thought")
            ).strip()
            return LLMResult(text=text, provider=prov, model=chosen_model)

        if prov == "anthropic":
            resp = await http_cli.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                },
                json={
                    "model": chosen_model,
                    "max_tokens": 1500,
                    "system": system_prompt,
                    "messages": [{"role": "user", "content": user_prompt}],
                },
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if resp.status_code != 200:
                logger.warning("Anthropic API HTTP %s: %s", resp.status_code, resp.text[:1000])
                return LLMResult("", prov, chosen_model, f"Anthropic API returned HTTP {resp.status_code}.")
            data = resp.json()
            blocks = data.get("content") or []
            text = "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text").strip()
            return LLMResult(text=text, provider=prov, model=chosen_model)

        # openai
        resp = await http_cli.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
            json={
                "model": chosen_model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.3,
            },
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            logger.warning("OpenAI API HTTP %s: %s", resp.status_code, resp.text[:1000])
            return LLMResult("", prov, chosen_model, f"OpenAI API returned HTTP {resp.status_code}.")
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return LLMResult("", prov, chosen_model, "OpenAI returned no choices.")
        text = str((choices[0].get("message") or {}).get("content", "")).strip()
        return LLMResult(text=text, provider=prov, model=chosen_model)

    import httpx

    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        return await _call(http_cli)
    except httpx.HTTPError as exc:
        logger.warning("LLM request failed (%s/%s): %s", prov, chosen_model, exc)
        return LLMResult("", prov, chosen_model, f"Network error calling {prov}: {exc}")
    except ValueError as exc:
        return LLMResult("", prov, chosen_model, f"Invalid JSON from {prov}: {exc}")


def _format_inline(escaped_text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped_text)


def render_markdown_to_html(md_text: str) -> str:
    if not md_text:
        return ""
    out: list[str] = []
    in_list = False

    def _close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    for raw_line in md_text.splitlines():
        line = raw_line.strip()
        if not line:
            _close_list()
            continue
        escaped = html.escape(line)
        if escaped.startswith("### "):
            _close_list()
            out.append(f"<h4>{_format_inline(escaped[4:])}</h4>")
        elif escaped.startswith("## "):
            _close_list()
            out.append(f"<h3>{_format_inline(escaped[3:])}</h3>")
        elif escaped.startswith("# "):
            _close_list()
            out.append(f"<h3>{_format_inline(escaped[2:])}</h3>")
        elif escaped.startswith("- ") or escaped.startswith("* ") or escaped.startswith("• "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_format_inline(escaped[2:])}</li>")
        else:
            _close_list()
            out.append(f"<p>{_format_inline(escaped)}</p>")

    _close_list()
    return "\n".join(out)


def build_digest_email(
    stats: TrendStats,
    summary_md: str,
    model_label: str,
) -> tuple[str, str, str]:
    subject = f"Daily Reflection Weekly Digest — {stats.as_of_date}"
    body_text = (
        f"{subject}\n"
        f"Logged days: {stats.entries_7d} (7d) / {stats.entries_30d} (30d)\n"
        f"Model: {model_label}\n\n"
        f"{summary_md}\n"
    )
    rendered = render_markdown_to_html(summary_md)
    body_html = (
        '<div style="font-family:Roboto,Arial,sans-serif;background:#eef1e9;padding:16px;color:#202124;">'
        '<div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #dadce0;'
        'border-top:8px solid #577023;border-radius:8px;padding:20px 24px;">'
        f'<h2 style="margin:0 0 4px;font-weight:500;">Daily Reflection Weekly Digest</h2>'
        f'<p style="margin:0 0 16px;color:#5f6368;font-size:13px;">'
        f'{html.escape(stats.as_of_date)} &middot; {stats.entries_7d} days (7d) / {stats.entries_30d} days (30d) '
        f'&middot; {html.escape(model_label)}</p>'
        f'<div style="line-height:1.55;font-size:14px;">{rendered}</div>'
        '</div></div>'
    )
    return subject, body_text, body_html
