from __future__ import annotations

import os
import weakref
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    import asyncio
    import ssl
    import httpx

DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_MAX_CONNECTIONS = 20
DEFAULT_MAX_KEEPALIVE_CONNECTIONS = 10

_ssl_context_cache: dict[tuple[str, str], Any] = {}
_loop_clients: "weakref.WeakKeyDictionary[Any, tuple[tuple[str, str], Any]]" = (
    weakref.WeakKeyDictionary()
)


def _current_cert_key() -> tuple[str, str]:
    return (
        os.environ.get("SSL_CERT_FILE", ""),
        os.environ.get("SSL_CERT_DIR", ""),
    )


def get_default_ssl_context() -> ssl.SSLContext:
    """Return a cached SSLContext for the current SSL_CERT_FILE / SSL_CERT_DIR env."""
    cert_key = _current_cert_key()
    ctx = _ssl_context_cache.get(cert_key)
    if ctx is not None:
        return ctx

    import ssl

    cert_file, cert_dir = cert_key
    if cert_file:
        ctx = ssl.create_default_context(cafile=cert_file)
    elif cert_dir:
        ctx = ssl.create_default_context(capath=cert_dir)
    else:
        import certifi

        ctx = ssl.create_default_context(cafile=certifi.where())

    if len(_ssl_context_cache) >= 8:
        _ssl_context_cache.clear()
    _ssl_context_cache[cert_key] = ctx
    return ctx


def _prune_closed_loops() -> None:
    stale = [loop for loop in list(_loop_clients.keys()) if loop.is_closed()]
    for loop in stale:
        _loop_clients.pop(loop, None)


def get_shared_client() -> httpx.AsyncClient:
    """Return a lazily-initialized pooled AsyncClient bound to the active event loop."""
    import asyncio
    import httpx

    loop = asyncio.get_running_loop()
    _prune_closed_loops()
    cert_key = _current_cert_key()

    existing = _loop_clients.get(loop)
    if existing is not None:
        existing_cert_key, existing_client = existing
        if existing_cert_key == cert_key and not existing_client.is_closed:
            return existing_client

    limits = httpx.Limits(
        max_connections=DEFAULT_MAX_CONNECTIONS,
        max_keepalive_connections=DEFAULT_MAX_KEEPALIVE_CONNECTIONS,
    )
    client = httpx.AsyncClient(
        timeout=DEFAULT_TIMEOUT_SECONDS,
        limits=limits,
        verify=get_default_ssl_context(),
    )

    async def _drop_shared_cookies(_response: Any) -> None:
        if client.cookies:
            client.cookies.clear()

    client.event_hooks["response"].append(_drop_shared_cookies)
    _loop_clients[loop] = (cert_key, client)
    return client


async def close_shared_client() -> None:
    """Close and remove the shared AsyncClient for the current event loop, if any."""
    if not _loop_clients:
        return
    import asyncio

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    entry = _loop_clients.pop(loop, None)
    if entry is not None:
        _cert_key, client = entry
        if not client.is_closed:
            await client.aclose()


def reset_shared_client() -> None:
    """Drop cached per-loop clients (useful in tests when resetting state)."""
    _loop_clients.clear()
