from __future__ import annotations

import asyncio

import httpx

from api import http_client


def test_shared_client_reuses_same_instance_and_limits_within_loop():
    http_client.reset_shared_client()

    async def _run():
        c1 = http_client.get_shared_client()
        c2 = http_client.get_shared_client()
        assert c1 is c2
        assert not c1.is_closed
        limits = c1._transport._pool._max_connections
        keepalive = c1._transport._pool._max_keepalive_connections
        assert limits == http_client.DEFAULT_MAX_CONNECTIONS
        assert keepalive == http_client.DEFAULT_MAX_KEEPALIVE_CONNECTIONS
        await http_client.close_shared_client()
        assert c1.is_closed

    asyncio.run(_run())


def test_shared_client_creates_fresh_client_across_event_loops_without_error():
    http_client.reset_shared_client()
    seen_ids: list[int] = []

    async def _run():
        c = http_client.get_shared_client()
        seen_ids.append(id(c))
        assert isinstance(c, httpx.AsyncClient)
        assert not c.is_closed
        await http_client.close_shared_client()

    asyncio.run(_run())
    asyncio.run(_run())
    assert len(seen_ids) == 2
    assert seen_ids[0] != seen_ids[1]


def test_shared_client_close_and_recreate_on_same_loop():
    http_client.reset_shared_client()

    async def _run():
        c1 = http_client.get_shared_client()
        await http_client.close_shared_client()
        assert c1.is_closed
        c2 = http_client.get_shared_client()
        assert c2 is not c1
        assert not c2.is_closed
        await http_client.close_shared_client()

    asyncio.run(_run())
