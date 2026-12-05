"""Scene orchestration tools — G3D04 Agent 三维编排工具面（ADR-0199 之上）。

四个 agent 面（全部编译为既有通道，零第二真相）：

- ``get_3d_capabilities``（只读）：typed 3D 能力快照——available/
  unavailable + alternatives；缺能力时明确报告，绝不只在 prompt 里列假工具。
- ``apply_scene_representation``（事务）：用户偏好 × 证据 × 媒介 →
  2d/2.5d/3d 决策（核是既有 ``plan_scene``）→ 既有 ``SetSceneIntent``
  （mapspec_store.set_scene 全事务管线）。dry_run 只回决策不写状态。
- ``fly_camera``（事务）：相机动作 → 既有 ``SetViewIntent``
  （mapspec_store.set_view）；user-wins 守卫（Interaction IR viewport 偏离
  / IR scene_camera 锁）命中时 typed 抑制，绝不偷改用户镜头。
- ``run_3d_analysis``（分析）：capability 门 → 六类三维分析经 registry
  真实 dispatch（单一执行真相：viewshed/line_of_sight/terrain_profile/
  surface_distance/surface_area/cut_fill_volume）→ 证据 + MethodUseContract
  摘要 + 失效绑定登记与旧绑定对账（analysis_binding_store——观察点/DEM/
  结果层 → staleness 裁决面）。

证据诚实边界：垂直证据只认 spec 内真实 raster-dem 源与 extrusion 采样
结论（scene3d.evidence）；无证据 → 诚实降级（偏好保留 + typed 注记），
绝不伪造高度/地形。
"""
import json
import logging
from typing import Any, Dict, List, Optional

from app.tools.registry import ToolRegistry, tool
from app.tools.strict_schema_types import OptNumListArg, OptNumMatrixArg
from app.services.mapspec_store import mapspec_store

logger = logging.getLogger(__name__)

_EVIDENCE_KEYS = (
    "is_compiled",
    "warnings",
    "checkpoint_id",
    "correction_hint",
    "message",
    "mutation_revision",
)

_LAYER_TYPE_TO_GEOMETRY = {
    "circle": "point", "symbol": "point", "heatmap": "point",
    "line": "line", "fill": "polygon", "fill-extrusion": "polygon",
    "raster": "raster", "hillshade": "raster",
}

#: G3D-V2-C（ADR-0276）：run_3d_analysis 的可编排分析族——#1829 时代
#: 仅 viewshed（decline 码自认欠账「待 G3D03」），#1773 四量测与本轮
#: cut/fill 现已全部经真实 registry dispatch 接入。表驱动：每个分析
#: 声明目标工具 + 必需参数 + 能力键（decline 码/alternatives 一致口径）。
_SCENE3D_ANALYSIS_TABLE: Dict[str, Dict[str, Any]] = {
    "viewshed": {
        "tool": "viewshed_analysis",
        "capability_key": "viewshed_analysis",
        "required": ("raster_path", "observer_x", "observer_y"),
        "family": "observer",
        "algorithm": "terrain.viewshed",
        "decline_code": "SCENE_CAP_VIEWSHED_NO_DEM",
        "alternatives": [
            "先经数据面注册 raster-dem 源（G3D01 DEM 管线）",
            "缓冲区近似可见性（语义不同，须向用户披露差异）",
        ],
    },
    "line_of_sight": {
        "tool": "line_of_sight_analysis",
        "capability_key": "line_of_sight",
        "required": ("raster_path", "observer_x", "observer_y",
                     "target_x", "target_y"),
        "family": "observer",
        "algorithm": "terrain.line_of_sight",
        "decline_code": "SCENE_CAP_VIEWSHED_NO_DEM",
        "alternatives": [
            "先经数据面注册 raster-dem 源（G3D01 DEM 管线）",
            "viewshed 掩膜 + 观察点（语义差异须披露）",
        ],
    },
    "terrain_profile": {
        "tool": "terrain_profile",
        "capability_key": "terrain_measurement",
        "required": ("raster_path", "vertices"),
        "family": "polyline",
        "algorithm": "terrain.profile",
        "decline_code": "SCENE_CAP_VIEWSHED_NO_DEM",
        "alternatives": [
            "先经数据面注册 raster-dem 源（G3D01 DEM 管线）",
            "2D 折线量测（无高程语义，须披露差异）",
        ],
    },
    "surface_distance": {
        "tool": "surface_distance_analysis",
        "capability_key": "terrain_measurement",
        "required": ("raster_path", "vertices"),
        "family": "polyline",
        "algorithm": "terrain.surface_distance",
        "decline_code": "SCENE_CAP_VIEWSHED_NO_DEM",
        "alternatives": [
            "先经数据面注册 raster-dem 源（G3D01 DEM 管线）",
            "2D 平面距离（无地形语义，须披露差异）",
        ],
    },
    "surface_area": {
        "tool": "surface_area_analysis",
        "capability_key": "terrain_measurement",
        "required": ("raster_path", "polygon"),
        "family": "polygon",
        "algorithm": "terrain.surface_area",
        "decline_code": "SCENE_CAP_VIEWSHED_NO_DEM",
        "alternatives": [
            "先经数据面注册 raster-dem 源（G3D01 DEM 管线）",
            "2D 平面面积（无粗糙度语义，须披露差异）",
        ],
    },
    "cut_fill_volume": {
        "tool": "cut_fill_volume_analysis",
        "capability_key": "cut_fill_volume",
        "required": ("raster_path", "polygon"),
        "family": "polygon",
        "algorithm": "terrain.cut_fill_volume",
        "decline_code": "SCENE_CAP_VIEWSHED_NO_DEM",
        "alternatives": [
            "先经数据面注册 raster-dem 源（G3D01 DEM 管线）",
            "surface_area_analysis（面积而非体积，语义不同）",
        ],
    },
}

#: 参数族 → 该族分析接受的顶层参数（review G4：跨族参数不交叉污染——
#: 给土方传 observer_x 是调用方错误，泛化透传只会得到内层工具的 generic
#: 校验错，不如在编排层就按族过滤并留下 typed 提示）。
_FAMILY_PARAMS = {
    "observer": {"raster_path", "observer_x", "observer_y", "target_x",
                 "target_y", "observer_height", "target_height",
                 "max_distance"},
    "polyline": {"raster_path", "vertices"},
    "polygon": {"raster_path", "polygon", "base_z", "reference",
                "max_invalid_fraction"},
}


def _geometry_kinds_of(mapspec: Optional[Dict[str, Any]]) -> List[str]:
    kinds = set()
    for layer in (mapspec or {}).get("layers") or []:
        if isinstance(layer, dict) and layer.get("type") in _LAYER_TYPE_TO_GEOMETRY:
            kinds.add(_LAYER_TYPE_TO_GEOMETRY[layer["type"]])
    return sorted(kinds)


async def _interaction_snapshot(session_id: str) -> Dict[str, Any]:
    from app.services.gis_harness.interaction_ir.projection import (
        interaction_snapshot_via_store,
    )
    from app.services.session_data import session_data_manager

    return await interaction_snapshot_via_store(session_data_manager, session_id)


async def _record_degrade_reason(
    session_id: str, decision: Any, apply_receipt: Dict[str, Any],
) -> Optional[str]:
    """决策降级注记 → Requirement IR ``scene.degrade_reason``（agent 记账）。

    返回记录结果面（recorded/cleared/skipped/error:code）；任何失败都
    fail-open——披露缺席不阻断场景应用。
    """
    try:
        from app.services.gis_harness.requirement_ir.service import (
            TurnPatch,
            apply_user_patches,
        )
        from app.services.session_data import session_data_manager

        notes = list(getattr(decision, "degradations", []) or [])
        reason = notes[0].code if notes else ""
        revision = apply_receipt.get("mutation_revision")
        # op_id 绑定决策状态指纹：同状态幂等（重放不重复记账），状态变化
        # 产生新 op_id（R2 P3：裸 revna 会让不同状态互相吞记账）
        from app.services.gis_harness.workflow_instance import canonical_fingerprint

        state_fp = canonical_fingerprint({
            "reason": reason, "mode": getattr(decision, "mode", ""),
            "terrain": bool(getattr(decision, "terrain", False)),
            "rev": revision,
        })[:10]
        patch = TurnPatch(
            op="set", path="scene.degrade_reason", value=reason,
            actor="agent", turn=int(revision or 0),
            reason="scene3d decision disclosure" if reason
                   else "scene3d decision: no degradation",
            op_id=f"scene3d-degrade-{state_fp}",
        )
        res = await apply_user_patches(session_data_manager, session_id, [patch])
        errors = [str(e) for e in (res.get("errors") or [])]
        if "requirement_document_absent" in errors:
            return "skipped"      # 会话尚无需求文档（如未走 intent）——非错误
        if errors:
            return f"error:{','.join(errors[:2])}"
        return "recorded" if reason else "cleared"
    except Exception as exc:  # noqa: BLE001 — 披露面 fail-open
        logger.warning("degrade_reason recording failed: %s", exc)
        return "error:exception"


def register_scene_orchestration_tools(registry: ToolRegistry) -> None:
    """注册 G3D04 场景编排工具面。"""

    @tool(registry, name="get_3d_capabilities",
          capabilities=["scene_representation", "terrain_scene_binding",
                        "scene_camera_action"],
          tier=2, domains=["mapspec"],
          description=(
              "探测当前会话的 3D 能力快照（typed）：scene_mode/terrain/"
              "extrusion/camera/viewshed_analysis 等各项 available 或 "
              "unavailable + reason + alternatives。证据只认 spec 内真实 "
              "raster-dem 源与 extrusion 采样结论；缺能力时返回替代路径，"
              "供决策与诚实降级使用（不是工具清单页）。"
          ),
          param_descriptions={
              "session_id": "会话 ID（读当前 MapSpec 作证据源）",
              "medium": "输出媒介（缺省 interactive；静态媒介影响 3D 档结论）",
          },
          side_effect="cacheable_read",
          network=False,
          deterministic=True,
          latency_class="fast",
          memory_class="light",
          scale_class="small",
          tags=("scene", "3d", "能力发现", "capability", "能力"),
          output_semantic_type="diagnostic",
          result_size_policy="inline_small",
          failure_modes=("invalid_args", "missing_data"),
          )
    async def get_3d_capabilities(
        session_id: Optional[str] = None,
        medium: str = "interactive",
    ) -> dict:
        if not session_id:
            return {"success": False, "message": "Missing session_id",
                    "command": "get_3d_capabilities"}
        try:
            from app.services.gis_harness.scene3d.capabilities import (
                probe_scene3d_capabilities,
            )
            from app.services.gis_harness.scene3d.evidence import (
                verify_vertical_evidence,
            )

            mapspec = await mapspec_store.get_mapspec(session_id)
            evidence = verify_vertical_evidence(mapspec)
            snapshot = probe_scene3d_capabilities(
                evidence, geometry_kinds=_geometry_kinds_of(mapspec),
                medium=medium if medium else "interactive",
            )
            return {
                "success": True,
                "command": "get_3d_capabilities",
                "capabilities": [e.model_dump() for e in snapshot.entries],
                "dem_source_ids": snapshot.dem_source_ids,
                "evidence": {
                    "has_elevation": evidence.has_elevation,
                    "has_height_attribute": evidence.has_height,
                    "records": [r.model_dump() for r in evidence.to_records()],
                },
                "notes": snapshot.notes,
            }
        except Exception as e:  # noqa: BLE001 — 工具边界统一错误面
            logger.error("get_3d_capabilities failed: %s", e)
            return {"success": False, "error": str(e),
                    "command": "get_3d_capabilities"}

    @tool(registry, name="apply_scene_representation",
          capabilities=["scene_representation", "terrain_scene_binding"],
          tier=2, domains=["mapspec"],
          description=(
              "应用三维表达决策：用户显式偏好（dimension/terrain/extrusion/"
              "exaggeration）× 已核实垂直证据 × 输出媒介 → 2d/2.5d/3d 场景档"
              "（决策核是确定性 plan_scene），编译为既有 SetSceneIntent 事务"
              "写入。无证据时 fail-closed 诚实降级（degradations 返回 typed "
              "注记，用户偏好不撤回）。dry_run=True 只回决策不写状态。"
          ),
          param_descriptions={
              "session_id": "会话 ID",
              "user_dimension": "用户显式维度偏好（2d/2.5d/3d；空=未表达，零推断）",
              "terrain_requested": "用户显式地形表达（None=未表达）",
              "extrusion_requested": "用户显式立体挤出（None=未表达）",
              "exaggeration": "请求的垂直夸张系数（钳制上限 10）",
              "medium": "输出媒介（interactive/screen/print/export_*；静态媒介禁 3D）",
              "purpose": "产品目的（exploration/analysis/communication/storytelling/comparison/monitoring）",
              "reduced_motion": "减少动效（相机过渡归零）",
              "dem_source_id": "terrain 绑定的 spec 内 raster-dem 源 id（缺省取第一个已核实源）",
              "dry_run": "True 只返回决策与场景配置建议，不写 MapSpec",
          },
          side_effect="state_mutation",
          network=False,
          deterministic=True,
          latency_class="fast",
          memory_class="light",
          scale_class="small",
          tags=("scene", "3d", "representation", "降级", "场景"),
          output_semantic_type="map_product",
          result_size_policy="inline_small",
          required_context=("map_state",),
          map_mutations=("theme",),
          failure_modes=("invalid_args", "revision_conflict", "missing_data"),
          )
    async def apply_scene_representation(
        session_id: Optional[str] = None,
        user_dimension: str = "",
        terrain_requested: Optional[bool] = None,
        extrusion_requested: Optional[bool] = None,
        exaggeration: Optional[float] = None,
        medium: str = "interactive",
        purpose: str = "analysis",
        reduced_motion: bool = False,
        dem_source_id: Optional[str] = None,
        dry_run: bool = False,
    ) -> dict:
        if not session_id:
            return {"success": False, "message": "Missing session_id",
                    "command": "apply_scene_representation"}
        try:
            from app.services.gis_harness.scene3d.capabilities import (
                probe_scene3d_capabilities,
            )
            from app.services.gis_harness.scene3d.decision import (
                decide_representation,
            )
            from app.services.gis_harness.scene3d.evidence import (
                verify_vertical_evidence,
            )

            mapspec = await mapspec_store.get_mapspec(session_id)
            evidence = verify_vertical_evidence(mapspec)
            capabilities = probe_scene3d_capabilities(
                evidence, geometry_kinds=_geometry_kinds_of(mapspec), medium=medium)
            # terrain 源选择：显式指定优先；否则在**已核实**源中取第一个
            # （编排层的证据支撑选择，不是猜测——decision 只认核实过的 id）
            verified_dem = dem_source_id or (
                evidence.dem_source_ids()[:1] or [None])[0]
            decision = decide_representation(
                user_dimension=user_dimension if user_dimension in ("2d", "2.5d", "3d") else "",
                terrain_requested=terrain_requested,
                extrusion_requested=extrusion_requested,
                exaggeration=exaggeration,
                medium=medium, purpose=purpose, reduced_motion=reduced_motion,
                geometry_kinds=_geometry_kinds_of(mapspec),
                evidence=evidence, capabilities=capabilities,
                dem_source_id=verified_dem,
            )
            out: Dict[str, Any] = {
                "success": True,
                "command": "apply_scene_representation",
                "decision": decision.model_dump(exclude={"scene_config"}),
            }
            if dry_run:
                out["suggested_scene"] = decision.scene_config
                out["dry_run"] = True
                return out
            res = await mapspec_store.set_scene(session_id, decision.scene_config)
            out["applied"] = bool(res.get("success", False))
            for key in _EVIDENCE_KEYS:
                if key in res and res[key] is not None:
                    out[key] = res[key]
            if res.get("mapspec") is not None:
                out["scene_applied"] = (res.get("mapspec") or {}).get("scene")
            # D4 披露闭环（review P1-4）：降级注记落 IR（agent 记账，
            # 跨轮可见）；无降级时清除旧注记。失败 fail-open（披露缺席
            # 不阻断场景应用，errors 透出）。
            out["degrade_reason_recorded"] = await _record_degrade_reason(
                session_id, decision, res)
            # G3D-V2-C（ADR-0276）：场景突变后对账 3D 分析绑定——观察点
            # 语义漂移/DEM 源消失的 Agent 可观察 ACK（stale_analyses 有界
            # 投影；fresh 不上行省 token）。相机通道不消费本面（fly_camera
            # 与 SetViewIntent 不触发失效——视域与镜头无关）。
            try:
                from app.services.gis_harness.scene3d.analysis_binding_store import (
                    evaluate_session_staleness,
                    stale_verdicts_only,
                )

                out["stale_analyses"] = stale_verdicts_only(
                    await evaluate_session_staleness(
                        session_id,
                        mapspec=res.get("mapspec")
                        if isinstance(res.get("mapspec"), dict)
                        else mapspec,
                    )
                )
            except Exception as staleness_exc:  # noqa: BLE001 — 只读对账面 fail-open
                logger.warning(
                    "apply_scene_representation staleness check failed: %s",
                    staleness_exc,
                )
            return out
        except Exception as e:  # noqa: BLE001
            logger.error("apply_scene_representation failed: %s", e)
            return {"success": False, "error": str(e),
                    "command": "apply_scene_representation"}

    @tool(registry, name="fly_camera",
          capabilities=["scene_camera_action"],
          tier=2, domains=["mapspec"],
          description=(
              "3D 相机动作（pitch/bearing/center/zoom，编译为既有 "
              "SetViewIntent 事务）。user-wins 守卫：用户 viewport 与 spec "
              "偏离（手动调镜头未落 spec）或 IR scene_camera 锁命中时，"
              "动作被 typed 抑制（status=user_wins_suppressed）——绝不偷改"
              "用户镜头；可据 suppressed_axes 只动未锁轴。"
          ),
          param_descriptions={
              "session_id": "会话 ID",
              "pitch": "目标俯仰角（0-85 度；缺省不改）",
              "bearing": "目标方位角（-180..180；缺省不改）",
              "center": "目标中心 [lng, lat]（缺省不改）",
              "zoom": "目标缩放级（缺省不改）",
          },
          side_effect="state_mutation",
          network=False,
          deterministic=True,
          latency_class="fast",
          memory_class="light",
          scale_class="small",
          tags=("scene", "3d", "camera", "相机", "视角", "user-wins"),
          output_semantic_type="map_product",
          result_size_policy="inline_small",
          required_context=("map_state",),
          map_mutations=("camera",),
          failure_modes=("invalid_args", "revision_conflict"),
          )
    async def fly_camera(
        session_id: Optional[str] = None,
        pitch: Optional[float] = None,
        bearing: Optional[float] = None,
        center: OptNumListArg = None,
        zoom: Optional[float] = None,
    ) -> dict:
        if not session_id:
            return {"success": False, "message": "Missing session_id",
                    "command": "fly_camera"}
        try:
            from app.services.gis_harness.scene3d.camera import plan_camera

            requested: Dict[str, Any] = {}
            if pitch is not None:
                requested["pitch"] = min(85.0, max(0.0, float(pitch)))
            if bearing is not None:
                raw_bearing = float(bearing) % 360.0
                requested["bearing"] = raw_bearing - 360.0 if raw_bearing > 180.0 else raw_bearing
            if center:
                if not isinstance(center, (list, tuple)) or len(center) < 2:
                    return {"success": False, "command": "fly_camera",
                            "error": "invalid center: expect [lng, lat]",
                            "reason_code": "invalid_args"}
                requested["center"] = [float(center[0]), float(center[1])]
            if zoom is not None:
                requested["zoom"] = max(0.0, min(24.0, float(zoom)))

            mapspec = await mapspec_store.get_mapspec(session_id)
            spec_view = (mapspec or {}).get("view") or {}
            snapshot = await _interaction_snapshot(session_id)
            camera_locks: List[str] = []
            user_camera: Dict[str, Any] = {}
            try:
                from app.services.gis_harness.requirement_ir import service as req_svc
                from app.services.session_data import session_data_manager

                # R2 N-3：直接读文档全量锁/相机偏好——summarize 的 locks[:8]
                # 截断会让 scene_camera 锁在 8 把 layer 锁之后不可见（守卫降级）
                state = await req_svc.load_state(session_data_manager, session_id)
                if state is not None:
                    doc = req_svc._doc_from(state.document)
                    camera_locks = [
                        str(lock.value) for lock in doc.intent.locks
                        if lock.scope == "scene_camera"
                        and lock.value in ("pitch", "bearing")
                    ]
                    scene_spec = doc.intent.scene
                    # 用户显式相机偏好（等值下发=执行用户选择）
                    if scene_spec.camera_pitch is not None:
                        user_camera["pitch"] = scene_spec.camera_pitch
                    if scene_spec.camera_bearing is not None:
                        user_camera["bearing"] = scene_spec.camera_bearing
            except Exception:  # noqa: BLE001 — IR 缺席不阻塞相机（守卫主面是交互快照）
                camera_locks = []

            plan = plan_camera(
                requested,
                interaction_snapshot=snapshot,
                spec_view=spec_view if isinstance(spec_view, dict) else {},
                camera_locks=camera_locks,
                user_camera=user_camera,
            )
            out: Dict[str, Any] = {
                "success": True,
                "command": "fly_camera",
                "status": plan.status,
                "reason_code": plan.reason_code,
                "detail": plan.detail,
            }
            if plan.suppressed_axes:
                out["suppressed_axes"] = plan.suppressed_axes
            if plan.status != "apply":
                out["applied"] = False
                return out
            res = await mapspec_store.set_view(
                session_id,
                center=plan.view.get("center"),
                zoom=plan.view.get("zoom"),
                pitch=plan.view.get("pitch"),
                bearing=plan.view.get("bearing"),
            )
            out["applied"] = bool(res.get("success", False))
            for key in _EVIDENCE_KEYS:
                if key in res and res[key] is not None:
                    out[key] = res[key]
            return out
        except Exception as e:  # noqa: BLE001
            logger.error("fly_camera failed: %s", e)
            return {"success": False, "error": str(e), "command": "fly_camera"}

    @tool(registry, name="run_3d_analysis",
          capabilities=["scene_representation"],
          tier=2, domains=["raster"],
          description=(
              "3D 分析编排（viewshed/line_of_sight/terrain_profile/"
              "surface_distance/surface_area/cut_fill_volume 六类）：先过 "
              "capability 门（DEM 证据 + 目标工具注册），不可用即 typed "
              "decline + alternatives；可用则经 registry 真实 dispatch 目标"
              "分析工具（单一执行真相），返回科学证据 + MethodUseContract 摘要"
              " + 失效绑定登记与旧绑定对账（观察点/DEM 源/结果层——拖点/换源"
              "判旧、camera-only 不判旧的 staleness 裁决面）。"
              "\n何时不用：天际线 skyline（算法未实现——decline 给 alternatives）。"
          ),
          param_descriptions={
              "session_id": "会话 ID",
              "analysis": "分析目标：viewshed | line_of_sight | terrain_profile | "
                          "surface_distance | surface_area | cut_fill_volume",
              "raster_path": "DEM GeoTIFF 路径（data_dir 内；来自数据面步骤的真实 ref）",
              "observer_x": "观察点世界 x（栅格 CRS 单位）",
              "observer_y": "观察点世界 y（栅格 CRS 单位）",
              "target_x": "目标点世界 x（line_of_sight 必需）",
              "target_y": "目标点世界 y（line_of_sight 必需）",
              "vertices": "折线顶点 [[x,y],...]（terrain_profile/surface_distance；JSON 文本或内联）",
              "polygon": "区域多边形顶点 [[x,y],...]（surface_area/cut_fill_volume）",
              "base_z": "cut_fill_volume 基准面绝对高程（reference=constant 时必需）",
              "reference": "cut_fill_volume 基准面模式：constant（默认）| mean",
              "observer_height": "观察者离地高度（米，默认 2；#1829 兼容顶层参数）",
              "target_height": "目标离地高度（米，默认 0）",
              "max_distance": "最大视线距离（米，默认 5000；viewshed/LOS）",
              "options": "其余分析参数 JSON（curvature/observer_z/sampling_step_m/nodata_policy/vertical_datum/"
                         "curvature/observer_z/sampling_step_m/nodata_policy/vertical_datum/"
                         "z_units 等——由目标工具的参数契约校验）",
              "dem_source_id": "绑定的 spec 内 raster-dem 源 id（失效对账用，可选）",
              "result_layer_id": "结果挂载层 id（失效对账用，可选）",
              "observer_feature_id": "观察点要素 id（用户点选语义，失效对账用，可选）",
          },
          side_effect="deterministic_compute",
          network=False,
          deterministic=True,
          latency_class="medium",
          memory_class="heavy",
          scale_class="large",
          tags=("3d", "viewshed", "视域", "通视", "剖面", "土方", "编排", "失效"),
          output_semantic_type="stats",
          result_size_policy="inline_small",
          crs_semantics="crs_agnostic",
          failure_modes=("invalid_args", "missing_data", "capability_unavailable", "memory"),
          )
    async def run_3d_analysis(
        session_id: Optional[str] = None,
        analysis: str = "viewshed",
        raster_path: str = "",
        observer_x: Optional[float] = None,
        observer_y: Optional[float] = None,
        target_x: Optional[float] = None,
        target_y: Optional[float] = None,
        vertices: OptNumMatrixArg = None,
        polygon: OptNumMatrixArg = None,
        base_z: Optional[float] = None,
        reference: str = "constant",
        observer_height: Optional[float] = None,
        target_height: Optional[float] = None,
        max_distance: Optional[float] = None,
        options: Optional[str] = None,
        dem_source_id: Optional[str] = None,
        result_layer_id: Optional[str] = None,
        observer_feature_id: Optional[str] = None,
    ) -> dict:
        command = "run_3d_analysis"
        if not session_id:
            return {"success": False, "message": "Missing session_id", "command": command}
        try:
            from app.services.gis_harness.scene3d.analysis_binding_store import (
                evaluate_session_staleness,
                register_analysis_binding,
                stale_verdicts_only,
            )
            from app.services.gis_harness.scene3d.evidence import (
                verify_vertical_evidence,
            )
            from app.services.gis_harness.scene3d.staleness import AnalysisBinding

            spec_entry = _SCENE3D_ANALYSIS_TABLE.get(analysis)
            if spec_entry is None:
                return {
                    "success": False,
                    "command": command,
                    "declined": True,
                    "reason_code": "SCENE_CAP_ALGORITHM_PENDING_G3D03",
                    "message": f"analysis={analysis!r} 暂不可用 [SCENE_CAP_ALGORITHM_PENDING_G3D03]",
                    "alternatives": [
                        "viewshed（视域掩膜）", "line_of_sight（两点通视）",
                        "terrain_profile / surface_distance / surface_area",
                        "cut_fill_volume（基准面土方）",
                    ],
                }

            mapspec = await mapspec_store.get_mapspec(session_id)
            evidence = verify_vertical_evidence(mapspec)
            # 数据资格门：六类分析的输入都是 terrain_surface——DEM 证据
            # 缺席统一 typed decline（不猜测数据路径）。
            if not (evidence.dem_source_ids() or evidence.has_elevation):
                return {
                    "success": False,
                    "command": command,
                    "declined": True,
                    "reason_code": spec_entry["decline_code"],
                    "message": (
                        f"{analysis} 需要 DEM 数据事实（capability 门拒绝）"
                        f" [{spec_entry['decline_code']}]"
                    ),
                    "alternatives": spec_entry["alternatives"],
                }
            if not raster_path:
                return {"success": False, "command": command,
                        "declined": True,
                        "reason_code": "SCENE_ANALYSIS_MISSING_RASTER_PATH",
                        "message": "缺 raster_path（DEM GeoTIFF 真实 ref 路径）——"
                                   "本工具不猜测数据路径 [SCENE_ANALYSIS_MISSING_RASTER_PATH]",
                        "alternatives": []}
            # 必需参数按分析族分派检查（观察点族 / 折线族 / 多边形族）；
            # 跨族参数按族过滤（review G4）——不向内层工具透传无关参数。
            family_allowed = _FAMILY_PARAMS[spec_entry["family"]]
            args: Dict[str, Any] = {"raster_path": raster_path}
            candidate: Dict[str, Any] = {}
            if observer_x is not None:
                candidate["observer_x"] = float(observer_x)
            if observer_y is not None:
                candidate["observer_y"] = float(observer_y)
            if target_x is not None:
                candidate["target_x"] = float(target_x)
            if target_y is not None:
                candidate["target_y"] = float(target_y)
            if vertices is not None:
                candidate["vertices"] = vertices
            if polygon is not None:
                candidate["polygon"] = polygon
            if base_z is not None:
                candidate["base_z"] = float(base_z)
            if analysis == "cut_fill_volume":
                candidate["reference"] = reference
            # #1829 兼容约定：viewshed/LOS 的三项高度/距离参数保持顶层
            # 可选（options JSON 同名键优先生效）。
            if observer_height is not None:
                candidate["observer_height"] = float(observer_height)
            if target_height is not None:
                candidate["target_height"] = float(target_height)
            if max_distance is not None:
                candidate["max_distance"] = float(max_distance)
            ignored_top_level: List[str] = []
            for key, value in candidate.items():
                if key in family_allowed:
                    args[key] = value
                else:
                    ignored_top_level.append(key)
            # options JSON 透传（目标工具的 apply_contract 是参数权威——
            # 编排层不做第二套校验）。
            ignored_options: List[str] = []
            if options:
                try:
                    extra = json.loads(options) if isinstance(options, str) else options
                except json.JSONDecodeError as exc:
                    return {"success": False, "command": command,
                            "declined": True,
                            "reason_code": "SCENE_ANALYSIS_BAD_OPTIONS_JSON",
                            "message": f"options 不是合法 JSON：{exc} [SCENE_ANALYSIS_BAD_OPTIONS_JSON]",
                            "alternatives": []}
                if isinstance(extra, dict):
                    passthrough = ("observer_height", "target_height",
                                   "max_distance", "curvature", "observer_z",
                                   "target_z", "sampling_step_m", "nodata_policy",
                                   "vertical_datum", "z_units",
                                   "override_vertical_datum",
                                   "max_invalid_fraction", "include_geometry")
                    for key in passthrough:
                        if key in extra and extra[key] is not None:
                            args[key] = extra[key]
                    # review G3：未知 options 键不静默丢弃（typo 参数按
                    # 默认值跑是 fail-open）——回显给调用方。
                    ignored_options = [
                        k for k in extra if k not in passthrough
                    ]
            missing = [
                key for key in spec_entry["required"] if args.get(key) in (None, "", [])
            ]
            if missing:
                return {"success": False, "command": command,
                        "declined": True,
                        "reason_code": "SCENE_ANALYSIS_MISSING_PARAMS",
                        "message": f"缺必需参数：{', '.join(missing)}（analysis={analysis}）"
                        " [SCENE_ANALYSIS_MISSING_PARAMS]",
                        "alternatives": []}

            from app.agent_pi_bridge import try_get_tool_registry
            registry = try_get_tool_registry()
            tool_name = spec_entry["tool"]
            if registry is None or not registry.has(tool_name):
                return {"success": False, "command": command, "declined": True,
                        "reason_code": "SCENE_CAP_TOOL_NOT_REGISTERED",
                        "message": f"{tool_name} 未注册", "alternatives": []}

            # 执行前对账旧绑定：上一轮分析的失效结论随本次 ACK 上行
            #（agent 可观察——"换观察点后旧视域已判旧"）。
            prior_stale: List[Dict[str, Any]] = []
            try:
                prior_stale = stale_verdicts_only(
                    await evaluate_session_staleness(
                        session_id, mapspec=mapspec,
                        dem_source_ids=evidence.dem_source_ids() or None,
                    )
                )
            except Exception as exc:  # noqa: BLE001 — 只读对账面 fail-open
                logger.warning("staleness pre-check failed: %s", exc)

            dispatch_args = dict(args)
            if "vertices" in dispatch_args and isinstance(dispatch_args["vertices"], list):
                dispatch_args["vertices"] = json.dumps(dispatch_args["vertices"])
            if "polygon" in dispatch_args and isinstance(dispatch_args["polygon"], list):
                dispatch_args["polygon"] = json.dumps(dispatch_args["polygon"])
            result = await registry.dispatch(
                tool_name, dispatch_args, session_id=session_id)
            if not isinstance(result, dict) or not result.get("success"):
                inner = result if isinstance(result, dict) else {}
                inner_kind = str(
                    inner.get("reason_code")
                    or inner.get("code")
                    or inner.get("error")
                    or inner.get("message")
                    or ""
                )[:160]
                return {
                    "success": False,
                    "command": command,
                    "declined": False,
                    "message": (
                        f"{tool_name} 执行失败（真实 dispatch）：{inner_kind}"
                    ),
                    "execution": inner or None,
                }

            # MethodUseContract 摘要（科学适用性披露面；权威在 registries）
            method_digest: Dict[str, Any] = {}
            try:
                from app.lib.gis.method_use_contract import build_method_use_contract
                contract = build_method_use_contract(spec_entry["algorithm"])
                method_digest = {
                    "algorithm_id": contract.algorithm_id,
                    "capabilities": contract.capabilities,
                    "scientific_preconditions": contract.scientific_preconditions,
                    "limitations": contract.limitations,
                    "assumptions": contract.assumptions,
                    "method_references": contract.method_references,
                    "findings": contract.findings,
                }
            except Exception as exc:  # noqa: BLE001 — 披露面失败不吞分析结果
                method_digest = {"error": str(exc)[:200]}

            binding = AnalysisBinding(
                analysis_goal=analysis,
                # 只绑定显式提供的源 id——raster_path 与 spec 源的对应关系
                # 本层不可核实，回填会把失效溯源建立在猜测上（零编造纪律）
                dem_source_id=dem_source_id or "",
                result_layer_id=result_layer_id or "",
                observer_feature_id=observer_feature_id or "",
                observer_x=float(observer_x) if observer_x is not None else None,
                observer_y=float(observer_y) if observer_y is not None else None,
            )
            binding_ack: Dict[str, Any] = {"staleness_schema": "scene3d_staleness.v1"}
            try:
                binding_ack.update(
                    await register_analysis_binding(session_id, binding)
                )
            except Exception as exc:  # noqa: BLE001 — 登记失败不吞分析结果
                binding_ack["register_error"] = str(exc)[:160]

            _echo_binding = (
                binding_ack.get("binding")
                if isinstance(binding_ack.get("binding"), dict)
                else binding.model_dump()
            )
            # 产物提升（G3D-V2-C）：嵌套 dispatch 的 geojson/profile_chart
            # 提升到编排层结果——外层 ToolDispatchService 缝据此铸
            # ref:geojson-*/ref:profile-* 并挂层/挂剖面组件（与直调目标
            # 工具同一上链通道；编排是薄包装，不是第二执行真相）。
            out: Dict[str, Any] = {
                "success": True,
                "command": command,
                "analysis": analysis,
                "result": result,
                "method_use_contract": method_digest,
                "staleness_binding": {**_echo_binding,
                                      "dem_source_binding": "explicit" if dem_source_id else "none"},
                "staleness_binding_ack": binding_ack,
                "prior_stale_analyses": prior_stale,
                "ignored_top_level_params": ignored_top_level,
                "ignored_options_keys": ignored_options,
            }
            if isinstance(result.get("geojson"), (dict, list)):
                out["geojson"] = result["geojson"]
                slim_inner = {
                    k: v for k, v in result.items() if k != "geojson"
                }
                out["result"] = slim_inner
                out["result_geojson_hoisted"] = True
            if isinstance(result.get("profile_chart"), dict):
                out["profile_chart"] = result["profile_chart"]
            return out
        except Exception as e:  # noqa: BLE001
            logger.error("run_3d_analysis failed: %s", e)
            return {"success": False, "error": str(e), "command": command}
