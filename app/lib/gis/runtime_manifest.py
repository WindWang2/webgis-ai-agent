"""Compiled GIS Runtime Manifest —— 运行时能力真相（GIS Harness Runtime v2）。

Phase 3（compile once + cross-registry validation）与 Phase 4（fingerprint
+ stale-plan guard）的载体。此前各 registry 在运行时互相扫描：

- ``plan_from_intent.resolve()`` 之后再 ``resolve_tool_for_capability()`` 重复
  解析（同一 intent 每会话 2-3 次）；
- ``capability_tool_map()`` 每次调用重建（无缓存）；
- ``validate_gis_library`` 只有测试调用 —— 悬空引用（孤儿工具/错绑
  capability/dangling alias）在运行期静默降级；
- plan / evidence 不携带 registry 版本 —— 部署升级后旧计划对新 registry
  语义静默重放（issue #1084）。

本模块在进程启动时把全部 registry 源编译为一份**不可变快照**：

    registry sources → validation → cross-registry graph → compiled manifest

并给出：
- O(1) 反查：``tool_to_capability`` / ``capability_to_tools`` /
  ``capability_to_algorithms`` / ``resolve_map_model``；
- 内容敏感的稳定指纹 ``manifest_fingerprint``（SHA256，descriptor 投影的
  canonical JSON，键排序；tool_candidates 的顺序参与指纹——顺序即解析
  优先级，语义承载）；
- 分类校验议题：``fatal``（启动 fail-fast）/ ``warning`` / ``planned``。

约束：
- 编译是**只读投影**——manifest 绝不反写 registry，registry 仍是注册权威；
- 指纹**不含** compiled_at / issue 文本（只含语义内容），同一 registry 内容
  跨进程/跨重启指纹稳定；
- 刷新：``refresh_runtime_manifest()``（测试/用户模板注册后调用）；
  ``get_runtime_manifest()`` 惰性编译一次并缓存。
"""
from __future__ import annotations

import hashlib
import json
import logging
import sys
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# v4（ADR-0204）：capability↔tool 绑定双声明面（算法候选链 + 工具 capabilities
# 声明）在编译期收敛对账 —— 绑定面进指纹属解析语义变化，版本号随之升级。
# v5（GOAL-20261130-01 D2）：工具投影增 descriptor_fingerprint（registry 全
# 契约摘要：input schema/side_effect/required_permission/requires_confirmation/
# description…）—— 同名工具 schema/权限/副作用变化此前对指纹盲（generation
# 不翻 → turn 边界换代不触发 → Pi 持续看到旧 schema/旧权限披露）。v5 起
# 任意契约变化必翻指纹，持久计划经 is_stale_plan 诚实判 stale（v3/v4 同惯例）。
MANIFEST_VERSION = 5


def capture_runtime_env() -> Dict[str, str]:
    """有界数值后端环境块（Wave-11，audit 08 §2.3/§6.2.6）。

    同一 (plan, params, data) 在 GEOS/PROJ/GDAL 升级后可能产出不同几何 ——
    缺了这些版本，"reproducible" 分类跨部署不可验证。此捕获把 Python /
    GEOS / PROJ / GDAL / shapely / pyproj / numpy 版本折叠进 manifest 指纹：
    数值后端变化 → manifest 指纹变化 → 旧持久计划经 ``is_stale_plan`` /
    ``check_plan_drift`` 诚实判 stale（无新存储、无 schema 变化）。

    边界：导入失败 → 该键诚实标 ``"unknown"``（绝不虚构版本）；键集固定
    （≤12 个）、值截断 —— 块有界且确定性（同环境跨进程同指纹）。
    """
    env: Dict[str, str] = {}
    try:
        major, minor, micro = sys.version_info[:3]
        env["python"] = f"{major}.{minor}.{micro}"
    except Exception:  # noqa: BLE001 - 环境探测失败按 unknown 披露
        env["python"] = "unknown"
    try:
        import shapely
        from shapely import geos_version_string

        env["geos"] = str(geos_version_string)
        env["shapely"] = str(shapely.__version__)
    except Exception:  # noqa: BLE001
        env["geos"] = "unknown"
        env["shapely"] = "unknown"
    try:
        import pyproj

        env["proj"] = str(
            getattr(pyproj, "proj_version_str", None)
            or getattr(pyproj, "proj_version", "") or "unknown"
        )
        env["pyproj"] = str(pyproj.__version__)
    except Exception:  # noqa: BLE001
        env["proj"] = "unknown"
        env["pyproj"] = "unknown"
    try:
        import rasterio

        env["gdal"] = str(rasterio.__gdal_version__)
    except Exception:  # noqa: BLE001
        env["gdal"] = "unknown"
    try:
        import numpy

        env["numpy"] = str(numpy.__version__)
    except Exception:  # noqa: BLE001
        env["numpy"] = "unknown"
    # 确定性（键排序）+ 值有界（版本串含 CAPI 后缀等，40 字符足够）。
    return {k: v[:40] for k, v in sorted(env.items())}

# severity 语义：
#  fatal   —— 运行时必需 contract 破损：启动 fail-fast（无逃生开关；破损
#             contract 不能带病上生产）。
#  warning —— 可恢复的漂移（部分候选缺失 / 悬空次要引用 / 重复注册）。
#  planned —— 有意的规划态（planned capability/model 无 native 实现）。
_SEVERITIES = ("fatal", "warning", "planned")


@dataclass(frozen=True)
class ManifestIssue:
    severity: str
    code: str
    detail: str

    def to_dict(self) -> Dict[str, str]:
        return {"severity": self.severity, "code": self.code, "detail": self.detail}


@dataclass
class CompiledRuntimeManifest:
    """不可变运行时能力快照（compile once, read everywhere）。"""

    manifest_version: int = MANIFEST_VERSION
    compiled_at: str = ""
    fingerprint: str = ""
    issues: List[ManifestIssue] = field(default_factory=list)
    # v3（Wave-11，audit 08 §6.2.6）：数值后端环境（python/GEOS/PROJ/GDAL/
    # shapely/pyproj/numpy 版本）—— 参与指纹：后端变化 ⇒ 指纹变化 ⇒ 旧计划
    # 诚实判 stale。
    runtime_env: Dict[str, str] = field(default_factory=dict)

    # ── 目录投影（id/name/status/version 的有界投影，不含大描述体）────
    capabilities: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    algorithms: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    tools: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    map_models: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    components: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    templates: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    recipes: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    product_templates: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # v3（ADR-0099）：参数契约投影（id → version + 参数名集）
    parameter_contracts: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    # ── cross-registry 图（O(1) 反查）──────────────────────────────────
    tool_to_capability: Dict[str, List[str]] = field(default_factory=dict)
    capability_to_tools: Dict[str, List[str]] = field(default_factory=dict)
    capability_to_algorithms: Dict[str, List[str]] = field(default_factory=dict)
    alias_to_map_model: Dict[str, str] = field(default_factory=dict)
    # v4（ADR-0204）：工具声明面溯源（tool → 声明的 capability ids）。与
    # 派生面（算法候选链）的差集即绑定来源 —— 不另建双份反查图。
    declared_capability_bindings: Dict[str, List[str]] = field(default_factory=dict)

    # ── 访问器 ─────────────────────────────────────────────────────────
    def capability_for_tool(self, tool_name: str) -> List[str]:
        """工具反查 capability（O(1)；无绑定返回空表）。"""
        return self.tool_to_capability.get(tool_name, [])

    def tools_for_capability(self, capability_id: str) -> List[str]:
        """capability 的可用工具（O(1) 读预排序表）。

        v4 排序：算法候选链按算法 priority 升序在前；声明面（工具
        capabilities= 元数据）按字典序追加在后 —— 见编译处 ADR-0204 注。
        """
        return self.capability_to_tools.get(capability_id, [])

    def fatal_issues(self) -> List[ManifestIssue]:
        return [i for i in self.issues if i.severity == "fatal"]

    def is_stale_plan(self, stored_fingerprint: Optional[str]) -> bool:
        """#1084：持久 plan/evidence 的 registry 指纹与当前不一致 → stale。

        空存储指纹（历史计划）不判 stale —— 只对显式携带指纹的计划 guard，
        避免升级即全量作废。
        """
        if not stored_fingerprint:
            return False
        stored = str(stored_fingerprint)
        if len(stored) != 64 or any(c not in "0123456789abcdef" for c in stored):
            # 损坏/截断的存储值不是"不同 registry 世代"的证据 —— 不判
            # stale（避免损坏记录把计划永久标记）。
            return False
        return stored != self.fingerprint

    def summary(self) -> Dict[str, object]:
        by_sev: Dict[str, int] = {s: 0 for s in _SEVERITIES}
        for issue in self.issues:
            by_sev[issue.severity] = by_sev.get(issue.severity, 0) + 1
        return {
            "manifest_version": self.manifest_version,
            "fingerprint": self.fingerprint,
            "runtime_env": dict(self.runtime_env),
            "counts": {
                "capabilities": len(self.capabilities),
                "algorithms": len(self.algorithms),
                "tools": len(self.tools),
                "map_models": len(self.map_models),
                "components": len(self.components),
                "templates": len(self.templates),
                "recipes": len(self.recipes),
                "product_templates": len(self.product_templates),
            },
            "issues": by_sev,
        }


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _registry_ids(registry: Any) -> List[str]:
    """all_ids 在各 registry 上有 property / method 两种形态，统一读取。"""
    attr = getattr(registry, "all_ids", None)
    if attr is None:
        return []
    return list(attr() if callable(attr) else attr)


def _project_capability(cap) -> Dict[str, object]:
    # v2（F06）：depends_on/alternative_to 改变解析语义（依赖降级/替代并
    # 集）→ 必须参与指纹（声明后既有持久计划诚实判 stale）。声明为空不
    # 占条目 —— 今日零声明 ⇒ 指纹零漂移（与 declared bindings 同纪律）。
    projection = {
        "id": cap.id,
        "status": getattr(cap, "status", "native"),
        "version": getattr(cap, "version", "1.0"),
        "category": getattr(cap, "category", ""),
        "domain": getattr(cap, "domain", ""),
        "fallback_capabilities": sorted(getattr(cap, "fallback_capabilities", None) or []),
    }
    depends_on = sorted(getattr(cap, "depends_on", None) or [])
    alternative_to = sorted(getattr(cap, "alternative_to", None) or [])
    if depends_on:
        projection["depends_on"] = depends_on
    if alternative_to:
        projection["alternative_to"] = alternative_to
    return projection


def _project_algorithm(algo) -> Dict[str, object]:
    return {
        "id": algo.id,
        "capabilities": sorted(algo.capabilities or []),
        # 顺序参与指纹：候选顺序 = 解析优先级（语义承载，不排序）。
        "tool_candidates": list(algo.tool_candidates or []),
        "runtime_status": getattr(algo, "runtime_status", "native"),
        "version": getattr(algo, "version", "1.0"),
        "contract_version": getattr(algo, "contract_version", 1),
        "priority": getattr(algo, "priority", 50),
        "fallback_algorithms": sorted(getattr(algo, "fallback_algorithms", None) or []),
        # ── v3（ADR-0099）：科学语义进指纹 —— CRS 门/成熟度/参数契约
        # 引用/前置条件/回退分类的变化都改变解析语义 ⇒ 旧 plan 判 stale。
        "crs_class": getattr(algo, "crs_class", ""),
        "scientific_status": getattr(algo, "scientific_status", ""),
        # V3（ADR-0117）：精度分类改变科学等价性语义 ⇒ 进指纹（缺省 ""
        # 时与旧投影逐位一致，存量计划不误判 stale）。
        "approximation_class": getattr(algo, "approximation_class", ""),
        "parameter_contract_ref": getattr(algo, "parameter_contract_ref", ""),
        "scientific_preconditions": sorted(
            getattr(algo, "scientific_preconditions", None) or []),
        "fallback_semantics": {
            str(k): str(v)
            for k, v in sorted(
                (getattr(algo, "fallback_semantics", None) or {}).items())
        },
    }


def _project_tool(meta: Any, descriptor_fingerprint: str = "") -> Dict[str, object]:
    def _get(key: str, default):
        if isinstance(meta, dict):
            return meta.get(key, default) or default
        return getattr(meta, key, default) or default
    # v4（ADR-0204）：声明的 capability 绑定进工具投影 —— 绑定漂移 →
    # manifest 指纹变化 → 旧计划诚实判 stale（与算法/recipe 绑定同语义）。
    raw_caps = meta.get("capabilities") if isinstance(meta, dict) \
        else getattr(meta, "capabilities", None)
    if isinstance(raw_caps, str):
        raw_caps = (raw_caps,)
    declared = sorted({str(c)[:128] for c in (raw_caps or ()) if str(c or "").strip()})
    return {
        "version": _get("version", "1.0"),
        "contract_version": _get("contract_version", 1),
        "tier": _get("tier", 1),
        "domains": sorted(_get("domains", []) or []),
        "capabilities": declared,
        # v4（ADR-0204）：输出契约面（同 capability 多 provider 等价性
        # 披露与 abi profile 的数据源；空串 = 未声明）。
        "output_semantic_type": str(_get("output_semantic_type", "") or ""),
        # v5（GOAL-20261130-01 D2）：全契约摘要 —— schema/权限/副作用/
        # 确认要求的同名变化必翻工具投影 → 翻 manifest 指纹 → registry
        # generation 变化 → turn 边界换代接管。键恒在（确定性投影），
        # registry 不支持时 ""（与 output_semantic_type 同缺省纪律）。
        "descriptor_fingerprint": str(descriptor_fingerprint or ""),
    }


def compile_runtime_manifest(tool_registry: Optional[Any] = None) -> CompiledRuntimeManifest:
    """从全部 registry 源编译快照 + 校验 + 指纹。

    ``tool_registry`` 缺省时惰性初始化一个进程内注册表（main.lifespan 传入
    真实实例；测试可传替身）。编译对单个 registry 的导入失败容错——该源
    记 ``fatal`` issue（strict 模式启动即拒）。
    """
    from datetime import datetime, timezone

    manifest = CompiledRuntimeManifest(compiled_at=datetime.now(timezone.utc).isoformat())
    issues: List[ManifestIssue] = []

    def _warn(code: str, detail: str) -> None:
        issues.append(ManifestIssue("warning", code, detail))

    def _fatal(code: str, detail: str) -> None:
        issues.append(ManifestIssue("fatal", code, detail))

    def _planned(code: str, detail: str) -> None:
        issues.append(ManifestIssue("planned", code, detail))

    # ── 1. capability / algorithm ─────────────────────────────────────
    cap_ids: set = set()
    algo_ids: set = set()
    try:
        from app.lib.gis.capability_registry import get_capability_registry
        cr = get_capability_registry()
        cap_ids = set(_registry_ids(cr))
        for cid in _registry_ids(cr):
            manifest.capabilities[cid] = _project_capability(cr.get(cid))
    except Exception as e:  # noqa: BLE001
        _fatal("capability_registry_unavailable", str(e))
    try:
        from app.lib.gis.algorithm_registry import get_algorithm_registry
        ar = get_algorithm_registry()
        algo_ids = set(_registry_ids(ar))
        for aid in _registry_ids(ar):
            manifest.algorithms[aid] = _project_algorithm(ar.get(aid))
    except Exception as e:  # noqa: BLE001
        _fatal("algorithm_registry_unavailable", str(e))
    # v3（ADR-0099）：参数契约投影 —— 契约参数/默认值变化改变执行语义，
    # 必须反映在指纹里（contract registry 只读投影，不反写）。
    try:
        from app.lib.gis.parameter_contracts import get_parameter_contract_registry
        pcr = get_parameter_contract_registry()
        for cid in _registry_ids(pcr):
            contract = pcr.get(cid)
            if contract is None:
                continue
            manifest.parameter_contracts[cid] = {
                "version": contract.version,
                "parameters": sorted(p.name for p in contract.parameters),
                "semantics": contract.model_dump(mode="json"),
            }
    except Exception as e:  # noqa: BLE001
        _warn("parameter_contract_registry_unavailable", str(e))

    # ── 2. tool registry（真实实例优先）──────────────────────────────
    tool_names: set = set()
    raw_tool_meta: Dict[str, object] = {}
    try:
        if tool_registry is None:
            # GOAL-20261130-01 权威优先（与 refresh_if_anchored 同纪律）：
            # set_tool_registry 已注入权威 registry 时，bare 编译（含惰性
            # 冷启动）一律以注入面为源 —— 否则裸编译（fresh + init_tools，
            # 无技能面）会在 init_tools→load_skills→锚定刷新链里被注入面
            # 改写缓存，函数返回值（裸面）与缓存（注入面）分叉成两代指纹，
            # stale 判定（session_plan_stale / _manifest_stale）随之连环
            # 误报（runtime_v2_manifest 三例回因）。
            try:
                from app.agent_pi_bridge import try_get_tool_registry

                injected = try_get_tool_registry()
            except Exception:  # noqa: BLE001 — 注入点缺席按惰性构建
                injected = None
            if injected is not None:
                tool_registry = injected
            else:
                from app.tools import init_tools
                from app.tools.registry import ToolRegistry
                tool_registry = ToolRegistry()
                init_tools(tool_registry)
        # v2(review R3-P1-1)：真实访问器是 metadata(name)/all_metadata()/
        # list_tools()（此前探测的 get_metadata/list_tool_names 不存在 →
        # 全部工具投影为默认值，network_tool_orphan 守卫恒不触发、指纹对
        # 工具 tier/contract_version 变化盲）。
        all_meta_getter = getattr(tool_registry, "all_metadata", None)
        if callable(all_meta_getter):
            tool_names = set(all_meta_getter().keys())
        else:
            tool_names = set(getattr(tool_registry, "_tools", {}).keys())
        meta_getter = getattr(tool_registry, "metadata", None)
        dfp_getter = getattr(tool_registry, "descriptor_fingerprint", None)
        raw_tool_meta: Dict[str, object] = {}
        for name in sorted(tool_names):
            meta = meta_getter(name) if callable(meta_getter) else None
            if meta is None:
                meta = {}
            raw_tool_meta[name] = meta
            # v5（GOAL-20261130-01 D2）：全契约摘要进投影（见 _project_tool）。
            dfp = ""
            if callable(dfp_getter):
                try:
                    dfp = str(dfp_getter(name) or "")
                except Exception:  # noqa: BLE001 — 单工具摘要失败不阻断编译
                    dfp = ""
            manifest.tools[name] = _project_tool(meta, descriptor_fingerprint=dfp)
            # v4（ADR-0204）：声明面溯源（声明为空不占条目）。
            declared = manifest.tools[name]["capabilities"]
            if declared:
                manifest.declared_capability_bindings[name] = declared
    except Exception as e:  # noqa: BLE001
        _fatal("tool_registry_unavailable", str(e))

    # ── 3. cross-registry 图 + 校验（algorithm ↔ tool ↔ capability）────
    for aid, proj in sorted(manifest.algorithms.items()):
        for cap in proj["capabilities"]:
            if cap not in cap_ids:
                _fatal("algorithm_dangling_capability", f"{aid} → capability {cap} 不存在")
        missing_tools = [t for t in proj["tool_candidates"] if t not in tool_names]
        if proj["runtime_status"] != "native":
            # planned 算法的前置声明候选允许缺失（规划态语义）。
            if missing_tools:
                _planned(
                    "planned_algorithm_missing_tools",
                    f"{aid}（planned）候选未注册: {missing_tools}",
                )
        elif proj["tool_candidates"] and missing_tools == proj["tool_candidates"]:
            # Native algorithms without any registered candidate cannot execute.
            _fatal(
                "algorithm_no_tool",
                f"{aid} 的全部候选工具不存在（模块加载失败？）: {missing_tools}",
            )
        elif missing_tools:
            _warn(
                "algorithm_partial_tools",
                f"{aid} 部分候选工具不存在（fallback 缩窄）: {missing_tools}",
            )
        for fb in proj["fallback_algorithms"]:
            if fb not in algo_ids:
                _warn("algorithm_dangling_fallback", f"{aid} → fallback 算法 {fb} 不存在")

    # 反查图（capability_to_tools 按算法 priority 升序 = 解析优先序）
    # R1 review（Quality V2）披露：本反查图是**描述性视图**（informational
    # /guard），不按 capability status 过滤 —— 与 AlgorithmRegistry 的
    # tool_to_capability（planned 过滤，dispatch 复用判定专用）语义不同，
    # 禁止把本视图用于复用/回填判定。
    for aid, proj in sorted(manifest.algorithms.items(), key=lambda kv: kv[1]["priority"]):
        for cap in proj["capabilities"]:
            manifest.capability_to_algorithms.setdefault(cap, []).append(aid)
            for t in proj["tool_candidates"]:
                if t not in tool_names:
                    continue
                caps_for_tool = manifest.tool_to_capability.setdefault(t, [])
                if cap not in caps_for_tool:
                    caps_for_tool.append(cap)
                tools_for_cap = manifest.capability_to_tools.setdefault(cap, [])
                if t not in tools_for_cap:
                    tools_for_cap.append(t)

    # ── v4（ADR-0204）：声明面 conformance 对账 + 绑定合并 ──────────────
    # 工具 capabilities= 声明面此前只进能力图（implements 边），manifest 对
    # 其全盲 —— 同一运行时两份不一致的 provider 视图。此处对账经纯函数校验
    # 器（悬空 id = fatal，与算法/recipe 悬空同级），再把合法声明并入反查图
    # （算法优先序在前、声明面字典序追加、去重）。反查图的「描述性视图」
    # 边界不变：仍不按 capability status 过滤，禁止用于复用/回填判定。
    try:
        from types import SimpleNamespace

        from app.lib.gis.capability_conformance import (
            CODE_ID_DANGLING,
            CODE_METADATA_INCOMPLETE,
            aggregate_tool_issues,
            validate_capability_conformance,
        )

        algo_view = [
            SimpleNamespace(
                capabilities=proj["capabilities"],
                tool_candidates=proj["tool_candidates"],
            )
            for proj in manifest.algorithms.values()
        ]
        conformance = validate_capability_conformance(
            capability_ids=cap_ids,
            algorithms=algo_view,
            tool_metadata=sorted(raw_tool_meta.items()),
        )
        for issue in conformance:
            if issue.severity == "fatal":
                _fatal(issue.code, f"{issue.tool} → capability {issue.capability}: {issue.detail}")
        # 容量类 warning 折叠为聚合单条（防 61+ 条启动噪音）；分歧逐条
        # 披露（有界 ≤8 —— 多 provider 等价性是逐能力语义，聚合会丢信息）。
        for agg in aggregate_tool_issues(
                conformance, codes=["capability_binding_unbacked"],
                code="tool_capability_divergence",
                detail_header="declared capability binding not algorithm-backed"):
            _warn(agg.code, agg.detail)
        for agg in aggregate_tool_issues(
                conformance, codes=[CODE_METADATA_INCOMPLETE],
                code="descriptor_metadata_incomplete",
                detail_header="capability-declaring tool with incomplete ABI metadata"):
            _warn(agg.code, agg.detail)
        divergence_shown = 0
        for issue in conformance:
            if issue.code == CODE_ID_DANGLING:
                continue
            if issue.code != "provider_output_contract_divergence" or divergence_shown >= 8:
                continue
            _warn(issue.code, f"{issue.capability}: {issue.detail}")
            divergence_shown += 1

        for name in sorted(manifest.declared_capability_bindings):
            for cap in manifest.declared_capability_bindings[name]:
                if cap not in cap_ids:
                    continue  # 悬空已 fatal，不入图（诚实缺省）
                caps_for_tool = manifest.tool_to_capability.setdefault(name, [])
                if cap not in caps_for_tool:
                    caps_for_tool.append(cap)
                tools_for_cap = manifest.capability_to_tools.setdefault(cap, [])
                if name not in tools_for_cap:
                    tools_for_cap.append(name)
    except Exception as e:  # noqa: BLE001 — 校验器缺席按既有语义编译
        _warn("capability_conformance_unavailable", str(e))

    # 网络域工具必须有 capability 归属（R2 parity 的持续防回归）。
    # 豁免：webgis_* 规划入口工具（harness 面，非 capability 分析）。
    for name, proj in sorted(manifest.tools.items()):
        if name.startswith("webgis_"):
            continue
        if "network" in proj["domains"] and name not in manifest.tool_to_capability:
            _warn("network_tool_orphan", f"{name} 无 capability 绑定（planner 不可达）")

    # planned capability 无 native 算法 → planned 议题（信息性）
    for cid, proj in sorted(manifest.capabilities.items()):
        if proj["status"] == "planned" and cid not in manifest.capability_to_algorithms:
            _planned("planned_capability", f"{cid} 为 planned 且无算法实现")
        if proj["status"] == "native" and cid not in manifest.capability_to_algorithms:
            _warn("capability_no_algorithm", f"native capability {cid} 无算法绑定")

    # ── 4. map model registry（别名解析）─────────────────────────────
    try:
        from app.lib.cartography.model_library import get_map_model_registry
        ml = get_map_model_registry()
        ml_ids = set(getattr(ml, "_by_id", {}).keys())
        for mid in sorted(ml_ids):
            model = ml.get(mid)
            manifest.map_models[mid] = {
                "runtime_status": getattr(model, "runtime_status", "native"),
                "version": getattr(model, "version", "1.0"),
                "aliases": sorted(getattr(model, "aliases", None) or []),
            }
        alias_map: Dict[str, str] = dict(getattr(ml, "_alias", {}) or {})
        for alias, target in sorted(alias_map.items()):
            if target not in ml_ids:
                _fatal("map_alias_dangling", f"别名 {alias} → 模型 {target} 不存在")
            else:
                manifest.alias_to_map_model[alias] = target
    except Exception as e:  # noqa: BLE001
        _warn("map_model_registry_unavailable", str(e))

    # ── 5. component / template / recipe / product template ──────────
    try:
        from app.lib.cartography.component_registry import get_component_registry
        comp = get_component_registry()
        for cid in _registry_ids(comp):
            d = comp.get(cid)
            manifest.components[cid] = {
                "type": getattr(d, "type", ""),
                "category": str(getattr(d, "category", "")),
                "runtime_status": getattr(d, "runtime_status", "native"),
            }
    except Exception as e:  # noqa: BLE001
        _warn("component_registry_unavailable", str(e))
    try:
        from app.schemas.template_registry import get_template_registry
        tr = get_template_registry()
        for tid in sorted(getattr(tr, "_by_id", {}).keys()):
            t = tr.get(tid)
            manifest.templates[tid] = {
                "kind": str(getattr(t, "kind", "")),
                "version": str(getattr(t, "version", "1")),
            }
    except Exception as e:  # noqa: BLE001
        _warn("template_registry_unavailable", str(e))
    try:
        from app.services.gis_harness.recipes import get_recipe_registry
        rr = get_recipe_registry()
        # Workflow V2（Goal C / C12）：recipe 投影从「空壳」修正为真实编排面
        # + 内容指纹。历史代码读 r.capabilities / r.task —— CartographyRecipe
        # 上不存在这两个属性，投影恒空、recipe 内容从不参与指纹；capability
        # 悬空 fatal 实际从未生效。修正后：capability 引用悬空 fatal（真正
        # 生效），workflow 语义变化必然改变 manifest.fingerprint → 旧计划
        # 经 is_stale_plan 可感知 stale（复用既有 manifest 体系，无第二套）。
        for rid in _registry_ids(rr):
            r = rr.get(rid)
            from app.services.gis_harness.workflow_schema import recipe_capability_ids
            caps = sorted(recipe_capability_ids(r))
            # R1-B10：指纹复用 registry 的注册期缓存（单一计算点），避免
            # 双份计算漂移（registry 原地改 recipe 时两处指纹会分叉）。
            manifest.recipes[rid] = {
                "capabilities": caps,
                "tasks": sorted(str(t) for t in (getattr(r, "intent_tasks", None) or [])),
                "schema_version": int(getattr(r, "schema_version", 1) or 1),
                "content_fingerprint": rr.content_fingerprint_of(rid)[:32],
                "primary_cartography": str(getattr(r, "primary_cartography", "") or ""),
            }
            for c in caps:
                if c not in cap_ids:
                    _fatal("recipe_dangling_capability", f"recipe {rid} → capability {c} 不存在")
    except Exception as e:  # noqa: BLE001
        _warn("recipe_registry_unavailable", str(e))
    try:
        from app.services.gis_harness.product_templates import get_product_template_registry
        ptr = get_product_template_registry()
        for pid in _registry_ids(ptr):
            manifest.product_templates[pid] = {}
    except Exception as e:  # noqa: BLE001
        _warn("product_template_registry_unavailable", str(e))

    # ── 6. 指纹（Phase 4）────────────────────────────────────────────
    # Wave-11：数值后端环境进指纹（先捕获再指纹 —— 同环境确定性）。
    manifest.runtime_env = capture_runtime_env()
    fingerprint_payload = {
        "manifest_version": MANIFEST_VERSION,
        "capabilities": manifest.capabilities,
        "algorithms": manifest.algorithms,
        "tools": manifest.tools,
        "map_models": manifest.map_models,
        "alias_to_map_model": manifest.alias_to_map_model,
        "components": manifest.components,
        "templates": manifest.templates,
        "recipes": manifest.recipes,
        "product_templates": manifest.product_templates,
        "parameter_contracts": manifest.parameter_contracts,
        "runtime_env": manifest.runtime_env,
    }
    manifest.fingerprint = hashlib.sha256(
        _canonical(fingerprint_payload).encode("utf-8"), usedforsecurity=False,
    ).hexdigest()
    manifest.issues = issues
    # 权威代发布（GOAL-20261130-01 读路径一致性收口）：缓存已锚定（非空）
    # 时，本次编译的投影即当前权威代 —— 直接发布到进程单例，保证
    # 「bare 编译返回值 == 进程缓存代」的不变量（stale 判定族
    # session_plan_stale / _manifest_stale 依赖此式）。否则注入面在两次
    # 刷新之间发生动态变化（测试的直接 register/替身）时，缓存停留在旧代
    # 而 bare 编译给出新代，stale 判定连环误报（runtime_v2_manifest 在
    # 全分片负载下的复红回因）。
    # 边界：未锚定（冷启动/未注入）绝不写入 —— #1084「未锚定绝不编译钉死
    # 进程」语义不变；本函数在 get_runtime_manifest 的锁内路径被调用时
    # 非阻塞取锁失败 → 跳过发布（该调用方随后自行赋值，结果同代，无死锁
    # —— threading.Lock 不可重入）。
    global _cached_manifest
    if _cached_manifest is not None and _lock.acquire(blocking=False):
        try:
            _cached_manifest = manifest
        finally:
            _lock.release()
    return manifest


_lock = threading.Lock()
_cached_manifest: Optional[CompiledRuntimeManifest] = None


def get_runtime_manifest(
    refresh: bool = False,
    tool_registry: Optional[Any] = None,
) -> CompiledRuntimeManifest:
    """进程级单例访问（compile once）。测试/模板注册后传 refresh=True。

    ``tool_registry`` 显式传入时按该 registry 编译（set_tool_registry /
    anchored refresh 的权威对齐路径）；缺省保持惰性构建（pre-injection
    兼容，#1084 语义不变）。

    WP6（GOAL-20261130-01）读路径纪律：缓存命中时**无锁直读**（快照引用
    发布后只读，CPython 引用读原子）；锁被编译持有时观测读返回**旧代快照**
    而不是阻塞等整轮编译 —— 1k descriptors 量级的重编译不得阻塞 turn 准入
    的 generation 读取（read-mostly 无惊群；基准见
    tests/benchmarks/test_pi_capability_epoch_perf.py）。缓存缺席（冷启动）
    才阻塞等待首次编译。
    """
    global _cached_manifest
    if not refresh:
        # C5（R1-C）：快照发布后只读、CPython 引用读原子 —— 缓存命中即
        # 真无锁直读。F3（R1-B）：invalidate 并发竞窗下本地引用可能为
        # None —— 回退阻塞慢路径（签名承诺非 None）。
        snapshot = _cached_manifest
        if snapshot is not None:
            return snapshot
    with _lock:
        if refresh or _cached_manifest is None:
            _cached_manifest = compile_runtime_manifest(tool_registry)
        return _cached_manifest


def refresh_runtime_manifest(
    tool_registry: Optional[Any] = None,
) -> CompiledRuntimeManifest:
    return get_runtime_manifest(refresh=True, tool_registry=tool_registry)


def invalidate_runtime_manifest_cache() -> None:
    """失效进程 manifest 缓存（GOAL-20261130-01 测试/热替场语义）。

    置空后下一个读者按当时真实 registry 源惰性重建 —— 与 master 的
    compile-once 首读语义一致。测试注入还原时优先用它而不是立即刷新：
    惰性路径的编译结果依赖当时全局单例状态，提前刷新会把"还原时刻"的
    指纹钉进缓存，与后续读者自己的重建产生分叉。
    """
    global _cached_manifest
    with _lock:
        _cached_manifest = None


def refresh_runtime_manifest_if_anchored(
    tool_registry: Optional[Any] = None,
) -> Optional[CompiledRuntimeManifest]:
    """动态注册（技能/用户模板等）后的**锚定重算**（能力代际，GOAL-20261130-01）。

    仅当进程 manifest 已被 ``set_tool_registry`` 锚定（缓存非空）才重编译：

    - 启动序 ``init_tools → load_skills → set_tool_registry`` 中 load_skills
      触发本函数时缓存仍为 None → no-op（注入时统一重编译），同时杜绝
      惰性编译路径的递归（compile→init_tools→load_skills→compile）；
    - **非阻塞取锁**：``compile_runtime_manifest`` 在 ``_lock`` 内执行，其
      惰性路径会 init_tools→load_skills→回到本函数 —— 阻塞取锁即自死锁
      （threading.Lock 不可重入）。取不到锁 = 上层正在编译 = no-op；
    - 未锚定绝不编译 —— 防止把空工具面指纹提前钉死进程（#1084 语义）；
    - ``PI_CAPABILITY_EPOCH_REFRESH=0`` kill switch → no-op（完全回到
      既有行为；回滚路径必须真实存在）。

    返回新 manifest；未刷新返回 None（调用方据此诚实降级，绝不谎报已换代）。
    """
    import os

    raw = (os.getenv("PI_CAPABILITY_EPOCH_REFRESH", "1") or "1").strip().lower()
    if raw in ("0", "false", "off", "no"):
        return None
    if not _lock.acquire(blocking=False):
        return None  # 上层编译进行中（锁不可重入）→ no-op
    try:
        anchored = _cached_manifest is not None
    finally:
        _lock.release()
    if not anchored:
        return None
    # 权威优先：投影始终对齐 set_tool_registry 注入的权威 registry。注入点
    # 缺席时绝不改写缓存 —— load_skills 携带的是局部/替身 registry，用它
    # 改写进程单例会让缓存与 bare 编译分叉成两代指纹（stale 判定连环误报，
    # runtime_v2_manifest 三例回因）。生产序不受影响：启动序 load_skills
    # 触发本函数时缓存仍为 None（上方 no-op）；动态注册重算均发生在
    # set_tool_registry 注入之后（injected 在场，照常对齐）。
    try:
        from app.agent_pi_bridge import try_get_tool_registry

        injected = try_get_tool_registry()
    except Exception:  # noqa: BLE001 — 注入点缺席按调用方 registry 编译
        injected = None
    if injected is None:
        return None
    source = injected
    # 变更基线：非阻塞取锁（编译进行中 → 无基线，跳过本轮 diff 记录）。
    if _lock.acquire(blocking=False):
        try:
            before = _cached_manifest
        finally:
            _lock.release()
    else:
        before = None
    manifest = get_runtime_manifest(refresh=True, tool_registry=source)
    # 变更证据（GOAL-20261130-01 WP2）：有界 ring —— "没有代事实不能宣称
    # 已更新"。失败只降级为无记录，绝不阻断刷新。
    try:
        from app.services.chat.pi_capability_epoch import (
            diff_tool_projections,
            record_capability_transition,
        )

        if before is None or str(before.fingerprint) == str(manifest.fingerprint):
            # F4（R1-B）+ P3-6（R1-A）：零变化不记证据；before 基线缺失
            # （锁忙）也不记 —— 否则 diff 把全量工具当 added，噪音挤掉
            # ring 里的真实变更历史。
            return manifest
        diff = diff_tool_projections(
            dict(getattr(before, "tools", {}) or {}),
            dict(getattr(manifest, "tools", {}) or {}),
        )
        record_capability_transition(
            reason="anchored_refresh",
            before_fingerprint=str(getattr(before, "fingerprint", "") or ""),
            after_fingerprint=str(getattr(manifest, "fingerprint", "") or ""),
            added=diff["added"],
            removed=diff["removed"],
            changed=diff["changed"],
        )
    except Exception:  # noqa: BLE001 — 证据面绝不阻断权威刷新
        logger.debug("[runtime-manifest] transition record skipped", exc_info=True)
    return manifest


def validate_runtime_manifest_strict(manifest: CompiledRuntimeManifest) -> None:
    """启动 fail-fast 门（lifespan 调用）。

    fatal 议题 → RuntimeError，一律 fail-fast，无降级逃生——manifest
    fatal=0 由 CI 守门 job 与测试保证，逃生口只会把破损 contract 放上
    生产（2026-12-07 移除原环境变量降级开关，见 GOAL-20261207-P1 WP6）。
    warning/planned → 日志（可观测，不阻断）。
    """
    fatal = manifest.fatal_issues()
    for issue in manifest.issues:
        logger.log(
            logging.WARNING if issue.severity == "fatal" else logging.INFO,
            "[runtime-manifest] %s %s: %s", issue.severity, issue.code, issue.detail,
        )
    if fatal:
        raise RuntimeError(
            "Compiled GIS Runtime Manifest has fatal issues: "
            + "; ".join(f"{i.code}: {i.detail}" for i in fatal)
        )
