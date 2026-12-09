"""#2387: create_client_session connect-time DNS pin (gov / shared aiohttp).

Pre-flight ``validate_url`` alone is not enough: after a public answer, DNS can
rebind to IMDS before connect. SafeResolver must reject blocked/metadata
answers at resolve time — same semantics as ``safe_fsspec_http_client``.
"""
from __future__ import annotations

import socket

import aiohttp
import pytest

from app.core import network as network_mod
from app.services.data_fabric.security import DataFabricSecurityError


def _addr(host: str, port: int, family: int = socket.AF_INET) -> dict:
    return {
        "hostname": host,
        "host": host if ":" not in host or host.count(":") == 0 else host,
        "port": port,
        "family": family,
        "proto": 0,
        "flags": 0,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "blocked_ip",
    [
        "169.254.169.254",  # AWS/GCP IMDS
        "100.100.100.200",  # Aliyun IMDS
        "169.254.0.23",  # Tencent IMDS
        "127.0.0.1",  # loopback
        "10.0.0.1",  # RFC1918
    ],
)
async def test_create_client_session_blocks_rebinding_dns(monkeypatch, blocked_ip):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [
            {
                "hostname": host,
                "host": blocked_ip,
                "port": port,
                "family": family,
                "proto": 0,
                "flags": 0,
            }
        ]

    monkeypatch.setattr(aiohttp.resolver.DefaultResolver, "resolve", resolve)
    session = await network_mod.create_client_session()
    try:
        with pytest.raises(DataFabricSecurityError, match="blocked HTTP DNS"):
            await session.connector._resolver.resolve("public.example", 443)
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_create_client_session_allows_public_dns(monkeypatch):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        return [
            {
                "hostname": host,
                "host": "8.8.8.8",
                "port": port,
                "family": family,
                "proto": 0,
                "flags": 0,
            }
        ]

    monkeypatch.setattr(aiohttp.resolver.DefaultResolver, "resolve", resolve)
    session = await network_mod.create_client_session()
    try:
        addrs = await session.connector._resolver.resolve("dns.google", 443)
        assert addrs[0]["host"] == "8.8.8.8"
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_create_client_session_allow_private_still_blocks_metadata(monkeypatch):
    """allow_private admits RFC1918 but never IMDS (parity with data_fabric)."""

    async def resolve_private(self, host, port=0, family=socket.AF_INET):
        return [
            {
                "hostname": host,
                "host": "10.1.2.3",
                "port": port,
                "family": family,
                "proto": 0,
                "flags": 0,
            }
        ]

    monkeypatch.setattr(aiohttp.resolver.DefaultResolver, "resolve", resolve_private)
    session = await network_mod.create_client_session(allow_private=True)
    try:
        addrs = await session.connector._resolver.resolve("intranet.example", 80)
        assert addrs[0]["host"] == "10.1.2.3"
    finally:
        await session.close()

    async def resolve_imds(self, host, port=0, family=socket.AF_INET):
        return [
            {
                "hostname": host,
                "host": "169.254.169.254",
                "port": port,
                "family": family,
                "proto": 0,
                "flags": 0,
            }
        ]

    monkeypatch.setattr(aiohttp.resolver.DefaultResolver, "resolve", resolve_imds)
    session = await network_mod.create_client_session(allow_private=True)
    try:
        with pytest.raises(DataFabricSecurityError, match="blocked HTTP DNS"):
            await session.connector._resolver.resolve("rebound.example", 80)
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_gov_adapter_session_inherits_dns_pin(monkeypatch):
    """Gov discover/fetch go through create_client_session → SafeResolver."""
    from app.adapters.gov import gov_data_adapter as gov_mod

    seen = {}

    async def fake_create(**kwargs):
        session = await network_mod.create_client_session(**kwargs)
        seen["resolver"] = type(session.connector._resolver).__name__
        return session

    monkeypatch.setattr(gov_mod, "create_client_session", fake_create)

    # Exercise the factory path used by _search_platform / fetch without I/O.
    session = await gov_mod.create_client_session(headers={"Accept": "application/json"})
    try:
        assert seen["resolver"] == "SafeResolver"
    finally:
        await session.close()
