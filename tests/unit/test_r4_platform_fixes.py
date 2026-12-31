"""R4 review fix swarm（2026-12-23）package E（平台面）回归。

- F160：SQLite 启动水位——全新库按 ``init_db`` 的真实序列
  （``upgrade_sqlite_schema`` → ``create_all``）启动后，``alembic_version``
  等于水位，且库内每张表的列都覆盖对应 ORM 模型（0123–0128 触及的表逐项钉住）；
- F161：``public_api_cache`` 进程内缓存有界（条目数 + 近似字节、LRU、过期即
  淘汰、``ttl_s <= 0`` 不缓存）；``fetch_external_json`` 的 ``provider`` 归一化
  （LLM 可控字符串不得无限铸造缓存键 / 限流桶）；``ProviderHealthTracker._state``
  有界；
- F180：磁盘缓存文件名只取决于安全摘要，敌意 ``provider`` 不逃出缓存目录；
- F181：HTTP 客户端异常文本里的 URL（userinfo / query）不回显、不入日志；
- F201：``cached_get_json`` 缺省施加响应字节帽（调用方不传 ``max_bytes``）；
- F183：登录限速为 (IP, 归一化用户名) 严格维 + 宽松得多的纯 IP 上限。

全部离线：HTTP 面走伪 session / ``tracked_provider_get`` 替身，登录面走
ASGITransport + MemoryRateLimiter + 临时 SQLite（口令校验打桩，不跑 scrypt）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any, NamedTuple

import pytest

# ---------------------------------------------------------------------------
# F160：SQLite 启动水位
# ---------------------------------------------------------------------------

# 集成收口（2026-12-31）：master 的 SQLite 水位随 #2573 迁移 0133 抬到
# 0133_product_expression_audit，但本常量当时漏改（0129）→ 本测试在 master 红；
# 对齐到实际水位。0134（pi_runtime_audit_events）刻意不抬 SQLite 水位
# （无 ORM 模型、fresh create_all 开发库缺席时写入方诚实降级，见 0134 文件头）。
EXPECTED_WATERMARK = "0133_product_expression_audit"

#: 水位之上的修订给既有表补的列（迁移 → 表 → 列），逐项钉住，防止「水位上抬了
#: 但某一列的 SQLite 分支其实是空操作」。
WATERMARK_ADDED_COLUMNS = {
    "python_exec_runs": {
        # 0123
        "mode", "state", "result_data", "result_images", "lease_until",
        # 0126
        "staged_inputs", "created_files", "modified_files",
        # 0127
        "env_lock", "env_requirements", "replay_of_run_id",
    },
    "workflow_notification_deliveries": {"self_heal_count"},  # 0128
    "workflow_notification_subscriptions": {"channel_config"},  # 0129
}
#: 0124/0126 新建的表（水位之下时只有 create_all 兜底；存量库没有这层兜底）。
WATERMARK_NEW_TABLES = {
    "workflow_notification_subscriptions",
    "workflow_notification_deliveries",
    "python_exec_session_locks",
}


class _BootResult(NamedTuple):
    version: str | None
    columns: dict[str, set[str]]


def _boot_sqlite_like_init_db(db_path: Path) -> _BootResult:
    """按 ``init_db`` 对 SQLite 的真实序列启动库：``upgrade_sqlite_schema`` → ``create_all``。"""
    import importlib

    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine, inspect

    from app.core import database
    from app.core.sqlite_schema import upgrade_sqlite_schema

    importlib.import_module("app.main")  # 与生产启动同口径：路由全部导入 → 模型全部注册
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"timeout": 30})
    try:
        upgrade_sqlite_schema(engine)
        database.Base.metadata.create_all(bind=engine)
        with engine.connect() as conn:
            version = MigrationContext.configure(conn).get_current_revision()
            inspector = inspect(conn)
            columns = {
                table: {c["name"] for c in inspector.get_columns(table)}
                for table in inspector.get_table_names()
            }
        return _BootResult(version, columns)
    finally:
        engine.dispose()


def test_fresh_sqlite_startup_reaches_watermark(tmp_path):
    from app.core.sqlite_schema import _MANAGED_WATERMARK

    booted = _boot_sqlite_like_init_db(tmp_path / "fresh-watermark.db")
    assert booted.version == EXPECTED_WATERMARK
    assert _MANAGED_WATERMARK == EXPECTED_WATERMARK


def test_fresh_sqlite_startup_has_every_model_column(tmp_path):
    """F160 主断言：全新库启动后，库内每张表的列都覆盖对应 ORM 模型声明的列。

    修复前 ``alembic_version=0122``、``python_exec_runs`` 只有 21 列（模型 32 列），
    工作台运行 API 全部 ``no such column: python_exec_runs.mode``。
    """
    from app.core import database

    booted = _boot_sqlite_like_init_db(tmp_path / "fresh-columns.db")
    metadata = database.Base.metadata
    missing = sorted(
        f"{table}.{column}"
        for table, db_columns in booted.columns.items()
        if table in metadata.tables
        for column in metadata.tables[table].columns.keys()
        if column not in db_columns
    )
    assert not missing, f"fresh SQLite 缺列（水位未覆盖或迁移 SQLite 分支为空操作）: {missing}"


def test_fresh_sqlite_startup_covers_columns_added_above_0122(tmp_path):
    """0123–0128 触及的表/列逐项在场（比泛化断言更直白的钉子）。"""
    from app.models.python_exec_run import PythonExecRun, PythonExecSessionLock
    from app.models.workflow_notification_outbound import (
        WorkflowNotificationDelivery,
        WorkflowNotificationSubscription,
    )

    booted = _boot_sqlite_like_init_db(tmp_path / "fresh-touched.db")
    for table, expected in WATERMARK_ADDED_COLUMNS.items():
        assert expected <= booted.columns.get(table, set()), table
    assert WATERMARK_NEW_TABLES <= set(booted.columns)
    for model in (PythonExecRun, PythonExecSessionLock,
                  WorkflowNotificationSubscription, WorkflowNotificationDelivery):
        model_columns = set(model.__table__.columns.keys())
        assert model_columns <= booted.columns[model.__tablename__], model.__tablename__


def test_existing_sqlite_at_0122_is_upgraded_in_place(tmp_path):
    """存量开发库（旧水位 0122、21 列、已有运行行）启动后被补齐 11 列且数据保留；
    0123 重建的状态 CHECK（新增 queued）在存量表上生效。"""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    from app.core.sqlite_schema import upgrade_sqlite_schema

    engine = create_engine(f"sqlite:///{tmp_path / 'existing-0122.db'}", connect_args={"timeout": 30})
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "migrations"))
    try:
        with engine.begin() as conn:
            config.attributes["connection"] = conn
            command.upgrade(config, "0122_ramp_editor_approval_countersign")
            conn.execute(text(
                "INSERT INTO python_exec_runs(id, session_id, status) "
                "VALUES ('run-1', 'sess-1', 'succeeded')"
            ))
            before = {c["name"] for c in inspect(conn).get_columns("python_exec_runs")}
        assert not WATERMARK_ADDED_COLUMNS["python_exec_runs"] & before  # 旧水位形态：一列都还没有
        assert len(before) == 21

        upgrade_sqlite_schema(engine)  # 存量库启动路径
        with engine.connect() as conn:
            after = {c["name"] for c in inspect(conn).get_columns("python_exec_runs")}
            row = conn.execute(text(
                "SELECT id, status, mode FROM python_exec_runs WHERE id='run-1'"
            )).one()
            conn.execute(text(
                "INSERT INTO python_exec_runs(id, session_id, status) "
                "VALUES ('run-2', 'sess-1', 'queued')"
            ))
            conn.execute(text(
                "INSERT INTO workflow_notification_deliveries(id, subscription_id, "
                "notification_id, project_id, status) VALUES ('d', 's', 'n', 'p', 'pending')"
            ))
    finally:
        engine.dispose()
    assert WATERMARK_ADDED_COLUMNS["python_exec_runs"] <= after
    assert tuple(row) == ("run-1", "succeeded", "sync")  # 旧行保留；mode 取 server_default


# ---------------------------------------------------------------------------
# F161 / F180 / F201：进程内缓存边界
# ---------------------------------------------------------------------------


@pytest.fixture
def clean_cache(monkeypatch):
    """每个用例独占进程内缓存；``PUBLIC_API_CACHE_DIR`` 缺省不落盘。"""
    from app.lib import public_api_cache

    monkeypatch.delenv("PUBLIC_API_CACHE_DIR", raising=False)
    public_api_cache.clear_memory_cache()
    yield public_api_cache
    public_api_cache.clear_memory_cache()


def _stub_upstream(monkeypatch, doc_for_url=None, *, accept_boundary=False):
    """替换 ``cached_get_json`` 依赖的 ``tracked_provider_get``。

    缺省替身刻意**不接受** ``max_bytes``：钉住「边界参数只在显式启用时透传」的
    既有兼容契约（tests/unit/test_public_source_status.py 的同款替身）；
    ``accept_boundary=True`` 供通用取数缝的端到端用例（它显式启用边界参数）。
    """
    from app.lib import public_api_cache

    calls: list[str] = []

    async def _respond(url):
        calls.append(url)
        return doc_for_url(url) if doc_for_url else {"ok": True, "url": url}

    if accept_boundary:
        async def _fake(provider, url, params=None, *, timeout=30.0,
                        json_content_type="application/json", **boundary):
            return await _respond(url)
    else:
        async def _fake(provider, url, params=None, *, method="GET", data=None,
                        timeout=30.0, json_content_type="application/json"):
            return await _respond(url)

    monkeypatch.setattr(public_api_cache, "tracked_provider_get", _fake)
    return calls


def _get(provider: str, url: str, **kwargs: Any) -> Any:
    from app.lib.public_api_cache import cached_get_json

    return asyncio.run(cached_get_json(provider, url, **kwargs))


def _url_digest(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:24]


def test_mem_cache_bounded_by_entries(clean_cache, monkeypatch):
    """条目数上限：200 个不同 URL 回源 200 次后，进程内缓存不超过上限（修复前无上限）。"""
    monkeypatch.setattr(clean_cache, "MAX_ENTRIES", 8)
    calls = _stub_upstream(monkeypatch)
    for i in range(200):
        _get("osrm", f"https://x.example/{i}")
    assert len(calls) == 200
    assert len(clean_cache._MEM) <= 8
    assert clean_cache.cache_stats()["entries"] <= 8


def test_mem_cache_bounded_by_approx_bytes(clean_cache, monkeypatch):
    """近似字节上限：单条 ~1KB 的载荷不会把缓存撑过字节预算；预算内尽量多留。"""
    monkeypatch.setattr(clean_cache, "MAX_ENTRIES", 10_000)
    monkeypatch.setattr(clean_cache, "MAX_BYTES", 20_000)
    _stub_upstream(monkeypatch, lambda url: {"url": url, "pad": "x" * 800})
    for i in range(300):
        _get("gbif", f"https://x.example/{i}")
    approx = clean_cache.cached_bytes()
    assert 0 < approx <= 20_000
    assert len(clean_cache._MEM) >= 5


def test_mem_cache_lru_evicts_least_recently_used(clean_cache, monkeypatch):
    monkeypatch.setattr(clean_cache, "MAX_ENTRIES", 3)
    _stub_upstream(monkeypatch)
    for i in range(3):
        _get("osrm", f"https://x.example/{i}")
    _get("osrm", "https://x.example/0")  # 触达 0 → 最近使用
    _get("osrm", "https://x.example/3")  # 淘汰最久未用的 1
    digests = {k.rsplit("_", 1)[1] for k in clean_cache._MEM}
    assert digests == {_url_digest(f"https://x.example/{i}") for i in (0, 2, 3)}


def test_expired_entries_are_evicted_on_write(clean_cache, monkeypatch):
    """TTL 过期的条目在下次写入时被清除（修复后不再「过期也常驻」）。"""
    monkeypatch.setattr(clean_cache, "MAX_ENTRIES", 100)
    _stub_upstream(monkeypatch)
    now = {"t": 1_000.0}
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: now["t"])
    _get("osrm", "https://x.example/a", ttl_s=10)
    assert clean_cache.cache_stats()["entries"] == 1
    now["t"] += 3600
    _get("osrm", "https://x.example/b")
    assert clean_cache.cache_stats()["entries"] == 1
    assert {k.rsplit("_", 1)[1] for k in clean_cache._MEM} == {_url_digest("https://x.example/b")}


def test_zero_or_negative_ttl_never_caches(clean_cache, monkeypatch, tmp_path):
    """``ttl_s <= 0``：内存与磁盘都不缓存，每次都回源。"""
    monkeypatch.setenv("PUBLIC_API_CACHE_DIR", str(tmp_path / "cache"))
    calls = _stub_upstream(monkeypatch)
    for ttl in (0, -5):
        for _ in range(2):
            _get("osrm", f"https://x.example/{ttl}", ttl_s=ttl)
    assert len(calls) == 4
    assert len(clean_cache._MEM) == 0
    assert not (tmp_path / "cache").exists()


def test_entry_does_not_outlive_its_write_ttl(clean_cache, monkeypatch):
    """写入时的 TTL 决定条目寿命：之后用更长 TTL 读同一 URL 也不得命中陈旧条目。"""
    calls = _stub_upstream(monkeypatch)
    now = {"t": 1_000.0}
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: now["t"])
    _get("iss", "https://x.example/pos", ttl_s=30)
    now["t"] += 40
    _get("iss", "https://x.example/pos")  # 缺省 3600s
    assert len(calls) == 2


def test_disk_entry_honors_write_ttl_on_longer_read(clean_cache, monkeypatch, tmp_path):
    """F273：落盘信封保存 expires_at/ttl_s；写入 TTL 过后用更长 TTL 读不得复活。"""
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("PUBLIC_API_CACHE_DIR", str(cache_dir))
    calls = _stub_upstream(monkeypatch)
    now = {"t": 1_000.0}
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: now["t"])
    _get("iss", "https://x.example/pos", ttl_s=30)
    assert len(calls) == 1
    written = list(cache_dir.iterdir())
    assert len(written) == 1
    envelope = json.loads(written[0].read_text(encoding="utf-8"))
    assert envelope["ttl_s"] == 30 and envelope["expires_at"] == 1_030.0
    now["t"] += 60
    clean_cache.clear_memory_cache()
    _get("iss", "https://x.example/pos", ttl_s=3600)
    assert len(calls) == 2


def test_disk_hit_promoted_to_memory_respects_write_ttl(clean_cache, monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("PUBLIC_API_CACHE_DIR", str(cache_dir))
    calls = _stub_upstream(monkeypatch)
    now = {"t": 2_000.0}
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: now["t"])
    _get("iss", "https://x.example/pos2", ttl_s=30)
    assert len(calls) == 1
    clean_cache.clear_memory_cache()
    now["t"] += 20
    _get("iss", "https://x.example/pos2", ttl_s=3600)  # 磁盘命中，剩余写入寿命 10s
    assert len(calls) == 1
    now["t"] += 20  # 超过写入 TTL → 内存条目也不得继续命中
    _get("iss", "https://x.example/pos2", ttl_s=3600)
    assert len(calls) == 2


def test_disk_entry_honors_read_ttl_upper_bound(clean_cache, monkeypatch, tmp_path):
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("PUBLIC_API_CACHE_DIR", str(cache_dir))
    calls = _stub_upstream(monkeypatch)
    now = {"t": 3_000.0}
    monkeypatch.setattr("app.lib.public_api_cache.time.time", lambda: now["t"])
    _get("iss", "https://x.example/pos3", ttl_s=3600)
    assert len(calls) == 1
    clean_cache.clear_memory_cache()
    now["t"] += 40
    _get("iss", "https://x.example/pos3", ttl_s=30)
    assert len(calls) == 2


def test_single_entry_over_byte_budget_is_not_cached(clean_cache, monkeypatch):
    monkeypatch.setattr(clean_cache, "MAX_BYTES", 200)
    _stub_upstream(monkeypatch, lambda url: {"pad": "x" * 5000})
    out = _get("worldbank", "https://x.example/big")
    assert out["pad"].startswith("x")  # 结果照常交付
    assert len(clean_cache._MEM) == 0


# ---------------------------------------------------------------------------
# F161：provider 归一化（fetch_external_json）
# ---------------------------------------------------------------------------

_URL = "https://api.citybik.es/v2/networks/velib"
_HOST = "api.citybik.es"
_OSRM_URL = "https://router.project-osrm.org/route/v1/driving/116.4,39.9;116.5,40.0"


def _fetch_tool(monkeypatch, tmp_path, captured: dict):
    import app.tools.public_fetch_tools as pft
    from app.tools.registry import ToolRegistry

    async def _fake_cache(provider, url, ttl_s=0, timeout=0.0,
                          json_content_type=None, max_bytes=None, redirect_gate=None):
        captured.setdefault("providers", []).append(provider)
        return {"network": {"stations": []}}

    monkeypatch.setattr(pft, "cached_get_json", _fake_cache)
    monkeypatch.setattr(pft, "ensure_workspace", lambda sid: tmp_path)
    monkeypatch.setattr(pft, "validate_fetch_url", lambda url: (url, None))  # 免 DNS
    registry = ToolRegistry()
    pft.register_public_fetch_tools(registry)
    return registry.get("fetch_external_json")


def test_fetch_provider_defaults_to_host_and_keeps_known_labels(monkeypatch, tmp_path):
    """缺省 = 主机名；已知数据源标签在其自有主机上照旧生效（与专用工具同桶）。"""
    captured: dict = {}
    tool = _fetch_tool(monkeypatch, tmp_path, captured)
    out = asyncio.run(tool(url=_URL, session_id="s"))
    assert out.get("success") is True and out["provider"] == _HOST and out["warnings"] == []
    for provider in ("osrm", " OSRM "):
        out = asyncio.run(tool(url=_OSRM_URL, session_id="s", provider=provider))
        assert out.get("success") is True and out["provider"] == "osrm" and out["warnings"] == []
    assert captured["providers"] == [_HOST, "osrm", "osrm"]


def test_fetch_known_label_on_foreign_host_falls_back_to_host(monkeypatch, tmp_path):
    """已知标签打在别家主机：不得跨主机劫持该 provider 的限流 / 熔断 / 缓存桶。"""
    captured: dict = {}
    tool = _fetch_tool(monkeypatch, tmp_path, captured)
    for label in ("gbif", "amap", "AMAP", "osrm"):
        out = asyncio.run(tool(url=_URL, session_id="s", provider=label))
        assert out.get("success") is True and out["provider"] == _HOST, out
        assert len(out["warnings"]) == 1 and label.casefold() in out["warnings"][0], out
    assert set(captured["providers"]) == {_HOST}


def test_known_provider_labels_cover_builtin_names():
    import app.tools.public_fetch_tools as pft
    from app.services.provider_health import PROVIDER_NAMES

    assert PROVIDER_NAMES <= set(pft._KNOWN_PROVIDER_HOSTS)
    resolve = pft.resolve_provider_bucket
    assert resolve("gbif", "api.gbif.org") == ("gbif", [])
    assert resolve("rainviewer", "tilecache.rainviewer.com") == ("rainviewer", [])
    assert resolve("", "api.gbif.org") == ("api.gbif.org", [])
    assert resolve("api.gbif.org", "api.gbif.org") == ("api.gbif.org", [])  # 标签即主机名
    # 后缀匹配不得被前缀仿冒主机骗过
    bucket, warnings = resolve("gbif", "api.gbif.org.evil.test")
    assert bucket == "api.gbif.org.evil.test" and warnings


@pytest.mark.parametrize("hostile", [
    "../../x", "..\\..\\x", "\\\\evil\\share\\p", "//evil.share/p", "C:\\p", "a/b",
    "p-" + "z" * 400, "p?x=1#f", "p\x00null", "p\nline", "桶名", "<script>",
])
def test_fetch_hostile_provider_is_normalized_to_host(monkeypatch, tmp_path, hostile):
    """敌意 / 任意标签不成为新桶：按 URL 主机名分桶，并以显式告警披露（绝不静默）。"""
    captured: dict = {}
    tool = _fetch_tool(monkeypatch, tmp_path, captured)
    out = asyncio.run(tool(url=_URL, session_id="s", provider=hostile))
    assert out.get("success") is True, out
    assert captured["providers"] == [_HOST]
    assert out["provider"] == _HOST
    assert len(out["warnings"]) == 1 and _HOST in out["warnings"][0], out


def test_fetch_non_string_provider_is_normalized_to_host(monkeypatch, tmp_path):
    captured: dict = {}
    tool = _fetch_tool(monkeypatch, tmp_path, captured)
    for bad in (123, ["a"], {"p": 1}):
        out = asyncio.run(tool(url=_URL, session_id="s", provider=bad))
        assert out.get("success") is True and out["provider"] == _HOST
    assert captured["providers"] == [_HOST] * 3


def test_fetch_rotated_provider_labels_share_one_bucket(monkeypatch, tmp_path):
    """「每换一个 provider 串 = 新缓存键 / 新限流桶」的旧缺陷：同一 URL 轮换 60 个
    标签，下游只见到 1 个桶（= 主机名）。"""
    captured: dict = {}
    tool = _fetch_tool(monkeypatch, tmp_path, captured)
    for i in range(60):
        out = asyncio.run(tool(url=_URL, session_id="s", provider=f"p-{i:04d}"))
        assert out.get("success") is True
    assert set(captured["providers"]) == {_HOST}


def test_fetch_unknown_label_never_reaches_disk_cache_name(clean_cache, monkeypatch, tmp_path):
    """端到端（真实 cached_get_json + 替身上游）：未知标签轮换 60 次只留 1 个缓存条目。"""
    _stub_upstream(monkeypatch, accept_boundary=True)
    tool = _fetch_tool_hostile_passthrough(monkeypatch, tmp_path)
    for i in range(60):
        out = asyncio.run(tool(url=_URL, session_id="s", provider=f"p-{i:04d}"))
        assert out.get("success") is True, out
    assert clean_cache.cache_stats()["entries"] == 1


def _fetch_tool_hostile_passthrough(monkeypatch, tmp_path):
    """只替换网络面（``tracked_provider_get``），保留真实的 provider 归一化与缓存。"""
    import app.tools.public_fetch_tools as pft
    from app.tools.registry import ToolRegistry

    monkeypatch.setattr(pft, "ensure_workspace", lambda sid: tmp_path)
    monkeypatch.setattr(pft, "validate_fetch_url", lambda url: (url, None))  # 免 DNS
    registry = ToolRegistry()
    pft.register_public_fetch_tools(registry)
    return registry.get("fetch_external_json")


# ---------------------------------------------------------------------------
# F161：ProviderHealthTracker._state 有界
# ---------------------------------------------------------------------------


def test_tracker_state_is_bounded():
    from app.services.provider_health import ProviderHealthTracker

    tracker = ProviderHealthTracker(max_tracked_providers=16)

    async def _flood():
        for i in range(500):
            assert await tracker.record_attempt(f"p-{i}") is True
            await tracker.record_error(f"p-{i}", RuntimeError("down"))

    asyncio.run(_flood())
    assert len(tracker._state) <= 16


def test_tracker_never_evicts_builtin_providers():
    """内置 provider（健康面板逐项披露）的状态不被敌意标签洪水的 LRU 淘汰。"""
    from app.services.provider_health import PROVIDER_NAMES, ProviderHealthTracker

    tracker = ProviderHealthTracker(max_tracked_providers=8)

    async def _scenario():
        for name in sorted(PROVIDER_NAMES):
            await tracker.record_attempt(name)
        for _ in range(5):
            await tracker.record_attempt("amap")
            await tracker.record_error("amap", RuntimeError("down"))
        for i in range(200):
            await tracker.record_attempt(f"junk-{i}")
            await tracker.record_error(f"junk-{i}", RuntimeError("down"))

    asyncio.run(_scenario())
    assert set(PROVIDER_NAMES) <= set(tracker._state)
    assert tracker._state["amap"].circuit_open is True
    assert len(tracker._state) <= 8


def test_tracker_lru_keeps_recently_used_state():
    from app.services.provider_health import ProviderHealthTracker

    tracker = ProviderHealthTracker(max_tracked_providers=4)

    async def _scenario():
        for name in ("a", "b", "c", "d"):
            await tracker.record_attempt(name)
        await tracker.record_attempt("a")  # 触达 → 最近使用
        await tracker.record_attempt("e")  # 淘汰最久未用的 b

    asyncio.run(_scenario())
    assert set(tracker._state) == {"a", "c", "d", "e"}


def test_tracker_default_cap_is_bounded():
    from app.services.provider_health import ProviderHealthTracker

    assert 16 <= ProviderHealthTracker.MAX_TRACKED_PROVIDERS <= 4096


# ---------------------------------------------------------------------------
# F180：磁盘缓存文件名
# ---------------------------------------------------------------------------

_DISK_NAME_RE = re.compile(r"^[0-9a-f]{64}\.json$")


@pytest.mark.parametrize("hostile", [
    "../../x", "..\\..\\x", "\\\\evil\\share\\p", "//evil.share/p", "C:\\p", "a/b",
])
def test_disk_cache_name_is_digest_only(clean_cache, monkeypatch, tmp_path, hostile):
    """启用 PUBLIC_API_CACHE_DIR 后：敌意 provider 不得逃出缓存目录 / 变成 UNC 路径。"""
    cache_dir = tmp_path / "cache"
    monkeypatch.setenv("PUBLIC_API_CACHE_DIR", str(cache_dir))
    _stub_upstream(monkeypatch)
    out = _get(hostile, "https://x.example/p?k=v")
    assert out["ok"] is True
    written = list(cache_dir.iterdir())
    assert len(written) == 1
    assert written[0].parent == cache_dir
    assert _DISK_NAME_RE.match(written[0].name), written[0].name
    # 缓存目录之外什么都没写；敌意串不出现在任何路径里
    assert [p.name for p in tmp_path.iterdir()] == ["cache"]
    payload = json.loads(written[0].read_text(encoding="utf-8"))
    assert payload["data"] == {"ok": True, "url": "https://x.example/p?k=v"}
    # 同键二次读取命中磁盘缓存（不再回源）
    assert _get(hostile, "https://x.example/p?k=v")["ok"] is True


def test_disk_cache_name_is_flat_digest_and_guard_rejects_unsafe_names(clean_cache):
    from app.lib import public_api_cache as pac

    for hostile in ("../../x", "..\\x", "\\\\host\\share\\k", "/abs/k", "k\x00", "a/b_c-d"):
        name = pac._disk_file_name(pac.cache_key(hostile, "https://x/y"))
        assert Path(name).name == name and _DISK_NAME_RE.match(name), name
    for unsafe in ("a/../../x", "..\\x", "\\\\host\\share\\k", "/abs/k", "sub/k.json", "", "k\x00"):
        with pytest.raises(ValueError):
            pac._flat_cache_file_name(unsafe)


def test_in_memory_cache_key_semantics_unchanged(clean_cache):
    from app.lib.public_api_cache import cache_key

    assert cache_key("osrm", "https://x/y").startswith("osrm_")
    assert cache_key("osrm", "a") != cache_key("osrm", "b")
    assert cache_key("osrm", "https://x/y") != cache_key("gbif", "https://x/y")


# ---------------------------------------------------------------------------
# F181：异常文本中的 URL 不回显
# ---------------------------------------------------------------------------

_SECRET_URL = "https://restapi.amap.com/v3/place/text?keywords=park&key=SECRET-KEY-123"


def _content_type_error(url: str):
    """与 aiohttp ``resp.json()`` 声明类型不符时抛出的同型异常（str 含完整 URL）。"""
    from aiohttp import ContentTypeError
    from aiohttp.client_reqrep import RequestInfo
    from multidict import CIMultiDict, CIMultiDictProxy
    from yarl import URL

    request_info = RequestInfo(URL(url), "GET", CIMultiDictProxy(CIMultiDict()), real_url=URL(url))
    return ContentTypeError(
        request_info, (), status=200,
        message="Attempt to decode JSON with unexpected mimetype: text/plain", headers=None,
    )


class _RaisingResp:
    status = 200
    headers = {"Content-Type": "text/plain"}

    def __init__(self, exc):
        self._exc = exc

    async def json(self, content_type="application/json"):
        raise self._exc


class _JsonResp:
    status = 200
    headers = {"Content-Type": "application/json"}

    def __init__(self):
        self.json_called = False

    async def json(self, content_type="application/json"):
        self.json_called = True
        return {"direct": True}


class _Ctx:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *exc):
        return False


def _install_session(monkeypatch, responses):
    from app.core import network as net_mod

    class _Session:
        def get(self, url, **kwargs):
            return _Ctx(responses.pop(0))

    async def _client():
        return _Session()

    monkeypatch.setattr(net_mod, "get_shared_client", _client)


def test_tracked_get_does_not_echo_or_log_request_url(caplog, monkeypatch):
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get

    _install_session(monkeypatch, [_RaisingResp(_content_type_error(_SECRET_URL))])
    with caplog.at_level(logging.WARNING, logger="app.services.provider_health"):
        result = asyncio.run(tracked_provider_get(
            "amap", _SECRET_URL, {}, tracker=ProviderHealthTracker(error_threshold=1),
        ))
    assert "error" in result and "JSON decode error" in result["error"]
    assert "SECRET-KEY-123" not in result["error"]
    assert "restapi.amap.com/v3/place/text" in result["error"]  # 主机/路径保留，便于定位
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert logged, "熔断打开应产生一条告警日志"
    assert "SECRET-KEY-123" not in logged
    assert "keywords=park" not in logged


def test_sanitize_error_text_strips_userinfo_query_fragment():
    from app.services.provider_health import _sanitize_error_text

    text = (
        "0, message='Attempt to decode JSON with unexpected mimetype: text/plain', "
        f"url='{_SECRET_URL}' url2='https://user:pw123@cdn.example.com/a/b?token=abc#frag' "
        "plain=1"
    )
    out = _sanitize_error_text(text)
    for secret in ("SECRET-KEY-123", "keywords=park", "pw123", "user:", "token=abc", "#frag"):
        assert secret not in out, secret
    assert "https://restapi.amap.com/v3/place/text" in out
    assert "https://cdn.example.com/a/b" in out
    assert out.count("plain=1") == 1
    assert _sanitize_error_text(out) == out  # 幂等


def test_record_error_log_line_is_sanitized(caplog):
    from app.services.provider_health import ProviderHealthTracker

    tracker = ProviderHealthTracker(error_threshold=1)
    with caplog.at_level(logging.WARNING, logger="app.services.provider_health"):
        asyncio.run(tracker.record_error("tianditu", _content_type_error(_SECRET_URL)))
    assert "SECRET-KEY-123" not in caplog.records[0].getMessage()
    assert "ContentTypeError" in caplog.records[0].getMessage()


def test_blocked_redirect_target_is_returned_without_query(monkeypatch):
    """重定向被门拦下时回给调用方的 ``redirect_target`` 同样不带 query。"""
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get

    _install_session(monkeypatch, [
        type("_Redir", (), {"status": 302, "headers": {"Location": "https://10.0.0.9/admin?k=SECRET-KEY-123"}})(),
    ])
    result = asyncio.run(tracked_provider_get(
        "amap", "https://api.citybik.es/x", {}, max_bytes=1024,
        redirect_gate=lambda target: "blocked", tracker=ProviderHealthTracker(),
    ))
    assert result["error_type"] == "RedirectBlocked"
    assert result["redirect_target"] == "https://10.0.0.9/admin"


# ---------------------------------------------------------------------------
# F201：缺省响应字节帽
# ---------------------------------------------------------------------------


class _FakeResp:
    def __init__(self, status, headers=None, body=b'{"ok": true}'):
        self.status = status
        self.headers = headers or {"Content-Type": "application/json"}

        class _Content:
            async def read(self, n=-1):
                return body[:n] if isinstance(n, int) and n > 0 else body

        self.content = _Content()

    async def json(self, content_type="application/json"):  # 有界路径不应再走到
        raise AssertionError("bounded path must not call resp.json()")


def test_cached_get_json_applies_default_cap_without_max_bytes(clean_cache, monkeypatch):
    """worldbank/weather/osrm/gbif 调用方不传 max_bytes：超过缺省帽的响应被 typed 拒绝。"""
    monkeypatch.setattr(clean_cache, "DEFAULT_MAX_BYTES", 1024)
    _install_session(monkeypatch, [_FakeResp(200, body=b'{"pad": "' + b"a" * 5000 + b'"}')])
    out = _get("worldbank", "https://x.example/big")
    assert out.get("error_type") == "PayloadTooLarge", out
    assert clean_cache.cache_stats()["entries"] == 0


def test_cached_get_json_default_cap_is_the_fetch_seam_cap(clean_cache):
    """缺省帽与 fetch_external_json 的 16 MiB 传输上限同值（单一口径）。"""
    from app.tools.public_fetch_tools import MAX_PAYLOAD_BYTES

    assert clean_cache.DEFAULT_MAX_BYTES == MAX_PAYLOAD_BYTES


def test_cached_get_json_default_cap_lets_normal_response_through(clean_cache, monkeypatch):
    _install_session(monkeypatch, [_FakeResp(200, body=b'{"ok": true}')])
    assert _get("worldbank", "https://x.example/small") == {"ok": True}
    assert clean_cache.cache_stats()["misses"] == 1


def test_cached_get_json_explicit_max_bytes_still_wins(clean_cache, monkeypatch):
    monkeypatch.setattr(clean_cache, "DEFAULT_MAX_BYTES", 1024)
    body = b'{"pad": "aaaa"}'
    _install_session(monkeypatch, [_FakeResp(200, body=body)])
    assert _get("worldbank", "https://x.example/m", max_bytes=64 * 1024) == {"pad": "aaaa"}
    _install_session(monkeypatch, [_FakeResp(200, body=body)])
    assert _get("worldbank", "https://x.example/m2", max_bytes=4).get("error_type") == "PayloadTooLarge"


def test_declared_length_over_default_cap_rejected_before_read(clean_cache, monkeypatch):
    monkeypatch.setattr(clean_cache, "DEFAULT_MAX_BYTES", 1024)
    _install_session(monkeypatch, [
        _FakeResp(200, {"Content-Type": "application/json",
                        "Content-Length": str(clean_cache.DEFAULT_MAX_BYTES + 1)}, body=b'{}'),
    ])
    assert _get("osrm", "https://x.example/decl").get("error_type") == "PayloadTooLarge"


def test_bounded_path_keeps_content_type_validation(clean_cache, monkeypatch):
    """缺省 json_content_type="application/json" 的校验语义不因走有界读而丢失；
    显式 None（容忍 text/plain JSON）照旧放行。"""
    body = b'{"type": "FeatureCollection"}'
    _install_session(monkeypatch, [_FakeResp(200, {"Content-Type": "text/plain"}, body=body)])
    out = _get("natural-earth", "https://x.example/strict")
    assert "error" in out and "JSON decode error" in out["error"], out
    _install_session(monkeypatch, [_FakeResp(200, {"Content-Type": "text/plain"}, body=body)])
    assert _get("natural-earth", "https://x.example/lenient", json_content_type=None) == {
        "type": "FeatureCollection"}
    _install_session(monkeypatch, [_FakeResp(200, {"Content-Type": "application/json"}, body=body)])
    assert _get("natural-earth", "https://x.example/json") == {"type": "FeatureCollection"}


def test_response_cap_context_is_reset_after_call(clean_cache, monkeypatch):
    from app.services import provider_health

    _stub_upstream(monkeypatch)
    assert provider_health.RESPONSE_CAP_POLICY.get() is None
    _get("osrm", "https://x.example/ctx")
    assert provider_health.RESPONSE_CAP_POLICY.get() is None
    _get("osrm", "https://x.example/ctx", max_bytes=4096)
    assert provider_health.RESPONSE_CAP_POLICY.get() is None


def test_tracked_get_direct_callers_keep_opt_in_semantics(monkeypatch):
    """直接调用 tracked_provider_get 且不传 max_bytes 的既有调用方：语义不变
    （仍走 resp.json()，不接受缺省帽）。"""
    from app.services.provider_health import ProviderHealthTracker, tracked_provider_get

    resp = _JsonResp()
    _install_session(monkeypatch, [resp])
    out = asyncio.run(tracked_provider_get("amap", "https://x.example/d", {},
                                           tracker=ProviderHealthTracker()))
    assert out == {"direct": True} and resp.json_called


# ---------------------------------------------------------------------------
# F183：登录限速的两个维度
# ---------------------------------------------------------------------------

_PASSWORD = "correct-horse-battery"


class _LoginClient:
    def __init__(self, app, engine):
        from httpx import ASGITransport, AsyncClient

        self._client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        self._engine = engine

    async def login(self, identifier: str, password: str = "wrong-password",
                    ip: str = "203.0.113.1") -> tuple[int, dict]:
        resp = await self._client.post(
            "/api/v1/auth/login", json={"identifier": identifier, "password": password},
            headers={"X-Real-IP": ip},
        )
        return resp.status_code, resp.json()

    async def aclose(self) -> None:
        await self._client.aclose()
        await self._engine.dispose()


@pytest.fixture
async def login_app(tmp_path, monkeypatch):
    """独立 FastAPI 应用 + 临时 SQLite（alice / bob 两个真实用户）+ 独立 limiter。"""
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from app.api.routes import auth as auth_routes
    from app.core.database import get_async_db
    from app.core.exception import (
        unified_http_exception_handler,
        unified_validation_exception_handler,
    )
    from app.core.rate_limiter import MemoryRateLimiter
    from app.models.db_model import Base, User

    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")  # 用 X-Real-IP 模拟不同来源 IP
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'login.db'}",
                                 connect_args={"check_same_thread": False})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with session_maker() as session:
        for name in ("alice", "bob"):
            session.add(User(id=f"u-{name}", username=name, email=f"{name}@example.com",
                             password_hash="stub-hash", role="viewer",
                             is_active=True, token_version=0))
        await session.commit()

    async def _override_get_async_db():
        async with session_maker() as s:
            yield s

    limiter = MemoryRateLimiter()

    async def _get_test_limiter():
        return limiter

    monkeypatch.setattr(auth_routes, "get_rate_limiter", _get_test_limiter)
    # 口令校验打桩（不跑 scrypt）；渐进延迟是独立机制（password_policy），一并中和
    monkeypatch.setattr(auth_routes, "verify_password",
                        lambda password, stored: password == _PASSWORD)
    monkeypatch.setattr(auth_routes, "record_login_failure", lambda identifier: 0.0)
    monkeypatch.setattr(auth_routes, "reset_login_failures", lambda identifier: None)

    app = FastAPI()
    app.add_exception_handler(StarletteHTTPException, unified_http_exception_handler)
    app.add_exception_handler(RequestValidationError, unified_validation_exception_handler)
    app.include_router(auth_routes.router, prefix="/api/v1")
    app.dependency_overrides[get_async_db] = _override_get_async_db
    client = _LoginClient(app, engine)
    yield client
    await client.aclose()


def _message(body: dict) -> str:
    """统一信封（message）与 legacy detail 两种形态取文案。"""
    return str(body.get("message") or body.get("detail") or "")


async def test_login_five_failures_do_not_lock_target_account(login_app):
    """F183：同 NAT 的 5 次失败不再锁死出口；也不能用受害者用户名定向锁号。"""
    for _ in range(5):
        assert (await login_app.login("alice"))[0] == 401
    status, body = await login_app.login("alice", _PASSWORD)
    assert status == 200 and body["access_token"], body
    status, body = await login_app.login("bob", _PASSWORD)
    assert status == 200 and body["access_token"], body
    assert (await login_app.login("alice", ip="203.0.113.2"))[0] == 401


async def test_login_per_ip_failure_ceiling_is_much_looser_but_exists(login_app):
    """纯 IP 失败上限：跨账号 spraying 要撞到宽松得多的上限才整体 429，且只影响该 IP。"""
    from app.api.routes import auth as auth_routes

    ceiling = auth_routes._LOGIN_FAIL_IP_CEILING
    assert ceiling >= 100
    for i in range(ceiling - 1):
        assert (await login_app.login(f"acct-{i:04d}"))[0] == 401
    status, _ = await login_app.login("bob", _PASSWORD)
    assert status == 200
    assert (await login_app.login("acct-9999"))[0] == 401  # 第 ceiling 次失败
    status, body = await login_app.login("bob", _PASSWORD)
    assert status == 429 and _message(body) == "登录失败次数过多，请 5 分钟后再试"
    assert (await login_app.login("alice", ip="203.0.113.9"))[0] == 401


async def test_login_lockout_response_does_not_enumerate_usernames(login_app):
    """锁定态 429 的响应对存在 / 不存在的账号完全一致（反枚举语义保持）。"""
    from app.api.routes import auth as auth_routes

    for _ in range(auth_routes._LOGIN_FAIL_IP_CEILING):
        assert (await login_app.login("ghost-user"))[0] == 401
    existing = await login_app.login("alice")
    ghost = await login_app.login("ghost-user")
    assert existing[0] == ghost[0] == 429
    assert existing == ghost


async def test_login_per_ip_attempt_ceiling_is_much_looser_but_exists(login_app):
    """成功登录不消耗失败台账（#839 保持），且同一 IP 连续成功登录不再 30 次就撞墙。"""
    from app.api.routes import auth as auth_routes

    ceiling = auth_routes._LOGIN_ATTEMPT_IP_CEILING
    assert ceiling >= 10 * 30
    for _ in range(60):  # 修复前：第 31 次起 429「登录尝试过于频繁」
        status, body = await login_app.login("bob", _PASSWORD)
        assert status == 200, body
    for _ in range(ceiling - 60):
        assert (await login_app.login("bob", _PASSWORD))[0] == 200
    status, body = await login_app.login("bob", _PASSWORD)
    assert status == 429 and _message(body) == "登录尝试过于频繁，请 5 分钟后再试"
    assert (await login_app.login("bob", _PASSWORD, ip="203.0.113.7"))[0] == 200
