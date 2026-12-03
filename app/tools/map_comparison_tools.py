"""情境化多地图对比工具面（GOAL-20261201-06 WP08）。

四个工具共用 ``map_comparison`` 领域服务与同一 ``set_comparison`` 前端命令通道：
- ``webgis_comparison_inspect``：只读场景/命名现场/指代解析；
- ``webgis_comparison_open``：创建/替换活动比较场景（CAS，零 MapSpec 突变）；
- ``webgis_comparison_configure``：绑定/交换/同步/时相/活动窗格（CAS）；
- ``webgis_comparison_close``：关闭活动场景（幂等）。

纪律：Agent 只能指名**已验证的 view_id / source ref**；「左图 / 右图」必须经
inspect 解析，不能凭视觉位置猜。写操作返回 typed command，由前端执行并回报
渲染观测；工具返回不等于地图已加载。候选审阅不触发 adopt、不发布、不导出。
"""

from __future__ import annotations

import logging
import secrets
from typing import Any, Dict, List, Literal, Mapping, Optional

from pydantic import BaseModel, Field

from app.tools.registry import ToolExecutionPolicy, ToolRegistry

logger = logging.getLogger(__name__)


def _err(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    return {"ok": False, "success": False, "error": code, "message": message[:240], **extra}


class ComparisonInspectArgs(BaseModel):
    reference: str = Field(default="", max_length=96, description="left/right/baseline/之前的对比/精确 view_id 或命名现场 id；空=当前场景")


class ComparisonOpenArgs(BaseModel):
    kind: Literal["side-by-side", "swipe"] = "side-by-side"
    # 嵌套 Pydantic 模型会生成 $ref，而既有 registry 的 OpenAI schema 投影不保留
    # $defs（Pi 校验因此 unresolved）。这里使用闭合 dict + 手动严格校验，语义不变。
    left: Optional[Dict[str, Any]] = Field(default=None, description="pane: {source,family?,time?}")
    right: Optional[Dict[str, Any]] = Field(default=None, description="pane: {source,family?,time?}")
    sync: Dict[str, Any] = Field(default_factory=dict, description="pan/zoom/bearing/pitch/time 可选 bool")
    active_pane: Optional[Literal["left", "right"]] = None
    expected_version: Optional[int] = Field(default=None, ge=0)


class ComparisonConfigureArgs(BaseModel):
    action: Literal["bind", "swap", "sync", "time", "active_pane"]
    side: Optional[Literal["left", "right"]] = None
    pane: Optional[Dict[str, Any]] = Field(default=None, description="bind 时的 pane: {source,family?,time?}")
    sync: Dict[str, Any] = Field(default_factory=dict, description="pan/zoom/bearing/pitch/time 可选 bool")
    time: Optional[Dict[str, Any]] = Field(default=None, description="time: {mode,frame_id?}")
    active_pane: Optional[Literal["left", "right"]] = None
    expected_version: int = Field(ge=0)


class ComparisonCloseArgs(BaseModel):
    expected_version: Optional[int] = Field(default=None, ge=0)


def _closed_mapping(raw: Any, allowed: set[str], label: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label} must be an object")
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(f"{label} has unknown fields: {sorted(unknown)}")
    return raw


def _source_model(raw: Any) -> Dict[str, Any]:
    from app.services.map_comparison.contracts import is_ref_identifier

    if not isinstance(raw, Mapping):
        raise ValueError("source must be an object")
    kind = raw.get("kind")
    if kind == "current":
        _closed_mapping(raw, {"kind"}, "current source")
        return {"kind": "current"}
    if kind == "candidate":
        _closed_mapping(raw, {"kind", "candidate_id"}, "candidate source")
        candidate_id = raw.get("candidate_id")
        if not is_ref_identifier(candidate_id):
            raise ValueError("candidate source requires a valid candidate_id")
        return {"kind": "candidate", "candidate_id": candidate_id}
    if kind == "history_anchor":
        _closed_mapping(raw, {"kind", "anchor_id"}, "history_anchor source")
        anchor_id = raw.get("anchor_id")
        if not is_ref_identifier(anchor_id):
            raise ValueError("history_anchor source requires a valid anchor_id")
        return {"kind": "history_anchor", "anchor_id": anchor_id}
    if kind == "checkpoint":
        _closed_mapping(raw, {"kind", "map_revision"}, "checkpoint source")
        revision = raw.get("map_revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ValueError("checkpoint source requires a non-negative map_revision")
        return {"kind": "checkpoint", "map_revision": revision}
    raise ValueError("source.kind must be current/candidate/history_anchor/checkpoint")


def _time_model(raw: Any) -> Dict[str, Any]:
    from app.services.map_comparison.contracts import is_ref_identifier

    if not isinstance(raw, Mapping):
        raise ValueError("time must be an object")
    mode = raw.get("mode", "linked")
    if mode == "linked":
        _closed_mapping(raw, {"mode"}, "linked time")
        return {"mode": "linked"}
    if mode == "independent":
        _closed_mapping(raw, {"mode", "frame_id"}, "independent time")
        frame_id = raw.get("frame_id")
        if not is_ref_identifier(frame_id):
            raise ValueError("independent time requires a valid frame_id")
        return {"mode": "independent", "frame_id": frame_id}
    raise ValueError("time.mode must be linked/independent")


def _pane_model(raw: Any, role: str) -> Dict[str, Any]:
    pane = _closed_mapping(raw, {"source", "family", "time"}, "pane")
    family = pane.get("family")
    if family is not None and (not isinstance(family, str) or len(family) > 128):
        raise ValueError("pane.family must be a string of at most 128 characters")
    return {
        "binding": {
            "schema_version": "map_comparison.pane_binding.v1",
            "view_id": f"pv-{secrets.token_hex(4)}",
            "role": role,
            "source": _source_model(pane.get("source", {"kind": "current"})),
            "time": _time_model(pane.get("time", {"mode": "linked"})),
        },
        "family": family,
    }


def _sync_model(raw: Any, base: Optional[Dict[str, Any]] = None) -> Dict[str, bool]:
    sync = _closed_mapping(raw, {"pan", "zoom", "bearing", "pitch", "time"}, "sync")
    out = dict(base or {"pan": True, "zoom": True, "bearing": True, "pitch": True, "time": True})
    for key in ("pan", "zoom", "bearing", "pitch", "time"):
        value = sync.get(key)
        if value is not None:
            if not isinstance(value, bool):
                raise ValueError(f"sync.{key} must be boolean")
            out[key] = value
    return out


def _scene_command(scene: Any, verifications: Optional[List[Any]] = None) -> Dict[str, Any]:
    return {
        "ok": True,
        "success": True,
        "command": "set_comparison",
        "params": {
            "active": scene.status == "active",
            "kind": scene.kind,
            "left": scene.left.model_dump(mode="json") if scene.left else None,
            "right": scene.right.model_dump(mode="json") if scene.right else None,
            "sync": scene.sync.model_dump(mode="json"),
            "active_pane": scene.active_pane,
            "scene_id": scene.scene_id,
            "scene_version": scene.version,
            "origin": scene.origin,
        },
        "verifications": [item.model_dump(mode="json") for item in (verifications or [])],
        "message": "比较场景已提交；等待前端执行并回报实际渲染观测",
    }


def _scene_error(exc: Exception) -> Dict[str, Any]:
    code = str(getattr(exc, "code", "tool_error"))
    out = _err(code, str(getattr(exc, "message", exc)))
    current = getattr(exc, "current_scene", None)
    if current is not None:
        out["current_scene"] = current.model_dump(mode="json")
    verifications = getattr(exc, "verifications", None)
    if verifications:
        out["verifications"] = [item.model_dump(mode="json") for item in verifications]
    return out


def register_map_comparison_tools(registry: ToolRegistry) -> None:
    """注册多视图对比工具族（inspect/open/configure/close）。"""

    @registry.tool(
        name="webgis_comparison_inspect",
        capabilities=["gis_map_comparison"],
        tier=2,
        domains=["meta"],
        description=(
            "只读检视当前多视图比较现场：pane 稳定 view_id/角色/来源/时相、同步维度、"
            "选择归属、渲染观测、命名现场；支持 left/right/baseline/之前的对比/精确 id。"
            "歧义返回候选，绝不猜。读结果不含大数据/凭据。"
        ),
        args_model=ComparisonInspectArgs,
        execution_policy=ToolExecutionPolicy.INLINE,
        side_effect="cacheable_read",
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=["多视图", "对比", "情境", "map comparison"],
        output_semantic_type="json",
        result_size_policy="inline_small",
        failure_modes=["missing_data", "reference_unresolvable"],
    )
    async def webgis_comparison_inspect(reference: str = "", session_id: Optional[str] = None) -> Dict[str, Any]:
        if not session_id:
            return _err("missing_session", "Missing session_id context")
        try:
            from app.services.map_comparison.projection import (
                comparison_situation_value,
                resolve_comparison_reference,
            )
            from app.services.map_comparison.scene_service import get_scene, verify_scene

            value = await comparison_situation_value(session_id)
            resolved = await resolve_comparison_reference(session_id, reference) if reference else None
            if resolved and resolved.get("status") != "ok":
                return {**resolved, "ok": False, "success": False}
            scene = await get_scene(session_id)
            verifications = await verify_scene(session_id, scene) if scene is not None and scene.status == "active" else []
            comparability = None
            if scene is not None and scene.left is not None and scene.right is not None and len(verifications) == 2:
                from app.services.map_comparison.comparability import evaluate_comparability

                evidence = []
                for verification in verifications:
                    evidence.append({
                        "source_kind": verification.source_kind,
                        "family": verification.family,
                        "frame": verification.frame,
                        "temporal_applied": verification.temporal_applied,
                        "data_refs": verification.data_refs,
                        "data_refs_truncated": verification.data_refs_truncated,
                        "classification_digest": verification.classification_digest,
                        "classification_applicable": verification.classification_digest is not None,
                        "review_only": verification.review_only,
                        "candidate_stale": bool(verification.stale_reasons) or verification.candidate_impact not in (None, "", "current"),
                        "verified_status": verification.status,
                    })
                comparability = evaluate_comparability(evidence[0], evidence[1])
            return {
                "ok": True,
                "success": True,
                "comparison": value,
                "resolved": resolved,
                "verifications": [item.model_dump(mode="json") for item in verifications],
                "comparability": comparability,
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("[map-comparison] inspect failed: %s", type(exc).__name__)
            return _err("tool_error", type(exc).__name__)

    @registry.tool(
        name="webgis_comparison_open",
        capabilities=["gis_map_comparison"],
        tier=2,
        domains=["meta"],
        description=(
            "打开/替换双窗格比较现场。来源仅允许 current committed layer、已授权 scenario "
            "candidate、history_anchor、可读 checkpoint；服务端铸稳定 view_id 并验证归属。"
            "零 MapSpec 突变、零 adopt。返回 set_comparison 命令，等待前端真实渲染。"
        ),
        args_model=ComparisonOpenArgs,
        execution_policy=ToolExecutionPolicy.INLINE,
        side_effect="state_mutation",
        data_mutations=["session_state"],
        network=False,
        deterministic=False,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=["多视图", "对比", "打开", "map comparison"],
        output_semantic_type="json",
        result_size_policy="inline_small",
        failure_modes=["invalid_args", "capacity", "candidate_unavailable"],
    )
    async def webgis_comparison_open(
        kind: Literal["side-by-side", "swipe"] = "side-by-side",
        left: Optional[Dict[str, Any]] = None,
        right: Optional[Dict[str, Any]] = None,
        sync: Optional[Dict[str, Any]] = None,
        active_pane: Optional[Literal["left", "right"]] = None,
        expected_version: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return _err("missing_session", "Missing session_id context")
        try:
            from app.services.map_comparison.scene_service import get_scene, put_scene, verify_scene

            current = await get_scene(session_id)
            current_version = current.version if current is not None and current.status == "active" else 0
            if expected_version is not None and expected_version != current_version:
                return _err("comparison_scene_changed", "比较场景版本已变化", current_version=current_version)
            request = {
                "schema_version": "map_comparison.scene.v1",
                "kind": kind,
                "left": _pane_model(left, "baseline") if left is not None else None,
                "right": _pane_model(right, "comparee") if right is not None else None,
                "sync": _sync_model(sync or {}),
                "active_pane": active_pane,
            }
            scene = await put_scene(session_id, request, current_version, origin="agent")
            verifications = await verify_scene(session_id, scene)
            return _scene_command(scene, verifications)
        except Exception as exc:  # noqa: BLE001
            return _scene_error(exc)

    @registry.tool(
        name="webgis_comparison_configure",
        capabilities=["gis_map_comparison"],
        tier=2,
        domains=["meta"],
        description=(
            "配置当前比较现场：bind（指定侧来源/族/时相）、swap（交换左右，view_id 随绑定）、"
            "sync（五维联动）、time（某侧时相）、active_pane（用户当前操作窗格）。"
            "必须带 expected_version；CAS 失败返回当前场景，绝不按过时左右名写入。"
        ),
        args_model=ComparisonConfigureArgs,
        execution_policy=ToolExecutionPolicy.INLINE,
        side_effect="state_mutation",
        data_mutations=["session_state"],
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=["多视图", "对比", "配置", "map comparison"],
        output_semantic_type="json",
        result_size_policy="inline_small",
        failure_modes=["invalid_args", "comparison_scene_changed", "scene_not_active"],
    )
    async def webgis_comparison_configure(
        action: Literal["bind", "swap", "sync", "time", "active_pane"],
        expected_version: int,
        side: Optional[Literal["left", "right"]] = None,
        pane: Optional[Dict[str, Any]] = None,
        sync: Optional[Dict[str, Any]] = None,
        time: Optional[Dict[str, Any]] = None,
        active_pane: Optional[Literal["left", "right"]] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return _err("missing_session", "Missing session_id context")
        try:
            from app.services.map_comparison.scene_service import get_scene, put_scene, verify_scene

            current = await get_scene(session_id)
            if current is None or current.status != "active":
                return _err("scene_not_active", "当前没有活动比较场景")
            if current.version != expected_version:
                return _err("comparison_scene_changed", "比较场景版本已变化", current_scene=current.model_dump(mode="json"))
            request: Dict[str, Any] = {
                "schema_version": "map_comparison.scene.v1",
                "kind": current.kind,
                "left": current.left.model_dump(mode="json") if current.left else None,
                "right": current.right.model_dump(mode="json") if current.right else None,
                "sync": current.sync.model_dump(mode="json"),
                "active_pane": current.active_pane,
                "selection": current.selection.model_dump(mode="json") if current.selection else None,
                "viewport": {key: value.model_dump(mode="json") for key, value in current.viewport.items()},
                "renders": {key: value.model_dump(mode="json") for key, value in current.renders.items()},
            }
            if action == "bind":
                if side not in {"left", "right"} or pane is None:
                    return _err("invalid_args", "bind 需要 side 与 pane")
                request[side] = _pane_model(pane, "baseline" if side == "left" else "comparee")
            elif action == "swap":
                request["left"], request["right"] = request["right"], request["left"]
                if request["active_pane"] == "left":
                    request["active_pane"] = "right"
                elif request["active_pane"] == "right":
                    request["active_pane"] = "left"
            elif action == "sync":
                request["sync"] = _sync_model(sync or {}, request["sync"])
            elif action == "time":
                if side not in {"left", "right"} or time is None:
                    return _err("invalid_args", "time 需要 side 与 time")
                target = request[side]
                if target is None:
                    return _err("pane_missing", "该侧没有可配置窗格")
                target = {**target, "binding": {**target["binding"], "time": _time_model(time)}}
                request[side] = target
            elif action == "active_pane":
                if active_pane not in {"left", "right"}:
                    return _err("invalid_args", "active_pane 必须是 left/right")
                request["active_pane"] = active_pane
            scene = await put_scene(session_id, request, expected_version, origin="agent")
            verifications = await verify_scene(session_id, scene)
            return _scene_command(scene, verifications)
        except Exception as exc:  # noqa: BLE001
            return _scene_error(exc)

    @registry.tool(
        name="webgis_comparison_close",
        capabilities=["gis_map_comparison"],
        tier=2,
        domains=["meta"],
        description="关闭当前比较场景（幂等）；不删除数据/候选，不改变主图 MapSpec。",
        args_model=ComparisonCloseArgs,
        execution_policy=ToolExecutionPolicy.INLINE,
        side_effect="state_mutation",
        data_mutations=["session_state"],
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=["多视图", "对比", "关闭", "map comparison"],
        output_semantic_type="json",
        result_size_policy="inline_small",
        failure_modes=["comparison_scene_changed"],
    )
    async def webgis_comparison_close(
        expected_version: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not session_id:
            return _err("missing_session", "Missing session_id context")
        try:
            from app.services.map_comparison.scene_service import close_scene, get_scene

            current = await get_scene(session_id)
            current_version = current.version if current is not None else 0
            if expected_version is not None and expected_version != current_version:
                return _err("comparison_scene_changed", "比较场景版本已变化", current_version=current_version)
            scene = await close_scene(session_id)
            if scene is None:
                return {
                    "ok": True,
                    "success": True,
                    "command": "set_comparison",
                    "params": {"active": False},
                    "message": "当前没有活动比较场景",
                }
            return _scene_command(scene)
        except Exception as exc:  # noqa: BLE001
            return _scene_error(exc)


__all__ = ["register_map_comparison_tools"]
