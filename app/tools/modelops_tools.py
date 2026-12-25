"""ModelOps agent tools（ADR-0119 §2；Epic §N）。

工具面契约：Harness 只见 typed capabilities 与结构化结果，**不触
provider internals**。全部入口经 :class:`ModelOpsService`（owner scope
恰好一维；推理可取消；异常 typed 带 correction_hint）。

capability id 复用既有词表（R1-m1：``image_segmentation`` 已存在于
``app/lib/gis/capabilities/raster.py:216``；不新增悬空 id）。
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.tools.strict_schema_types import (  # noqa: F401 —— strict 投影（ADR-0325 WP2）
    DictArg,
    OptDictArg,
    OptNumListArg,
    OptNumMatrixArg,
)
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

MAX_SOURCE_URI_LEN = 2048


def register_modelops_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="modelops_list_models",
        description="列出当前 owner scope 可见的 GeoAI 推理模型（内置种子 + 自注册）",
        param_descriptions={
            "task_type": "按任务类型过滤（如 semantic_segmentation/object_detection）",
            "project_id": "项目 scope（与 session_id 二选一）",
            "session_id": "会话 scope（与 project_id 二选一）",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="pure",
        tags=("modelops", "geoai"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        capabilities=['modelops_governance'],
    )
    async def modelops_list_models(
        task_type: Optional[str] = None,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.services.modelops.service import get_modelops_service, normalize_scope

        scope = normalize_scope(session_id=session_id, project_id=project_id)
        service = get_modelops_service()
        models = service.list_models(
            session_id=scope.get("session_id"),
            project_id=scope.get("project_id"),
            task_type=task_type,
        )
        return {"models": models, "count": len(models)}

    @tool(
        registry,
        name="modelops_inspect_model",
        description="检视一个 GeoAI 模型的完整描述符（能力/空间要求/资源/包校验报告）",
        param_descriptions={
            "model_id": "模型 id",
            "model_version": "可选；缺省取最新注册版本",
            "project_id": "项目 scope",
            "session_id": "会话 scope",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="pure",
        tags=("modelops", "geoai"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        capabilities=['modelops_governance'],
    )
    async def modelops_inspect_model(
        model_id: str,
        model_version: Optional[str] = None,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.services.modelops.service import get_modelops_service, normalize_scope

        scope = normalize_scope(session_id=session_id, project_id=project_id)
        return get_modelops_service().inspect_model(
            model_id,
            model_version=model_version,
            session_id=scope.get("session_id"),
            project_id=scope.get("project_id"),
        )

    @tool(
        registry,
        name="modelops_check_compatibility",
        description="检查模型与输入栅格的语义兼容性（波段/分辨率/CRS/时序），失败 typed",
        param_descriptions={
            "model_id": "模型 id",
            "source_uri": "输入栅格路径（COG/GeoTIFF）",
            "project_id": "项目 scope",
            "session_id": "会话 scope",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="pure",
        tags=("modelops", "geoai"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        capabilities=['modelops_governance'],
    )
    async def modelops_check_compatibility(
        model_id: str,
        source_uri: str,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.services.modelops.service import get_modelops_service, normalize_scope

        scope = normalize_scope(session_id=session_id, project_id=project_id)
        return await get_modelops_service().check_compatibility_async(
            model_id, source_uri[:MAX_SOURCE_URI_LEN],
            session_id=scope.get("session_id"), project_id=scope.get("project_id"),
        )

    @tool(
        registry,
        name="modelops_estimate_resources",
        description="估算一次推理的资源需求（设备/批尺寸/tile 数/VRAM/host 内存）",
        param_descriptions={
            "model_id": "模型 id",
            "source_uri": "输入栅格路径",
            "project_id": "项目 scope",
            "session_id": "会话 scope",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="pure",
        tags=("modelops", "geoai"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        capabilities=['modelops_governance'],
    )
    async def modelops_estimate_resources(
        model_id: str,
        source_uri: str,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.services.modelops.service import get_modelops_service, normalize_scope

        scope = normalize_scope(session_id=session_id, project_id=project_id)
        return await get_modelops_service().estimate_resources_async(
            model_id, source_uri[:MAX_SOURCE_URI_LEN],
            session_id=scope.get("session_id"), project_id=scope.get("project_id"),
        )

    @tool(
        registry,
        name="modelops_run_inference",
        description="运行 GeoAI 推理（分割/检测/实例/嵌入/分类/时序/变化检测/融合），产物可渲染并带完整 provenance",
        param_descriptions={
            "model_id": "模型 id",
            "source_uri": "输入栅格路径（COG/GeoTIFF；懒窗口读取，绝不整幅加载）",
            "task_type": "多任务模型时必填（如 semantic_segmentation）",
            "source_uri_b": "双时相变化检测的后时相栅格（change_detection 必填）",
            "roi_bbox": "ROI 像素框 [x0, y0, x1, y1]（可选；缺省全幅）",
            "vectorize": "分割/变化/融合结果矢量化为多边形 GeoJSON（可选）",
            "postgis_table": "矢量多边形同步发布到 PostGIS 表名（可选；需环境 DSN）",
            "project_id": "项目 scope（与 session_id 二选一）",
            "session_id": "会话 scope",
            "score_threshold": "检测分数阈值（0-1）",
        },
        tier=2,
        domains=["raster"],
        cost="heavy",
        timeout=900.0,
        side_effect="artifact_creation",
        tags=("modelops", "geoai"),
        latency_class="slow",
        memory_class="heavy",
        result_size_policy="bounded",
        capabilities=['model_image_segmentation', 'model_object_detection', 'model_instance_segmentation', 'model_change_detection', 'model_super_resolution', 'model_temporal_forecast', 'model_temporal_classification', 'model_embedding'],
    )
    async def modelops_run_inference(
        model_id: str,
        source_uri: str,
        task_type: Optional[str] = None,
        source_uri_b: Optional[str] = None,
        roi_bbox: OptNumListArg = None,
        vectorize: bool = False,
        postgis_table: Optional[str] = None,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
        score_threshold: float = 0.5,
    ) -> dict:
        # 引擎契约在 services 平面（app/lib/modelops 是纯契约层，无 engine）。
        from app.lib.modelops.errors import ModelOpsError
        from app.services.modelops.engine import InferenceRequest
        from app.services.modelops.service import get_modelops_service, normalize_scope

        scope = normalize_scope(session_id=session_id, project_id=project_id)
        if postgis_table:
            # LLM 提供的标识符在工具面就收敛（与发布通道同一白名单），
            # 绝不把未校验表名交给引擎/DDL。
            from app.services.modelops.geo_output import validate_table_name

            try:
                postgis_table = validate_table_name(postgis_table)
            except (TypeError, ValueError) as exc:
                raise ModelOpsError(
                    str(exc),
                    correction_hint="pass a lowercase identifier matching ^[a-z_][a-z0-9_]{0,62}$",
                ) from exc
        service = get_modelops_service()
        roi: Optional[List[float]] = None
        if roi_bbox is not None:
            if len(roi_bbox) != 4:
                raise ModelOpsError(
                    "roi_bbox must be [x0, y0, x1, y1] (pixel coords)",
                    correction_hint="pass exactly four numbers",
                )
            roi = [float(v) for v in roi_bbox]
            # 校验口径必须与交给引擎的 int 截断值一致：小数像素 ROI
            # （如 10.0/10.9）按 float 校验会通过，但 int() 截断后 x0==x1，
            # 形成零宽窗口。
            if not (int(roi[0]) < int(roi[2]) and int(roi[1]) < int(roi[3])):
                raise ModelOpsError(
                    f"invalid roi_bbox {roi}: x0<x1 and y0<y1 required",
                    correction_hint="pass [x0, y0, x1, y1] with x0<x1 and y0<y1",
                )
        request = InferenceRequest(
            model_id=model_id,
            source_uri=source_uri[:MAX_SOURCE_URI_LEN],
            owner_scope=scope,
            task_type=task_type,
            source_uri_b=source_uri_b[:MAX_SOURCE_URI_LEN] if source_uri_b else None,
            roi_bbox=tuple(int(v) for v in roi) if roi is not None else None,
            vectorize_classes=bool(vectorize),
            postgis_table=postgis_table,
            score_threshold=float(score_threshold),
        )
        result = await service.run_inference_async(request)
        return _result_payload(result)

    @tool(
        registry,
        name="modelops_run_promptable",
        description="运行 promptable 分割（point/box prompt，像素或地理坐标），输出目标掩膜",
        param_descriptions={
            "model_id": "promptable 模型 id",
            "source_uri": "输入栅格路径",
            "points": "点 prompt 列表 [[x,y],…]",
            "boxes": "框 prompt 列表 [[x,y,w,h],…]",
            "geographic_coords": "prompt 为地图坐标（经仿射变换到像素；默认像素坐标）",
            "project_id": "项目 scope",
            "session_id": "会话 scope",
        },
        tier=2,
        domains=["raster"],
        cost="heavy",
        timeout=600.0,
        side_effect="artifact_creation",
        tags=("modelops", "geoai"),
        latency_class="slow",
        memory_class="heavy",
        result_size_policy="bounded",
        capabilities=["model_promptable_segmentation"],
    )
    async def modelops_run_promptable(
        model_id: str,
        source_uri: str,
        points: OptNumMatrixArg = None,
        boxes: OptNumMatrixArg = None,
        geographic_coords: bool = False,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.lib.modelops.errors import ModelOpsError
        from app.lib.modelops.promptable import PromptSpec
        from app.services.modelops.engine import InferenceRequest
        from app.services.modelops.service import get_modelops_service, normalize_scope

        if not points and not boxes:
            raise ModelOpsError(
                "promptable inference requires points or boxes",
                correction_hint="pass points=[[x,y],…] and/or boxes=[[x,y,w,h],…]",
            )
        scope = normalize_scope(session_id=session_id, project_id=project_id)
        prompt = PromptSpec(
            points=tuple(tuple(map(float, p)) for p in (points or [])),
            boxes=tuple(tuple(map(float, b)) for b in (boxes or [])),
        )
        request = InferenceRequest(
            model_id=model_id,
            source_uri=source_uri[:MAX_SOURCE_URI_LEN],
            owner_scope=scope,
            prompt=prompt,
            prompt_crs=bool(geographic_coords),
        )
        result = await get_modelops_service().run_inference_async(request)
        return _result_payload(result)

    @tool(
        registry,
        name="modelops_evaluate_model",
        description="评估模型输出（IoU/F1/混淆矩阵 或 检测 P/R/AP），含空间泄漏审计",
        param_descriptions={
            "task_type": "segmentation | object_detection | classification",
            "predictions_path": "预测栅格路径（分割/分类）",
            "references_path": "参考标签栅格路径（分割/分类）",
            "project_id": "项目 scope",
            "session_id": "会话 scope",
        },
        tier=2,
        domains=["raster"],
        cost="heavy",
        timeout=600.0,
        side_effect="pure",
        tags=("modelops", "geoai"),
        latency_class="medium",
        memory_class="medium",
        result_size_policy="bounded",
        capabilities=['modelops_governance'],
    )
    async def modelops_evaluate_model(
        task_type: str,
        predictions_path: str,
        references_path: Optional[str] = None,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.lib.modelops.errors import ModelOpsError
        from app.services.modelops.evaluation_service import EvaluationRequest
        from app.services.modelops.service import get_modelops_service, normalize_scope

        if task_type in ("segmentation", "classification") and not references_path:
            raise ModelOpsError(
                f"{task_type} evaluation requires references_path",
                correction_hint="pass the label raster path",
            )
        scope = normalize_scope(session_id=session_id, project_id=project_id)
        request = EvaluationRequest(
            owner_scope=scope,
            task_type=task_type,
            predictions_path=Path(predictions_path),
            references_path=Path(references_path) if references_path else None,
        )
        return await get_modelops_service().evaluate_async(request)

    @tool(
        registry,
        name="modelops_compare_results",
        description="对比两次推理的 manifest（模型/参数/性能/复用身份差异）",
        param_descriptions={
            "manifest_a": "第一个推理 manifest（JSON dict 或文件路径）",
            "manifest_b": "第二个推理 manifest",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="pure",
        tags=("modelops", "geoai"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        capabilities=['modelops_governance'],
    )
    async def modelops_compare_results(manifest_a: DictArg, manifest_b: DictArg) -> dict:
        from app.services.modelops.service import get_modelops_service

        return get_modelops_service().compare_results(manifest_a, manifest_b)

    @tool(
        registry,
        name="modelops_inspect_provenance",
        description="检视推理 manifest 的出处字段（模型/预处理/tile/性能/产物，已脱敏）",
        param_descriptions={
            "manifest": "推理 manifest（modelops_run_inference 返回的 manifest 字段）",
            "section": "可选：只看某一段（model/provider/preprocess/tile_plan/performance…）",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="pure",
        tags=("modelops", "geoai"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        capabilities=['modelops_governance'],
    )
    async def modelops_inspect_provenance(manifest: DictArg, section: Optional[str] = None) -> dict:
        from app.services.modelops.service import get_modelops_service

        return get_modelops_service().inspect_provenance(manifest, section=section)

    @tool(
        registry,
        name="modelops_record_metrics",
        description="登记模型训练指标/评估结果/晋升退役状态（append-only lineage）",
        output_semantic_type="object",
        result_size_policy="inline_small",
        param_descriptions={
            "model_id": "模型 id",
            "model_version": "模型版本",
            "event_type": "training_metrics | evaluation | promotion | retirement",
            "payload": "事件载荷（metrics 摘要/评估引用/阶段；不得含 secret）",
            "actor": "操作者标识（可选）",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="state_mutation",
        tags=("modelops", "geoai"),
        latency_class="fast",
        memory_class="light",
        capabilities=['modelops_governance'],
    )
    async def modelops_record_metrics(
        model_id: str,
        model_version: str,
        event_type: str,
        payload: OptDictArg = None,
        actor: Optional[str] = None,
    ) -> dict:
        from app.services.modelops.service import get_modelops_service

        service = get_modelops_service()
        if event_type == "training_metrics":
            event = service.record_training_metrics(
                model_id, model_version,
                metrics=(payload or {}).get("metrics") or {},
                actor=actor or "",
            )
        elif event_type == "evaluation":
            event = service.record_evaluation_ref(
                model_id, model_version,
                data_object_id=(payload or {}).get("evaluation_data_object_id"),
                metrics_summary=(payload or {}).get("metrics_summary"),
                dataset_refs=(payload or {}).get("dataset_refs"),
                actor=actor or "",
            )
        elif event_type == "promotion":
            event = service.set_deployment_state(
                model_id, model_version,
                promote=True,
                stage=(payload or {}).get("stage") or "production",
                actor=actor or "",
            )
        elif event_type == "retirement":
            event = service.set_deployment_state(
                model_id, model_version, promote=False, actor=actor or "",
            )
        else:
            from app.lib.modelops.errors import ModelOpsError

            raise ModelOpsError(
                f"event_type must be training_metrics/evaluation/promotion/retirement "
                f"(got {event_type!r})"
            )
        return {"recorded": True, "seq": event["seq"], "ts": event["ts"]}

    @tool(
        registry,
        name="modelops_model_history",
        description="查看模型版本的 lineage 时间线（指标/评估/部署状态推导）",
        param_descriptions={
            "model_id": "模型 id",
            "model_version": "可选；缺省返回全部版本",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="pure",
        tags=("modelops", "geoai"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        capabilities=['modelops_governance'],
    )
    async def modelops_model_history(
        model_id: str,
        model_version: Optional[str] = None,
    ) -> dict:
        from app.services.modelops.service import get_modelops_service

        return get_modelops_service().model_history(
            model_id, model_version=model_version
        )

    @tool(
        registry,
        name="modelops_publish_layers",
        description="把推理产物注册为地图图层（含样式建议与模型 provenance），返回可供 display_layer/finalize_display 使用的图层引用",
        param_descriptions={
            "outputs": "modelops_run_inference 返回的 outputs 字典",
            "manifest": "同一次推理的 manifest（provenance 链来源）",
            "project_id": "项目 scope（与 session_id 二选一）",
            "session_id": "会话 scope",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        timeout=120.0,
        side_effect="state_mutation",
        tags=("modelops", "geoai", "图层"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        capabilities=['modelops_governance'],
    )
    async def modelops_publish_layers(
        outputs: DictArg,
        manifest: OptDictArg = None,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.services.modelops.layer_delivery import publish_layers
        from app.services.modelops.service import normalize_scope

        # Review F215: bind the readable output root to the *trusted* owner
        # scope (session_id is injected by ToolRegistry) and require the
        # server-written owner manifest in the run directory to match it.
        # Without this, an LLM-supplied path could import another tenant's
        # inference GeoJSON from the shared registry outputs directory.
        scope = normalize_scope(session_id=session_id, project_id=project_id)
        # 矢量产物：从磁盘读 GeoJSON（outputs 只带路径）。
        # Review F7: ``outputs`` is a free-form LLM argument — only accept
        # paths that resolve inside this owner's modelops inference output
        # root, cap the size, and read off the event loop.
        feature_collections: Dict[str, Dict[str, Any]] = {}
        for role, payload in (outputs or {}).items():
            path = payload.get("path") if isinstance(payload, dict) else None
            if not (path and str(path).endswith(".geojson")):
                continue
            safe = _contained_output_path(path, owner_scope=scope)
            if safe is None:
                logger.warning(
                    "modelops_publish_layers: rejected out-of-scope path for role %s", role,
                )
                continue
            try:
                feature_collections[role] = await asyncio.to_thread(
                    _read_geojson_capped, safe
                )
            except Exception as exc:  # noqa: BLE001 — 读文件失败的角色跳过
                logger.warning("layer payload read failed for %s: %s", role, exc)
        result = await publish_layers(
            outputs,
            manifest,
            session_id=scope.get("session_id"),
            project_id=scope.get("project_id"),
            feature_collections=feature_collections,
        )
        result["suggested_show_refs"] = [
            layer["ref_id"] for layer in result["layers"] if layer.get("registered")
        ]
        return result

    @tool(
        registry,
        name="modelops_cancel_inference",
        description="取消一次进行中的推理（取消键 = 提交返回的 run_id）",
        param_descriptions={
            "cancel_key": "取消键（modelops_run_inference 返回的 run_id）",
            "project_id": "项目 scope（与 session_id 二选一）",
            "session_id": "会话 scope",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="state_mutation",
        tags=("modelops", "geoai"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="inline_small",
        capabilities=['modelops_governance'],
    )
    async def modelops_cancel_inference(
        cancel_key: str,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> dict:
        from app.services.modelops.service import get_modelops_service, normalize_scope

        # Review F246: cancel tokens carry the owner scope; only the same
        # owner scope may cancel (mismatch is indistinguishable from absent).
        scope = normalize_scope(session_id=session_id, project_id=project_id)
        cancelled = get_modelops_service().cancel(cancel_key, owner_scope=scope)
        return {"cancelled": bool(cancelled), "cancel_key": cancel_key}


_PUBLISH_GEOJSON_MAX_BYTES = 64 * 1024 * 1024
_MANIFEST_MAX_BYTES = 512 * 1024


def _modelops_output_root() -> Path:
    from app.services.modelops.service import get_modelops_service

    return (Path(get_modelops_service()._settings.registry_dir) / "outputs").resolve()


def _contained_output_path(
    path: Any, *, owner_scope: Optional[Dict[str, str]] = None
) -> Optional[Path]:
    """Review F7/F215: resolve ``path`` and require it under *this owner's*
    inference output root, with a matching server-written owner manifest."""
    import json as _json

    if not owner_scope:
        return None
    try:
        from app.services.modelops.registry import scope_key

        root = (_modelops_output_root() / scope_key(owner_scope)).resolve()
        resolved = Path(str(path)).resolve()
    except Exception:  # noqa: BLE001
        return None
    if not resolved.is_relative_to(root) or not resolved.is_file():
        return None
    # Verify the server-written manifest in the run directory: an output path
    # must belong to the same owner scope (defense in depth if directories
    # are ever shared or a stale run was copied in).
    manifest_path = resolved.parent / "inference_manifest.json"
    try:
        if manifest_path.stat().st_size > _MANIFEST_MAX_BYTES:
            return None
        manifest = _json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(manifest, dict):
        return None
    manifest_scope = manifest.get("owner_scope")
    if not isinstance(manifest_scope, dict) or dict(manifest_scope) != dict(owner_scope):
        return None
    return resolved


def _read_geojson_capped(path: Path) -> Dict[str, Any]:
    import json as _json

    size = path.stat().st_size
    if size > _PUBLISH_GEOJSON_MAX_BYTES:
        raise ValueError(f"geojson too large ({size} bytes)")
    return _json.loads(path.read_text(encoding="utf-8"))


def _result_payload(result: Any) -> dict:
    """InferenceResult → 工具结果（产物路径/DataObject id/manifest/性能）。"""
    payload: Dict[str, Any] = {
        "run_id": result.run_id,
        "status": result.status,
        "reused": result.reused,
        "task_type": result.task_type,
        "outputs": {
            role: {k: v for k, v in out.items() if k != "path"} | {"path": out.get("path")}
            for role, out in (result.outputs or {}).items()
        },
        "performance": result.perf,
        "manifest": result.manifest,
    }
    if result.reuse_key:
        payload["reuse_key"] = result.reuse_key
    return payload
