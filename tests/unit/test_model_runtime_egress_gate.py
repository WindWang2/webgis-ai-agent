"""ADR-0355 WP2：模型运行时 provider 基址 pinning 的出站强制化。

与 ADR-0197 的全局 allowlist 不同：这里的受信来源是**运维配置的
provider base_url 本身**。池化 httpx client 在 unrestricted/cloud 模式下
也必须 pinning——请求路径/绝对 URL/重定向不得把主机改写出去；私网
自托管 provider 因来自运维配置而保持可用。云元数据端点永不构成合法
provider 基址（即使误配也 fail-closed）。
"""
from __future__ import annotations

import httpx
import pytest

from app.services.chat.llm_client import LLMHttpClientRegistry
from app.services.chat.model_runtime.egress_gate import (
    REASON_INVALID_PROVIDER_BASE_URL,
    REASON_METADATA_BLOCKED,
    REASON_PROVIDER_HOST_MISMATCH,
    ProviderEgressPinningError,
)
from app.services.chat.model_runtime.provider import (
    FailureKind,
    classify_exception,
)


def _mock_registry(handler) -> LLMHttpClientRegistry:
    return LLMHttpClientRegistry(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_configured_provider_base_url_is_allowed():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    registry = _mock_registry(handler)
    client = await registry.acquire("https://llm.example.com/v1")
    try:
        response = await client.post(
            "https://llm.example.com/v1/chat/completions", json={})
        assert response.status_code == 200
        assert seen == ["https://llm.example.com/v1/chat/completions"]
    finally:
        await registry.aclose_all()


@pytest.mark.asyncio
async def test_operator_config_resolved_base_url_is_the_trusted_origin(monkeypatch):
    """受信锚点实测：`resolve_llm_config()` 解析出的运维配置基址可放行。"""
    from app.core.config import settings
    from app.services.chat.model_config import resolve_llm_config

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(settings, "LLM_BASE_URL", "http://127.0.0.1:8080/v1")
    cfg = resolve_llm_config()
    registry = _mock_registry(handler)
    client = await registry.acquire(cfg.base_url)
    try:
        response = await client.post(
            "http://127.0.0.1:8080/v1/chat/completions", json={})
        assert response.status_code == 200
        assert seen == ["http://127.0.0.1:8080/v1/chat/completions"]
    finally:
        await registry.aclose_all()


@pytest.mark.asyncio
@pytest.mark.parametrize("rewritten", [
    "https://evil.example.com/v1/chat/completions",          # 换 host
    "https://llm.example.com:444/v1/chat/completions",       # 换端口
    "http://llm.example.com/v1/chat/completions",            # 换 scheme
    "https://llm.example.com@evil.example.com/v1/chat/completions",  # userinfo 掩护
])
async def test_rewritten_host_request_is_denied_before_transport(rewritten: str):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    registry = _mock_registry(handler)
    client = await registry.acquire("https://llm.example.com/v1")
    try:
        with pytest.raises(ProviderEgressPinningError) as excinfo:
            await client.post(rewritten, json={})
        assert excinfo.value.reason == REASON_PROVIDER_HOST_MISMATCH
        assert seen == []  # 连接/transport 前拒绝
    finally:
        await registry.aclose_all()


@pytest.mark.asyncio
async def test_cross_host_redirect_is_not_followed_by_default():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host == "evil.example.com":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(
            302, headers={"location": "https://evil.example.com/v1/chat/completions"})

    registry = _mock_registry(handler)
    client = await registry.acquire("https://llm.example.com/v1")
    try:
        response = await client.post(
            "https://llm.example.com/v1/chat/completions", json={})
        assert response.status_code == 302
        assert seen == ["https://llm.example.com/v1/chat/completions"]
        assert all("evil.example.com" not in url for url in seen)
    finally:
        await registry.aclose_all()


@pytest.mark.asyncio
async def test_cross_host_redirect_is_denied_even_if_follow_requested():
    """调用方显式 follow_redirects=True 也不能绕过 pinning。"""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host == "evil.example.com":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(
            302, headers={"location": "https://evil.example.com/v1/chat/completions"})

    registry = _mock_registry(handler)
    client = await registry.acquire("https://llm.example.com/v1")
    try:
        with pytest.raises(ProviderEgressPinningError) as excinfo:
            await client.post(
                "https://llm.example.com/v1/chat/completions", json={},
                follow_redirects=True)
        assert excinfo.value.reason == REASON_PROVIDER_HOST_MISMATCH
        assert all("evil.example.com" not in url for url in seen)
    finally:
        await registry.aclose_all()


@pytest.mark.asyncio
async def test_private_self_hosted_provider_base_url_remains_available():
    """私网/回环自托管 provider 是运维配置基址 → 不因 pinning 被拒绝。"""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    registry = _mock_registry(handler)
    client = await registry.acquire("http://127.0.0.1:8080/v1")
    try:
        response = await client.post(
            "http://127.0.0.1:8080/v1/chat/completions", json={})
        assert response.status_code == 200
        assert seen == ["http://127.0.0.1:8080/v1/chat/completions"]
    finally:
        await registry.aclose_all()


@pytest.mark.asyncio
async def test_cloud_metadata_endpoint_is_never_a_valid_provider_base_url():
    registry = _mock_registry(lambda request: httpx.Response(200))
    with pytest.raises(ProviderEgressPinningError) as excinfo:
        await registry.acquire("http://169.254.169.254/latest/meta-data")
    assert excinfo.value.reason == REASON_METADATA_BLOCKED


@pytest.mark.asyncio
async def test_cloud_metadata_hostname_subdomain_is_never_valid():
    """metadata 主机名的子域同样 fail-closed（与 EgressPolicy 的
    is_metadata_hostname 语义 parity：精确匹配之外子域也不放过）。"""
    registry = _mock_registry(lambda request: httpx.Response(200))
    with pytest.raises(ProviderEgressPinningError) as excinfo:
        await registry.acquire("https://x.metadata.google.internal/v1")
    assert excinfo.value.reason == REASON_METADATA_BLOCKED


@pytest.mark.asyncio
async def test_invalid_provider_base_url_fails_closed_before_client_creation():
    registry = _mock_registry(lambda request: httpx.Response(200))
    with pytest.raises(ProviderEgressPinningError) as excinfo:
        await registry.acquire("not-a-url")
    assert excinfo.value.reason == REASON_INVALID_PROVIDER_BASE_URL


@pytest.mark.asyncio
async def test_explicit_default_port_is_same_origin_and_allowed():
    """显式 :443 与隐式默认端口是同一 origin（规范化端口比较），
    不得误伤合法请求。"""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    registry = _mock_registry(handler)
    client = await registry.acquire("https://llm.example.com/v1")
    try:
        response = await client.post(
            "https://llm.example.com:443/v1/chat/completions", json={})
        assert response.status_code == 200
        assert len(seen) == 1
    finally:
        await registry.aclose_all()


@pytest.mark.asyncio
@pytest.mark.parametrize("base", [
    "http://[64:ff9b::a9fe:a9fe]/latest/meta-data",   # NAT64 折叠 169.254.169.254
    "http://[::ffff:169.254.169.254]/latest/meta-data",  # IPv4-mapped IPv6
])
async def test_metadata_ip_literal_folding_is_never_valid_provider_base(base: str):
    """IPv6 字面量折叠形态的云元数据地址同样 fail-closed（与
    app.core.egress 同一 canonical 清单）。"""
    registry = _mock_registry(lambda request: httpx.Response(200))
    with pytest.raises(ProviderEgressPinningError) as excinfo:
        await registry.acquire(base)
    assert excinfo.value.reason == REASON_METADATA_BLOCKED


def test_pinning_error_maps_to_provider_unavailable_failure_kind():
    err = ProviderEgressPinningError(
        REASON_PROVIDER_HOST_MISMATCH,
        expected_origin="https://llm.example.com:443",
        actual_origin="https://evil.example.com:443",
    )
    assert classify_exception(err) is FailureKind.PROVIDER_UNAVAILABLE
