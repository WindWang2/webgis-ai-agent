"""同步 httpx 出站栈的连接期 SSRF 钉扎（残余 R1 收口，2026-12-19）回归。

背景：``safe_httpx_get`` 之前是「``validate_url`` 预检 + 裸 ``httpx.get``」
—— 预检与 httpcore 连接期各解析一次 DNS，两次答案可不同（重绑定窗口）。
收口后连接期钉扎：``SSRFSafeSyncTransport`` 用 ``validated_hostaddrs``
（同一道门）解析并校验一次，把请求 target 改写为已校验数值 IP，TLS 身份
经 httpcore ``sni_hostname`` 扩展保留原主机名 —— httpcore 连接期不再自行
解析，第二次解析不可能绕过校验。

测试不依赖网络：伪 DNS 以计数序列给出前后不同的答案；基类
``httpx.HTTPTransport.handle_request`` 打桩捕获改写后的请求。
"""
from __future__ import annotations

import socket

import httpx
import pytest

from app.core.ssrf_http import DataFabricSecurityError
from app.services.data_fabric.security import SSRFSafeSyncTransport, safe_httpx_get

PUBLIC_IP = "93.184.216.34"  # global 单播（example.com 历史地址）
PUBLIC_IP_2 = "93.184.216.35"
IMDS = "169.254.169.254"


def _seq_dns(monkeypatch, answers: list[list[str]]):
    """伪 DNS：按调用序返回不同答案清单；耗尽后重复最后一个。"""
    calls = {"n": 0}

    def fake_getaddrinfo(host, port=None, *args, **kwargs):
        idx = min(calls["n"], len(answers) - 1)
        calls["n"] += 1
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 0))
            for ip in answers[idx]
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    return calls


def _stub_base_transport(monkeypatch, *, fail_hosts: set[str] | None = None):
    """打桩 httpx.HTTPTransport.handle_request：捕获实发请求快照，可对指定目标失败。

    捕获必须是**快照**（host / sni_hostname / Host 头）：transport 在
    finally 里恢复 request.url，按引用捕获会被恢复动作抹掉。
    """
    captured: list[dict] = []
    fail_hosts = fail_hosts or set()

    def fake_handle(self, request):
        captured.append(
            {
                "host": request.url.host,
                "sni": request.extensions.get("sni_hostname"),
                "host_header": request.headers.get("Host"),
                "raw_url": str(request.url),
                "params": dict(request.url.params),
            }
        )
        if request.url.host in fail_hosts:
            raise httpx.ConnectError(f"refusing to connect to {request.url.host}")
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake_handle)
    return captured


# ── 验收核心：伪 DNS 两次解析不同地址，第二次不绕过校验 ────────────────────


def test_second_resolution_rebinding_is_rejected(monkeypatch):
    """预检解析到公网（通过）→ 连接期解析变 IMDS → 必须拒绝而非静默改连。"""
    _seq_dns(monkeypatch, [[PUBLIC_IP], [IMDS]])
    with pytest.raises(DataFabricSecurityError, match="blocked private IP"):
        safe_httpx_get("https://rebind.example/fetch", timeout=5.0)


def test_rebinding_after_vetting_never_reaches_connection(monkeypatch):
    """钉扎：已校验清单固定后，连接期的任何再解析都不改变连接目标。"""
    calls = _seq_dns(monkeypatch, [[PUBLIC_IP], [PUBLIC_IP], [IMDS], [IMDS]])
    captured = _stub_base_transport(monkeypatch)
    transport = SSRFSafeSyncTransport()
    request = httpx.Request("GET", "https://rebind.example/fetch")
    resp = transport.handle_request(request)
    assert resp.status_code == 200
    # 连接 target = 已校验地址（第 2 次解析的公网答案），而非第 3+ 次的 IMDS
    assert len(captured) == 1
    assert captured[0]["host"] == PUBLIC_IP
    # TLS 身份保留原主机名；Host 头天然保留
    assert captured[0]["sni"] == "rebind.example"
    assert captured[0]["host_header"] == "rebind.example"
    # 调用方看到的 URL 恢复原状（Client 真实链路里 Response.url 委托 request.url）
    assert request.url == "https://rebind.example/fetch"
    # 传输层只做唯一一次权威解析（validated_hostaddrs）；伪 DNS 的后续
    # 答案（IMDS）从未被消费 —— httpcore 若真实建连，连的是数值 IP（无 DNS）
    assert calls["n"] == 1


# ── 多地址逐个尝试 ──────────────────────────────────────────────────────────


def test_multi_address_failover_within_vetted_list(monkeypatch):
    """已校验多地址：第一个连接失败降级第二个（requests 侧 mixin 同语义）。"""
    _seq_dns(monkeypatch, [[PUBLIC_IP, PUBLIC_IP_2]])
    captured = _stub_base_transport(monkeypatch, fail_hosts={PUBLIC_IP})
    transport = SSRFSafeSyncTransport()
    resp = transport.handle_request(httpx.Request("GET", "https://multi.example/fetch"))
    assert resp.status_code == 200
    assert [r["host"] for r in captured] == [PUBLIC_IP, PUBLIC_IP_2]
    assert all(r["sni"] == "multi.example" for r in captured)


def test_all_addresses_failing_raises_last_connect_error(monkeypatch):
    _seq_dns(monkeypatch, [[PUBLIC_IP, PUBLIC_IP_2]])
    _stub_base_transport(monkeypatch, fail_hosts={PUBLIC_IP, PUBLIC_IP_2})
    transport = SSRFSafeSyncTransport()
    with pytest.raises(httpx.ConnectError):
        transport.handle_request(httpx.Request("GET", "https://multi.example/fetch"))


# ── 校验失败短路：不做任何连接 ──────────────────────────────────────────────


def test_private_dns_answer_short_circuits_before_connect(monkeypatch):
    calls = _seq_dns(monkeypatch, [[IMDS]])
    captured = _stub_base_transport(monkeypatch)
    transport = SSRFSafeSyncTransport()
    with pytest.raises(DataFabricSecurityError, match="blocked private IP"):
        transport.handle_request(httpx.Request("GET", "https://internal.example/x"))
    assert captured == []  # 连接从未发起
    assert calls["n"] == 1  # 唯一一次解析就拒绝


@pytest.mark.parametrize(
    "ip",
    ["127.0.0.1", "10.0.0.1", "192.168.1.1", "::1", "100.100.100.200"],
)
def test_blocked_ip_classes_rejected(monkeypatch, ip):
    _seq_dns(monkeypatch, [[ip]])
    transport = SSRFSafeSyncTransport()
    with pytest.raises(DataFabricSecurityError):
        transport.handle_request(httpx.Request("GET", "https://blocked.example/x"))


# ── 字面量 IP ──────────────────────────────────────────────────────────────


def test_literal_public_ip_passthrough_no_rewrite(monkeypatch):
    _stub_base_transport(monkeypatch)
    transport = SSRFSafeSyncTransport()
    request = httpx.Request("GET", f"https://{PUBLIC_IP}/x")
    resp = transport.handle_request(request)
    assert resp.status_code == 200
    assert request.url.host == PUBLIC_IP  # 无改写（URL 已是数值地址）


def test_literal_blocked_ip_rejected(monkeypatch):
    transport = SSRFSafeSyncTransport()
    with pytest.raises(DataFabricSecurityError):
        transport.handle_request(httpx.Request("GET", "https://169.254.169.254/x"))


# ── fake-ip 豁免同口径（R5/R6 后的新网段）───────────────────────────────────


def test_fake_ip_exempt_public_source_pins_fake_address(monkeypatch):
    """白名单公开源解析到 fake-ip 段（198.19.x，R6 补段）→ 放行并钉到假地址。"""
    _seq_dns(monkeypatch, [["198.19.1.202"]])
    captured = _stub_base_transport(monkeypatch)
    transport = SSRFSafeSyncTransport()  # 默认 fake_ip_exempt=True
    resp = transport.handle_request(httpx.Request("GET", "https://api.worldbank.org/v2/country"))
    assert resp.status_code == 200
    assert captured[0]["host"] == "198.19.1.202"  # 钉扎目标 = fake-ip 地址本身


def test_fake_ip_non_public_source_still_blocked(monkeypatch):
    """非白名单主机解析到 fake-ip 段 → 仍拦截（豁免双条件不被钉扎放宽）。"""
    _seq_dns(monkeypatch, [["198.19.1.202"]])
    transport = SSRFSafeSyncTransport()
    with pytest.raises(DataFabricSecurityError):
        transport.handle_request(httpx.Request("GET", "https://internal.example/x"))


# ── safe_httpx_get 包装 ────────────────────────────────────────────────────


def test_safe_httpx_get_end_to_end_passes_vetted(monkeypatch):
    """包装层：validate_url 预检 + 传输层钉扎全链放行（公网答案）。"""
    _seq_dns(monkeypatch, [[PUBLIC_IP]])
    captured = _stub_base_transport(monkeypatch)
    resp = safe_httpx_get(
        "https://rebind.example/fetch",
        params={"q": "1"},
        timeout=5.0,
        headers={"X-Test": "1"},
    )
    assert resp.status_code == 200
    assert captured[0]["host"] == PUBLIC_IP
    assert captured[0]["host_header"] == "rebind.example"
    assert captured[0]["params"] == {"q": "1"}


def test_safe_httpx_get_rejects_blocked_hostname_before_transport(monkeypatch):
    calls = _seq_dns(monkeypatch, [[PUBLIC_IP]])
    captured = _stub_base_transport(monkeypatch)
    with pytest.raises(DataFabricSecurityError):
        safe_httpx_get("https://localhost/fetch")
    assert captured == []
    assert calls["n"] == 0  # 主机名门在解析前就拒绝


def test_transport_accepts_unresolved_host_fail_closed(monkeypatch):
    _seq_dns(monkeypatch, [[]])
    transport = SSRFSafeSyncTransport()
    with pytest.raises(DataFabricSecurityError, match="unable to resolve"):
        transport.handle_request(httpx.Request("GET", "https://nxdomain.example/x"))
