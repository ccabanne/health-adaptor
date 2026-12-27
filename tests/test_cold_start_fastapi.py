from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import jinja2
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from api import auth, forms, index, insights
from scripts.compile_templates import check_templates_up_to_date

REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_fresh_python(code: str, env_overrides: dict[str, str | None] | None = None, cwd: Path | None = None) -> str:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    for k, v in (env_overrides or {}).items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(cwd or REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def test_fastapi_kept_intact_and_docs_disabled():
    assert isinstance(index.app, FastAPI)
    assert index.app.docs_url is None
    assert index.app.redoc_url is None
    assert index.app.openapi_url is None

    reqs = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert any(line.strip().lower().startswith("fastapi") for line in reqs.splitlines())

    client = TestClient(index.app)
    for path in ("/docs", "/redoc", "/openapi.json"):
        resp = client.get(path)
        assert resp.status_code == 404, f"{path} should be disabled (404)"


def test_cold_import_skips_heavy_optional_modules_under_vercel():
    code = """
import json, sys
import api.index
check = [
    "fastapi", "httpx", "jinja2", "cryptography", "dotenv",
    "click", "pygments", "api.forms", "api.health", "api.insights", "api.sheets",
]
print(json.dumps({m: (m in sys.modules) for m in check}))
"""
    out = _run_fresh_python(code, env_overrides={"VERCEL": "1"})
    loaded = json.loads(out)
    assert loaded["fastapi"] is True
    for mod in (
        "httpx",
        "jinja2",
        "cryptography",
        "dotenv",
        "click",
        "pygments",
        "api.forms",
        "api.health",
        "api.insights",
        "api.sheets",
    ):
        assert loaded[mod] is False, f"{mod} should not be eagerly imported at cold start"


def test_cold_healthz_does_not_import_heavy_modules():
    code = """
import asyncio, json, sys
import api.index as idx

async def run():
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "GET", "scheme": "https", "path": "/healthz",
        "raw_path": b"/healthz", "query_string": b"", "headers": [(b"host", b"test")],
        "client": ("127.0.0.1", 1234), "server": ("test", 443),
    }
    status = 0
    chunks = []
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))
    await idx.app(scope, receive, send)
    return status, b"".join(chunks).decode("utf-8")

status, body = asyncio.run(run())
heavy = {m: (m in sys.modules) for m in ("httpx", "jinja2", "cryptography", "dotenv", "api.health", "api.sheets")}
print(json.dumps({"status": status, "body": json.loads(body), "heavy": heavy}))
"""
    data = json.loads(_run_fresh_python(code, env_overrides={"VERCEL": "1"}))
    assert data["status"] == 200
    assert data["body"] == {"status": "ok"}
    assert all(v is False for v in data["heavy"].values()), f"Unexpected imports: {data['heavy']}"


def test_cold_bridge_skips_jinja2_and_httpx():
    key = Fernet.generate_key().decode()
    secret = "bridge-test-secret"
    ts = str(int(time.time()))
    canonical = f"{ts}|2026-12-25|23:10|06:55|7.42|48.3"
    sig = hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
    qs = f"ts={ts}&date=2026-12-25&bedtime=23:10&wake_time=06:55&hours_slept=7.42&hrv_ms=48.3&sig={sig}"

    code = f"""
import asyncio, json, sys
import api.index as idx

async def run():
    scope = {{
        "type": "http", "asgi": {{"version": "3.0"}}, "http_version": "1.1",
        "method": "GET", "scheme": "https", "path": "/bridge",
        "raw_path": b"/bridge", "query_string": {qs.encode()!r}, "headers": [(b"host", b"test")],
        "client": ("127.0.0.1", 1234), "server": ("test", 443),
    }}
    status = 0
    headers = []
    async def receive():
        return {{"type": "http.request", "body": b"", "more_body": False}}
    async def send(msg):
        nonlocal status
        if msg["type"] == "http.response.start":
            status = msg["status"]
            headers.extend((k.decode(), v.decode()) for k, v in msg.get("headers", []))
    await idx.app(scope, receive, send)
    return status, headers

status, headers = asyncio.run(run())
print(json.dumps({{
    "status": status,
    "has_cookie": any(k == "set-cookie" and "dr_session=" in v for k, v in headers),
    "jinja2": "jinja2" in sys.modules,
    "httpx": "httpx" in sys.modules,
    "dotenv": "dotenv" in sys.modules,
}}))
"""
    data = json.loads(
        _run_fresh_python(
            code,
            env_overrides={
                "VERCEL": "1",
                "SESSION_SECRET_KEY": key,
                "ALLOWED_EMAIL": "owner@gmail.com",
                "BRIDGE_API_KEY": secret,
                "OAUTH_REDIRECT_URI": "https://example.vercel.app/auth/callback",
            },
        )
    )
    assert data["status"] == 303
    assert data["has_cookie"] is True
    assert data["jinja2"] is False
    assert data["httpx"] is False
    assert data["dotenv"] is False


def test_dotenv_guarded_by_vercel_and_file_existence(tmp_path: Path):
    code = """
import json, os, sys
import api.index
print(json.dumps({
    "dotenv_loaded": "dotenv" in sys.modules,
    "marker": os.getenv("PR5_DOTENV_MARKER", ""),
}))
"""
    # 1. No .env file and not on Vercel -> dotenv not imported
    r_no_file = json.loads(
        _run_fresh_python(
            code,
            env_overrides={"VERCEL": None, "PR5_DOTENV_MARKER": None},
            cwd=tmp_path,
        )
    )
    assert r_no_file["dotenv_loaded"] is False
    assert r_no_file["marker"] == ""

    # Create .env in tmp_path
    (tmp_path / ".env").write_text("PR5_DOTENV_MARKER=from_local_dotenv\n", encoding="utf-8")

    # 2. On Vercel even if .env exists -> dotenv skipped
    r_vercel = json.loads(
        _run_fresh_python(
            code,
            env_overrides={"VERCEL": "1", "PR5_DOTENV_MARKER": None},
            cwd=tmp_path,
        )
    )
    assert r_vercel["dotenv_loaded"] is False
    assert r_vercel["marker"] == ""

    # 3. Local dev (VERCEL unset) with .env present -> dotenv loads it
    r_local = json.loads(
        _run_fresh_python(
            code,
            env_overrides={"VERCEL": None, "PR5_DOTENV_MARKER": None},
            cwd=tmp_path,
        )
    )
    assert r_local["dotenv_loaded"] is True
    assert r_local["marker"] == "from_local_dotenv"


def test_compiled_templates_up_to_date_and_byte_for_byte_identical():
    assert check_templates_up_to_date() is True

    fs_templates = index._create_templates(dev_auto_reload=True)
    mod_templates = index._create_templates(dev_auto_reload=False)
    assert isinstance(fs_templates.env.loader, jinja2.FileSystemLoader)
    assert isinstance(mod_templates.env.loader, jinja2.ModuleLoader)

    stats = insights.TrendStats(
        as_of_date="2026-12-25",
        entries_7d=5,
        entries_30d=20,
        metrics=[
            insights.MetricStat(
                key="hours_slept",
                label="Sleep Hrs",
                avg_7d=7.5,
                avg_30d=7.25,
                delta=0.25,
                min_30d=5.5,
                max_30d=8.5,
                count_7d=5,
                count_30d=20,
                unit="h",
                decimals=2,
                sparkline_svg='<svg class="sparkline" width="128" height="30"></svg>',
            )
        ],
        avg_bedtime_7d="23:15",
        avg_bedtime_30d="23:30",
        avg_wake_7d="07:00",
        avg_wake_30d="07:10",
        symptoms_7d=[("Fatigue", 2)],
        symptoms_30d=[("Fatigue", 6), ("Headache", 3)],
        med_changes=[{"date": "2026-12-10", "change": "Adjusted dose <test> & verify"}],
    )

    contexts = {
        "base.html": {},
        "index.html": {
            "date_str": "2026-12-25",
            "email": "owner@gmail.com",
            "csrf_token": "csrf-123",
            "already_logged": True,
            "warnings": ['Warning with <script>alert("x")</script> & quotes'],
            "errors": {"notes": "Enter reflection notes."},
            "sleep_autofilled": True,
            "hrv_autofilled": False,
            "symptom_options": index.SYMPTOM_OPTIONS,
            "form_values": {
                "date": "2026-12-25",
                "bedtime": "23:15",
                "wake_time": "07:00",
                "hours_slept": "7.50",
                "hrv_ms": "46.2",
                "anxiety": "2",
                "sensitivity": "1",
                "outlook": "8",
                "mental_speed": "7",
                "symptoms": ["Fatigue", "Headache"],
                "symptoms_other": "Dry eyes & <tag>",
                "medication_change": "None",
                "notes": 'Great day "quoted" <ok>',
            },
            "extra_metrics": {k: ("56" if k == "resting_hr_bpm" else "") for k in index.EXTRA_METRIC_KEYS},
            "extra_metric_labels": index.EXTRA_METRIC_LABELS,
            "extra_metrics_count": 1,
            "async_extra_metrics": True,
        },
        "insights.html": {
            "email": "owner@gmail.com",
            "csrf_token": "csrf-456",
            "stats": stats,
            "load_error": None,
            "llm_error": None,
            "summary_html": "<h3>Summary</h3><p>All good &amp; steady.</p>",
            "summary_md": "## Summary\nAll good & steady.",
            "model_label": "gemini/gemini-4-neon",
            "digest_saved": True,
            "digest_save_error": None,
            "llm_provider": "gemini",
            "llm_model": "gemini-4-neon",
        },
        "success.html": {
            "submission": {
                "date": "2026-12-25",
                "bedtime": "23:15",
                "wake_time": "07:00",
                "hours_slept": "7.50",
                "hrv_ms": "46.2",
                "anxiety": "2",
                "sensitivity": "1",
                "outlook": "8",
                "mental_speed": "7",
                "medication_change": "None",
                "notes": "Steady day & <safe>",
            },
            "symptoms_display": "Fatigue, Other: Dry eyes",
            "sheets_saved": True,
            "sheets_error": None,
            "doctor_result": forms.DoctorFormResult(
                mode="direct_post",
                submitted=False,
                prefill_url="https://docs.google.com/forms/d/e/ABC/viewform?usp=pp_url&entry.1=2",
                status_code=302,
                error="Redirected",
            ),
            "extra_metrics": {k: ("8400" if k == "steps" else "") for k in index.EXTRA_METRIC_KEYS},
            "extra_metric_labels": index.EXTRA_METRIC_LABELS,
            "extra_metrics_count": 1,
        },
    }

    for name, ctx in contexts.items():
        fs_html = fs_templates.env.get_template(name).render(ctx)
        mod_html = mod_templates.env.get_template(name).render(ctx)
        assert mod_html == fs_html, f"Compiled output mismatch for {name}"
        assert "<script>alert(" not in mod_html


def test_templates_loader_selection_and_fallbacks(tmp_path: Path, monkeypatch):
    # Default: uses ModuleLoader with auto_reload=False
    monkeypatch.delenv("DEV_AUTO_RELOAD", raising=False)
    default_t = index._create_templates()
    assert isinstance(default_t.env.loader, jinja2.ModuleLoader)
    assert default_t.env.auto_reload is False

    # DEV_AUTO_RELOAD=1 -> FileSystemLoader with auto_reload=True
    monkeypatch.setenv("DEV_AUTO_RELOAD", "1")
    dev_t = index._create_templates()
    assert isinstance(dev_t.env.loader, jinja2.FileSystemLoader)
    assert dev_t.env.auto_reload is True

    # Missing compiled dir -> falls back to FileSystemLoader with auto_reload=False
    monkeypatch.delenv("DEV_AUTO_RELOAD", raising=False)
    missing_t = index._create_templates(compiled_dir=tmp_path / "does_not_exist")
    assert isinstance(missing_t.env.loader, jinja2.FileSystemLoader)
    assert missing_t.env.auto_reload is False

    # Empty compiled dir -> falls back to FileSystemLoader with auto_reload=False
    empty_dir = tmp_path / "empty_compiled"
    empty_dir.mkdir()
    empty_t = index._create_templates(compiled_dir=empty_dir)
    assert isinstance(empty_t.env.loader, jinja2.FileSystemLoader)
    assert empty_t.env.auto_reload is False


def test_pure_asgi_session_middleware_replaces_base_http_middleware(monkeypatch):
    middleware_classes = [m.cls for m in index.app.user_middleware]
    assert index.PersistRefreshedSessionMiddleware in middleware_classes
    assert BaseHTTPMiddleware not in middleware_classes

    # Verify non-HTTP scope passes through cleanly
    called_scopes: list[dict] = []

    async def dummy_app(scope, receive, send):
        called_scopes.append(scope)
        if scope["type"] == "http":
            if scope.get("path") == "/refresh":
                scope.setdefault("state", {})["refreshed_session"] = {
                    "email": "owner@gmail.com",
                    "health_access_token": "new-tok",
                }
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "https://example.vercel.app/auth/callback")

    mw = index.PersistRefreshedSessionMiddleware(dummy_app)

    async def _noop_receive():
        return {}

    async def _run():
        # Lifespan passthrough
        sent_lifespan = []
        await mw({"type": "lifespan"}, _noop_receive, lambda m: sent_lifespan.append(m))

        # Normal HTTP without refreshed_session -> no Set-Cookie
        sent_plain: list[dict] = []
        async def capture_plain(msg):
            sent_plain.append(msg)
        await mw({"type": "http", "path": "/plain"}, _noop_receive, capture_plain)

        # HTTP with refreshed_session -> injects Set-Cookie
        sent_refresh: list[dict] = []
        async def capture_refresh(msg):
            sent_refresh.append(msg)
        await mw({"type": "http", "path": "/refresh"}, _noop_receive, capture_refresh)
        return sent_plain, sent_refresh

    sent_plain, sent_refresh = asyncio.run(_run())
    assert called_scopes[0]["type"] == "lifespan"
    assert sent_plain[0]["headers"] == []

    refresh_headers = sent_refresh[0]["headers"]
    assert len(refresh_headers) == 1
    hdr_name, hdr_val = refresh_headers[0]
    assert hdr_name == b"set-cookie"
    decoded = hdr_val.decode("latin-1")
    assert decoded.startswith(f"{auth.COOKIE_NAME}=")
    assert "HttpOnly" in decoded
    assert "Secure" in decoded
    assert "SameSite=lax" in decoded
    assert "Path=/" in decoded

    # Verify cookie value decrypts to the refreshed session and matches Response.set_cookie format
    cookie_val = decoded.split(";", 1)[0].split("=", 1)[1]
    assert auth.decrypt_session(cookie_val) == {
        "email": "owner@gmail.com",
        "health_access_token": "new-tok",
    }

    ref_resp = Response()
    auth.set_session_cookie(ref_resp, {"email": "owner@gmail.com"})
    ref_attrs = ref_resp.headers["set-cookie"].split(";", 1)[1]
    our_attrs = auth.build_session_cookie_header({"email": "owner@gmail.com"}).decode("latin-1").split(";", 1)[1]
    assert our_attrs == ref_attrs


def test_lazy_submodule_access_and_unknown_attr():
    for attr in ("forms", "health", "insights", "sheets", "templates"):
        assert getattr(index, attr) is not None
    with pytest.raises(AttributeError):
        getattr(index, "definitely_not_a_real_attribute")


def test_bridge_root_degrades_gracefully_on_dropped_webhook(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("SESSION_SECRET_KEY", key)
    monkeypatch.setenv("OAUTH_REDIRECT_URI", "http://localhost:8000/auth/callback")
    monkeypatch.setenv("ALLOWED_EMAIL", "owner@gmail.com")
    monkeypatch.setenv("SHEETS_WEBHOOK_URL", "https://script.google.com/macros/s/TEST/exec")
    monkeypatch.setenv("SHEETS_WEBHOOK_SECRET", "wh-secret")
    monkeypatch.setenv("TIMEZONE", "America/Los_Angeles")

    orig_post = index.sheets._post_webhook

    async def dropped_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection reset by peer", request=request)

    async def wrapped_post(payload, webhook_url=None, client=None):
        transport = httpx.MockTransport(dropped_handler)
        async with httpx.AsyncClient(transport=transport) as mock_client:
            return await orig_post(payload, webhook_url=webhook_url, client=mock_client)

    monkeypatch.setattr(index.sheets, "_post_webhook", wrapped_post)

    session = {
        "mode": "bridge",
        "email": "owner@gmail.com",
        "expires_at": int(time.time()) + 3600,
        "bridge_biometrics": {
            "date": "2026-12-25",
            "bedtime": "23:10",
            "wake_time": "06:55",
            "hours_slept": "7.42",
            "hrv_ms": "48.3",
        },
    }
    client = TestClient(index.app, follow_redirects=False)
    client.cookies.set(auth.COOKIE_NAME, auth.encrypt_session(session))

    resp = client.get("/")
    assert resp.status_code == 200
    assert "Network error calling Sheets webhook" in resp.text
    assert "48.3" in resp.text
    assert "23:10" in resp.text
