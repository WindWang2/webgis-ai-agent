"""MapCritique —— 地图感知观察批评（V7 ADR-0134 D5）。

V6 基线（render_observation + observation_states + completion validators）
已覆盖图层可见性 / 挂载 / 数据在场 / 组件槽位 / 布局重叠 / 导出对齐；
V7 Goal Phase E 要求的**制图语义级**缺口（audit W6）：

- blank map（全层 rendered 但数据全缺 ——「文件生成成功」≠「有内容的图」）；
- invalid bounds（结果 bbox 倒置/非有限）；
- scalebar / north_arrow / title 出版件完整性（facet 槽位只覆盖 legend 族
  —— semantics.py 自注「不建第三词表」，本模块同样只消费既有词表）；
- label collision（渲染遥测比率 → 既有 CARTO_LABEL_* 阈值，telemetry
  缺席诚实降级）；
- overlay mismatch 聚合面（planned ∩ observed = ∅ 的硬错位披露）。

契约：

- **纯函数**：``critique_map_state(chapter, mapspec, observation)`` ——
  同输入同 findings；不写状态、不修状态（修复路由走既有通道：
  findings 带 ``family`` → ``_apply_repairs`` 的 add_component /
  runtime_repair 的 reassert；无修复 → 披露）。
- **Findings = 既有 MapCompletionFinding**（同词表同 schema —— finalizer
  可直接并轨消费；不建第二 finding 类型）。
- **诚实缺席**：observation 缺席的检查一律跳过（不猜）；导出件完整性
  仅在「有结果图层 + 声明导出 png/pdf」时检查（不对抗交互-only 产品）。
- **闭环**：observation → critique → repair → re-observe 的驱动点复用
  既有 finalizer 触发面（tool_result / turn_settled / observation POST）
  —— 本模块是那个闭环的「看」半边，「修」半边全量复用 V4-V6 通道。
"""
from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional, Tuple

from app.services.gis_harness.completion.contracts import MapCompletionFinding

logger = logging.getLogger(__name__)

#: 检查词表（封闭）。
C_BLANK_MAP = "blank_map_risk"
C_INVALID_BOUNDS = "invalid_result_bounds"
C_EXPORT_COMPLETENESS = "export_component_missing"
C_LABEL_COLLISION = "label_collision"
C_OVERLAY_MISMATCH = "planned_observed_mismatch"
# Track B（M13）：导出标注确定性 findings（证据面，不建新 verdict engine ——
# 严重度只有 warning/info，修复路由留给既有 user/agent 通道）。
C_EXPORT_LABEL_BUDGET = "export_label_budget_exceeded"
C_EXPORT_LABEL_SUPPRESSED = "export_label_suppressed"
C_EXPORT_LABEL_TRUNCATED = "export_label_truncated"

#: 出版件组件完整性词表（消费既有组件类型词表 —— 不建第三词表）。
_PUBLICATION_COMPONENTS: Tuple[str, ...] = ("title", "north_arrow", "scale_bar")

#: label collision 遥测键（render observation payload 的可选字段）。
_LABEL_COLLISION_KEYS: Tuple[str, ...] = (
    "label_collision_ratio", "labels_collision_ratio",
)


def _spec_components(mapspec: Optional[Dict[str, object]]) -> List[Dict[str, object]]:
    """spec 组件面：canonical 形态在 ``layout.components``（MapSpecLayoutConfig；
    与 tools_component/product_graph/runtime_bridge 同读径）。顶层
    ``components`` 键只作手工/旧载荷兼容回落 —— 只读顶层会让真实 spec 的
    出版组件恒判缺席（假阳性 warning + add_component 修复路由）。
    """
    if not isinstance(mapspec, dict):
        return []
    layout = mapspec.get("layout")
    comps = layout.get("components") if isinstance(layout, dict) else None
    if comps is None:
        comps = mapspec.get("components")
    return [c for c in (comps or []) if isinstance(c, dict)]


def _component_types(mapspec: Optional[Dict[str, object]]) -> set:
    return {
        str(c.get("type") or "") for c in _spec_components(mapspec) if c.get("type")
    }


def _planned_layers(chapter: Dict[str, object]) -> List[Dict[str, object]]:
    return [
        ly for ly in (chapter.get("map_layers") or [])
        if isinstance(ly, dict) and ly.get("layer_id")
    ]


def _observed_layers(observation: Optional[Dict[str, object]]) -> Dict[str, Dict[str, object]]:
    """观察层索引（layer_id → 条目），双形状兼容。

    canonical 载荷是 list[dict]（chat_schema，条目带 id/runtime_store_id，
    索引口径与 render_observation._observed_layers_by_id 同源）；dict 形状
    保留兼容（旧客户端/手工构造）。此前对 list 调 .items() 抛
    AttributeError，被 pipeline 的 except 整体吞掉 —— 五项 V7 检查全数
    静默失效。
    """
    if not isinstance(observation, dict):
        return {}
    raw = observation.get("layers")
    if isinstance(raw, dict):
        return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
    out: Dict[str, Dict[str, object]] = {}
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        for key in ("id", "runtime_store_id"):
            val = str(entry.get(key) or "")
            if val and val not in out:
                out[val] = entry
    return out


def _finite_bbox(bbox: Any) -> bool:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return False
    try:
        values = [float(v) for v in bbox]
    except (TypeError, ValueError):
        return False
    if any(not math.isfinite(v) for v in values):
        return False
    minx, miny, maxx, maxy = values
    return minx < maxx and miny < maxy


def _label_collision_ratio(observation: Optional[Dict[str, object]]) -> Optional[float]:
    """遥测比率提取（可选键；缺席 → None —— 诚实降级不猜）。"""
    if not isinstance(observation, dict):
        return None
    for key in _LABEL_COLLISION_KEYS:
        raw = observation.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            value = float(raw)
            if 0.0 <= value <= 1.0:
                return value
    labels = observation.get("labels")
    if isinstance(labels, dict):
        raw = labels.get("collision_ratio")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            value = float(raw)
            if 0.0 <= value <= 1.0:
                return value
    return None


def _label_thresholds() -> Tuple[float, float]:
    """既有 CARTO_LABEL_* 阈值（config 缺席 → 保守默认 0.10/0.25）。"""
    try:
        from app.core.config import settings

        return float(getattr(settings, "CARTO_LABEL_WARN_RATIO", 0.10)), float(
            getattr(settings, "CARTO_LABEL_FAIL_RATIO", 0.25))
    except Exception:  # noqa: BLE001 — settings 缺席按保守默认
        return 0.10, 0.25


# ── 检查（纯函数）────────────────────────────────────────────────────────


def check_blank_map(
    chapter: Dict[str, object],
    observation: Optional[Dict[str, object]],
) -> List[MapCompletionFinding]:
    """全层已渲染但特征计数全 0 → blank_map_risk（error；无遥测则缺席）。

    viewport-scoped 计数为 0 不谎报 —— 只在 observation 明确携带
    feature_count 键的层上判定（与 observation_states 的 data_present
    纪律同源：证据缺席不给结论）。"""
    observed = _observed_layers(observation)
    if not observed:
        return []
    rendered_layers = []
    counts: List[int] = []
    for _lid, entry in observed.items():
        if entry.get("render_complete") is not True:
            continue
        rendered_layers.append(entry)
        fc = entry.get("feature_count")
        if isinstance(fc, (int, float)) and not isinstance(fc, bool):
            counts.append(int(fc))
    if not rendered_layers:
        return []
    # 诚实缺席：任一已渲染层未报计数 → 证据不全，不猜（与
    # observation_states 的 data_present 纪律同源）。
    if len(counts) != len(rendered_layers):
        return []
    if counts and all(c <= 0 for c in counts):
        return [MapCompletionFinding(
            code=C_BLANK_MAP,
            severity="error",
            target="map",
            detail=(f"all {len(rendered_layers)} rendered layers report "
                    f"feature_count<=0 — 渲染成功但数据不在场"),
        )]
    return []


def check_invalid_bounds(
    chapter: Dict[str, object],
    observation: Optional[Dict[str, object]],
) -> List[MapCompletionFinding]:
    """结果 bbox 倒置/非有限 → invalid_result_bounds（error；仅观察证据）。

    评审 F12：只消费**本轮** render observation 携带的 bbox —— 上一代
    成品块的 stored bbox 可能陈旧（本轮重验会误报 error → failed）；
    观察缺席 → 不判（诚实缺席）。"""
    if not isinstance(observation, dict):
        return []
    bbox = observation.get("result_bbox")
    if bbox is None:
        return []
    if not _finite_bbox(bbox):
        return [MapCompletionFinding(
            code=C_INVALID_BOUNDS,
            severity="error",
            target="viewport",
            detail=f"result bbox invalid: {str(bbox)[:80]}",
        )]
    return []


def check_publication_components(
    chapter: Dict[str, object],
    mapspec: Optional[Dict[str, object]],
) -> List[MapCompletionFinding]:
    """出版件完整性：有结果图层且声明 png/pdf 导出 → title/north_arrow/
    scale_bar 应在 spec 组件中（缺席 → warning + add_component 修复路由）。

    legend/colorbar 族归 semantics/validators 既有检查 —— 本检查只补
    audit W6 点名的三件套，不重复别人的词表。"""
    if not _planned_layers(chapter):
        return []
    if not isinstance(mapspec, dict) or not _declares_publication_export(mapspec):
        return []  # 无 spec / 交互-only 产品不做出版件要求（不对抗既有模板）
    present = _component_types(mapspec)
    findings: List[MapCompletionFinding] = []
    for comp_type in _PUBLICATION_COMPONENTS:
        if comp_type in present:
            continue
        findings.append(MapCompletionFinding(
            code=C_EXPORT_COMPLETENESS,
            severity="warning",
            target=comp_type,
            detail=f"publication export declared but component '{comp_type}' missing",
            family=[comp_type],
        ))
    return findings


def check_label_collision(
    observation: Optional[Dict[str, object]],
) -> List[MapCompletionFinding]:
    """遥测比率 vs 既有 CARTO_LABEL_* 阈值（可选遥测；缺席 → 零 finding）。"""
    ratio = _label_collision_ratio(observation)
    if ratio is None:
        return []
    warn_t, fail_t = _label_thresholds()
    if ratio >= fail_t:
        return [MapCompletionFinding(
            code=C_LABEL_COLLISION,
            severity="error",
            target="labels",
            detail=f"label collision ratio {ratio:.2f} >= fail threshold {fail_t:.2f}",
        )]
    if ratio >= warn_t:
        return [MapCompletionFinding(
            code=C_LABEL_COLLISION,
            severity="warning",
            target="labels",
            detail=f"label collision ratio {ratio:.2f} >= warn threshold {warn_t:.2f}",
        )]
    return []


def check_overlay_mismatch(
    chapter: Dict[str, object],
    observation: Optional[Dict[str, object]],
) -> List[MapCompletionFinding]:
    """planned ∩ observed = ∅ 且观察在场 → 硬错位披露（error）。

    与 render_observation 的逐层 missing 不同：这是聚合面 —— 全部计划层
    一个都没观察到（观察可能对错了 spec / revision）。"""
    planned = {str(ly.get("layer_id")) for ly in _planned_layers(chapter)}
    observed = _observed_layers(observation)
    if not planned or not observed:
        return []
    if planned.isdisjoint(observed.keys()):
        return [MapCompletionFinding(
            code=C_OVERLAY_MISMATCH,
            severity="error",
            target="map",
            detail=(f"none of {len(planned)} planned layers observed "
                    f"(observed={len(observed)}) — 疑似观察/spec 错位"),
        )]
    return []


# ── Track B（M13）：导出标注确定性 findings（只读编译适配） ────────────────


def check_export_label_diagnostics(
    mapspec: Optional[Dict[str, object]],
) -> List[MapCompletionFinding]:
    """确定性导出编译的标注证据（budget/抑制/截断）→ bounded findings。

    只读适配（不建 verdict engine）：spec 声明 deterministic 碰撞 + 出版
    导出时，用 ``compile_mapspec_to_svg_detailed`` 的确定性 diagnostics
    产出**证据级** finding（warning/info）：
    - ``label_budget_exceeded``：MAX_LABELS_PER_EXPORT 预算外的标注被丢 ——
      出版图可能少名字（warning）；
    - ``label_collision_relaxed``：抑制数超过放置数一半 —— 密度告警
      （warning）；
    - ``label_truncated``：文本被截断（info，可读性披露）。

    编译失败/条件不满足 → 零 finding（诚实缺席，绝不猜）。修复路由（若
    用户/Agent 决定收口）走既有组件/图层 mutation 通道，不在本检查内。
    """
    if not isinstance(mapspec, dict):
        return []
    labels_cfg = (mapspec.get("layout") or {}).get("labels") if isinstance(mapspec.get("layout"), dict) else None
    if not isinstance(labels_cfg, dict) or labels_cfg.get("collision") != "deterministic":
        return []
    if not _declares_publication_export(mapspec):
        return []
    has_symbol = any(
        isinstance(ly, dict) and ly.get("type") in ("symbol", "text")
        for ly in (mapspec.get("layers") or [])
    )
    if not has_symbol:
        return []
    try:
        from app.services.mapspec_to_svg import compile_mapspec_to_svg_detailed

        result = compile_mapspec_to_svg_detailed(
            mapspec, target_dpi=96, width=800, height=600, padding=20
        )
    except Exception:  # noqa: BLE001 - 证据面：编译失败不给结论
        logger.debug("export label diagnostics compile failed", exc_info=True)
        return []
    findings: List[MapCompletionFinding] = []
    seen_codes: set = set()
    for d in getattr(result, "diagnostics", []) or []:
        code = d.get("code")
        detail = str(d.get("detail") or "")[:120]
        # 同码去重（首条为准，R3 评审）：label_truncated 每要素一条会把
        # budget/suppressed 挤出聚合 12 条帽。
        if code in seen_codes:
            continue
        if code == "label_budget_exceeded":
            seen_codes.add(code)
            findings.append(MapCompletionFinding(
                code=C_EXPORT_LABEL_BUDGET,
                severity="warning",
                target="labels",
                detail=f"deterministic export dropped labels beyond budget ({detail})",
            ))
        elif code == "label_collision_relaxed":
            placed = _parse_placed(detail)
            suppressed = _parse_suppressed(detail)
            if placed is not None and suppressed is not None and suppressed * 2 > placed:
                seen_codes.add(code)
                findings.append(MapCompletionFinding(
                    code=C_EXPORT_LABEL_SUPPRESSED,
                    severity="warning",
                    target="labels",
                    detail=(f"deterministic export suppressed {suppressed} of "
                            f"{placed + suppressed} labels (density/fidelity risk)"),
                ))
        elif code == "label_truncated":
            seen_codes.add(code)
            findings.append(MapCompletionFinding(
                code=C_EXPORT_LABEL_TRUNCATED,
                severity="info",
                target="labels",
                detail=f"export labels truncated ({detail})",
            ))
    return findings


def _declares_publication_export(mapspec: Dict[str, object]) -> bool:
    """exports 声明是否含出版格式 —— 兼容 str（"png"）与 dict 形状。

    R3 评审：map_plan_compiler（projector.py:238）产出 ``{"fmt": "png", ...}``
    dict 元素，``str(dict)`` 永不等于 "png" 会让检查在主管道产物形状下
    静默失活 —— 按 fmt/format/type 键取值判定。
    """
    for e in (mapspec.get("exports") or []):
        fmt = ""
        if isinstance(e, str):
            fmt = e.lower()
        elif isinstance(e, dict):
            for key in ("fmt", "format", "type"):
                v = e.get(key)
                if isinstance(v, str):
                    fmt = v.lower()
                    break
        if fmt in ("png", "pdf", "svg", "jpg"):
            return True
    return False


def _parse_placed(detail: str) -> Optional[int]:
    try:
        return int(detail.split("placed=")[1].split()[0])
    except (IndexError, ValueError):
        return None


def _parse_suppressed(detail: str) -> Optional[int]:
    try:
        return int(detail.split("suppressed=")[1].split()[0])
    except (IndexError, ValueError):
        return None


# ── 聚合入口 ─────────────────────────────────────────────────────────────


def critique_map_state(
    chapter: Optional[Dict[str, object]],
    mapspec: Optional[Dict[str, object]] = None,
    observation: Optional[Dict[str, object]] = None,
) -> List[MapCompletionFinding]:
    """全量批评（纯函数；bounded findings —— 供 finalizer 并轨/独立消费）。"""
    if not isinstance(chapter, dict) or not chapter:
        return []
    findings: List[MapCompletionFinding] = []
    findings.extend(check_blank_map(chapter, observation))
    findings.extend(check_invalid_bounds(chapter, observation))
    findings.extend(check_publication_components(chapter, mapspec))
    findings.extend(check_label_collision(observation))
    findings.extend(check_overlay_mismatch(chapter, observation))
    findings.extend(check_export_label_diagnostics(mapspec))
    return findings[:12]


__all__ = [
    "C_BLANK_MAP",
    "C_INVALID_BOUNDS",
    "C_EXPORT_COMPLETENESS",
    "C_LABEL_COLLISION",
    "C_OVERLAY_MISMATCH",
    "C_EXPORT_LABEL_BUDGET",
    "C_EXPORT_LABEL_SUPPRESSED",
    "C_EXPORT_LABEL_TRUNCATED",
    "check_blank_map",
    "check_invalid_bounds",
    "check_publication_components",
    "check_label_collision",
    "check_overlay_mismatch",
    "check_export_label_diagnostics",
    "critique_map_state",
]
