"""ADR-0342 WP5 — tier2 饱和轮按域相关性自适应（12-10 P5 残余清偿）。

语义：固定预算 → ``base + min(max(n_relevant-1, 0) × 2KB, +6KB)`` 自适应
（n_relevant = 本轮 fresh ∪ declared 域数）。相关域越多，饱和轮给相关域
工具的装入空间越大；sticky-only 域经既有确定性 rank 自然让位。回滚开关
``TOOL_SCHEMA_TIER2_ADAPTIVE=0`` → 固定预算（12-10 语义）；显式
``TOOL_SCHEMA_TIER2_BUDGET_KB`` 覆盖语义不变（固定预算，不叠加）。

覆盖（任务书 Oracle：≥4 用例）：
1. 单相关域轮零漂移：canonical network 查询预算 = base（与 12-10 一致）；
2. 多相关域饱和轮扩容：相关域核心工具装入数严格增加（前后指标）；
3. 回退开关：``TOOL_SCHEMA_TIER2_ADAPTIVE=0`` → 多相关域轮回到固定预算；
4. 显式 env 覆盖：``TOOL_SCHEMA_TIER2_BUDGET_KB`` 在场 → 自适应不叠加；
5. budget 纯函数：确定性 + 线性 + 封顶 + env 回退；
6. 确定性：同输入重复调用选择集稳定（PYTHONHASHSEED 无关）。
"""
from __future__ import annotations

import json


from app.services.tool_catalog import (
    ToolCatalog,
    _TIER2_ADAPTIVE_MAX_BONUS_BYTES,
    _TIER2_ADAPTIVE_STEP_BYTES,
    _TIER2_SCHEMA_BUDGET_BYTES,
    _tier2_schema_budget_bytes,
)
from app.tools import init_tools
from app.tools.registry import ToolRegistry

MULTI_DOMAIN_QUERY = "对比成都各区县的医院分布热点，评估通勤可达性，并结合遥感 NDVI 影像"
NETWORK_QUERY = "帮我算一下从 A 到 B 的最短路径，看看开车多久能到"


def _prod_registry() -> ToolRegistry:
    r = ToolRegistry()
    init_tools(r)
    return r


def _tier2(schemas: list[dict], meta: dict) -> tuple[int, int]:
    """(tier2 装入件数, tier2 装入字节)。"""
    kept = [
        s for s in schemas
        if int(meta.get(s["function"]["name"], {}).get("tier", 1)) == 2
    ]
    return len(kept), sum(len(json.dumps(s, ensure_ascii=False)) for s in kept)


def _fresh_domain_tools(schemas: list[dict], meta: dict, domain: str) -> set[str]:
    return {
        s["function"]["name"] for s in schemas
        if int(meta.get(s["function"]["name"], {}).get("tier", 1)) == 2
        and domain in meta.get(s["function"]["name"], {}).get("domains", [])
    }


# ── 1. 单相关域轮零漂移 ───────────────────────────────────────────────────

def test_single_relevant_domain_budget_unchanged(monkeypatch):
    """canonical 单域查询（network）：自适应预算 = base = 12-10 固定预算。"""
    import app.services.tool_catalog as _tc

    monkeypatch.setattr(_tc, "_TIER2_BUDGET_ENV_EXPLICIT", False)
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_ADAPTIVE", raising=False)
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_BUDGET_KB", raising=False)
    r = _prod_registry()
    catalog = ToolCatalog(r, sticky_ttl=0)
    fresh = catalog.detect_domains(NETWORK_QUERY)
    assert fresh == {"network"}
    schemas = catalog.select_schemas(NETWORK_QUERY, session_id="t-single")
    meta = r.all_metadata()
    count, tier2_bytes = _tier2(schemas, meta)
    assert tier2_bytes <= _TIER2_SCHEMA_BUDGET_BYTES, (
        "单相关域轮预算必须与 12-10 固定预算逐字节一致（canonical 零漂移）")
    # 前后指标：network 域核心件不被挤出（12-10 基线行为保持）
    assert _fresh_domain_tools(schemas, meta, "network"), (
        "network 相关域 tier2 工具被预算挤出（路由质量回退）")


# ── 2. 多相关域饱和轮扩容 ──────────────────────────────────────────────────

def test_multi_relevant_domain_saturated_round_expands(monkeypatch):
    """7 相关域饱和轮：自适应预算 18→24KB，相关域工具装入严格增加。"""
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_ADAPTIVE", raising=False)
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_BUDGET_KB", raising=False)
    # 回退基线（=0 → 固定预算）
    monkeypatch.setenv("TOOL_SCHEMA_TIER2_ADAPTIVE", "0")
    r_fixed = _prod_registry()
    catalog_fixed = ToolCatalog(r_fixed, sticky_ttl=0)
    schemas_fixed = catalog_fixed.select_schemas(MULTI_DOMAIN_QUERY,
                                                 session_id="t-multi")
    meta_fixed = r_fixed.all_metadata()
    count_fixed, bytes_fixed = _tier2(schemas_fixed, meta_fixed)

    # 自适应（默认开）
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_ADAPTIVE")
    import app.services.tool_catalog as _tc

    monkeypatch.setattr(_tc, "_TIER2_BUDGET_ENV_EXPLICIT", False)
    r_adaptive = _prod_registry()
    catalog_adaptive = ToolCatalog(r_adaptive, sticky_ttl=0)
    fresh = catalog_adaptive.detect_domains(MULTI_DOMAIN_QUERY)
    assert len(fresh) >= 5, f"canonical 多域查询相关域不足: {sorted(fresh)}"
    schemas_adaptive = catalog_adaptive.select_schemas(MULTI_DOMAIN_QUERY,
                                                       session_id="t-multi")
    meta_adaptive = r_adaptive.all_metadata()
    count_adaptive, bytes_adaptive = _tier2(schemas_adaptive, meta_adaptive)

    # 前后指标（贴 LEDGER）：自适应轮 tier2 装入字节与件数严格增加
    assert bytes_adaptive > bytes_fixed, (
        f"自适应预算未扩容: adaptive={bytes_adaptive}B fixed={bytes_fixed}B")
    assert count_adaptive > count_fixed, (
        f"自适应预算未多收相关域工具: adaptive={count_adaptive} fixed={count_fixed}")
    assert bytes_adaptive <= _TIER2_SCHEMA_BUDGET_BYTES + _TIER2_ADAPTIVE_MAX_BONUS_BYTES


# ── 3. 回退开关 ────────────────────────────────────────────────────────────

def test_adaptive_disabled_env_restores_fixed_budget(monkeypatch):
    """``TOOL_SCHEMA_TIER2_ADAPTIVE=0`` → 预算恒 base（12-10 语义）。"""
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_BUDGET_KB", raising=False)
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_ADAPTIVE", raising=False)
    assert _tier2_schema_budget_bytes(7) == (
        _TIER2_SCHEMA_BUDGET_BYTES + _TIER2_ADAPTIVE_MAX_BONUS_BYTES)
    monkeypatch.setenv("TOOL_SCHEMA_TIER2_ADAPTIVE", "0")
    assert _tier2_schema_budget_bytes(7) == _TIER2_SCHEMA_BUDGET_BYTES
    assert _tier2_schema_budget_bytes(1) == _TIER2_SCHEMA_BUDGET_BYTES


# ── 4. 显式 env 覆盖语义不变 ───────────────────────────────────────────────

def test_explicit_budget_env_override_wins(monkeypatch):
    """显式 ``TOOL_SCHEMA_TIER2_BUDGET_KB`` = 固定预算（不叠加自适应）。"""
    import app.services.tool_catalog as tc

    monkeypatch.setenv("TOOL_SCHEMA_TIER2_BUDGET_KB", "20")
    monkeypatch.setattr(tc, "_TIER2_BUDGET_ENV_EXPLICIT", True)
    monkeypatch.setattr(tc, "_TIER2_SCHEMA_BUDGET_BYTES", 20 * 1024)
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_ADAPTIVE", raising=False)
    assert tc._tier2_schema_budget_bytes(9) == 20 * 1024


# ── 5. budget 纯函数 ───────────────────────────────────────────────────────

def test_budget_function_deterministic_linear_capped():
    """线性 + 封顶 + 单域零加成 + 重复调用稳定。"""
    base = _TIER2_SCHEMA_BUDGET_BYTES
    assert _tier2_schema_budget_bytes(0) == base
    assert _tier2_schema_budget_bytes(1) == base
    assert _tier2_schema_budget_bytes(2) == base + _TIER2_ADAPTIVE_STEP_BYTES
    assert _tier2_schema_budget_bytes(4) == base + 3 * _TIER2_ADAPTIVE_STEP_BYTES
    assert _tier2_schema_budget_bytes(100) == (
        base + _TIER2_ADAPTIVE_MAX_BONUS_BYTES)
    assert _tier2_schema_budget_bytes(5) == _tier2_schema_budget_bytes(5)


# ── 6. 确定性 ──────────────────────────────────────────────────────────────

def test_adaptive_selection_deterministic(monkeypatch):
    """同输入重复选择 → 选择集稳定（无 PYTHONHASHSEED 漂移）。"""
    import app.services.tool_catalog as _tc

    monkeypatch.setattr(_tc, "_TIER2_BUDGET_ENV_EXPLICIT", False)
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_ADAPTIVE", raising=False)
    monkeypatch.delenv("TOOL_SCHEMA_TIER2_BUDGET_KB", raising=False)
    r = _prod_registry()
    catalog = ToolCatalog(r, sticky_ttl=0)
    first = catalog.select_schemas(MULTI_DOMAIN_QUERY, session_id="t-det")
    second = catalog.select_schemas(MULTI_DOMAIN_QUERY, session_id="t-det")
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == json.dumps(
        second, ensure_ascii=False, sort_keys=True)
