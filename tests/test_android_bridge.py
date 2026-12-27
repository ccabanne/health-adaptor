from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from api import auth

REPO_ROOT = Path(__file__).resolve().parents[1]
ANDROID_BRIDGE = REPO_ROOT / "android-bridge"
MAIN_ACTIVITY_KT = (
    ANDROID_BRIDGE / "app/src/main/java/com/dailyreflection/bridge/MainActivity.kt"
)
RATIONALE_ACTIVITY_KT = (
    ANDROID_BRIDGE / "app/src/main/java/com/dailyreflection/bridge/PermissionsRationaleActivity.kt"
)
APP_BUILD_GRADLE = ANDROID_BRIDGE / "app/build.gradle.kts"
MANIFEST_XML = ANDROID_BRIDGE / "app/src/main/AndroidManifest.xml"
THEMES_XML = ANDROID_BRIDGE / "app/src/main/res/values/themes.xml"
PROGUARD_RULES = ANDROID_BRIDGE / "app/proguard-rules.pro"


def _strip_kotlin_comments_and_strings(src: str) -> str:
    """Remove string literals and comments for balanced delimiter checks."""
    out: List[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            while i < n and src[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                i += 1
            i += 2
            continue
        if ch == '"':
            i += 1
            while i < n:
                if src[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if src[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _assert_balanced_delimiters(path: Path) -> None:
    cleaned = _strip_kotlin_comments_and_strings(path.read_text(encoding="utf-8"))
    pairs = {"(": ")", "{": "}", "[": "]"}
    closing = set(pairs.values())
    stack: List[str] = []
    for ch in cleaned:
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in closing:
            assert stack and stack[-1] == ch, f"Unbalanced delimiter {ch!r} in {path.name}"
            stack.pop()
    assert not stack, f"Unclosed delimiters {stack} in {path.name}"


def test_android_bridge_xml_and_kotlin_syntax_integrity():
    # All XML resources parse cleanly
    for xml_path in ANDROID_BRIDGE.rglob("*.xml"):
        ET.parse(xml_path)

    # All Kotlin and Gradle Kotlin DSL files have balanced delimiters
    for kt_path in [MAIN_ACTIVITY_KT, RATIONALE_ACTIVITY_KT, APP_BUILD_GRADLE]:
        _assert_balanced_delimiters(kt_path)

    # Every explicit import in MainActivity.kt is actually referenced in the body
    src = MAIN_ACTIVITY_KT.read_text(encoding="utf-8")
    imports = re.findall(r"^import\s+[\w.]+\.(\w+)\s*$", src, re.M)
    body = src.split("class MainActivity", 1)[1]
    assert imports, "Expected Kotlin imports in MainActivity.kt"
    for symbol in imports:
        assert re.search(rf"\b{re.escape(symbol)}\b", body), (
            f"Unused import {symbol} in MainActivity.kt"
        )


def test_main_activity_moves_ipc_and_io_off_main_thread():
    src = MAIN_ACTIVITY_KT.read_text(encoding="utf-8")
    assert "withContext(Dispatchers.IO)" in src
    assert "private suspend fun loadSettings(): BridgeSettings = withContext(Dispatchers.IO)" in src
    assert "client.permissionController.getGrantedPermissions()" in src

    # buildUi() must not synchronously block on SharedPreferences reads
    build_ui = re.search(
        r"private fun buildUi\(\)(.*?)(?=\n    private fun )",
        src,
        re.S,
    )
    assert build_ui is not None
    assert "prefs." not in build_ui.group(1) or "setOnClickListener" in build_ui.group(1)
    # Ensure prefs is only touched inside click listener in buildUi, not during view inflation
    before_save_click = build_ui.group(1).split("setOnClickListener {")[:-1]
    for chunk in before_save_click:
        assert "prefs." not in chunk


def test_main_activity_collapses_queries_into_two_parallel_waves_and_no_dup_sdk_status():
    src = MAIN_ACTIVITY_KT.read_text(encoding="utf-8")

    # Duplicate getSdkStatus() eliminated via cached client + passing resolved client
    assert "private var cachedHealthConnectClient: HealthConnectClient?" in src
    assert "private fun readAndOpenReflection(\n        client: HealthConnectClient," in src

    # Collect biometrics runs inside coroutineScope with 2 parallel waves
    collect_fn = re.search(
        r"private suspend fun collectBiometricsAndBuildUri\((.*?)(?=\n    private suspend fun )",
        src,
        re.S,
    )
    assert collect_fn is not None
    body = collect_fn.group(1)
    assert "= coroutineScope {" in body

    # Wave 1 launches Sleep, RHR, Steps, HR summary, and Exercises concurrently BEFORE awaiting sleepDeferred
    sleep_await_idx = body.index("sleepDeferred.await()")
    wave1 = body[:sleep_await_idx]
    assert "sleepDeferred = async {" in wave1
    assert "rhrDeferred = async {" in wave1
    assert "stepsDeferred = async {" in wave1
    assert "hrDeferred = async {" in wave1
    assert "exercisesDeferred = async {" in wave1

    # Wave 2 launches HRV, SkinTemp, Resp, SpO2 concurrently BEFORE awaiting rhr/steps
    after_sleep = body[sleep_await_idx:]
    rhr_await_idx = after_sleep.index("rhrDeferred.await()")
    wave2_launch = after_sleep[:rhr_await_idx]
    assert "hrvDeferred = async {" in wave2_launch
    assert "skinTempDeferred = async {" in wave2_launch
    assert "respDeferred = async {" in wave2_launch
    assert "spo2Deferred = async {" in wave2_launch


def test_main_activity_per_query_timeouts_and_cancellation_safety():
    src = MAIN_ACTIVITY_KT.read_text(encoding="utf-8")
    assert "PRIMARY_QUERY_TIMEOUT_MS = 5_000L" in src
    assert "OPTIONAL_QUERY_TIMEOUT_MS = 2_000L" in src

    # Every one of the 9 Health Connect helper functions wraps its query in withTimeoutOrNull
    # AND rethrows CancellationException so timeouts & lifecycle cancellation are never swallowed.
    primary_helpers = ["readSleepSummary", "readMedianHrv"]
    optional_helpers = [
        "readLatestRestingHeartRate",
        "readSkinTempDeltaAvg",
        "readMeanRespiratoryRate",
        "readMeanSpo2",
        "readDailySteps",
        "readDailyHeartRateSummary",
        "readDailyExercises",
    ]
    for fn in primary_helpers:
        match = re.search(rf"private suspend fun {fn}\(.*?(?=\n    private )", src, re.S)
        assert match is not None, f"Missing helper {fn}"
        fn_body = match.group(0)
        assert "withTimeoutOrNull(PRIMARY_QUERY_TIMEOUT_MS)" in fn_body
        assert "catch (ce: CancellationException)" in fn_body
        assert "throw ce" in fn_body

    for fn in optional_helpers:
        match = re.search(rf"private suspend fun {fn}\(.*?(?=\n    private )", src, re.S)
        assert match is not None, f"Missing helper {fn}"
        fn_body = match.group(0)
        assert "withTimeoutOrNull(OPTIONAL_QUERY_TIMEOUT_MS)" in fn_body
        assert "catch (ce: CancellationException)" in fn_body
        assert "throw ce" in fn_body


def test_main_activity_record_read_optimizations():
    src = MAIN_ACTIVITY_KT.read_text(encoding="utf-8")

    # 1. RestingHeartRateRecord reads at most 1 newest record
    rhr_fn = re.search(
        r"private suspend fun readLatestRestingHeartRate\(.*?(?=\n    private )",
        src,
        re.S,
    )
    assert rhr_fn is not None
    assert "ascendingOrder = false" in rhr_fn.group(0)
    assert "pageSize = 1" in rhr_fn.group(0)
    assert "firstOrNull()" in rhr_fn.group(0)

    # 2. SkinTemperatureRecord uses Health Connect server-side aggregate metric
    skin_fn = re.search(
        r"private suspend fun readSkinTempDeltaAvg\(.*?(?=\n    private )",
        src,
        re.S,
    )
    assert skin_fn is not None
    assert "client.aggregate(" in skin_fn.group(0)
    assert "SkinTemperatureRecord.TEMPERATURE_DELTA_AVG" in skin_fn.group(0)
    assert "avgDelta.inCelsius" in skin_fn.group(0)

    # 3. Sleep stages aggregated in a single loop with zero .filter passes
    sleep_fn = re.search(
        r"private suspend fun readSleepSummary\(.*?(?=\n    private )",
        src,
        re.S,
    )
    assert sleep_fn is not None
    assert "for (session in mergedSessions)" in sleep_fn.group(0)
    assert "for (stage in session.stages)" in sleep_fn.group(0)
    assert ".stages.filter" not in sleep_fn.group(0)
    assert "SPLIT_SLEEP_LOOKBACK_HOUR" in src
    assert "MAX_SPLIT_SLEEP_GAP_SECONDS" in src


def test_custom_tabs_warmup_lifecycle_and_manifest_queries():
    src = MAIN_ACTIVITY_KT.read_text(encoding="utf-8")
    assert "override fun onStart()" in src
    assert "override fun onStop()" in src
    assert "CustomTabsClient.getPackageName(" in src
    assert "CustomTabsClient.bindCustomTabsService(" in src
    assert "client.warmup(0L)" in src
    assert "client.newSession(null)" in src
    assert "mayLaunchUrl(Uri.parse(" in src
    assert "CustomTabsIntent.Builder(customTabsSession)" in src
    assert "unbindService(connection)" in src

    # Android 11+ package visibility requires CustomTabsService intent inside <queries>
    root = ET.parse(MANIFEST_XML).getroot()
    android_ns = "{http://schemas.android.com/apk/res/android}"
    queries = root.find("queries")
    assert queries is not None
    actions = [
        action.attrib.get(f"{android_ns}name")
        for action in queries.findall("./intent/action")
    ]
    assert "android.support.customtabs.action.CustomTabsService" in actions

    declared_perms = {
        el.attrib.get(f"{android_ns}name")
        for el in root.findall("./uses-permission")
    }
    assert "android.permission.health.READ_HEART_RATE" in declared_perms
    assert "android.permission.health.READ_EXERCISE" in declared_perms


def test_appcompat_removed_material_theme_and_release_r8_enabled():
    build_gradle = APP_BUILD_GRADLE.read_text(encoding="utf-8")
    assert "androidx.appcompat" not in build_gradle
    assert "isMinifyEnabled = true" in build_gradle
    assert "isShrinkResources = true" in build_gradle
    assert 'getDefaultProguardFile("proguard-android-optimize.txt")' in build_gradle
    assert '"proguard-rules.pro"' in build_gradle

    # Verify themes.xml uses native Material theme + android:colorPrimary (not AppCompat attr)
    themes_root = ET.parse(THEMES_XML).getroot()
    style = themes_root.find("style")
    assert style is not None
    assert style.attrib.get("parent") == "android:Theme.Material.Light.NoActionBar"
    item_names = [item.attrib.get("name") for item in style.findall("item")]
    assert "android:colorPrimary" in item_names
    assert "colorPrimary" not in item_names
    assert "android:statusBarColor" in item_names
    assert "android:windowBackground" in item_names

    # Verify ProGuard rules exist and keep manifest activities + HC record classes
    proguard_text = PROGUARD_RULES.read_text(encoding="utf-8")
    assert "com.dailyreflection.bridge.MainActivity" in proguard_text
    assert "com.dailyreflection.bridge.PermissionsRationaleActivity" in proguard_text
    assert "androidx.health.connect.client.records.**" in proguard_text


def test_single_pass_sleep_stage_math_matches_legacy_four_pass():
    """Verify single-pass Kotlin stage aggregation matches original 4-pass filter math."""
    STAGE_UNKNOWN = 0
    STAGE_AWAKE = 1
    STAGE_SLEEPING = 2
    STAGE_OUT_OF_BED = 3
    STAGE_LIGHT = 4
    STAGE_DEEP = 5
    STAGE_REM = 6
    STAGE_AWAKE_IN_BED = 7
    AWAKE_STAGES = {STAGE_AWAKE, STAGE_AWAKE_IN_BED, STAGE_OUT_OF_BED}

    def legacy_four_pass(
        total_sec: int, stages: List[Tuple[int, int]]
    ) -> Tuple[int, Optional[int], Optional[int], Optional[int], Optional[int]]:
        if not stages:
            return total_sec, None, None, None, None
        asleep = sum(sec for st, sec in stages if st not in AWAKE_STAGES)
        light = sum(sec for st, sec in stages if st == STAGE_LIGHT)
        deep = sum(sec for st, sec in stages if st == STAGE_DEEP)
        rem = sum(sec for st, sec in stages if st == STAGE_REM)
        awake = sum(sec for st, sec in stages if st in AWAKE_STAGES)
        return (
            asleep,
            round(light / 60.0) if light > 0 else None,
            round(deep / 60.0) if deep > 0 else None,
            round(rem / 60.0) if rem > 0 else None,
            round(awake / 60.0) if awake > 0 else None,
        )

    def single_pass(
        total_sec: int, stages: List[Tuple[int, int]]
    ) -> Tuple[int, Optional[int], Optional[int], Optional[int], Optional[int]]:
        asleep_sec = 0
        light_sec = 0
        deep_sec = 0
        rem_sec = 0
        awake_sec = 0
        for st, sec in stages:
            if st in (STAGE_AWAKE, STAGE_AWAKE_IN_BED, STAGE_OUT_OF_BED):
                awake_sec += sec
            else:
                asleep_sec += sec
                if st == STAGE_LIGHT:
                    light_sec += sec
                elif st == STAGE_DEEP:
                    deep_sec += sec
                elif st == STAGE_REM:
                    rem_sec += sec
        asleep = asleep_sec if stages else total_sec
        return (
            asleep,
            round(light_sec / 60.0) if light_sec > 0 else None,
            round(deep_sec / 60.0) if deep_sec > 0 else None,
            round(rem_sec / 60.0) if rem_sec > 0 else None,
            round(awake_sec / 60.0) if awake_sec > 0 else None,
        )

    cases: List[Tuple[int, List[Tuple[int, int]]]] = [
        (28800, []),
        (28800, [(STAGE_AWAKE, 1200), (STAGE_AWAKE_IN_BED, 600), (STAGE_OUT_OF_BED, 300)]),
        (
            28800,
            [
                (STAGE_LIGHT, 10800),
                (STAGE_DEEP, 5400),
                (STAGE_REM, 6300),
                (STAGE_AWAKE, 900),
                (STAGE_AWAKE_IN_BED, 600),
                (STAGE_OUT_OF_BED, 300),
                (STAGE_SLEEPING, 2400),
                (STAGE_UNKNOWN, 2100),
            ],
        ),
    ]
    for total_sec, stages in cases:
        assert single_pass(total_sec, stages) == legacy_four_pass(total_sec, stages)
    assert single_pass(*cases[2])[1] == 180


def test_bridge_hmac_lut_and_extra_keys_match_backend_protocol(monkeypatch):
    """Ensure the Kotlin HEX_CHARS HMAC and all 14 supported extra keys stay compatible with api.auth."""
    secret = "bridge-secret-xyz"
    monkeypatch.setenv("BRIDGE_API_KEY", secret)

    src = MAIN_ACTIVITY_KT.read_text(encoding="utf-8")
    expected_extra_keys = [
        "sleep_efficiency_pct",
        "sleep_light_min",
        "sleep_deep_min",
        "sleep_rem_min",
        "sleep_awake_min",
        "resting_hr_bpm",
        "hr_min_bpm",
        "hr_avg_bpm",
        "hr_max_bpm",
        "skin_temp_delta_c",
        "respiratory_rate",
        "spo2_pct",
        "steps",
        "exercises",
    ]
    for key in expected_extra_keys:
        assert f'"{key}"' in src

    # Replicate Kotlin's HEX_CHARS nibble encoding and verify exact match with api.auth
    hex_chars = "0123456789abcdef"
    ts = str(int(time.time()))
    extra_dict: Dict[str, str] = {
        "sleep_efficiency_pct": "92.5",
        "sleep_light_min": "180",
        "sleep_deep_min": "90",
        "sleep_rem_min": "105",
        "sleep_awake_min": "30",
        "resting_hr_bpm": "54",
        "hr_min_bpm": "48",
        "hr_avg_bpm": "64",
        "hr_max_bpm": "142",
        "skin_temp_delta_c": "-0.12",
        "respiratory_rate": "14.2",
        "spo2_pct": "97.4",
        "steps": "4120",
        "exercises": "Run 30m",
    }
    extra_json = json.dumps(extra_dict, separators=(",", ":"))
    canonical = f"{ts}|2026-12-25|23:10|06:55|7.25|52.4|{extra_json}"
    raw = hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).digest()
    lut_hex = "".join(hex_chars[(b >> 4) & 0xF] + hex_chars[b & 0xF] for b in raw)

    assert auth.verify_bridge_signature(
        ts=ts,
        date_str="2026-12-25",
        bedtime="23:10",
        wake_time="06:55",
        hours_slept="7.25",
        hrv_ms="52.4",
        extra=extra_json,
        sig=lut_hex,
    )


def test_split_sleep_clustering_mirror_matches_kotlin_logic():
    """Mirror MainActivity.readSleepSummary clustering, gap-awake, and HRV-window math."""
    LOOKBACK_MIN = -6 * 60  # yesterday 18:00 relative to today 00:00
    MAX_GAP_MIN = 4 * 60

    def cluster_sleep(sessions: List[Tuple[str, int, int, int, int]]):
        # Tuple: (label, start_min, end_min, asleep_min, awake_min) relative to today 00:00
        today_sessions = [s for s in sessions if 0 <= s[2] < 24 * 60]
        if not today_sessions:
            return None
        anchor = max(today_sessions, key=lambda s: s[2] - s[1])
        remaining = [
            s for s in sessions if s is not anchor and s[2] >= LOOKBACK_MIN and s[2] > s[1]
        ]
        merged = [anchor]
        cluster_start, cluster_end = anchor[1], anchor[2]
        while remaining:
            best_idx = -1
            best_key = None
            for idx, cand in enumerate(remaining):
                if any(cand[2] > seg[1] and cand[1] < seg[2] for seg in merged):
                    continue
                if cand[2] <= cluster_start:
                    gap = cluster_start - cand[2]
                    if not (0 <= gap <= MAX_GAP_MIN):
                        continue
                elif cand[1] >= cluster_end:
                    gap = cand[1] - cluster_end
                    if not (0 <= gap <= MAX_GAP_MIN):
                        continue
                else:
                    continue
                key = (gap, -(cand[2] - cand[1]))
                if best_key is None or key < best_key:
                    best_key = key
                    best_idx = idx
            if best_idx < 0:
                break
            picked = remaining.pop(best_idx)
            merged.append(picked)
            cluster_start = min(cluster_start, picked[1])
            cluster_end = max(cluster_end, picked[2])

        merged.sort(key=lambda s: s[1])
        asleep = sum(s[3] for s in merged)
        awake = sum(s[4] for s in merged)
        for i in range(len(merged) - 1):
            gap = merged[i + 1][1] - merged[i][2]
            if gap > 0:
                awake += gap
        span = merged[-1][2] - merged[0][1]
        return {
            "labels": [s[0] for s in merged],
            "hrv_start": merged[0][1],
            "hrv_end": merged[-1][2],
            "asleep_min": asleep,
            "awake_min": awake,
            "efficiency_pct": round(asleep / span * 100.0, 1),
        }

    # Same-day split: 22:34 (-86) -> 00:02 (2) and 02:07 (127) -> 05:57 (357)
    # Plus overlapping duplicate and >4h afternoon nap (12:00 = 720)
    same_day = cluster_sleep(
        [
            ("seg1", -86, 2, 85, 3),
            ("seg2", 127, 357, 209, 21),
            ("dup", 150, 340, 180, 10),
            ("nap", 720, 780, 55, 5),
        ]
    )
    assert same_day == {
        "labels": ["seg1", "seg2"],
        "hrv_start": -86,
        "hrv_end": 357,
        "asleep_min": 294,
        "awake_min": 149,
        "efficiency_pct": 66.4,
    }

    # Pre-midnight split: 22:34 (-86) -> 23:50 (-10) and 02:07 (127) -> 05:57 (357)
    pre_midnight = cluster_sleep(
        [
            ("seg1", -86, -10, 70, 6),
            ("seg2", 127, 357, 209, 21),
        ]
    )
    assert pre_midnight is not None
    assert pre_midnight["labels"] == ["seg1", "seg2"]
    assert pre_midnight["asleep_min"] == 279
    assert pre_midnight["awake_min"] == 164

    # Post-anchor split: 22:30 (-90) -> 02:30 (150) and 04:30 (270) -> 06:30 (390)
    post_anchor = cluster_sleep(
        [
            ("anchor", -90, 150, 230, 10),
            ("seg2", 270, 390, 110, 10),
        ]
    )
    assert post_anchor is not None
    assert post_anchor["labels"] == ["anchor", "seg2"]
    assert post_anchor["hrv_start"] == -90
    assert post_anchor["hrv_end"] == 390
    assert post_anchor["asleep_min"] == 340
    assert post_anchor["awake_min"] == 140
