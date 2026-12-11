"""GeoAI agent tools（Platform 11 / ADR-0198；WP-F）。

工具面契约：GeoPrompt artifact 检视/编译、可提示分割（含多候选）、
候选精化（refine = 以选定候选为先验的重跑）、embedding（带 cache 观测）、
语义类 zero-shot 映射。全部经 :class:`ModelOpsService`；typed 失败带
correction_hint；先验数组不经 JSON（服务进程内直传）。

refine 语义：读取先前 run 的 ``prompt_candidates`` GeoJSON，把选定候选
栅格化为 mask sidecar（内容寻址），作为先验 artifact 重新推理——精化是
显式的二次提交，不隐式篡改原 run。
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.tools.strict_schema_types import (  # noqa: F401 —— strict 投影（ADR-0325 WP2）
    DictArg,
    OptDictArg,
    OptNumMatrixArg,
)
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

MAX_SOURCE_URI_LEN = 2048
#: semantic zero-shot 的逐 chip 明细上限（摘要 + 计数不受限）。
MAX_SEMANTIC_CHIP_DETAILS = 32


def register_geoai_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="geoai_prompt_artifact_inspect",
        description=(
            "检视 GeoPrompt artifact：校验 schema/几何/CRS 声明、计算内容寻址 "
            "artifact_id、几何统计；提供 source_uri 时做编译 dry-run（含往返"
            "容差审计与派生先验来源），不执行推理"
        ),
        param_descriptions={
            "artifact": "GeoPrompt artifact JSON（SCHEMA 见 docs/geoai 或 ADR-0198）",
            "source_uri": "可选；目标栅格路径（提供时执行编译 dry-run 审计）",
            "session_id": "会话 scope（与 project_id 二选一）",
            "project_id": "项目 scope",
        },
        tier=2,
        domains=["raster"],
        cost="light",
        side_effect="pure",
        tags=("geoai", "modelops"),
        latency_class="fast",
        memory_class="light",
        result_size_policy="bounded",
        capabilities=['model_promptable_segmentation'],
    )
    async def geoai_prompt_artifact_inspect(
        artifact: DictArg,
        source_uri: Optional[str] = None,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> dict:
        from app.lib.modelops.errors import ModelOpsError
        from app.lib.modelops.geo_prompt import GeoPromptArtifact

        try:
            parsed = GeoPromptArtifact.from_payload(artifact)
        except ModelOpsError as exc:
            return {"valid": False, "error": str(exc)}
        except (TypeError, ValueError) as exc:
            # 手写 artifact 的嵌套结构错型（未知键/非数值几何）——inspect
            # 是校验面，报告而非崩溃。
            return {"valid": False, "error": f"malformed artifact: {exc}"}
        payload = parsed.to_payload()
        result: Dict[str, Any] = {
            "valid": True,
            "artifact_id": payload["artifact_id"],
            "crs": parsed.crs,
            "geometry": {
                "points": len(parsed.points),
                "boxes": len(parsed.boxes),
                "polylines": len(parsed.polylines),
                "polygons": len(parsed.polygons),
            },
            "has_text": bool(parsed.text),
            "has_mask_ref": parsed.mask_ref is not None,
            "has_reference_layer": parsed.reference_layer is not None,
            "time": payload.get("time"),
            "target": payload.get("target"),
        }
        if source_uri:
            from app.services.modelops.service import get_modelops_service

            compiled = get_modelops_service().compile_geo_prompt(
                artifact, source_uri[:MAX_SOURCE_URI_LEN]
            )
            result["compile_audit"] = compiled["audit"]
            result["prompt_geometry"] = compiled["prompt"].geometry_payload()
        return result

    @tool(
        registry,
        name="geoai_run_promptable",
        description=(
            "GeoAI 可提示分割：接受 GeoPrompt artifact（多边形/折线/参考层/mask "
            "sidecar/文本）或直接 points/boxes；可请求多 mask 候选（含质量分）"
            "与 best|index 裁决；产物为掩膜 GeoJSON/栅格 + 完整 provenance"
        ),
        param_descriptions={
            "model_id": "promptable 模型 id",
            "source_uri": "输入栅格路径（COG/GeoTIFF）",
            "artifact": "GeoPrompt artifact JSON（与 points/boxes 二选一优先）",
            "points": "点 prompt [[x,y],…]（像素坐标，除非 geographic_coords）",
            "boxes": "框 prompt [[x,y,w,h],…]",
            "geographic_coords": "points/boxes 为地图坐标（artifact 自带 CRS 声明时无需）",
            "return_candidates": "返回全部 mask 候选（GeoJSON + 分数 + 来源）",
            "candidate_selection": "best（默认）| index（配合 selected_candidate）",
            "selected_candidate": "selection=index 时候选下标",
            "session_id": "会话 scope（与 project_id 二选一）",
            "project_id": "项目 scope",
        },
        tier=2,
        domains=["raster"],
        cost="heavy",
        timeout=600.0,
        side_effect="artifact_creation",
        tags=("geoai", "modelops"),
        latency_class="slow",
        memory_class="heavy",
        result_size_policy="bounded",
        capabilities=["model_promptable_segmentation"],
    )
    async def geoai_run_promptable(
        model_id: str,
        source_uri: str,
        artifact: OptDictArg = None,
        points: OptNumMatrixArg = None,
        boxes: OptNumMatrixArg = None,
        geographic_coords: bool = False,
        return_candidates: bool = False,
        candidate_selection: str = "best",
        selected_candidate: Optional[int] = None,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> dict:
        from app.lib.modelops.errors import ModelOpsError
        from app.lib.modelops.promptable import PromptSpec
        from app.services.modelops.engine import InferenceRequest
        from app.services.modelops.service import get_modelops_service, normalize_scope

        service = get_modelops_service()
        scope = normalize_scope(session_id=session_id, project_id=project_id)
        uri = source_uri[:MAX_SOURCE_URI_LEN]
        if artifact:
            compiled = service.compile_geo_prompt(artifact, uri)
            prompt: PromptSpec = compiled["prompt"]
            artifact_id: Optional[str] = compiled["artifact_id"]
            audit: Optional[dict] = compiled["audit"]
        elif points or boxes:
            prompt = PromptSpec(
                points=_coerce_prompt_geometry(points, "points", 2),
                boxes=_coerce_prompt_geometry(boxes, "boxes", 4),
            )
            artifact_id = None
            audit = None
        else:
            raise ModelOpsError(
                "geoai_run_promptable requires artifact or points/boxes",
                correction_hint="pass a GeoPrompt artifact or points=[[x,y],…]",
            )
        request = InferenceRequest(
            model_id=model_id,
            source_uri=uri,
            owner_scope=scope,
            prompt=prompt,
            prompt_artifact_id=artifact_id,
            prompt_audit=audit,
            return_candidates=bool(return_candidates),
            candidate_selection=candidate_selection,
            selected_candidate=(
                int(selected_candidate) if selected_candidate is not None else None
            ),
        )
        if artifact is None and (points or boxes):
            request = _replace_prompt_crs(request, geographic=geographic_coords)
        result = await service.run_inference_async(request)
        payload = _result_payload(result)
        if artifact:
            payload["prompt_artifact_id"] = artifact_id
        return payload

    @tool(
        registry,
        name="geoai_prompt_refine",
        description=(
            "候选精化：以先前 run 的选定 mask 候选为先验重新推理（候选几何栅格化"
            "为内容寻址 mask sidecar → GeoPrompt artifact → 重跑）。refine 是显式"
            "二次提交，不修改原 run"
        ),
        param_descriptions={
            "model_id": "promptable 模型 id",
            "source_uri": "输入栅格路径（须与原 run 相同）",
            "run_outputs": "原 run 的 outputs 字典（含 prompt_candidates 角色）",
            "candidate": "选定候选下标（来自原 run 的候选列表）",
            "session_id": "会话 scope",
            "project_id": "项目 scope",
        },
        tier=2,
        domains=["raster"],
        cost="heavy",
        timeout=600.0,
        side_effect="artifact_creation",
        tags=("geoai", "modelops"),
        latency_class="slow",
        memory_class="heavy",
        result_size_policy="bounded",
        capabilities=["model_promptable_segmentation"],
    )
    async def geoai_prompt_refine(
        model_id: str,
        source_uri: str,
        run_outputs: DictArg,
        candidate: int,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> dict:
        from app.lib.modelops.errors import ModelOpsError
        from app.services.modelops.service import get_modelops_service, normalize_scope

        cand_role = (run_outputs or {}).get("prompt_candidates") or {}
        cand_path = cand_role.get("path") if isinstance(cand_role, dict) else None
        if not cand_path:
            raise ModelOpsError(
                "run_outputs has no prompt_candidates artifact path",
                correction_hint="re-run with return_candidates=True first",
            )
        normalize_scope(session_id=session_id, project_id=project_id)  # 先验校验
        # review fix：refine 是重同步推理（栅格化 + 全推理），必须经
        # to_thread 卸载——async 工具直接阻塞事件循环会冻结全部协程。
        import asyncio

        service = get_modelops_service()
        result, meta = await asyncio.to_thread(
            service.run_prompt_refine,
            model_id,
            source_uri[:MAX_SOURCE_URI_LEN],
            str(cand_path),
            int(candidate),
            session_id=session_id,
            project_id=project_id,
        )
        out = _result_payload(result)
        out["refined_from"] = meta
        return out

    @tool(
        registry,
        name="geoai_embed",
        description=(
            "GeoAI embedding 推理（逐窗特征向量），附带 embedding cache 观测"
            "（命中/未命中/条目/字节）与失效入口提示"
        ),
        param_descriptions={
            "model_id": "embedding 模型 id",
            "source_uri": "输入栅格路径",
            "session_id": "会话 scope",
            "project_id": "项目 scope",
        },
        tier=2,
        domains=["raster"],
        cost="heavy",
        timeout=600.0,
        side_effect="artifact_creation",
        tags=("geoai", "modelops"),
        latency_class="slow",
        memory_class="medium",
        result_size_policy="bounded",
        capabilities=["model_embedding"],
    )
    async def geoai_embed(
        model_id: str,
        source_uri: str,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> dict:
        from app.services.modelops.engine import InferenceRequest
        from app.services.modelops.service import get_modelops_service, normalize_scope

        service = get_modelops_service()
        scope = normalize_scope(session_id=session_id, project_id=project_id)
        result = await service.run_inference_async(InferenceRequest(
            model_id=model_id,
            source_uri=source_uri[:MAX_SOURCE_URI_LEN],
            owner_scope=scope,
            task_type="embedding",
        ))
        payload = _result_payload(result)
        payload["embedding_cache"] = service.embedding_cache_stats()
        return payload

    @tool(
        registry,
        name="geoai_semantic_zero_shot",
        description=(
            "语义类 zero-shot：注册类别原型并把 embedding run 的逐窗向量映射到"
            "类别（余弦 top-k）。无文本 encoder 接线时 typed 拒绝（平台不伪装"
            "文本理解）；stub encoder 的结果显式标注 stub=true"
        ),
        param_descriptions={
            "classes": "类别名列表（如 ['water','forest','urban']）",
            "model_id": "embedding 模型 id（须与 encoder 维度一致）",
            "source_uri": "输入栅格路径",
            "top_k": "每窗返回的 top-k（默认 1）",
            "session_id": "会话 scope",
            "project_id": "项目 scope",
        },
        tier=2,
        domains=["raster"],
        cost="heavy",
        timeout=600.0,
        side_effect="state_mutation",
        tags=("geoai", "modelops"),
        latency_class="slow",
        memory_class="medium",
        result_size_policy="bounded",
        capabilities=['model_promptable_segmentation'],
    )
    async def geoai_semantic_zero_shot(
        classes: List[str],
        model_id: str,
        source_uri: str,
        top_k: int = 1,
        session_id: Optional[str] = None,
        project_id: Optional[str] = None,
    ) -> dict:
        import numpy as np

        from app.services.modelops.engine import InferenceRequest
        from app.services.modelops.service import get_modelops_service, normalize_scope

        service = get_modelops_service()
        scope = normalize_scope(session_id=session_id, project_id=project_id)
        # Review F8: per-call class map — never mutate the process-global map
        # across the inference await (cross-session label race / class leak).
        class_map = service.new_semantic_class_map()
        registered = class_map.register(classes, replace=True)
        result = await service.run_inference_async(InferenceRequest(
            model_id=model_id,
            source_uri=source_uri[:MAX_SOURCE_URI_LEN],
            owner_scope=scope,
            task_type="embedding",
        ))
        items = await asyncio.to_thread(lambda: json.loads(
            Path(result.outputs["embeddings"]["path"]).read_text(encoding="utf-8")
        ))
        per_chip = []
        counter: Dict[str, int] = {}
        for item in items:
            vec = np.asarray(item["vector"], dtype=np.float32).tolist()
            mapped = class_map.map_embedding(vec, top_k=top_k)
            label = mapped["top"][0]["class"]
            counter[label] = counter.get(label, 0) + 1
            if len(per_chip) < MAX_SEMANTIC_CHIP_DETAILS:
                per_chip.append({
                    "chip_index": item.get("chip_index"),
                    "window": item.get("core_window"),
                    "top": mapped["top"],
                })
        return {
            "registered": registered,
            "chips_total": len(items),
            "label_distribution": dict(sorted(counter.items(), key=lambda kv: -kv[1])),
            "per_chip": per_chip,
            "details_truncated": len(items) > len(per_chip),
            "run_id": result.run_id,
        }


def _coerce_prompt_geometry(
    values: Optional[List[List[float]]], kind: str, arity: int
) -> tuple:
    """points/boxes 数值化 + 元数校验；畸形输入 → typed 失败。

    裸 ``map(float, p)`` 会让非数值/不等长 prompt 抛未捕获的
    ValueError/TypeError，绕过本模块 typed 失败 + correction_hint 契约。
    """
    from app.lib.modelops.errors import ModelOpsError

    if not values:
        return ()
    example = "[x,y]" if arity == 2 else "[x,y,w,h]"
    hint = f"pass {kind} as [[x,y],…] with exactly {arity} numbers per entry ({example})"
    if not isinstance(values, (list, tuple)):
        raise ModelOpsError(
            f"{kind} prompt must be a list of {arity}-number entries",
            correction_hint=hint,
        )
    coerced: List[tuple] = []
    for entry in values:
        if not isinstance(entry, (list, tuple)) or len(entry) != arity:
            raise ModelOpsError(
                f"{kind} prompt entry {entry!r} must be exactly {arity} numbers",
                correction_hint=hint,
            )
        try:
            coerced.append(tuple(float(v) for v in entry))
        except (TypeError, ValueError) as exc:
            raise ModelOpsError(
                f"{kind} prompt entry {entry!r} is not numeric: {exc}",
                correction_hint=hint,
            ) from exc
    return tuple(coerced)


def _replace_prompt_crs(request, *, geographic: bool):
    from dataclasses import replace as _dc_replace

    return _dc_replace(request, prompt_crs=bool(geographic))


def _result_payload(result: Any) -> dict:
    """InferenceResult → 工具结果（与 modelops 工具面同口径）。"""
    payload: Dict[str, Any] = {
        "run_id": result.run_id,
        "status": result.status,
        "reused": result.reused,
        "task_type": result.task_type,
        "outputs": dict(result.outputs or {}),
        "performance": result.perf,
        "manifest": result.manifest,
    }
    if result.reuse_key:
        payload["reuse_key"] = result.reuse_key
    return payload
