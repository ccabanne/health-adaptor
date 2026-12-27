from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import time
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Optional
from urllib.parse import urlencode, urlparse

from fastapi import Request, Response

from api import http_client

if TYPE_CHECKING:
    import httpx
    from cryptography.fernet import Fernet

logger = logging.getLogger(__name__)

COOKIE_NAME = "dr_session"
OAUTH_STATE_COOKIE = "dr_oauth_state"

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

HEALTH_OAUTH_SCOPES = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/googlehealth.sleep.readonly",
    "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly",
    "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly",
]

SHEETS_OAUTH_SCOPES = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/spreadsheets",
]

SESSION_MAX_AGE_SECONDS = 30 * 24 * 3600
REFRESH_BUFFER_SECONDS = 60
HTTP_TIMEOUT_SECONDS = 15.0


class AuthRedirectError(Exception):
    """Raised when the user must be redirected to /auth/login."""

    def __init__(self, clear_cookie: bool = False) -> None:
        super().__init__("Authentication required")
        self.clear_cookie = clear_cookie


@lru_cache(maxsize=8)
def _fernet_for_key(key: str) -> Fernet:
    from cryptography.fernet import Fernet

    return Fernet(key.encode("utf-8"))


def get_fernet(secret_key: str | None = None) -> Fernet:
    key = secret_key if secret_key is not None else os.getenv("SESSION_SECRET_KEY", "")
    if not key:
        raise ValueError("SESSION_SECRET_KEY environment variable is not set")
    return _fernet_for_key(key)


def encrypt_session(session_data: dict[str, Any], secret_key: str | None = None) -> str:
    fernet = get_fernet(secret_key)
    payload = json.dumps(session_data, separators=(",", ":")).encode("utf-8")
    return fernet.encrypt(payload).decode("utf-8")


def decrypt_session(token: str, secret_key: str | None = None) -> dict[str, Any] | None:
    if not token:
        return None
    cleaned = token.strip()
    if len(cleaned) >= 2 and cleaned[0] == '"' and cleaned[-1] == '"':
        cleaned = cleaned[1:-1]
    from cryptography.fernet import InvalidToken

    try:
        fernet = get_fernet(secret_key)
        decrypted = fernet.decrypt(cleaned.encode("utf-8"))
        data = json.loads(decrypted.decode("utf-8"))
        if not isinstance(data, dict):
            return None
        return data
    except (InvalidToken, ValueError, TypeError, json.JSONDecodeError):
        return None


def is_secure_cookie(redirect_uri: str | None = None) -> bool:
    uri = redirect_uri if redirect_uri is not None else os.getenv("OAUTH_REDIRECT_URI", "")
    if not uri:
        return True
    parsed = urlparse(uri)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme == "http" and hostname in {"localhost", "127.0.0.1"}:
        return False
    return True


def build_session_cookie_header(
    session_data: dict[str, Any],
    secret_key: str | None = None,
) -> bytes:
    """Build raw Set-Cookie header value bytes matching Response.set_cookie."""
    from http.cookies import SimpleCookie

    encrypted = encrypt_session(session_data, secret_key=secret_key)
    cookie: SimpleCookie = SimpleCookie()
    cookie[COOKIE_NAME] = encrypted
    cookie[COOKIE_NAME]["max-age"] = SESSION_MAX_AGE_SECONDS
    cookie[COOKIE_NAME]["path"] = "/"
    if is_secure_cookie():
        cookie[COOKIE_NAME]["secure"] = True
    cookie[COOKIE_NAME]["httponly"] = True
    cookie[COOKIE_NAME]["samesite"] = "lax"
    return cookie.output(header="").strip().encode("latin-1")


def set_session_cookie(
    response: Response,
    session_data: dict[str, Any],
    secret_key: str | None = None,
) -> None:
    encrypted = encrypt_session(session_data, secret_key=secret_key)
    response.set_cookie(
        key=COOKIE_NAME,
        value=encrypted,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        secure=is_secure_cookie(),
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        httponly=True,
        secure=is_secure_cookie(),
        samesite="lax",
    )


def generate_csrf_token(email: str, secret_key: str | None = None) -> str:
    key = secret_key if secret_key is not None else os.getenv("SESSION_SECRET_KEY", "")
    if not key:
        raise ValueError("SESSION_SECRET_KEY environment variable is not set")
    message = f"csrf:{email.strip().lower()}".encode("utf-8")
    return hmac.new(key.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_csrf_token(
    email: str,
    token: str | None,
    secret_key: str | None = None,
) -> bool:
    if not email or not token:
        return False
    try:
        expected = generate_csrf_token(email, secret_key=secret_key)
    except ValueError:
        return False
    return hmac.compare_digest(expected, token)


def compute_bridge_signature(
    ts: str,
    date_str: str,
    bedtime: str,
    wake_time: str,
    hours_slept: str,
    hrv_ms: str,
    secret: str | None = None,
    extra: str = "",
) -> str:
    key = secret if secret is not None else os.getenv("BRIDGE_API_KEY", "")
    if not key:
        raise ValueError("BRIDGE_API_KEY environment variable is not set")
    canonical = f"{ts}|{date_str}|{bedtime}|{wake_time}|{hours_slept}|{hrv_ms}"
    if extra:
        canonical = f"{canonical}|{extra}"
    return hmac.new(key.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_bridge_signature(
    ts: str,
    date_str: str,
    bedtime: str,
    wake_time: str,
    hours_slept: str,
    hrv_ms: str,
    sig: str,
    max_age_seconds: int = 300,
    secret: str | None = None,
    extra: str = "",
) -> bool:
    key = secret if secret is not None else os.getenv("BRIDGE_API_KEY", "")
    if not key or not ts or not sig:
        return False
    try:
        ts_int = int(ts)
    except ValueError:
        return False
    if abs(time.time() - ts_int) > max_age_seconds:
        return False
    expected = compute_bridge_signature(
        ts=ts,
        date_str=date_str,
        bedtime=bedtime,
        wake_time=wake_time,
        hours_slept=hours_slept,
        hrv_ms=hrv_ms,
        secret=key,
        extra=extra,
    )
    return hmac.compare_digest(expected, sig.strip().lower())


def is_email_allowed(email: str | None, allowed_email: str | None = None) -> bool:
    target = (
        allowed_email
        if allowed_email is not None
        else os.getenv("ALLOWED_EMAIL", "")
    )
    if not email or not target:
        return False
    return email.strip().lower() == target.strip().lower()


def build_google_auth_url(
    state: str,
    client_id: str | None = None,
    redirect_uri: str | None = None,
    scopes: list[str] | None = None,
    login_hint: str | None = None,
) -> str:
    cid = client_id if client_id is not None else os.getenv("GOOGLE_CLIENT_ID", "")
    ruri = redirect_uri if redirect_uri is not None else os.getenv("OAUTH_REDIRECT_URI", "")
    scope_list = scopes if scopes is not None else HEALTH_OAUTH_SCOPES
    params = {
        "client_id": cid,
        "redirect_uri": ruri,
        "response_type": "code",
        "scope": " ".join(scope_list),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    if login_hint:
        params["login_hint"] = login_hint
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def extract_email_from_id_token(
    id_token: str | None,
    expected_client_id: str | None = None,
) -> str | None:
    """Extract verified email from a Google OIDC id_token received over direct TLS."""
    if not id_token or not isinstance(id_token, str):
        return None
    parts = id_token.split(".")
    if len(parts) != 3:
        return None
    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode(payload_b64 + padding)
        claims = json.loads(raw.decode("utf-8"))
    except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(claims, dict):
        return None

    cid = (
        expected_client_id
        if expected_client_id is not None
        else os.getenv("GOOGLE_CLIENT_ID", "")
    )
    aud = claims.get("aud")
    if cid and aud is not None:
        if isinstance(aud, list):
            if cid not in aud:
                return None
        elif str(aud) != cid:
            return None

    email_verified = claims.get("email_verified")
    if email_verified is False or (
        isinstance(email_verified, str) and email_verified.strip().lower() == "false"
    ):
        return None

    email = claims.get("email")
    if not isinstance(email, str) or not email.strip():
        return None
    return email.strip()


async def exchange_code_for_tokens(
    code: str,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    data = {
        "code": code,
        "client_id": os.getenv("GOOGLE_CLIENT_ID", ""),
        "client_secret": os.getenv("GOOGLE_CLIENT_SECRET", ""),
        "redirect_uri": os.getenv("OAUTH_REDIRECT_URI", ""),
        "grant_type": "authorization_code",
    }
    http_cli = client if client is not None else http_client.get_shared_client()
    resp = await http_cli.post(GOOGLE_TOKEN_URL, data=data, timeout=HTTP_TIMEOUT_SECONDS)
    resp.raise_for_status()
    return resp.json()


async def fetch_userinfo(
    access_token: str,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {access_token}"}
    http_cli = client if client is not None else http_client.get_shared_client()
    resp = await http_cli.get(GOOGLE_USERINFO_URL, headers=headers, timeout=HTTP_TIMEOUT_SECONDS)
    resp.raise_for_status()
    return resp.json()


async def refresh_access_token(
    refresh_token: str,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any] | None:
    if not refresh_token:
        return None
    import httpx

    data = {
        "refresh_token": refresh_token,
        "client_id": os.getenv("GOOGLE_CLIENT_ID", ""),
        "client_secret": os.getenv("GOOGLE_CLIENT_SECRET", ""),
        "grant_type": "refresh_token",
    }
    http_cli = client if client is not None else http_client.get_shared_client()
    try:
        resp = await http_cli.post(GOOGLE_TOKEN_URL, data=data, timeout=HTTP_TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        logger.warning("Token refresh request failed: %s", exc)
        return None

    if resp.status_code != 200:
        logger.warning("Token refresh returned status %s", resp.status_code)
        return None
    try:
        payload = resp.json()
    except ValueError:
        return None
    if not payload.get("access_token"):
        return None
    return payload


async def validate_session(
    request: Request,
    *,
    require_health: bool = True,
    require_sheets: bool = True,
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    raw_cookie = request.cookies.get(COOKIE_NAME)
    if not raw_cookie:
        raise AuthRedirectError(clear_cookie=False)

    session = decrypt_session(raw_cookie)
    if not session:
        raise AuthRedirectError(clear_cookie=True)

    if session.get("mode") == "bridge":
        if not is_email_allowed(session.get("email")):
            raise AuthRedirectError(clear_cookie=True)
        try:
            bridge_expires_at = float(session.get("expires_at", 0))
        except (TypeError, ValueError):
            raise AuthRedirectError(clear_cookie=True)
        if time.time() >= bridge_expires_at:
            raise AuthRedirectError(clear_cookie=True)
        return session

    required_keys = (
        "email",
        "health_access_token",
        "health_expires_at",
        "sheets_access_token",
        "sheets_expires_at",
    )
    if not all(session.get(k) for k in required_keys):
        raise AuthRedirectError(clear_cookie=True)

    if not is_email_allowed(session.get("email")):
        logger.warning("Session email %s is not permitted", session.get("email"))
        raise AuthRedirectError(clear_cookie=True)

    try:
        health_expires_at = float(session["health_expires_at"])
        sheets_expires_at = float(session["sheets_expires_at"])
    except (TypeError, ValueError):
        raise AuthRedirectError(clear_cookie=True)

    now = time.time()
    need_health_refresh = require_health and (now >= health_expires_at - REFRESH_BUFFER_SECONDS)
    need_sheets_refresh = require_sheets and (now >= sheets_expires_at - REFRESH_BUFFER_SECONDS)

    if not need_health_refresh and not need_sheets_refresh:
        return session

    health_refresh = session.get("health_refresh_token") if need_health_refresh else None
    sheets_refresh = session.get("sheets_refresh_token") if need_sheets_refresh else None

    if need_health_refresh and not health_refresh:
        raise AuthRedirectError(clear_cookie=True)
    if need_sheets_refresh and not sheets_refresh:
        raise AuthRedirectError(clear_cookie=True)

    shared_client = client if client is not None else http_client.get_shared_client()
    health_refreshed: dict[str, Any] | None = None
    sheets_refreshed: dict[str, Any] | None = None

    if need_health_refresh and need_sheets_refresh:
        health_refreshed, sheets_refreshed = await asyncio.gather(
            refresh_access_token(health_refresh, client=shared_client),
            refresh_access_token(sheets_refresh, client=shared_client),
        )
    elif need_health_refresh:
        health_refreshed = await refresh_access_token(health_refresh, client=shared_client)
    elif need_sheets_refresh:
        sheets_refreshed = await refresh_access_token(sheets_refresh, client=shared_client)

    updated_session = dict(session)
    if need_health_refresh:
        if not health_refreshed:
            raise AuthRedirectError(clear_cookie=True)
        updated_session["health_access_token"] = health_refreshed["access_token"]
        updated_session["health_refresh_token"] = health_refreshed.get("refresh_token", health_refresh)
        updated_session["health_expires_at"] = int(now + int(health_refreshed.get("expires_in", 3600)))

    if need_sheets_refresh:
        if not sheets_refreshed:
            raise AuthRedirectError(clear_cookie=True)
        updated_session["sheets_access_token"] = sheets_refreshed["access_token"]
        updated_session["sheets_refresh_token"] = sheets_refreshed.get("refresh_token", sheets_refresh)
        updated_session["sheets_expires_at"] = int(now + int(sheets_refreshed.get("expires_in", 3600)))

    request.state.refreshed_session = updated_session
    return updated_session


async def get_valid_session(request: Request) -> dict[str, Any]:
    return await validate_session(request, require_health=True, require_sheets=True)


async def get_valid_sheets_session(request: Request) -> dict[str, Any]:
    return await validate_session(request, require_health=False, require_sheets=True)


async def get_valid_health_session(request: Request) -> dict[str, Any]:
    return await validate_session(request, require_health=True, require_sheets=False)
