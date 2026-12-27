from __future__ import annotations

from contextlib import asynccontextmanager
import hashlib
import hmac
import importlib
import json
import os
import re
import secrets
import sys
import time
from dataclasses import dataclass
from datetime import date as _date, datetime, timedelta
from pathlib import Path
from typing import Any, AsyncIterator, List, Optional

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api import auth

if not os.getenv("VERCEL") and os.path.exists(".env"):
    from dotenv import load_dotenv

    load_dotenv()

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
COMPILED_TEMPLATES_DIR = TEMPLATES_DIR / "_compiled"
ASSETS_DIR = TEMPLATES_DIR / "assets"

_LAZY_SUBMODULES = frozenset({"forms", "health", "http_client", "insights", "sheets"})
_templates_instance: Any = None


def _get_submodule(name: str) -> Any:
    mod = globals().get(name)
    if mod is None:
        mod = importlib.import_module(f"api.{name}")
        globals()[name] = mod
    return mod


def _should_use_dev_reload() -> bool:
    return os.getenv("DEV_AUTO_RELOAD", "").strip().lower() in {"1", "true", "yes"}


def _create_templates(
    *,
    templates_dir: Optional[Path] = None,
    compiled_dir: Optional[Path] = None,
    dev_auto_reload: Optional[bool] = None,
) -> Any:
    import jinja2
    from fastapi.templating import Jinja2Templates

    t_dir = templates_dir if templates_dir is not None else TEMPLATES_DIR
    c_dir = compiled_dir if compiled_dir is not None else COMPILED_TEMPLATES_DIR
    use_reload = _should_use_dev_reload() if dev_auto_reload is None else dev_auto_reload

    if not use_reload and c_dir.is_dir() and any(c_dir.glob("tmpl_*.py")):
        loader: Any = jinja2.ModuleLoader(str(c_dir))
        auto_reload = False
    else:
        loader = jinja2.FileSystemLoader(str(t_dir))
        auto_reload = use_reload

    env = jinja2.Environment(
        loader=loader,
        autoescape=True,
        auto_reload=auto_reload,
    )
    return Jinja2Templates(env=env)


def get_templates() -> Any:
    override = globals().get("templates")
    if override is not None:
        return override
    global _templates_instance
    if _templates_instance is None:
        _templates_instance = _create_templates()
    return _templates_instance


def __getattr__(name: str) -> Any:
    if name == "templates":
        return get_templates()
    if name in _LAZY_SUBMODULES:
        return _get_submodule(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">'
    '<rect width="192" height="192" rx="40" fill="#577023"/>'
    '<circle cx="96" cy="96" r="46" fill="none" stroke="#ffffff" stroke-width="11"/>'
    '<path d="M74 97l15 15 30-32" fill="none" stroke="#ffffff" stroke-width="11" '
    'stroke-linecap="round" stroke-linejoin="round"/>'
    '</svg>'
)

@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        http_client_mod = sys.modules.get("api.http_client")
        if http_client_mod is not None:
            await http_client_mod.close_shared_client()


_VERIFIED_SHEET_HEADERS: dict[tuple[str, str], float] = {}
_VERIFIED_HEADERS_TTL_SECONDS = 3600.0


def clear_verified_sheet_headers_cache() -> None:
    _VERIFIED_SHEET_HEADERS.clear()


def _is_sheet_network_or_config_error(warning: Optional[str]) -> bool:
    if not warning:
        return False
    lower = warning.lower()
    return (
        "network error" in lower
        or "timed out" in lower
        or "timeout" in lower
        or "not configured" in lower
    )


_STATIC_CACHE_CONTROL = "public, max-age=86400"


@dataclass(frozen=True)
class _StaticAsset:
    body: bytes
    media_type: str
    etag: str
    headers: dict[str, str]


def _make_static_asset(body: bytes, media_type: str) -> _StaticAsset:
    etag = f'"{hashlib.sha256(body).hexdigest()[:16]}"'
    return _StaticAsset(
        body=body,
        media_type=media_type,
        etag=etag,
        headers={
            "Cache-Control": _STATIC_CACHE_CONTROL,
            "ETag": etag,
        },
    )


def _etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    if not if_none_match:
        return False
    raw = if_none_match.strip()
    if raw == "*":
        return True
    target = etag[2:] if etag.startswith("W/") else etag
    for candidate in raw.split(","):
        token = candidate.strip()
        if token.startswith("W/"):
            token = token[2:]
        if token == target:
            return True
    return False


def _serve_static_asset(request: Request, asset: _StaticAsset) -> Response:
    if _etag_matches(request.headers.get("if-none-match"), asset.etag):
        return Response(status_code=304, headers=asset.headers)
    return Response(content=asset.body, media_type=asset.media_type, headers=asset.headers)


_MANIFEST_BYTES = json.dumps(
    {
        "name": "Daily Reflection",
        "short_name": "Reflection",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#eef1e9",
        "theme_color": "#577023",
        "icons": [
            {
                "src": "/icon.svg",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any maskable",
            },
            {
                "src": "/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
            },
            {
                "src": "/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
            },
        ],
    },
    separators=(",", ":"),
).encode("utf-8")

_STATIC_MANIFEST = _make_static_asset(_MANIFEST_BYTES, "application/manifest+json")
_STATIC_ICON_SVG = _make_static_asset(ICON_SVG.encode("utf-8"), "image/svg+xml")
_STATIC_ICON_192 = _make_static_asset((ASSETS_DIR / "icon-192.png").read_bytes(), "image/png")
_STATIC_ICON_512 = _make_static_asset((ASSETS_DIR / "icon-512.png").read_bytes(), "image/png")


class PersistRefreshedSessionMiddleware:
    """Pure ASGI middleware that appends Set-Cookie only when OAuth tokens refreshed."""

    def __init__(self, asgi_app: ASGIApp) -> None:
        self.app = asgi_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message.get("type") == "http.response.start":
                state = scope.get("state")
                refreshed = (
                    state.get("refreshed_session")
                    if isinstance(state, dict)
                    else None
                )
                if refreshed:
                    raw_headers = list(message.get("headers") or ())
                    raw_headers.append(
                        (b"set-cookie", auth.build_session_cookie_header(refreshed))
                    )
                    message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)


app = FastAPI(
    title="Daily Reflection Helper",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=_lifespan,
)
app.add_middleware(PersistRefreshedSessionMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=500)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

SYMPTOM_OPTIONS: list[str] = [
    "Nausea",
    "Muscle Twitching",
    "Palpitations",
    "Fatigue",
    "Apathy",
    "Lack of Pleasure",
    "Heart Rate Variability",
    "Low Appetite",
    "Headache",
    "Sweating",
    "Temperature Dysregulation",
]

EXTRA_METRIC_KEYS: tuple[str, ...] = (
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

EXTRA_METRIC_LABELS: dict[str, str] = {
    "resting_hr_bpm": "Resting HR (bpm)",
    "sleep_deep_min": "Sleep Deep (min)",
    "sleep_rem_min": "Sleep REM (min)",
    "sleep_awake_min": "Sleep Awake (min)",
    "sleep_efficiency_pct": "Sleep Efficiency (%)",
    "skin_temp_delta_c": "Skin Temp Delta (°C)",
    "respiratory_rate": "Respiratory Rate",
    "spo2_pct": "SpO2 (%)",
    "steps": "Steps",
    "sleep_light_min": "Sleep Light (min)",
    "active_zone_minutes": "Active Zone Minutes",
    "exercises": "Exercises",
    "hr_min_bpm": "HR Min (bpm)",
    "hr_avg_bpm": "HR Avg (bpm)",
    "hr_max_bpm": "HR Max (bpm)",
}


@app.exception_handler(auth.AuthRedirectError)
async def handle_auth_redirect(
    request: Request,
    exc: auth.AuthRedirectError,
) -> RedirectResponse:
    response = RedirectResponse(url="/auth/login", status_code=303)
    if exc.clear_cookie:
        auth.clear_session_cookie(response)
    return response


@app.get("/healthz")
async def healthz() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.get("/manifest.webmanifest")
async def pwa_manifest(request: Request) -> Response:
    return _serve_static_asset(request, _STATIC_MANIFEST)


@app.get("/icon.svg")
@app.get("/favicon.ico")
async def icon_svg(request: Request) -> Response:
    return _serve_static_asset(request, _STATIC_ICON_SVG)


@app.get("/icon-192.png")
async def icon_192(request: Request) -> Response:
    return _serve_static_asset(request, _STATIC_ICON_192)


@app.get("/icon-512.png")
async def icon_512(request: Request) -> Response:
    return _serve_static_asset(request, _STATIC_ICON_512)


@app.get("/auth/login")
async def login() -> RedirectResponse:
    state = f"health:{secrets.token_urlsafe(24)}"
    auth_url = auth.build_google_auth_url(state=state, scopes=auth.HEALTH_OAUTH_SCOPES)
    response = RedirectResponse(url=auth_url, status_code=302)
    response.set_cookie(
        key=auth.OAUTH_STATE_COOKIE,
        value=state,
        max_age=600,
        httponly=True,
        secure=auth.is_secure_cookie(),
        samesite="lax",
        path="/",
    )
    return response


@app.get("/auth/callback")
async def auth_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
) -> Any:
    if error:
        return HTMLResponse(
            content=f"<h1>Authentication Cancelled</h1><p>{error}</p><p><a href='/auth/login'>Try again</a></p>",
            status_code=400,
        )

    expected_state = request.cookies.get(auth.OAUTH_STATE_COOKIE)
    if not state or not expected_state or not hmac.compare_digest(state, expected_state):
        return HTMLResponse(
            content="<h1>Invalid OAuth State</h1><p>Please try signing in again.</p><p><a href='/auth/login'>Sign in</a></p>",
            status_code=400,
        )

    purpose = state.split(":", 1)[0] if ":" in state else ""
    if purpose not in {"health", "sheets"}:
        return HTMLResponse(
            content="<h1>Invalid OAuth State</h1><p>Please try signing in again.</p><p><a href='/auth/login'>Sign in</a></p>",
            status_code=400,
        )

    if not code:
        return HTMLResponse(
            content="<h1>Missing Authorization Code</h1><p><a href='/auth/login'>Try again</a></p>",
            status_code=400,
        )

    shared_client = _get_submodule("http_client").get_shared_client()
    tokens = await auth.exchange_code_for_tokens(code, client=shared_client)
    access_token = tokens.get("access_token")
    if not access_token:
        return HTMLResponse(
            content="<h1>Token Exchange Failed</h1><p>No access token returned.</p>",
            status_code=502,
        )

    email = auth.extract_email_from_id_token(tokens.get("id_token")) or ""
    if not email:
        userinfo = await auth.fetch_userinfo(access_token, client=shared_client)
        email = userinfo.get("email", "")
    if not auth.is_email_allowed(email):
        denied = HTMLResponse(
            content="<h1>403 Forbidden</h1><p>This Google account is not authorized to use this app.</p>",
            status_code=403,
        )
        denied.delete_cookie(key=auth.OAUTH_STATE_COOKIE, path="/")
        return denied

    expires_in = int(tokens.get("expires_in", 3600))
    expires_at = int(time.time() + expires_in)

    if purpose == "health":
        partial_session = {
            "email": email,
            "health_access_token": access_token,
            "health_refresh_token": tokens.get("refresh_token", ""),
            "health_expires_at": expires_at,
        }
        next_state = f"sheets:{secrets.token_urlsafe(24)}"
        sheets_auth_url = auth.build_google_auth_url(
            state=next_state,
            scopes=auth.SHEETS_OAUTH_SCOPES,
            login_hint=email,
        )
        response = RedirectResponse(url=sheets_auth_url, status_code=303)
        auth.set_session_cookie(response, partial_session)
        response.set_cookie(
            key=auth.OAUTH_STATE_COOKIE,
            value=next_state,
            max_age=600,
            httponly=True,
            secure=auth.is_secure_cookie(),
            samesite="lax",
            path="/",
        )
        return response

    raw_session = request.cookies.get(auth.COOKIE_NAME)
    existing = auth.decrypt_session(raw_session) if raw_session else None
    if (
        not existing
        or not existing.get("health_access_token")
        or (existing.get("email") or "").strip().lower() != email.strip().lower()
    ):
        restart = RedirectResponse(url="/auth/login", status_code=303)
        auth.clear_session_cookie(restart)
        restart.delete_cookie(
            key=auth.OAUTH_STATE_COOKIE,
            path="/",
            httponly=True,
            secure=auth.is_secure_cookie(),
            samesite="lax",
        )
        return restart

    session_data = {
        **existing,
        "email": email,
        "sheets_access_token": access_token,
        "sheets_refresh_token": tokens.get("refresh_token", ""),
        "sheets_expires_at": expires_at,
    }

    response = RedirectResponse(url="/", status_code=303)
    auth.set_session_cookie(response, session_data)
    response.delete_cookie(
        key=auth.OAUTH_STATE_COOKIE,
        path="/",
        httponly=True,
        secure=auth.is_secure_cookie(),
        samesite="lax",
    )
    return response


@app.post("/auth/logout")
async def logout() -> HTMLResponse:
    response = HTMLResponse(
        content=(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Signed Out</title></head>"
            "<body style='font-family:system-ui,sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem;'>"
            "<h1>Signed Out</h1>"
            "<p>Your session cookie has been cleared.</p>"
            "<p><a href='/auth/login'>Sign in with Google</a></p>"
            "</body></html>"
        ),
        status_code=200,
    )
    auth.clear_session_cookie(response)
    return response


@app.get("/bridge")
async def bridge_entry(
    ts: str = "",
    date: str = "",
    bedtime: str = "",
    wake_time: str = "",
    hours_slept: str = "",
    hrv_ms: str = "",
    extra: str = "",
    sig: str = "",
) -> Any:
    if not auth.verify_bridge_signature(
        ts=ts,
        date_str=date,
        bedtime=bedtime,
        wake_time=wake_time,
        hours_slept=hours_slept,
        hrv_ms=hrv_ms,
        sig=sig,
        extra=extra,
    ):
        return HTMLResponse(
            content="<h1>403 Forbidden</h1><p>Invalid or expired bridge signature.</p>",
            status_code=403,
        )

    allowed_email = os.getenv("ALLOWED_EMAIL", "").strip()
    if not allowed_email:
        return HTMLResponse(
            content="<h1>500 Configuration Error</h1><p>ALLOWED_EMAIL is not configured.</p>",
            status_code=500,
        )

    extra_data: dict[str, str] = {}
    if extra:
        try:
            parsed_extra = json.loads(extra)
            if isinstance(parsed_extra, dict):
                for key in EXTRA_METRIC_KEYS:
                    val = parsed_extra.get(key)
                    if val is not None:
                        cleaned_val = str(val).strip()
                        if cleaned_val:
                            extra_data[key] = cleaned_val[:200]
        except ValueError:
            pass

    session_data = {
        "mode": "bridge",
        "email": allowed_email,
        "expires_at": int(time.time() + 12 * 3600),
        "bridge_biometrics": {
            "date": date.strip(),
            "bedtime": bedtime.strip(),
            "wake_time": wake_time.strip(),
            "hours_slept": hours_slept.strip(),
            "hrv_ms": hrv_ms.strip(),
            **extra_data,
        },
    }
    response = RedirectResponse(url="/", status_code=303)
    auth.set_session_cookie(response, session_data)
    return response


@app.get("/api/biometrics/extra")
async def api_biometrics_extra(
    request: Request,
    target_date: Optional[str] = None,
) -> JSONResponse:
    try:
        session = await auth.get_valid_health_session(request)
    except auth.AuthRedirectError as exc:
        resp = JSONResponse({"error": "Authentication required"}, status_code=401)
        if exc.clear_cookie:
            auth.clear_session_cookie(resp)
        return resp

    parsed_date: Optional[_date] = None
    if target_date is not None and target_date.strip() != "":
        raw_date = target_date.strip()
        if not _DATE_RE.match(raw_date):
            return JSONResponse(
                {"error": "Invalid target_date format (expected YYYY-MM-DD)."},
                status_code=400,
            )
        try:
            parsed_date = _date.fromisoformat(raw_date)
        except ValueError:
            return JSONResponse(
                {"error": "Invalid calendar date for target_date."},
                status_code=400,
            )

    health_mod = _get_submodule("health")
    if session.get("mode") == "bridge":
        bio = session.get("bridge_biometrics") or {}
        fallback_date = (
            parsed_date.isoformat()
            if parsed_date is not None
            else health_mod.get_local_date()[0].isoformat()
        )
        metrics = {
            k: str(bio.get(k, "")).strip()[:200]
            for k in EXTRA_METRIC_KEYS
            if str(bio.get(k, "")).strip()
        }
        return JSONResponse(
            {"date": bio.get("date") or fallback_date, "metrics": metrics, "failed": []},
            headers={"Cache-Control": "no-store"},
        )

    shared_client = _get_submodule("http_client").get_shared_client()
    extra_res = await health_mod.fetch_extra_biometrics(
        session["health_access_token"],
        target_date=parsed_date,
        client=shared_client,
    )
    return JSONResponse(
        {"date": extra_res.date_str, "metrics": extra_res.metrics, "failed": extra_res.failed},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/", response_class=HTMLResponse)
async def index(
    request: Request,
    session: dict[str, Any] = Depends(auth.get_valid_session),
) -> HTMLResponse:
    health_mod = _get_submodule("health")
    sheets_mod = _get_submodule("sheets")
    today, _tz = health_mod.get_local_date()
    today_str = today.isoformat()

    if session.get("mode") == "bridge":
        bio = session.get("bridge_biometrics") or {}
        bio_date = bio.get("date") or today_str
        bedtime_val = bio.get("bedtime") or None
        wake_val = bio.get("wake_time") or None
        hours_val: Optional[float] = None
        if bio.get("hours_slept"):
            try:
                hours_val = round(float(bio["hours_slept"]), 2)
            except ValueError:
                hours_val = None
        hrv_val: Optional[float] = None
        if bio.get("hrv_ms"):
            try:
                hrv_val = round(float(bio["hrv_ms"]), 1)
            except ValueError:
                hrv_val = None

        sleep_autofilled = bool(bedtime_val or wake_val or hours_val is not None)
        hrv_autofilled = hrv_val is not None
        bio_warnings: list[str] = []
        if not sleep_autofilled:
            bio_warnings.append(
                "No sleep data received from Health Connect yet. You can enter it manually."
            )
        if not hrv_autofilled:
            bio_warnings.append(
                "No HRV data received from Health Connect yet. You can enter it manually."
            )

        biometrics = health_mod.BiometricsResult(
            date_str=bio_date,
            bedtime=bedtime_val,
            wake_time=wake_val,
            hours_slept=hours_val,
            hrv_ms=hrv_val,
            sleep_autofilled=sleep_autofilled,
            hrv_autofilled=hrv_autofilled,
            warnings=bio_warnings,
        )

        if sheets_mod.is_webhook_configured():
            shared_client = _get_submodule("http_client").get_shared_client()
            already_logged, check_warning = await sheets_mod.check_already_logged_via_webhook(
                bio_date,
                client=shared_client,
            )
            sheet_warnings = [check_warning] if check_warning else []
        else:
            already_logged = False
            sheet_warnings = ["SHEETS_WEBHOOK_URL is not configured for bridge mode."]

        today_str = bio_date
    else:
        import asyncio

        shared_client = _get_submodule("http_client").get_shared_client()

        async def _sync_sheets() -> tuple[bool, list[str]]:
            sid = os.getenv("SPREADSHEET_ID", "").strip()
            sheet_name = os.getenv("SHEET_NAME", "Reflections").strip() or "Reflections"
            cache_key = (sid, sheet_name)
            now_mono = time.monotonic()
            headers_cached = bool(
                sid
                and cache_key in _VERIFIED_SHEET_HEADERS
                and (now_mono - _VERIFIED_SHEET_HEADERS[cache_key]) < _VERIFIED_HEADERS_TTL_SECONDS
            )

            headers_warning: Optional[str] = None
            if not headers_cached:
                headers_ok, headers_warning = await sheets_mod.ensure_headers(
                    session["sheets_access_token"],
                    client=shared_client,
                )
                if headers_ok and sid:
                    if len(_VERIFIED_SHEET_HEADERS) >= 64:
                        _VERIFIED_SHEET_HEADERS.clear()
                    _VERIFIED_SHEET_HEADERS[cache_key] = now_mono
                elif not headers_ok and _is_sheet_network_or_config_error(headers_warning):
                    return False, [headers_warning] if headers_warning else []

            already, check_warning = await sheets_mod.check_already_logged(
                session["sheets_access_token"],
                today_str,
                client=shared_client,
            )
            sheet_warnings_inner: list[str] = []
            for msg in (headers_warning, check_warning):
                if msg and msg not in sheet_warnings_inner:
                    sheet_warnings_inner.append(msg)
            return already, sheet_warnings_inner

        biometrics, (already_logged, sheet_warnings) = await asyncio.gather(
            health_mod.fetch_core_biometrics(
                session["health_access_token"],
                target_date=today,
                client=shared_client,
            ),
            _sync_sheets(),
        )

    warnings = list(biometrics.warnings)
    for msg in sheet_warnings:
        if msg not in warnings:
            warnings.append(msg)

    form_values = {
        "date": biometrics.date_str,
        "bedtime": biometrics.bedtime or "",
        "wake_time": biometrics.wake_time or "",
        "hours_slept": f"{biometrics.hours_slept:.2f}" if biometrics.hours_slept is not None else "",
        "hrv_ms": f"{biometrics.hrv_ms:.1f}" if biometrics.hrv_ms is not None else "",
        "anxiety": "",
        "sensitivity": "",
        "outlook": "",
        "mental_speed": "",
        "symptoms": [],
        "symptoms_other": "",
        "medication_change": "",
        "notes": "",
    }

    is_bridge = session.get("mode") == "bridge"
    if is_bridge:
        bio = session.get("bridge_biometrics") or {}
        extra_metrics = {key: str(bio.get(key, "")).strip()[:200] for key in EXTRA_METRIC_KEYS}
    else:
        extra_metrics = {
            "resting_hr_bpm": "",
            "sleep_deep_min": str(biometrics.sleep_deep_min) if biometrics.sleep_deep_min is not None else "",
            "sleep_rem_min": str(biometrics.sleep_rem_min) if biometrics.sleep_rem_min is not None else "",
            "sleep_awake_min": str(biometrics.sleep_awake_min) if biometrics.sleep_awake_min is not None else "",
            "sleep_efficiency_pct": f"{biometrics.sleep_efficiency_pct:.1f}" if biometrics.sleep_efficiency_pct is not None else "",
            "skin_temp_delta_c": "",
            "respiratory_rate": "",
            "spo2_pct": "",
            "steps": "",
            "sleep_light_min": str(biometrics.sleep_light_min) if biometrics.sleep_light_min is not None else "",
            "active_zone_minutes": "",
            "exercises": "",
            "hr_min_bpm": "",
            "hr_avg_bpm": "",
            "hr_max_bpm": "",
        }
    extra_metrics_count = sum(1 for v in extra_metrics.values() if v)

    return get_templates().TemplateResponse(
        request=request,
        name="index.html",
        context={
            "date_str": today_str,
            "email": session["email"],
            "csrf_token": auth.generate_csrf_token(session["email"]),
            "already_logged": already_logged,
            "warnings": warnings,
            "errors": {},
            "sleep_autofilled": biometrics.sleep_autofilled,
            "hrv_autofilled": biometrics.hrv_autofilled,
            "symptom_options": SYMPTOM_OPTIONS,
            "form_values": form_values,
            "extra_metrics": extra_metrics,
            "extra_metric_labels": EXTRA_METRIC_LABELS,
            "extra_metrics_count": extra_metrics_count,
            "async_extra_metrics": not is_bridge,
        },
    )


def _validate_scale(
    raw_value: str,
    label: str,
    min_val: int,
    max_val: int,
) -> tuple[str, Optional[str]]:
    text = raw_value.strip()
    if text == "":
        return "", f"Select a rating for {label} ({min_val}–{max_val})."
    try:
        num = int(text)
    except ValueError:
        return text, f"{label} must be a whole number between {min_val} and {max_val}."
    if not (min_val <= num <= max_val):
        return text, f"{label} must be between {min_val} and {max_val}."
    return str(num), None


def _validate_submission(
    date_val: str,
    bedtime: str,
    wake_time: str,
    hours_slept: str,
    hrv_ms: str,
    anxiety: str,
    sensitivity: str,
    outlook: str,
    mental_speed: str,
    symptoms: list[str],
    symptoms_other: str,
    medication_change: str,
    notes: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    errors: dict[str, str] = {}
    allowed_symptoms = set(SYMPTOM_OPTIONS)
    cleaned_symptoms: list[str] = []
    seen: set[str] = set()
    for item in symptoms:
        text = item.strip()
        if text in allowed_symptoms and text not in seen:
            cleaned_symptoms.append(text)
            seen.add(text)

    cleaned: dict[str, Any] = {
        "date": date_val.strip(),
        "bedtime": bedtime.strip(),
        "wake_time": wake_time.strip(),
        "hours_slept": hours_slept.strip(),
        "hrv_ms": hrv_ms.strip(),
        "anxiety": anxiety.strip(),
        "sensitivity": sensitivity.strip(),
        "outlook": outlook.strip(),
        "mental_speed": mental_speed.strip(),
        "symptoms": cleaned_symptoms,
        "symptoms_other": symptoms_other.strip(),
        "medication_change": medication_change.strip(),
        "notes": notes.strip(),
    }

    if not _DATE_RE.match(cleaned["date"]):
        errors["date"] = "Enter a valid date in YYYY-MM-DD format."
    if not _TIME_RE.match(cleaned["bedtime"]):
        errors["bedtime"] = "Enter a valid bedtime in HH:MM format."
    if not _TIME_RE.match(cleaned["wake_time"]):
        errors["wake_time"] = "Enter a valid wake time in HH:MM format."

    try:
        hours_float = float(cleaned["hours_slept"])
        if not (0.0 <= hours_float <= 24.0):
            errors["hours_slept"] = "Hours slept must be between 0 and 24."
        else:
            cleaned["hours_slept"] = f"{round(hours_float, 2):.2f}"
    except ValueError:
        errors["hours_slept"] = "Enter a numeric value for hours slept."

    if cleaned["hrv_ms"]:
        try:
            hrv_float = float(cleaned["hrv_ms"])
            if not (0.0 <= hrv_float <= 500.0):
                errors["hrv_ms"] = "HRV must be between 0 and 500 ms."
            else:
                cleaned["hrv_ms"] = f"{round(hrv_float, 1):.1f}"
        except ValueError:
            errors["hrv_ms"] = "Enter a numeric value for HRV (ms)."

    for key, label, hi in (
        ("anxiety", "Anxiety", 5),
        ("sensitivity", "Sensitivity", 5),
        ("outlook", "Outlook", 10),
        ("mental_speed", "Mental Speed or Decisiveness", 10),
    ):
        val, err = _validate_scale(cleaned[key], label, 0, hi)
        cleaned[key] = val
        if err:
            errors[key] = err

    if not cleaned["notes"]:
        errors["notes"] = "Enter reflection notes (at least a few words about today)."

    return cleaned, errors


@app.post("/submit", response_class=HTMLResponse)
async def submit(
    request: Request,
    csrf_token: str = Form(""),
    date: str = Form(""),
    bedtime: str = Form(""),
    wake_time: str = Form(""),
    hours_slept: str = Form(""),
    hrv_ms: str = Form(""),
    anxiety: str = Form(""),
    sensitivity: str = Form(""),
    outlook: str = Form(""),
    mental_speed: str = Form(""),
    symptoms: List[str] = Form(default=[]),
    symptoms_other: str = Form(""),
    medication_change: str = Form(""),
    notes: str = Form(""),
    resting_hr_bpm: str = Form(""),
    sleep_deep_min: str = Form(""),
    sleep_rem_min: str = Form(""),
    sleep_awake_min: str = Form(""),
    sleep_efficiency_pct: str = Form(""),
    skin_temp_delta_c: str = Form(""),
    respiratory_rate: str = Form(""),
    spo2_pct: str = Form(""),
    steps: str = Form(""),
    sleep_light_min: str = Form(""),
    active_zone_minutes: str = Form(""),
    exercises: str = Form(""),
    hr_min_bpm: str = Form(""),
    hr_avg_bpm: str = Form(""),
    hr_max_bpm: str = Form(""),
    session: dict[str, Any] = Depends(auth.get_valid_sheets_session),
) -> HTMLResponse:
    if not auth.verify_csrf_token(session["email"], csrf_token):
        return HTMLResponse(
            content="<h1>403 Forbidden</h1><p>Invalid CSRF token. Please reload the form and try again.</p>",
            status_code=403,
        )

    extra_metrics: dict[str, str] = {
        "resting_hr_bpm": resting_hr_bpm.strip(),
        "sleep_deep_min": sleep_deep_min.strip(),
        "sleep_rem_min": sleep_rem_min.strip(),
        "sleep_awake_min": sleep_awake_min.strip(),
        "sleep_efficiency_pct": sleep_efficiency_pct.strip(),
        "skin_temp_delta_c": skin_temp_delta_c.strip(),
        "respiratory_rate": respiratory_rate.strip(),
        "spo2_pct": spo2_pct.strip(),
        "steps": steps.strip(),
        "sleep_light_min": sleep_light_min.strip(),
        "active_zone_minutes": active_zone_minutes.strip(),
        "exercises": exercises.strip()[:200],
        "hr_min_bpm": hr_min_bpm.strip(),
        "hr_avg_bpm": hr_avg_bpm.strip(),
        "hr_max_bpm": hr_max_bpm.strip(),
    }
    extra_metrics_count = sum(1 for v in extra_metrics.values() if v)

    cleaned, errors = _validate_submission(
        date_val=date,
        bedtime=bedtime,
        wake_time=wake_time,
        hours_slept=hours_slept,
        hrv_ms=hrv_ms,
        anxiety=anxiety,
        sensitivity=sensitivity,
        outlook=outlook,
        mental_speed=mental_speed,
        symptoms=symptoms,
        symptoms_other=symptoms_other,
        medication_change=medication_change,
        notes=notes,
    )

    health_mod = _get_submodule("health")
    if errors:
        return get_templates().TemplateResponse(
            request=request,
            name="index.html",
            context={
                "date_str": cleaned["date"] or health_mod.get_local_date()[0].isoformat(),
                "email": session["email"],
                "csrf_token": auth.generate_csrf_token(session["email"]),
                "already_logged": False,
                "warnings": [],
                "errors": errors,
                "sleep_autofilled": False,
                "hrv_autofilled": False,
                "symptom_options": SYMPTOM_OPTIONS,
                "form_values": cleaned,
                "extra_metrics": extra_metrics,
                "extra_metric_labels": EXTRA_METRIC_LABELS,
                "extra_metrics_count": extra_metrics_count,
                "async_extra_metrics": False,
            },
            status_code=422,
        )

    forms_mod = _get_submodule("forms")
    sheets_mod = _get_submodule("sheets")
    shared_client = _get_submodule("http_client").get_shared_client()
    doctor_result = await forms_mod.submit_doctor_form(
        cleaned,
        timeout=forms_mod.DOCTOR_FORM_TIMEOUT_SECONDS,
    )

    symptom_parts = list(cleaned["symptoms"])
    if cleaned["symptoms_other"]:
        symptom_parts.append(f"Other: {cleaned['symptoms_other']}")
    symptoms_display = ", ".join(symptom_parts)

    _today, tz = health_mod.get_local_date()
    submitted_at = datetime.now(tz).isoformat(timespec="seconds")
    row_values = [
        cleaned["date"],
        cleaned["bedtime"],
        cleaned["wake_time"],
        cleaned["hours_slept"],
        cleaned["hrv_ms"],
        cleaned["anxiety"],
        cleaned["sensitivity"],
        cleaned["outlook"],
        cleaned["mental_speed"],
        symptoms_display,
        cleaned["medication_change"],
        cleaned["notes"],
        "Yes" if doctor_result.submitted else "No",
        submitted_at,
        *[extra_metrics[k] for k in EXTRA_METRIC_KEYS],
    ]
    if session.get("mode") == "bridge" or (
        not session.get("sheets_access_token") and sheets_mod.is_webhook_configured()
    ):
        sheets_saved, sheets_error = await sheets_mod.append_reflection_via_webhook(
            row_values,
            client=shared_client,
        )
    else:
        sheets_saved, sheets_error = await sheets_mod.append_reflection(
            session["sheets_access_token"],
            row_values,
            client=shared_client,
        )

    if sheets_saved:
        clear_recent_rows_cache()

    return get_templates().TemplateResponse(
        request=request,
        name="success.html",
        context={
            "submission": cleaned,
            "symptoms_display": symptoms_display,
            "sheets_saved": sheets_saved,
            "sheets_error": sheets_error,
            "doctor_result": doctor_result,
            "extra_metrics": extra_metrics,
            "extra_metric_labels": EXTRA_METRIC_LABELS,
            "extra_metrics_count": extra_metrics_count,
        },
    )


_RECENT_ROWS_CACHE_TTL_SECONDS = 60.0
_RECENT_ROWS_CACHE_MAX_ENTRIES = 16
_RECENT_ROWS_CACHE: dict[tuple[Any, ...], tuple[float, list[list[str]]]] = {}


def clear_recent_rows_cache() -> None:
    _RECENT_ROWS_CACHE.clear()


def _recent_rows_cache_key(session: dict[str, Any], limit: int) -> tuple[Any, ...]:
    sheets_mod = _get_submodule("sheets")
    sid, name = sheets_mod._get_sheet_config()
    webhook_url = os.getenv("SHEETS_WEBHOOK_URL", "").strip()
    webhook_secret = os.getenv("SHEETS_WEBHOOK_SECRET", "")
    token = str(session.get("sheets_access_token") or "")
    token_fp = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16] if token else ""
    return (
        session.get("mode", "oauth"),
        sid,
        name,
        limit,
        webhook_url,
        webhook_secret,
        token_fp,
        sheets_mod.read_reflections_via_webhook,
        sheets_mod.read_reflections,
    )


async def _load_recent_rows_with_meta(
    session: dict[str, Any],
    limit: int = 60,
    bypass_cache: bool = False,
    client: Optional[Any] = None,
) -> tuple[list[list[str]], Optional[str], bool]:
    sheets_mod = _get_submodule("sheets")
    cache_key = _recent_rows_cache_key(session, limit)
    now = time.monotonic()
    if not bypass_cache:
        cached = _RECENT_ROWS_CACHE.get(cache_key)
        if cached is not None:
            cached_at, cached_rows = cached
            if now - cached_at <= _RECENT_ROWS_CACHE_TTL_SECONDS:
                return list(cached_rows), None, False
            _RECENT_ROWS_CACHE.pop(cache_key, None)

    shared_client = (
        client if client is not None else _get_submodule("http_client").get_shared_client()
    )
    rows: list[list[str]]
    err: Optional[str]
    webhook_failed = False

    if session.get("mode") != "bridge" and session.get("sheets_access_token"):
        rows, err = await sheets_mod.read_reflections(
            session["sheets_access_token"],
            limit=limit,
            client=shared_client,
        )
        if err and sheets_mod.is_webhook_configured():
            wh_rows, wh_err = await sheets_mod.read_reflections_via_webhook(
                limit=limit,
                client=shared_client,
            )
            if not wh_err:
                rows, err = wh_rows, None
            else:
                rows, webhook_failed = [], True
    elif sheets_mod.is_webhook_configured():
        rows, err = await sheets_mod.read_reflections_via_webhook(limit=limit, client=shared_client)
        webhook_failed = bool(err)
    else:
        return [], "Neither SHEETS_WEBHOOK_URL nor a Google Sheets token is available.", False

    if err is None:
        if cache_key not in _RECENT_ROWS_CACHE and len(_RECENT_ROWS_CACHE) >= _RECENT_ROWS_CACHE_MAX_ENTRIES:
            oldest_key = min(_RECENT_ROWS_CACHE, key=lambda k: _RECENT_ROWS_CACHE[k][0])
            _RECENT_ROWS_CACHE.pop(oldest_key, None)
        _RECENT_ROWS_CACHE[cache_key] = (now, rows)
        return list(rows), None, False

    return rows, err, webhook_failed


async def _load_recent_rows(
    session: dict[str, Any],
    limit: int = 60,
    bypass_cache: bool = False,
    client: Optional[Any] = None,
) -> tuple[list[list[str]], Optional[str]]:
    rows, err, _webhook_failed = await _load_recent_rows_with_meta(
        session,
        limit=limit,
        bypass_cache=bypass_cache,
        client=client,
    )
    return rows, err


@app.get("/insights", response_class=HTMLResponse)
async def insights_page(
    request: Request,
    session: dict[str, Any] = Depends(auth.get_valid_sheets_session),
) -> HTMLResponse:
    health_mod = _get_submodule("health")
    insights_mod = _get_submodule("insights")
    today, _tz = health_mod.get_local_date()
    cutoff_30_str = (today - timedelta(days=29)).isoformat()
    today_str = today.isoformat()
    shared_client = _get_submodule("http_client").get_shared_client()
    raw_rows, load_error = await _load_recent_rows(session, client=shared_client)
    entries = insights_mod.parse_sheet_rows(raw_rows, min_date=cutoff_30_str, max_date=today_str)
    stats = insights_mod.compute_trend_stats(entries, today=today)

    return get_templates().TemplateResponse(
        request=request,
        name="insights.html",
        context={
            "email": session["email"],
            "csrf_token": auth.generate_csrf_token(session["email"]),
            "stats": stats,
            "load_error": load_error,
            "llm_error": None,
            "summary_html": "",
            "summary_md": "",
            "model_label": "",
            "digest_saved": None,
            "digest_save_error": None,
            "llm_provider": os.getenv("LLM_PROVIDER", "gemini").strip().lower(),
            "llm_model": os.getenv("LLM_MODEL", "").strip()
            or insights_mod.DEFAULT_MODELS.get(
                os.getenv("LLM_PROVIDER", "gemini").strip().lower(),
                "gemini-4-neon",
            ),
        },
    )


@app.post("/insights/generate", response_class=HTMLResponse)
async def insights_generate(
    request: Request,
    csrf_token: str = Form(""),
    save_to_sheet: str = Form(""),
    session: dict[str, Any] = Depends(auth.get_valid_sheets_session),
) -> HTMLResponse:
    if not auth.verify_csrf_token(session["email"], csrf_token):
        return HTMLResponse(
            content="<h1>403 Forbidden</h1><p>Invalid CSRF token. Please reload the page and try again.</p>",
            status_code=403,
        )

    health_mod = _get_submodule("health")
    insights_mod = _get_submodule("insights")
    sheets_mod = _get_submodule("sheets")
    today, _tz = health_mod.get_local_date()
    cutoff_30_str = (today - timedelta(days=29)).isoformat()
    today_str = today.isoformat()
    shared_client = _get_submodule("http_client").get_shared_client()
    raw_rows, load_error, webhook_failed = await _load_recent_rows_with_meta(
        session,
        client=shared_client,
    )
    entries = insights_mod.parse_sheet_rows(raw_rows, min_date=cutoff_30_str, max_date=today_str)
    stats = insights_mod.compute_trend_stats(entries, today=today)

    summary_html = ""
    summary_md = ""
    model_label = ""
    llm_error: Optional[str] = None
    digest_saved: Optional[bool] = None
    digest_save_error: Optional[str] = None

    if not load_error:
        sys_prompt, usr_prompt = insights_mod.build_insights_prompt(stats, entries)
        llm_res = await insights_mod.generate_llm_summary(sys_prompt, usr_prompt, client=shared_client)
        model_label = f"{llm_res.provider}/{llm_res.model}" if llm_res.model else llm_res.provider
        if llm_res.error:
            llm_error = llm_res.error
        else:
            summary_md = llm_res.text
            summary_html = insights_mod.render_markdown_to_html(summary_md)
            if save_to_sheet.lower() in {"1", "true", "yes", "on"}:
                digest_row = [
                    stats.as_of_date,
                    "on_demand",
                    model_label,
                    f"{stats.entries_7d} / {stats.entries_30d}",
                    summary_md,
                    json.dumps(stats.to_snapshot_dict(), separators=(",", ":")),
                ]
                has_sheets_token = bool(session.get("sheets_access_token"))
                if session.get("mode") != "bridge" and has_sheets_token:
                    digest_saved, digest_save_error = await sheets_mod.append_digest(
                        session["sheets_access_token"],
                        digest_row,
                        client=shared_client,
                    )
                    if not digest_saved and sheets_mod.is_webhook_configured() and not webhook_failed:
                        wh_saved, wh_err = await sheets_mod.append_digest_via_webhook(
                            digest_row,
                            client=shared_client,
                        )
                        if wh_saved:
                            digest_saved, digest_save_error = wh_saved, wh_err
                elif sheets_mod.is_webhook_configured() and not webhook_failed:
                    digest_saved, digest_save_error = await sheets_mod.append_digest_via_webhook(
                        digest_row,
                        client=shared_client,
                    )
                    if not digest_saved and has_sheets_token:
                        direct_saved, direct_err = await sheets_mod.append_digest(
                            session["sheets_access_token"],
                            digest_row,
                            client=shared_client,
                        )
                        if direct_saved:
                            digest_saved, digest_save_error = direct_saved, direct_err
                elif has_sheets_token:
                    digest_saved, digest_save_error = await sheets_mod.append_digest(
                        session["sheets_access_token"],
                        digest_row,
                        client=shared_client,
                    )

    return get_templates().TemplateResponse(
        request=request,
        name="insights.html",
        context={
            "email": session["email"],
            "csrf_token": auth.generate_csrf_token(session["email"]),
            "stats": stats,
            "load_error": load_error,
            "llm_error": llm_error,
            "summary_html": summary_html,
            "summary_md": summary_md,
            "model_label": model_label,
            "digest_saved": digest_saved,
            "digest_save_error": digest_save_error,
            "llm_provider": os.getenv("LLM_PROVIDER", "gemini").strip().lower(),
            "llm_model": os.getenv("LLM_MODEL", "").strip()
            or insights_mod.DEFAULT_MODELS.get(
                os.getenv("LLM_PROVIDER", "gemini").strip().lower(),
                "gemini-4-neon",
            ),
        },
    )


@app.post("/api/digest/weekly")
async def weekly_digest(request: Request) -> JSONResponse:
    expected_secret = os.getenv("DIGEST_CRON_SECRET", "").strip()
    if not expected_secret:
        return JSONResponse(
            {"ok": False, "error": "DIGEST_CRON_SECRET is not configured."},
            status_code=500,
        )

    auth_header = request.headers.get("authorization", "")
    token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    if not token or not hmac.compare_digest(expected_secret, token):
        return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)

    sheets_mod = _get_submodule("sheets")
    payload: dict[str, Any] = {}
    raw_body = await request.body()
    if raw_body and raw_body.strip():
        try:
            parsed_body = json.loads(raw_body)
        except ValueError:
            return JSONResponse(
                {"ok": False, "error": "Invalid JSON request body."},
                status_code=400,
            )
        if not isinstance(parsed_body, dict):
            return JSONResponse(
                {"ok": False, "error": "Request body must be a JSON object."},
                status_code=400,
            )
        payload = parsed_body

    has_inline_rows = "rows" in payload
    if has_inline_rows and not isinstance(payload["rows"], list):
        return JSONResponse(
            {"ok": False, "error": "'rows' must be a list of rows."},
            status_code=400,
        )
    local_delivery = bool(payload.get("local_delivery", False))

    needs_webhook = (not has_inline_rows) or (not local_delivery)
    if needs_webhook and not sheets_mod.is_webhook_configured():
        return JSONResponse(
            {"ok": False, "error": "SHEETS_WEBHOOK_URL is not configured."},
            status_code=500,
        )

    shared_client = _get_submodule("http_client").get_shared_client()
    if has_inline_rows:
        raw_rows: list[list[str]] = [
            [str(cell) if cell is not None else "" for cell in row]
            for row in payload["rows"]
            if isinstance(row, list)
        ]
    else:
        raw_rows, read_err = await sheets_mod.read_reflections_via_webhook(
            limit=60,
            client=shared_client,
        )
        if read_err:
            return JSONResponse({"ok": False, "error": read_err}, status_code=502)

    health_mod = _get_submodule("health")
    insights_mod = _get_submodule("insights")
    today, _tz = health_mod.get_local_date()
    cutoff_30_str = (today - timedelta(days=29)).isoformat()
    today_str = today.isoformat()
    entries = insights_mod.parse_sheet_rows(raw_rows, min_date=cutoff_30_str, max_date=today_str)
    stats = insights_mod.compute_trend_stats(entries, today=today, include_sparklines=False)
    sys_prompt, usr_prompt = insights_mod.build_insights_prompt(stats, entries)
    llm_res = await insights_mod.generate_llm_summary(sys_prompt, usr_prompt, client=shared_client)
    if llm_res.error:
        return JSONResponse({"ok": False, "error": llm_res.error}, status_code=502)

    model_label = f"{llm_res.provider}/{llm_res.model}"
    subject, body_text, body_html = insights_mod.build_digest_email(
        stats,
        llm_res.text,
        model_label,
    )

    to_email = os.getenv("ALLOWED_EMAIL", "").strip()
    digest_sheet_name = os.getenv("DIGEST_SHEET_NAME", "Digests").strip() or "Digests"
    digest_row = [
        stats.as_of_date,
        "weekly_sunday",
        model_label,
        f"{stats.entries_7d} / {stats.entries_30d}",
        llm_res.text,
        json.dumps(stats.to_snapshot_dict(), separators=(",", ":")),
    ]

    if local_delivery:
        return JSONResponse(
            {
                "ok": True,
                "status": "ok",
                "local_delivery": True,
                "as_of_date": stats.as_of_date,
                "entries_7d": stats.entries_7d,
                "entries_30d": stats.entries_30d,
                "model": model_label,
                "to": to_email,
                "subject": subject,
                "body_text": body_text,
                "body_html": body_html,
                "digest_row": digest_row,
                "digest_sheet_name": digest_sheet_name,
                "digest_headers": sheets_mod.DIGEST_HEADERS,
            },
            status_code=200,
        )

    import asyncio

    async def _send_email() -> tuple[bool, Optional[str]]:
        if not to_email:
            return False, "ALLOWED_EMAIL is not configured."
        return await sheets_mod.send_digest_email_via_webhook(
            to_email,
            subject,
            body_text,
            body_html,
            client=shared_client,
        )

    email_outcome, digest_outcome = await asyncio.gather(
        _send_email(),
        sheets_mod.append_digest_via_webhook(digest_row, client=shared_client),
        return_exceptions=True,
    )

    if isinstance(email_outcome, BaseException):
        email_sent, email_err = False, f"Email webhook error: {email_outcome}"
    else:
        email_sent, email_err = email_outcome

    if isinstance(digest_outcome, BaseException):
        digest_saved, digest_err = False, f"Archive webhook error: {digest_outcome}"
    else:
        digest_saved, digest_err = digest_outcome

    return JSONResponse(
        {
            "ok": bool(email_sent or digest_saved),
            "as_of_date": stats.as_of_date,
            "entries_7d": stats.entries_7d,
            "entries_30d": stats.entries_30d,
            "model": model_label,
            "email_sent": email_sent,
            "email_error": email_err,
            "digest_archived": digest_saved,
            "digest_error": digest_err,
        },
        status_code=200 if (email_sent and digest_saved) else 207,
    )
