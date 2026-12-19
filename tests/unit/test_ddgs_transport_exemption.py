"""DDGS 库内传输的出站豁免登记与主机清单锁（残余 R3 收口，2026-12-19）。

背景：web_crawler 的 DuckDuckGo 兜底走 duckduckgo-search 库内部 HTTP 传输
（primp 客户端，Rust 扩展，无 transport/resolver 注入点）——Python 层出站
策略挂不进去。收口方式：
  1. 配置了部署代理（HTTPS_PROXY / HTTP_PROXY）时经代理出网（代理是部署方
     出站策略的执行点）—— ``_ddg_search`` 传 ``proxy=``；
  2. 全部目标主机登记为带理由的豁免（app/core/network_dependency.py 的
     ``web_search_ddgs`` 条目），本文件把安装版本源码里的目标主机清单钉死：
     版本升级新增主机 → 本测试红，需人工复核后再扩登记。
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

from app.core import network_dependency as nd

# 已登记豁免的 DDGS 目标主机（全部公网搜索引擎面；新增主机必须人工复核）。
REGISTERED_DDGS_HOSTS = frozenset(
    {
        "www.bing.com",          # 8.1.1 text() 实际唯一生效 backend
        "duckduckgo.com",        # vqd 提取（部分路径）
        "html.duckduckgo.com",   # html backend（当前禁用，保留登记）
        "lite.duckduckgo.com",   # lite backend（当前禁用，保留登记）
    }
)

# 源码扫描会带出的**文档性** host（逐条核实过出现位置，均非请求目标）：
#   docs.python.org   __init__.py:16 logging 配置注释链接
#   www.google.com    duckduckgo_search.py:245,322 广告链接**改写对**的左侧值
#                     （结果里的 google 跳转链接被替换为 duckduckgo.com/y.js
#                     的真实目标——库不向 google.com 发请求）
#   user              duckduckgo_search.py:49 proxy 参数 docstring 示例
#                     "http://user:pass@example.com:3128"
# 这三个主机若在未来版本成为真实请求目标，仍受下一条「任何新主机须登记」
# 的扩散检查约束——本集合只豁免**已知文档出现位置**，扩此集合同样要复核。
DOC_ONLY_HOSTS = frozenset({"docs.python.org", "www.google.com", "user"})

_URL_HOST_RE = re.compile(r"https?://([A-Za-z0-9.\-]+)", re.IGNORECASE)


def _installed_package_dir() -> Path:
    duckduckgo_search = importlib.import_module("duckduckgo_search")
    return Path(duckduckgo_search.__file__).resolve().parent


def _extract_target_hosts() -> set[str]:
    """扫描安装版 duckduckgo_search 源码中的所有 http(s) 主机（剥离尾点）。"""
    pkg_dir = _installed_package_dir()
    hosts: set[str] = set()
    for py_file in sorted(pkg_dir.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8", errors="replace")
        for match in _URL_HOST_RE.finditer(text):
            host = match.group(1).lower().rstrip(".")
            if host:
                hosts.add(host)
    return hosts


def test_ddgs_target_host_list_does_not_expand():
    """目标主机清单不扩大：安装版源码的主机 − 已知文档 host ⊆ 登记豁免清单。

    版本升级若引入新主机（新 backend / 新 CDN / 文档新链接），此处即红 ——
    扩大清单必须人工复核后连带扩 REGISTERED_DDGS_HOSTS（真实目标）或
    DOC_ONLY_HOSTS（文档引用），并与 network_dependency.web_search_ddgs 同步。
    """
    found = _extract_target_hosts()
    assert found, "扫描不到任何目标主机（源码扫描失效？）——测试自检失败"
    assert {"duckduckgo.com", "www.bing.com"} <= found, "实际生效目标消失，扫描口径失效"
    unexpected = found - REGISTERED_DDGS_HOSTS - DOC_ONLY_HOSTS
    assert not unexpected, (
        f"duckduckgo_search 出现未登记的目标主机 {sorted(unexpected)} —— "
        "请人工复核后扩 REGISTERED_DDGS_HOSTS（真实目标）/ DOC_ONLY_HOSTS（文档）"
        "与 network_dependency.web_search_ddgs"
    )


def test_registered_host_list_covers_ddg_domain_and_active_backend():
    """登记清单自身完备性：DDG 主域 + 实际生效 backend 必须在场。"""
    assert {"duckduckgo.com", "www.bing.com"} <= REGISTERED_DDGS_HOSTS
    found = _extract_target_hosts()
    assert {"duckduckgo.com", "www.bing.com"} <= found


def test_web_search_ddgs_dependency_registered_as_exempt():
    """network_dependency 的豁免登记在场且如实标注「不可强制」。"""
    deps = {d.id: d for d in nd.network_dependencies()}
    assert "web_search_ddgs" in deps
    dep = deps["web_search_ddgs"]
    assert dep.enforced_by_egress_guard is False
    assert dep.public_only is True
    endpoint_host = re.match(r"https?://([^/]+)", dep.constant_endpoint).group(1)
    assert endpoint_host in REGISTERED_DDGS_HOSTS
    assert "app/tools/web_crawler.py" in dep.call_sites[0]


# ── 经部署代理出网（策略执行点）────────────────────────────────────────────


class _FakeDDGS:
    """捕获构造参数的 DDGS 替身。"""

    instances: list["_FakeDDGS"] = []

    def __init__(self, timeout=None, proxy=None, headers=None, proxies=None, verify=True):
        self.timeout = timeout
        self.proxy = proxy
        self.text_results = [
            {"title": "t", "body": "b", "href": "https://example.com/a"},
        ]
        _FakeDDGS.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def text(self, keywords=None, region=None, max_results=None):
        return self.text_results[: max_results or len(self.text_results)]


@pytest.fixture()
def fake_ddgs(monkeypatch):
    _FakeDDGS.instances = []
    from app.tools import web_crawler

    monkeypatch.setattr(web_crawler, "DDGS", _FakeDDGS)
    return web_crawler


@pytest.mark.asyncio
async def test_ddgs_receives_policy_proxy_when_configured(monkeypatch, fake_ddgs):
    from app.core.config import settings

    monkeypatch.setattr(settings, "HTTPS_PROXY", "http://proxy.internal:7890")
    monkeypatch.setattr(settings, "HTTP_PROXY", None)
    result = await fake_ddgs._ddg_search_async("test query", 3)
    assert "error" not in result
    assert result["provider"] == "duckduckgo"
    assert _FakeDDGS.instances[0].proxy == "http://proxy.internal:7890"


@pytest.mark.asyncio
async def test_ddgs_without_proxy_stays_direct(monkeypatch, fake_ddgs):
    from app.core.config import settings

    monkeypatch.setattr(settings, "HTTPS_PROXY", None)
    monkeypatch.setattr(settings, "HTTP_PROXY", None)
    result = await fake_ddgs._ddg_search_async("test query", 3)
    assert "error" not in result
    assert _FakeDDGS.instances[0].proxy is None


@pytest.mark.asyncio
async def test_ddgs_http_proxy_fallback_order(monkeypatch, fake_ddgs):
    from app.core.config import settings

    monkeypatch.setattr(settings, "HTTPS_PROXY", None)
    monkeypatch.setattr(settings, "HTTP_PROXY", "http://proxy2.internal:3128")
    await fake_ddgs._ddg_search_async("q", 3)
    assert _FakeDDGS.instances[0].proxy == "http://proxy2.internal:3128"
