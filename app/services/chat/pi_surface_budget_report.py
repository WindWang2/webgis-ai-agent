"""Pi 工具面预算报告（ADR-0347 WP1/WP2/WP3 的单一测量源）。

两道 schema 预算（tier-2 装入预算 / per-turn 动态面激活预算）的占用、
余量与被挤出名单的唯一测量实现 —— 护栏脚本
（``scripts/pi_tool_description_budget.py``）、pi_doctor surface 域
budget facts、pi-observability 端点（前端预算区）与质量闸测试
（``tests/quality/test_tool_description_guardrail.py``）全部消费本模块，
不复制测量逻辑（防漂移纪律与 ``pi_strict_hygiene`` 同）。

测量口径（与 tests/quality/test_structural_perf_gates.py 一致）：
- 字符数 = ``len(json.dumps(x, ensure_ascii=False))``（registry.schema_size
  的 #1062 注册期缓存同量纲；历史口径名"byte"实为字符数）；
- tier-2：进程内 spy 包装 ``ToolCatalog._enforce_schema_budget`` 观察真实
  贪心的装入/挤出（不复制贪心逻辑 —— 单一执行权威）；
- 动态面：``compute_turn_active_tools`` 的 disclosure 键
  （``surface_budget`` / ``surface_bytes`` / ``budget_dropped``）——
  同为生产路径的既有披露，不建第二事实源。

诚实降级：registry 不可建 / 测量异常 → 报告 ``{"available": False,
"reason_code": ...}``，绝不产假 0。
"""
from __future__ import annotations

import json
import logging
import threading
from copy import deepcopy
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)

#: canonical 观测查询（与 structural gate / 墙钟基线同源的单域代表查询 ——
#: 预算余量的报告口径；多域饱和轮走 adaptive 预算，报告同时给 budget）。
CANONICAL_QUERY = "帮我算一下从 A 到 B 的最短路径，看看开车多久能到"

#: 工具说明（description）长度护栏上限（字符数；ADR-0347 WP2）。
#: 依据：tier-1 必发工具每轮恒在 context（33 件），上限取现存最大者
#: （propose_plan 425）的 ~1.2 倍；tier-2 单件说明上限 ≈ 18KB 预算的
#: 3.5%（最坏情形单件占预算 < 4%），并覆盖压缩后目标线
#: （webgis_component_update 压缩前 1307 字符为历史最大违例）。
DESCRIPTION_LIMIT_TIER1 = 512
DESCRIPTION_LIMIT_TIER2 = 640

#: 参数描述长度护栏上限（字符数；ADR-0351 WP1）。参数描述与工具说明同吃
#: schema 字节预算；按参数个数分级是因为高 arity 工具的描述总量随参数
#: 数线性增长，单参数必须更严，避免参数面成为工具说明护栏的旁路。
#: 低 arity 允许一个 typed 合同参数携带紧凑形状说明；中/高 arity 逐级
#: 收紧到工具说明上限的约 31%/25%。
PARAM_DESCRIPTION_LIMIT_LOW_ARITY = 240
PARAM_DESCRIPTION_LIMIT_MID_ARITY = 200
PARAM_DESCRIPTION_LIMIT_HIGH_ARITY = 160


def fresh_catalog() -> Any:
    """进程内污染免疫的干净 ToolCatalog（structural gate 同款三连重置）。"""
    from app.lib.gis.algorithm_registry import reset_algorithm_registry
    from app.lib.gis.artifacts import reset_artifact_type_registry
    from app.lib.gis.capability_registry import reset_capability_registry
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    from app.services.tool_catalog import ToolCatalog

    reset_algorithm_registry()
    reset_capability_registry()
    reset_artifact_type_registry()
    reg = ToolRegistry()
    init_tools(reg)
    return ToolCatalog(reg)


def _unavailable(reason_code: str) -> Dict[str, object]:
    return {"available": False, "reason_code": str(reason_code)[:48]}


#: 测量互斥锁（review P2-5）：spy 是类级瞬时替换 —— 并发测量会互相覆盖
#: captured 且污染生产热路径。同一进程内一次只允许一个测量（doctor /
#: CLI 是单进程单调用；观测端点经 asyncio.to_thread + 本锁串行化），
#: 忙时 typed ``measurement_busy``（不排队、不产假值）。
_MEASURE_LOCK = threading.Lock()


def tier2_budget_report(
    catalog: Any,
    user_message: str,
    *,
    session_id: str = "budget-report",
    turn_id: str = "t-budget-report",
) -> Dict[str, object]:
    """tier-2 装入预算的占用报告（spy 观察真实贪心，零复制逻辑）。

    返回 ``{"available": True, "budget_chars", "used_chars",
    "headroom_chars", "packed": [...], "evicted": [...], ...}``；
    ``evicted`` 按贪心序（rank 序）排列 —— 即「挤掉哪些工具」的权威名单。
    """
    from app.services.tool_catalog import ToolCatalog
    from app.services.tool_catalog import _tier2_schema_budget_bytes

    if not _MEASURE_LOCK.acquire(blocking=False):
        return _unavailable("measurement_busy")
    captured: Dict[str, object] = {}
    original = ToolCatalog._enforce_schema_budget

    def _spy(
        self: Any,
        schemas: List[dict],
        msg: Optional[str],
        declared_domains: Optional[set],
        active_domains: set,
        fresh_domains: Optional[set] = None,
        surface: Any = None,
        activation_disclosure: Optional[dict] = None,
    ) -> List[dict]:
        out = original(
            self, schemas, msg, declared_domains, active_domains,
            fresh_domains=fresh_domains, surface=surface,
            activation_disclosure=activation_disclosure,
        )
        try:
            fresh = fresh_domains if fresh_domains is not None \
                else self.detect_domains(msg or "")
            relevant = sorted(fresh | set(declared_domains or ()))
            budget = _tier2_schema_budget_bytes(len(relevant))
            meta = self.registry.all_metadata()
            preferred = (
                set(getattr(surface, "preferred_tools", ()) or ())
                if surface is not None else set()
            )
            in_names = [
                s.get("function", {}).get("name", "") for s in schemas]
            out_names = {
                s.get("function", {}).get("name", "") for s in out}
            tier1 = {
                n for n in in_names
                if int(meta.get(n, {}).get("tier", 1)) == 1}
            candidates = [
                n for n in in_names
                if n not in tier1 and n not in preferred]
            packed = [n for n in candidates if n in out_names]
            evicted = [n for n in candidates if n not in out_names]
            sizes = {}
            for n in candidates:
                s = self.registry.schema_size(n)
                sizes[n] = int(s) if s is not None else 0
            used = sum(sizes[n] for n in packed)
            if activation_disclosure and activation_disclosure.get("on_demand_activation"):
                captured["on_demand_activation"] = deepcopy(
                    activation_disclosure["on_demand_activation"])
            captured.update({
                "budget_chars": int(budget),
                "used_chars": int(used),
                "headroom_chars": int(budget - used),
                "packed": packed,
                "packed_count": len(packed),
                "evicted": evicted,
                "evicted_count": len(evicted),
                "candidates_count": len(candidates),
                "relevant_domain_count": len(relevant),
            })
        except Exception:  # noqa: BLE001 — 测量失败不产假值
            captured.clear()
            captured["measurement_failed"] = True
        return out

    setattr(ToolCatalog, "_enforce_schema_budget", _spy)
    try:
        schemas = catalog.select_schemas(
            user_message, session_id=session_id, turn_id=turn_id)
    except Exception as exc:  # noqa: BLE001 — typed 降级
        return _unavailable(type(exc).__name__)
    finally:
        setattr(ToolCatalog, "_enforce_schema_budget", original)
        _MEASURE_LOCK.release()

    if captured.get("measurement_failed") or not captured:
        return _unavailable("measurement_failed")
    payload = json.dumps(schemas, ensure_ascii=False)
    return {
        "available": True,
        **captured,
        "selected_chars": len(payload),
        "selected_count": len(schemas),
    }


def dynamic_surface_budget_report(
    user_message: str,
    *,
    session_id: str = "budget-report",
    turn_id: str = "t-budget-report",
    registry: Any = None,
) -> Dict[str, object]:
    """per-turn 动态面激活预算的占用报告（spy 观察真实贪心）。

    ``dropped`` 为预算贪心的**原始挤出名单**（重钉补回前的装入结果 ——
    「按序贪心装到哪、挤掉谁」的权威口径；重钉把产品路径钩子塞回激活面
    的既有行为不在此抹平，最终激活面见 ``active``）。``registry``：调用方
    已持有的 ToolRegistry（pi_doctor / pi-observability 端点注入真注册面，
    避免诊断进程二次 init）；缺席时桥全局注入（lifespan 前的 CLI 进程临时
    注入干净 registry，finally 还原）。
    """
    from app.services.chat import pi_native_surface as pns

    # compute_turn_active_tools 经 agent_pi_bridge.get_tool_registry() 取
    # 全局 registry —— lifespan 注入前的 CLI/诊断进程（pi_doctor、护栏
    # 脚本）里是未初始化态（拿不到 → 空面）。缺席且调用方未持有时临时
    # 注入干净 registry，finally 还原（服务进程内恒已有真注入）。
    import app.agent_pi_bridge as _bridge

    bridge_prior = _bridge.try_get_tool_registry()
    registry = registry if registry is not None else bridge_prior
    swapped = False
    if registry is None:
        from app.tools import init_tools
        from app.tools.registry import ToolRegistry

        reg = ToolRegistry()
        init_tools(reg)
        registry = reg
    if bridge_prior is not registry:
        _bridge._tool_registry = registry
        swapped = True

    if not _MEASURE_LOCK.acquire(blocking=False):
        return _unavailable("measurement_busy")
    captured: Dict[str, object] = {}
    original = pns.apply_surface_byte_budget

    def _spy(
        registry: Any, names: Any, *, disclosure: Any = None
    ) -> "tuple[Any, Dict[str, Any]]":
        kept, info = original(registry, names, disclosure=disclosure)
        try:
            captured.update({
                "budget_chars": int(info.get("budget") or 0),
                "used_chars": int(info.get("bytes_used") or 0),
                "dropped": [str(n) for n in info.get("dropped") or []],
                "selection_order": [str(n) for n in names],
            })
        except Exception:  # noqa: BLE001 — 测量失败不产假值
            captured.clear()
            captured["measurement_failed"] = True
        return kept, info

    setattr(pns, "apply_surface_byte_budget", _spy)
    try:
        active = pns.compute_turn_active_tools(
            user_message, session_id=session_id, turn_id=turn_id)
    except Exception as exc:  # noqa: BLE001 — typed 降级
        return _unavailable(type(exc).__name__)
    finally:
        setattr(pns, "apply_surface_byte_budget", original)
        if swapped:
            _bridge._tool_registry = bridge_prior
        _MEASURE_LOCK.release()

    if captured.get("measurement_failed") or not captured:
        return _unavailable("measurement_failed")
    if not active:
        return _unavailable("empty_active_surface")
    budget = captured["budget_chars"]
    used = captured["used_chars"]
    if budget <= 0:
        return _unavailable("budget_disabled")
    return {
        "available": True,
        "budget_chars": budget,
        "used_chars": used,
        "headroom_chars": budget - used,
        "active": [str(n) for n in active],
        "active_count": len(active),
        "dropped": captured["dropped"],
        "dropped_count": len(captured["dropped"]),
    }


def description_inventory(registry: Any) -> List[Dict[str, object]]:
    """注册面逐工具说明清单（name / tier / 说明字符数 / schema 字符数）。

    说明超限护栏与压缩前后的对照都以此为准（单一测量源）。schema_size
    缺席（缓存未建）→ 0（防御性，与预算面同纪律）。
    """
    out: List[Dict[str, object]] = []
    meta = registry.all_metadata()
    for schema in registry.get_schemas():
        fn = schema.get("function", {}) if isinstance(schema, dict) else {}
        name = str(fn.get("name") or "")
        if not name:
            continue
        description = str(fn.get("description") or "")
        size = registry.schema_size(name)
        out.append({
            "name": name,
            "tier": int(meta.get(name, {}).get("tier", 1)),
            "description_chars": len(description),
            "schema_size_chars": int(size) if size is not None else 0,
        })
    return out


def param_description_limit(param_count: int) -> int:
    """按工具参数个数分级的单参数描述上限（ADR-0351 WP1）。"""
    if int(param_count) <= 5:
        return PARAM_DESCRIPTION_LIMIT_LOW_ARITY
    if int(param_count) <= 10:
        return PARAM_DESCRIPTION_LIMIT_MID_ARITY
    return PARAM_DESCRIPTION_LIMIT_HIGH_ARITY


#: 嵌套内层字段的递归深度上限（防病理自引用 schema；正常投影面 ≤3 层）。
_PARAM_NESTED_WALK_MAX_DEPTH = 6


def _walk_param_descriptions(
    name: str,
    base_path: str,
    spec: Any,
    depth: int,
    limit: int,
    tier: int,
    schema_size_chars: int,
    out: List[Dict[str, Any]],
    _visited: Set[int] | None = None,
) -> None:
    """递归收集嵌套对象/数组内层字段说明（ADR-0353 WP6①）。

    路径用点号/``[]`` 后缀（``bbox.crs``、``steps[].args.name``）；内层
    字段沿用其工具的参数个数分级上限（嵌套描述不该比同工具顶层参数长）。
    深度超限按防御性截断（不再深入），不抛错；``_visited`` 按对象身份
    拦截环引用（review P2-2：深度上限拦得住线性自引用，宽扇出环靠
    visited 拦总功）。组合分支 anyOf/oneOf/allOf 内的嵌套对象同入护栏。
    """
    if depth > _PARAM_NESTED_WALK_MAX_DEPTH or not isinstance(spec, dict):
        return
    if _visited is None:
        _visited = set()
    if id(spec) in _visited:
        return
    _visited.add(id(spec))
    properties = spec.get("properties")
    if isinstance(properties, dict):
        for key, sub in properties.items():
            if not isinstance(sub, dict):
                continue
            path = f"{base_path}.{key}" if base_path else str(key)
            description = str(sub.get("description") or "")
            if description:
                out.append({
                    "name": name,
                    "param": path,
                    "tier": tier,
                    "description_chars": len(description),
                    "param_count": 0,
                    "limit_chars": limit,
                    "schema_size_chars": schema_size_chars,
                })
            _walk_param_descriptions(name, path, sub, depth + 1,
                                     limit, tier, schema_size_chars, out,
                                     _visited)
    additional = spec.get("additionalProperties")
    if isinstance(additional, dict):
        path = f"{base_path}.<additional>"
        description = str(additional.get("description") or "")
        if description:
            out.append({
                "name": name,
                "param": path,
                "tier": tier,
                "description_chars": len(description),
                "param_count": 0,
                "limit_chars": limit,
                "schema_size_chars": schema_size_chars,
            })
        _walk_param_descriptions(name, path, additional, depth + 1,
                                 limit, tier, schema_size_chars, out,
                                     _visited)
    items = spec.get("items")
    if isinstance(items, dict):
        path = f"{base_path}[]"
        description = str(items.get("description") or "")
        if description:
            out.append({
                "name": name,
                "param": path,
                "tier": tier,
                "description_chars": len(description),
                "param_count": 0,
                "limit_chars": limit,
                "schema_size_chars": schema_size_chars,
            })
        _walk_param_descriptions(name, path, items, depth + 1,
                                 limit, tier, schema_size_chars, out,
                                     _visited)
    # 组合关键字分支（anyOf/oneOf/allOf）内的嵌套对象同样入护栏：分支内
    # 的字段仍是该参数的内层描述，沿用同一路径前缀（分支间路径重合可接
    # 受 —— 护栏只关心「哪工具哪字段的说明多长」）。
    for combinator in ("anyOf", "oneOf", "allOf"):
        branches = spec.get(combinator)
        if not isinstance(branches, list):
            continue
        for branch in branches[:8]:
            if isinstance(branch, dict):
                _walk_param_descriptions(name, base_path, branch, depth + 1,
                                         limit, tier, schema_size_chars, out,
                                     _visited)


def param_description_inventory(registry: Any) -> List[Dict[str, Any]]:
    """注册面逐参数说明清单（tool / param / 字符数 / 参数数 / 上限）。

    口径与工具说明护栏一致：LLM-facing schema 顶层参数 + **嵌套对象的
    内层字段描述**（ADR-0353 WP6① 把 ADR-0351 的顶层口径扩展到嵌套层；
    路径 ``param.inner`` / ``param[].inner``，内层沿用其工具的分级上限，
    ``param_count`` 仅顶层行携带、嵌套行记 0 表示沿用工具级上限）。字符数
    = Python 字符数；空说明不入清单。手写 ``parameters=``、pydantic
    ``Field(description=...)`` 与 ``param_descriptions=`` 三条注册通道
    最终都落在同一 schema 面，因此无需分通道测量。
    """
    out: List[Dict[str, Any]] = []
    meta = registry.all_metadata()
    for schema in registry.get_schemas():
        fn = schema.get("function", {}) if isinstance(schema, dict) else {}
        name = str(fn.get("name") or "")
        if not name:
            continue
        parameters = fn.get("parameters", {}) if isinstance(fn, dict) else {}
        properties = parameters.get("properties", {}) if isinstance(parameters, dict) else {}
        if not isinstance(properties, dict):
            continue
        param_count = len(properties)
        size = registry.schema_size(name)
        limit = param_description_limit(param_count)
        tier = int(meta.get(name, {}).get("tier", 1))
        size_chars = int(size) if size is not None else 0
        for param, spec in properties.items():
            if not isinstance(spec, dict):
                continue
            description = str(spec.get("description") or "")
            if description:
                out.append({
                    "name": name,
                    "param": str(param),
                    "tier": tier,
                    "description_chars": len(description),
                    "param_count": param_count,
                    "limit_chars": limit,
                    "schema_size_chars": size_chars,
                })
            # 无自身描述但有嵌套子字段的参数同样要递归（steps/tags 类分支）。
            _walk_param_descriptions(name, str(param), spec, 1,
                                     limit, tier, size_chars, out)
    return out


def param_description_guardrail_violations(registry: Any) -> List[Dict[str, Any]]:
    """参数说明长度护栏违例清单（ADR-0351 WP1；空列表 = 通过）。"""
    violations: List[Dict[str, Any]] = []
    for item in param_description_inventory(registry):
        if item["description_chars"] <= item["limit_chars"]:
            continue
        violations.append({
            **item,
            "over_by_chars": item["description_chars"] - item["limit_chars"],
        })
    violations.sort(key=lambda v: (-v["description_chars"], v["name"], v["param"]))
    return violations


def description_guardrail_violations(
    registry: Any,
    *,
    limit_tier1: int = DESCRIPTION_LIMIT_TIER1,
    limit_tier2: int = DESCRIPTION_LIMIT_TIER2,
) -> List[Dict[str, object]]:
    """说明长度护栏违例清单（ADR-0347 WP2；空列表 = 通过）。

    每条违例带 ``over_by_chars``（截断目标 = 上限）；「会挤掉哪些工具」
    的可读提示由调用方（护栏脚本/测试）用 ``tier2_budget_report`` 的
    ``evicted`` 名单给出 —— 本函数只产违例清单，不预模拟挤出面。
    """
    violations: List[Dict[str, object]] = []
    for item in description_inventory(registry):
        limit = limit_tier1 if item["tier"] == 1 else limit_tier2
        if item["description_chars"] <= limit:
            continue
        violations.append({
            **item,
            "limit_chars": limit,
            "over_by_chars": item["description_chars"] - limit,
        })
    violations.sort(key=lambda v: (-v["description_chars"], v["name"]))
    return violations
