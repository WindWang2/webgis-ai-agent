"""Bounded cartographic desired-state review and AUTO_SAFE repair.

This module composes the existing semantic evaluator; it is not a second
validator or an agent loop. It only edits an immutable MapSpec candidate's
presentation fields and leaves runtime ACK/convergence to the harness stage.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
import json
import math
from typing import Any, Callable, Dict, List, Optional, Set

from app.contracts.workbench_locks import (
    LOCK_CONFLICT_CODE,
    is_entity_locked,
    locked_layer_ids_of,
)
from app.lib.cartography.semantic_checks import (
    _paint_methods,
    _paint_output_colors,
    evaluate_cartography_semantics,
)


MAX_REPAIR_ITERATIONS = 2
_SOURCE_METADATA_KEYS = (
    "type",
    "ref",
    "ref_id",
    # Raw URL/dataPath values may contain userinfo, signed query strings, or
    # private object names. ``data_fingerprint`` carries stable source identity
    # without putting credentials into review evidence.
    "bounds",
    "imageSize",
    "profile",
    "profile_fingerprint",
    "data_fingerprint",
)
_LAYER_METADATA_KEYS = (
    "id",
    "source",
    "type",
    "visible",
    "minzoom",
    "maxzoom",
    "layout",
    "paint",
    "filter",
    "legend_spec",
    # label 刻意不进指纹键集：指纹是地图状态的身份（修订门 / 撤销 / 取代
    # 守卫 / 黄金语料都以它为准），键集一变全部漂移。step 结果摘要需要的
    # label 由 llm_result_formatter._with_layer_labels 另行补带。
    # v1.5/v1.6 语义缩放字段：表达窗口计划与结构 zoom 门参与身份推导
    # （RenderWork work_id / C13 截图 revision 门 / superseded 代守卫都从
    # 该指纹派生——representation-only 变异不能是"隐身代"）。
    "representation",
    "visibility",
    "provenance",
    "cartographic_intent",
    "cartographic_profile",
    "grammar_decision",
    # F263(a)：渲染/数据语义字段不得成为指纹盲区 —— raster_style /
    # symbol_asset / diagram_symbol / flow / trajectory 任一变化都必须
    # 产生新指纹（旧观察/undo checkpoint 不得盖章到新 revision）。
    "raster_style",
    "symbol_asset",
    "diagram_symbol",
    "flow",
    "trajectory",
)
_MAX_METADATA_NODES = 4_096
_MAX_METADATA_DEPTH = 8
_MAX_METADATA_ITEMS = 256
_MAX_METADATA_STRING = 512


def _bounded_metadata(
    value: Any,
    *,
    depth: int = 0,
    budget: Optional[List[int]] = None,
) -> Any:
    """Copy structured evidence into a finite, credential-safe projection."""
    if budget is None:
        budget = [_MAX_METADATA_NODES]
    if budget[0] <= 0 or depth > _MAX_METADATA_DEPTH:
        return {"truncated": True}
    budget[0] -= 1
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return {"non_finite": str(value)}
        return value
    if isinstance(value, str):
        if len(value) <= _MAX_METADATA_STRING:
            return value
        digest = hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()
        return {"sha256": digest, "length": len(value)}
    if isinstance(value, dict):
        projected = {
            str(key): _bounded_metadata(item, depth=depth + 1, budget=budget)
            for key, item in list(value.items())[:_MAX_METADATA_ITEMS]
        }
        if len(value) > _MAX_METADATA_ITEMS:
            omitted = list(value.items())[_MAX_METADATA_ITEMS:]
            payload = json.dumps(
                omitted, ensure_ascii=False, sort_keys=True, default=str,
                separators=(",", ":"),
            ).encode("utf-8")
            projected["__omitted_metadata__"] = {
                "count": len(omitted),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        return projected
    if isinstance(value, (list, tuple)):
        projected = [
            _bounded_metadata(item, depth=depth + 1, budget=budget)
            for item in value[:_MAX_METADATA_ITEMS]
        ]
        if len(value) > _MAX_METADATA_ITEMS:
            omitted = value[_MAX_METADATA_ITEMS:]
            payload = json.dumps(
                omitted, ensure_ascii=False, sort_keys=True, default=str,
                separators=(",", ":"),
            ).encode("utf-8")
            projected.append({
                "__omitted_metadata__": len(omitted),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
        return projected
    return {"unsupported_type": type(value).__name__}


def _profile_metadata(value: Any, budget: List[int]) -> Any:
    if not isinstance(value, dict):
        return {"profile_type": type(value).__name__}
    projected = {
        key: _bounded_metadata(value.get(key), budget=budget)
        for key in (
            "featureCount", "geometryTypes", "bbox", "crs", "crs_status",
            "fields_status",
        )
        if key in value
    }
    fields = value.get("fields")
    if isinstance(fields, dict):
        projected["fields"] = {
            str(field_name): {
                key: _bounded_metadata(field_info.get(key), budget=budget)
                for key in (
                    "type", "min", "max", "mean", "null_count", "sampleValues",
                )
                if isinstance(field_info, dict) and key in field_info
            }
            for field_name, field_info in list(fields.items())[:_MAX_METADATA_ITEMS]
        }
        if len(fields) > _MAX_METADATA_ITEMS:
            digest = hashlib.sha256()
            for field_name, field_info in list(fields.items())[_MAX_METADATA_ITEMS:]:
                item = {
                    str(field_name): {
                        key: field_info.get(key)
                        for key in (
                            "type", "min", "max", "mean", "null_count", "sampleValues",
                        )
                        if isinstance(field_info, dict) and key in field_info
                    }
                }
                digest.update(json.dumps(
                    item, ensure_ascii=False, sort_keys=True, default=str,
                    separators=(",", ":"),
                ).encode("utf-8"))
            projected["fields_omitted"] = {
                "count": len(fields) - _MAX_METADATA_ITEMS,
                "sha256": digest.hexdigest(),
            }
    return projected


def _project_source(source: Any, budget: List[int]) -> dict[str, object]:
    if not isinstance(source, dict):
        return {"descriptor_type": type(source).__name__}
    projected = {
        key: (
            _profile_metadata(source[key], budget)
            if key == "profile"
            else _bounded_metadata(source[key], budget=budget)
        )
        for key in _SOURCE_METADATA_KEYS
        if key in source
        and not (
            key in ("ref", "ref_id")
            and (
                not isinstance(source[key], str)
                or not source[key].startswith("ref:")
            )
        )
    }
    return projected


def _project_layer(layer: Any, budget: List[int]) -> Optional[dict[str, object]]:
    if not isinstance(layer, dict):
        return None
    return {
        key: _bounded_metadata(layer[key], budget=budget)
        for key in _LAYER_METADATA_KEYS
        if key in layer
    }


def _omitted_digest(items: Any, projector: Callable[[Any, List[int]], Any]) -> str:
    digest = hashlib.sha256()
    for identity, value in items:
        projected = projector(value, [_MAX_METADATA_NODES])
        digest.update(json.dumps(
            [identity, projected], ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8"))
    return digest.hexdigest()


def _fresh_budget() -> List[int]:
    """独立节点预算（每投影项一份）。

    共享单个预算时，先消费的域（sources）耗尽 4096 后，后续
    layers/layout/view/scene 全塌为 ``{"truncated": True}`` —— 指纹对
    paint/视野/表现变更失明，陈旧观察可被盖章到新 revision。与
    ``_omitted_digest`` 的逐项预算同口径。
    """
    return [_MAX_METADATA_NODES]


def cartographic_projection(mapspec: dict[str, object]) -> dict[str, object]:
    """Return the bounded metadata that can affect cartographic review.

    Source payloads are deliberately excluded. The profile and stable source
    descriptor are sufficient for the deterministic rules and keep review O(1)
    with respect to feature count.
    """
    sources = mapspec.get("sources") if isinstance(mapspec.get("sources"), dict) else {}
    projected_sources: dict[str, object] = {}
    layers = mapspec.get("layers") if isinstance(mapspec.get("layers"), list) else []
    source_items = list(sources.items())
    for source_id, source in source_items[:_MAX_METADATA_ITEMS]:
        projected_sources[str(source_id)] = _project_source(source, _fresh_budget())
    omitted_sources = source_items[_MAX_METADATA_ITEMS:]
    if omitted_sources:
        projected_sources["__omitted_sources__"] = {
            "count": len(omitted_sources),
            "sha256": _omitted_digest(omitted_sources, _project_source),
        }
    projected_layers = []
    for layer in layers[:_MAX_METADATA_ITEMS]:
        projected = _project_layer(layer, _fresh_budget())
        if projected is not None:
            projected_layers.append(projected)
    omitted_layers = list(enumerate(layers[_MAX_METADATA_ITEMS:], _MAX_METADATA_ITEMS))
    if omitted_layers:
        projected_layers.append({
            "__omitted_layers__": len(omitted_layers),
            "sha256": _omitted_digest(omitted_layers, _project_layer),
        })
    projection = {
        "version": mapspec.get("version"),
        "cartographic_profile": _bounded_metadata(
            mapspec.get("cartographic_profile"), budget=_fresh_budget()
        ),
        "view": _bounded_metadata(mapspec.get("view") or {}, budget=_fresh_budget()),
        "layout": _bounded_metadata(mapspec.get("layout") or {}, budget=_fresh_budget()),
        "time": _bounded_metadata(mapspec.get("time") or {}, budget=_fresh_budget()),
        # D1（评审）：scene（mode/terrain/camera/assets）此前不进指纹 ——
        # scene-only 变更（换模式/资产增删显隐）revision 前进而指纹不变，
        # 观察接受门只比对指纹，settle 窗口内的旧观察被误盖章到新 revision
        #（scene3d_assets/layers 证据归属错代）。与 view/layout/time 同款
        # 有界投影（指针/参数面，无数据负载；预算与截断语义一致）。
        "scene": _bounded_metadata(mapspec.get("scene") or {}, budget=_fresh_budget()),
        "sources": projected_sources,
        "layers": projected_layers,
        "source_count": len(sources),
        "layer_count": len(layers),
    }
    # v1.8（GOAL 03）：时态控制层**在场才**进投影 —— 时间游标/播放/对照
    # 变化必须是可观察 spec 变更（displayed_at 门控依赖）；同时存量无
    # temporal 的 spec 指纹逐位不变（product manifest 跨版本不漂移）。
    if mapspec.get("temporal"):
        projection["temporal"] = _bounded_metadata(
            mapspec.get("temporal"), budget=_fresh_budget())
    # F263(a)：多画幅帧产物配置（frame_product）此前不进指纹 ——
    # 帧布局/产物变化会成为「隐身代」。在场才投影（存量 spec 指纹逐位
    # 不变，mutation parity golden 不漂移）。
    if mapspec.get("frame_product"):
        projection["frame_product"] = _bounded_metadata(
            mapspec.get("frame_product"), budget=_fresh_budget())
    return projection


def cartographic_fingerprint(mapspec: dict[str, object]) -> str:
    payload = json.dumps(
        cartographic_projection(mapspec),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"carto-sha256:{hashlib.sha256(payload).hexdigest()}"


def _fingerprint(value: Any) -> str:
    payload = json.dumps(
        _bounded_metadata(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _failure_fingerprint(review: dict[str, object]) -> str:
    failures = [
        {
            "rule": check.get("rule"),
            "status": check.get("status"),
            "layer_id": check.get("layer_id"),
            "source_id": check.get("source_id"),
            "evidence": check.get("evidence") or {},
        }
        for check in review.get("checks", [])
        if check.get("status") == "fail"
    ]
    return _fingerprint(failures)


def _plan_auto_safe_repairs(review: dict[str, object]) -> List[dict[str, object]]:
    repairs: List[dict[str, object]] = []
    seen: set[str] = set()
    for check in review.get("checks", []):
        if check.get("status") != "fail" or check.get("repairability") != "auto_safe":
            continue
        fix = check.get("suggested_fix")
        if not isinstance(fix, dict) or not fix.get("operation"):
            continue
        fingerprint = _fingerprint(fix)
        if fingerprint not in seen:
            seen.add(fingerprint)
            repairs.append(copy.deepcopy(fix))
    return repairs


def _palette_name_for(colors: List[Any]) -> str:
    """替换色对应的色带名：与目录色带逐色一致取其名；是感知均匀锚点采样
    （carto.color.separability 的替代色带）记为 Viridis；都不是则留空。"""
    from app.lib.cartography.palettes import COLOR_PALETTES, perceptual_ramp

    wanted = list(colors)
    for name, ramp in COLOR_PALETTES.items():
        if list(ramp) == wanted:
            return name
    try:
        alternative = perceptual_ramp(len(wanted))
    except (ValueError, ZeroDivisionError):
        # 替代色带不可生成（长度不受支持）：不猜名字，按「未命中」回落。
        alternative = None
    return "Viridis" if alternative is not None and alternative == wanted else ""


def _apply_palette_change(layer: dict[str, object], colors: List[Any]) -> None:
    """AUTO_SAFE change_palette：按位替换图例色与 paint 输出色（长度一致才动）。

    只换呈现色，不触碰分类断点/类别键——分类语义由 legend_spec 的
    min/max/breaks/categories[].key 承载，颜色仅是呈现。长度不匹配时
    不动（下一次评审仍失败 → repair_exhausted，诚实终止）。
    换带后图例的色带名随实际颜色走，并把替换缘由并入 why：否则图例写着
    A、画的是 B，证据自相矛盾。
    """
    if not isinstance(colors, list) or not colors:
        return
    legend_spec = layer.get("legend_spec")
    if isinstance(legend_spec, dict):
        ramp_key = (
            "palette_colors"
            if isinstance(legend_spec.get("palette_colors"), list)
            else "colors" if isinstance(legend_spec.get("colors"), list)
            else None
        )
        if ramp_key and len(legend_spec[ramp_key]) == len(colors):
            previous = str(legend_spec.get("palette_id") or legend_spec.get("palette") or "")
            legend_spec[ramp_key] = list(colors)
            applied = _palette_name_for(colors)
            if applied and applied != previous:
                legend_spec["palette"] = applied
                legend_spec["palette_id"] = applied
                reason = f"color-separability repair: {previous or 'previous'} -> {applied}"
                legend_spec["why"] = f"{legend_spec.get('why') or ''} {reason}".strip()
        categories = legend_spec.get("categories")
        if isinstance(categories, list) and len(categories) == len(colors):
            for category, color in zip(categories, colors, strict=True):
                if isinstance(category, dict):
                    category["color"] = color
    paint = layer.get("paint")
    if not isinstance(paint, dict):
        return
    for _prop, spec in _paint_methods(paint):
        outputs = _paint_output_colors(spec)
        if len(outputs) != len(colors):
            continue
        method = spec.get("method")
        if method == "step":
            if spec.get("default") is not None:
                spec["default"] = colors[0]
                rest = colors[1:]
            else:
                rest = colors
            stops = spec.get("stops") or []
            for stop, color in zip(stops, rest, strict=True):
                if isinstance(stop, list) and len(stop) >= 2:
                    stop[1] = color
        elif method == "interpolate":
            for stop, color in zip(spec.get("stops") or [], colors, strict=True):
                if isinstance(stop, list) and len(stop) >= 2:
                    stop[1] = color
        elif method == "match":
            for case, color in zip(spec.get("cases") or [], colors, strict=True):
                if isinstance(case, list) and len(case) >= 2:
                    case[1] = color


def _apply_repairs(
    mapspec: dict[str, object], repairs: List[dict[str, object]]
) -> dict[str, object]:
    candidate = _presentation_copy(mapspec)
    layers = candidate.get("layers") if isinstance(candidate.get("layers"), list) else []
    by_id = {
        layer.get("id"): layer for layer in layers
        if isinstance(layer, dict) and layer.get("id")
    }
    for repair in repairs:
        operation = repair.get("operation")
        if operation not in (
            "normalize_opacity",
            "refresh_style_from_legend",
            "set_layer_visibility",
            "change_palette",
            "set_map_legend_visibility",
            "resolve_floating_layout",
        ):
            continue
        if operation == "resolve_floating_layout":
            # V7（Goal 08 Phase G/I）：浮动组件越界的确定性钳回 —— 只挪
            # x/y（尺寸/状态/数据绑定不动），presentation-only；目标坐标
            # 来自 layout_geometry.resolve_floating_rects 的调整建议。
            placements = repair.get("placements")
            if not isinstance(placements, list):
                continue
            layout = candidate.get("layout")
            if not isinstance(layout, dict):
                continue
            components = layout.get("components")
            if not isinstance(components, list):
                continue
            moves = {
                p.get("component_id"): p
                for p in placements
                if isinstance(p, dict) and p.get("component_id")
            }
            for component in components:
                if not isinstance(component, dict):
                    continue
                move = moves.get(component.get("id"))
                if move is None:
                    continue
                placement = component.get("placement")
                if not isinstance(placement, dict):
                    continue
                if placement.get("mode") != "floating":
                    continue  # 用户 anchor 槽组件不由本修复触碰
                x, y = move.get("x"), move.get("y")
                if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                    placement["x"] = x
                    placement["y"] = y
            continue
        if operation == "set_map_legend_visibility":
            layout = candidate.get("layout")
            if not isinstance(layout, dict):
                layout = {}
                candidate["layout"] = layout
            legend = layout.get("legend")
            if not isinstance(legend, dict):
                legend = {}
                layout["legend"] = legend
            legend["visible"] = bool(repair.get("value"))
            continue
        if operation == "change_palette":
            layer = by_id.get(repair.get("layer_id"))
            value = repair.get("value")
            if isinstance(layer, dict) and isinstance(value, dict):
                _apply_palette_change(layer, value.get("colors"))
            continue
        layer = by_id.get(repair.get("layer_id"))
        if operation == "set_layer_visibility":
            if isinstance(layer, dict):
                layer["visible"] = bool(repair.get("visible"))
                layout = layer.get("layout")
                if isinstance(layout, dict) and layout.get("visibility") == "none":
                    layout["visibility"] = "visible"
                # v2(audit H5): 修复翻转可见性后 intent 印记必须同步 ——
                # expected_visible/presentation_owner 描述状态的来历，不
                # 更新会让 agent/repair 溯源失真（结构性维持 user-wins，
                # 不再依赖"修复只计划于 expected_visible=True"的偶然前提）。
                intent = layer.get("cartographic_intent")
                if isinstance(intent, dict):
                    intent["expected_visible"] = bool(repair.get("visible"))
                    if intent.get("presentation_owner") != "user":
                        intent["presentation_owner"] = "system"
            continue
        prop = repair.get("property")
        value = repair.get("value")
        if not isinstance(layer, dict) or not isinstance(prop, str):
            continue
        paint = layer.setdefault("paint", {})
        if isinstance(paint, dict):
            paint[prop] = value
    return candidate


RepairExecutor = Callable[[Dict[str, Any], List[Dict[str, Any]]], Dict[str, Any]]
CurrentGuard = Callable[[str], bool]


def _presentation_copy(mapspec: dict[str, object]) -> dict[str, object]:
    """Copy mutable presentation fields while sharing immutable data bodies.

    Review and AUTO_SAFE repair never edit source datasets.  Deep-copying a
    100k-feature inlineData payload merely to change opacity defeats the
    metadata-first contract, so source/unknown payload values remain shared
    and only their small containers plus presentation fields are copied.
    """
    candidate = dict(mapspec)
    sources = mapspec.get("sources")
    if isinstance(sources, dict):
        candidate["sources"] = {
            source_id: dict(source) if isinstance(source, dict) else source
            for source_id, source in sources.items()
        }
    layers = mapspec.get("layers")
    if isinstance(layers, list):
        copied_layers = []
        for layer in layers:
            if not isinstance(layer, dict):
                copied_layers.append(layer)
                continue
            copied = dict(layer)
            for key in (
                "layout", "paint", "legend_spec", "provenance",
                "cartographic_intent",
                # F10（ADR-0205 D7 生产传递）：grammar 决策工件是 review/
                # repair 各轮只读对账的证据面，深拷随行（兄弟键先例同
                # provenance；缺失/坏工件由消费方 not_evaluated 披露）。
                "grammar_decision",
            ):
                if key in layer:
                    copied[key] = copy.deepcopy(layer[key])
            copied_layers.append(copied)
        candidate["layers"] = copied_layers
    for key in ("view", "layout"):
        if key in mapspec:
            candidate[key] = copy.deepcopy(mapspec[key])
    return candidate


@dataclass
class CartographicLoopResult:
    mapspec: Dict[str, Any]
    status: str
    review: Dict[str, Any]
    initial_fingerprint: str
    final_fingerprint: str
    attempts: List[Dict[str, Any]] = field(default_factory=list)
    termination_reason: str = ""
    counters: Dict[str, int] = field(default_factory=dict)
    # V5（ADR-0118 D2）：被调用方声明抑制、未执行的 repair operations
    # （user-wins —— 显式 intent 不被 AUTO_SAFE 静默覆盖）。
    suppressed_repairs: List[str] = field(default_factory=list)
    # W15 锁下沉：命中被锁图层的 repair（未执行 + 机器可读披露，
    # 含 layer_locked token；统一 guard 判定）。
    locked_suppressed: List[Dict[str, Any]] = field(default_factory=list)
    # ADR-0205 D7：grammar 只读对账段（有 GrammarDecision 才评；
    # 缺失 = None，诚实不新增阻断，不参与 status 判定）。
    grammar_audit: Optional[Dict[str, Any]] = None
    # 方向 5（C7）：representation-at-scale 只读报告（逐层活跃带/模式/
    # 门/理由；无表达声明的 spec = None —— 不新增阻断，不参与 status）。
    representation_report: Optional[Dict[str, Any]] = None

    @property
    def repair_count(self) -> int:
        return len(self.attempts)

    def to_dict(self) -> dict[str, object]:
        return {
            "stage": "desired_state",
            "status": self.status,
            "review": self.review,
            "initial_fingerprint": self.initial_fingerprint,
            "final_fingerprint": self.final_fingerprint,
            "attempts": self.attempts,
            "repair_count": self.repair_count,
            "termination_reason": self.termination_reason,
            "counters": self.counters,
            "suppressed_repairs": self.suppressed_repairs,
            "locked_suppressed": self.locked_suppressed,
            "grammar_audit": self.grammar_audit,
            "representation_report": self.representation_report,
        }


def _run_grammar_audit(
    mapspec: dict[str, object],
    grammar_decision: Any,
) -> Optional[dict[str, object]]:
    """ADR-0205 D7：grammar 只读对账（有 decision 才评；异常诚实
    not_evaluated，绝不影响 status/verdict）。"""
    if grammar_decision is None:
        return None
    try:
        layers = (
            mapspec.get("layers")
            if isinstance(mapspec.get("layers"), list) else []
        )
        audit = grammar_decision.audit(layers)
        return audit.model_dump()
    except Exception as exc:  # noqa: BLE001 - 审计只读，绝不阻断 review 主线
        return {
            "evaluated": False,
            "grammar_version": None,
            "findings": [],
            "error": f"grammar audit failed: {exc}",
        }


def representation_at_scale_report(mapspec: dict[str, object]) -> Optional[dict[str, object]]:
    """方向 5（C7）：spec → representation-at-scale 只读报告。

    逐层给出：参考（view）zoom、语义带、活跃表达模式、结构 zoom 门、
    窗口计划与理由码；无任何表达声明的 spec 返回 None（诚实缺席，不造
    空报告）。视觉聚合语义在场时附带 scope 标记（防「视觉聚合误当分析
    结果」—— 与协议层的 AggregationSemantics 同口径）。
    """
    from app.lib.cartography.representation import (
        ZOOM_DOMAIN_MAX,
        ZOOM_DOMAIN_MIN,
        normalize_windows,
        tier_of_zoom,
        zoom_gate_of_layer,
    )

    layers = mapspec.get("layers") if isinstance(mapspec.get("layers"), list) else []
    view = mapspec.get("view") if isinstance(mapspec.get("view"), dict) else {}
    raw_zoom = view.get("zoom")
    zoom = float(raw_zoom) if isinstance(raw_zoom, (int, float)) and not isinstance(raw_zoom, bool) else 11.0
    rows: List[dict[str, object]] = []
    any_declared = False
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        declared = layer.get("representation")
        if not (isinstance(declared, dict) and isinstance(declared.get("windows"), list)):
            continue
        any_declared = True
        windows = declared["windows"]
        normalized = normalize_windows(windows)
        gate = zoom_gate_of_layer(layer)
        row: dict[str, object] = {
            "layer_id": layer.get("id"),
            "tier": tier_of_zoom(zoom),
            "zoom": zoom,
            "windows_valid": normalized is not None,
        }
        if normalized:
            z = min(ZOOM_DOMAIN_MAX - 1e-9, max(ZOOM_DOMAIN_MIN, zoom))
            active = next(
                (w for w in normalized if w.min_zoom <= z < w.max_zoom),
                normalized[-1],
            )
            row["active_mode"] = active.mode
            row["active_reason_codes"] = active.reason_codes[:8]
            row["windows"] = [
                {"min_zoom": w.min_zoom, "max_zoom": w.max_zoom, "mode": w.mode}
                for w in normalized
            ]
            if any(w.mode in ("point_cluster", "visual_heatmap", "aggregate_grid")
                   for w in normalized):
                row["aggregation_scope"] = "visual_only"
        row["zoom_gate"] = {k: v for k, v in gate.items()}
        rows.append(row)
    if not any_declared:
        return None
    return {
        "zoom": zoom,
        "tier": tier_of_zoom(zoom),
        "layers": rows[:64],
        "layer_count": len(rows),
    }


def review_cartography(
    mapspec: dict[str, object],
    source_profiles: Optional[Dict[str, dict[str, object]]] = None,
    *,
    grammar_decision: Any = None,
) -> CartographicLoopResult:
    """Read-only desired-state review with explicit repairability semantics.

    ``grammar_decision``（ADR-0205）：可选 GrammarDecision 工件——在场时
    附带只读 ``grammar_audit`` 段（图例↔colorbar 配对、通道负载、表达
    层型），只披露不阻断。
    """
    current = _presentation_copy(mapspec)
    fingerprint = cartographic_fingerprint(current)
    review = evaluate_cartography_semantics(current, source_profiles).to_dict()
    if review["status"] == "pass":
        status = "passed"
    elif review["status"] == "warning" and review.get("passed") is True:
        status = "passed_with_warnings"
    elif review["status"] == "warning":
        status = "partial"
    elif review["status"] == "not_evaluated":
        status = "not_evaluated"
    else:
        repairable = any(
            check.get("status") == "fail"
            and check.get("repairability") in ("auto_safe", "auto_with_semantic_risk")
            for check in review.get("checks", [])
        )
        status = "failed_repairable" if repairable else "failed_unrepairable"
    return CartographicLoopResult(
        mapspec=current,
        status=status,
        review=review,
        initial_fingerprint=fingerprint,
        final_fingerprint=fingerprint,
        attempts=[],
        termination_reason="review_only",
        counters={
            "review_invocations": 1,
            "rule_invocations": len(review.get("checks", [])),
            "metadata_sources": len(mapspec.get("sources") or {}),
            "full_data_loads": 0,
            "repair_attempts": 0,
        },
        grammar_audit=_run_grammar_audit(current, grammar_decision),
        representation_report=representation_at_scale_report(current),
    )


def review_and_repair_cartography(
    mapspec: dict[str, object],
    source_profiles: Optional[Dict[str, dict[str, object]]] = None,
    *,
    max_iterations: int = MAX_REPAIR_ITERATIONS,
    repair_executor: RepairExecutor = _apply_repairs,
    is_current: Optional[CurrentGuard] = None,
    suppressed_repairs: Optional[Set[str]] = None,
    grammar_decision: Any = None,
) -> CartographicLoopResult:
    """Review and repair an immutable desired MapSpec with hard termination.

    This stage does not claim frontend convergence. ``is_current`` is a
    generation guard for callers that reconcile against mutable state; a false
    result terminates as ``superseded`` before a patch is applied.

    ``suppressed_repairs``（V5，ADR-0118 D2）：调用方声明本轮变异**不许被
    自动修复覆盖**的 repair operation 集合 —— 典型是 SetLayoutIntent 显式
    ``legend.visible=False`` 时的 ``set_map_legend_visibility``。被抑制的
    finding 仍进入 review 证据（诚实披露可读性顾虑），但提交对象保持
    用户/agent 的显式意图（user-wins）。
    """
    bounded_iterations = max(0, min(int(max_iterations), MAX_REPAIR_ITERATIONS))
    current = _presentation_copy(mapspec)
    initial_fingerprint = cartographic_fingerprint(current)
    attempts: List[dict[str, object]] = []
    seen_failures: set[str] = set()
    seen_patches: set[str] = set()
    review_invocations = 0
    rule_invocations = 0
    applied_suppressions: List[str] = []
    # W15 锁下沉：统一 guard —— 候选 mapspec 的 workbench 锁集（锁守卫
    # 契约 ADR-0216 归位 app/contracts，无循环依赖，模块级导入即可）。
    guard_locked_layers = frozenset(
        locked_layer_ids_of(current) if isinstance(current, dict) else []
    )
    locked_suppressed: Dict[str, dict[str, object]] = {}

    while True:
        report = evaluate_cartography_semantics(current, source_profiles)
        review = report.to_dict()
        review_invocations += 1
        rule_invocations += len(review.get("checks", []))

        if review["status"] == "pass":
            status, reason = "passed", "quality_converged"
            break
        if review["status"] == "warning" and review.get("passed") is True:
            status, reason = "passed_with_warnings", "quality_converged_with_warnings"
            break
        if review["status"] == "warning":
            status, reason = "partial", "deterministic_evidence_incomplete"
            break
        if review["status"] == "not_evaluated":
            status, reason = "not_evaluated", "missing_evidence"
            break

        failure_fp = _failure_fingerprint(review)
        if failure_fp in seen_failures:
            status, reason = "repair_exhausted", "repeated_failure"
            break
        seen_failures.add(failure_fp)

        repairs = _plan_auto_safe_repairs(review)
        if suppressed_repairs:
            kept = [r for r in repairs if r.get("operation") not in suppressed_repairs]
            for r in repairs:
                op = r.get("operation")
                if op in suppressed_repairs and op not in applied_suppressions:
                    applied_suppressions.append(op)
            repairs = kept
        if guard_locked_layers:
            kept = []
            for r in repairs:
                lid = r.get("layer_id")
                # 统一 guard 复用 is_entity_locked（含层族双向语义，与 gis
                # 侧一致）—— 精确匹配会让锁逻辑层拦不住物理层修复（反之亦
                # 然），留下换 id 拼法绕过用户锁的缺口。
                if isinstance(lid, str) and is_entity_locked(lid, guard_locked_layers):
                    if lid not in locked_suppressed:
                        locked_suppressed[lid] = {
                            "code": LOCK_CONFLICT_CODE,
                            "layer_id": lid,
                            "operation": r.get("operation"),
                            "message": (
                                f"[{LOCK_CONFLICT_CODE}] 图层 {lid} 被用户锁定，"
                                "AUTO_SAFE 修复已拒绝（用户解锁是唯一 override）。"
                            ),
                        }
                else:
                    kept.append(r)
            repairs = kept
        if not repairs:
            has_semantic_risk = any(
                check.get("status") == "fail"
                and check.get("repairability") == "auto_with_semantic_risk"
                for check in review.get("checks", [])
            )
            status = "failed_repairable" if has_semantic_risk else "failed_unrepairable"
            reason = "semantic_risk_requires_explicit_intent" if has_semantic_risk else "no_auto_safe_repair"
            break
        if len(attempts) >= bounded_iterations:
            status, reason = "repair_exhausted", "max_iterations"
            break

        patch_fp = _fingerprint(repairs)
        if patch_fp in seen_patches:
            status, reason = "repair_exhausted", "repeated_patch"
            break
        seen_patches.add(patch_fp)

        current_fingerprint = cartographic_fingerprint(current)
        if is_current is not None and not is_current(current_fingerprint):
            status, reason = "superseded", "stale_generation"
            break

        next_mapspec = repair_executor(_presentation_copy(current), copy.deepcopy(repairs))
        if not isinstance(next_mapspec, dict):
            next_mapspec = current
        next_fingerprint = cartographic_fingerprint(next_mapspec)
        attempts.append({
            "iteration": len(attempts) + 1,
            "input_fingerprint": current_fingerprint,
            "failure_fingerprint": failure_fp,
            "patch_fingerprint": patch_fp,
            "repairs": repairs,
            "output_fingerprint": next_fingerprint,
            "state_changed": next_fingerprint != current_fingerprint,
        })
        current = _presentation_copy(next_mapspec)

    final_fingerprint = cartographic_fingerprint(current)
    return CartographicLoopResult(
        mapspec=current,
        status=status,
        review=review,
        initial_fingerprint=initial_fingerprint,
        final_fingerprint=final_fingerprint,
        attempts=attempts,
        termination_reason=reason,
        counters={
            "review_invocations": review_invocations,
            "rule_invocations": rule_invocations,
            "metadata_sources": len((mapspec.get("sources") or {})),
            "full_data_loads": 0,
            "repair_attempts": len(attempts),
        },
        suppressed_repairs=sorted(applied_suppressions),
        locked_suppressed=[
            locked_suppressed[k] for k in sorted(locked_suppressed)
        ],
        grammar_audit=_run_grammar_audit(current, grammar_decision),
        representation_report=representation_at_scale_report(current),
    )


__all__ = [
    "CartographicLoopResult",
    "MAX_REPAIR_ITERATIONS",
    "cartographic_fingerprint",
    "cartographic_projection",
    "review_cartography",
    "review_and_repair_cartography",
]
