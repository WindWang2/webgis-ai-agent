"""cube 活窗口冻结 — 比较成果物化 ref + MapSpec 表达（GOAL-20261129-05 WP4）。

把比较/窗口的**派生数值栅格**冻结为可复现专题图层：

- 物化：比较结果 → 有界 GTiff（session raster 域，≤ 源分辨率 × 窗口；
  transform 用窗口局部 affine；nodata = NaN 区，float32）；
- 注册：``session_data_manager.store(kind="numeric_raster")`` —— 与 G20
  既有 ref 通道同一身份面（tile/快照/导出/失效全继承）；
- 提交：``raster_authoring.service.commit_expression`` 单事务写
  UpsertLayerIntent + numeric_raster source（CAS/幂等/stale 语义全部
  继承 G20 既有契约 —— 本模块零新建导出/图例管线）；
- 幂等：同一 ``mutation_id`` 重放返回同一 receipt（commit 侧幂等键）。

诚实披露：冻结产物携带比较回执的 valid/nan/missing 统计与
comparison_scale；导出/渲染分辨率 vs 源分辨率由 G20 descriptor
（bounded 投影）在既有链路上如实呈现。
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence

import numpy as np

from app.services.lakehouse.cube_compare import compare_cube_times

logger = logging.getLogger(__name__)

#: 冻结产物图层 id 前缀（MapSpec 图层命名空间，与既有 analysis 族并存）。
LAYER_ID_PREFIX = "cube-freeze"


async def freeze_cube_comparison(
    session_id: str,
    ref: str,
    *,
    time_a: str,
    time_b: str,
    bbox: Sequence[float],
    bbox_crs: str = "EPSG:4326",
    variables: Optional[Sequence[str]] = None,
    operation: str = "difference",
    assume_compatible: bool = False,
    max_cells: int = 1_000_000,
    ref_b: Optional[str] = None,
    layer_id: Optional[str] = None,
    expected_revision: Optional[int] = None,
    owner_token: Optional[str] = None,
    origin: str = "agent",
    actor: str = "cube_freeze",
    mutation_id: Optional[str] = None,
    colormap: str = "viridis",
    trusted_dispatch: bool = True,
) -> Dict[str, Any]:
    """比较 → 物化 GTiff → numeric_raster ref → MapSpec 表达层（单事务）。"""
    from app.services.lakehouse.cube_window import CubeWindowError

    # 多变目拒绝前置（review R2 P3-4）：单波段表达契约在**读之前**即可
    # 判定 —— 不为必然拒绝的请求花有界 IO。
    if variables is not None and len(list(variables)) > 1:
        raise CubeWindowError(
            f"freeze materializes a single variable (single-band expression "
            f"contract); got {sorted(str(v) for v in variables)} — freeze "
            "one variable at a time",
            code="CUBE_WINDOW_VARIABLE_UNKNOWN",
        )
    # 变量集上限由 compare 的既有闸（≤4）把守
    compare = await compare_cube_times(
        session_id, ref,
        time_a=time_a, time_b=time_b,
        bbox=bbox, bbox_crs=bbox_crs,
        variables=variables, operation=operation,
        assume_compatible=assume_compatible, max_cells=max_cells,
        ref_b=ref_b,
    )
    data = compare.get("data") or {}
    if not data:
        raise CubeWindowError(
            "comparison produced no variables to freeze",
            code="CUBE_WINDOW_NO_INTERSECTION",
        )
    if len(data) > 1:
        # G20 单波段连续表达契约：物化 GTiff count=1 —— 多变目会静默
        # 丢弃（review P1-4）→ typed 拒绝，调用方逐变量冻结。
        raise CubeWindowError(
            f"freeze materializes a single variable (single-band expression "
            f"contract); got {sorted(data)} — freeze one variable at a time",
            code="CUBE_WINDOW_VARIABLE_UNKNOWN",
        )

    # 物化（窗口局部 transform；float32；NaN→nodata）
    tif_path = await asyncio.to_thread(
        _materialize_comparison_tif, session_id, compare,
    )
    from app.services.session_data import session_data_manager

    ref_id = str(await session_data_manager.store(
        session_id,
        {"kind": "numeric_raster", "file_path": str(tif_path)},
        prefix="raster",
    ))
    mutation = mutation_id or f"cube-freeze-{uuid.uuid4().hex[:12]}"
    layer = layer_id or f"{LAYER_ID_PREFIX}-{mutation[-12:]}"

    from app.services.raster_authoring.service import (
        commit_expression,
        current_revision,
    )

    revision = expected_revision
    if revision is None:
        revision = await current_revision(session_id)
    try:
        receipt = await commit_expression(
            session_id, ref_id, layer,
            request={
            **default_expression_request_from(compare),
            "colormap": colormap,
            "provenance": {
                "kind": "cube_live_window_compare",
                "source_ref": ref,
                **({"ref_b": ref_b} if ref_b else {}),
                "time_a": str(time_a), "time_b": str(time_b),
                "operation": operation,
                "comparison_scale": (compare.get("grid") or {}).get(
                    "comparison_scale"),
                "valid_pixels": {name: meta.get("valid_pixels")
                                 for name, meta in (compare.get("variables") or {}).items()},
                "nan_pixels": {name: meta.get("nan_pixels")
                               for name, meta in (compare.get("variables") or {}).items()},
                "missing_rate": {name: meta.get("missing_rate")
                                 for name, meta in (compare.get("variables") or {}).items()},
                "warnings": compare.get("warnings") or [],
            },
        },
            expected_revision=revision,
            owner_token=owner_token,
            origin=origin, actor=actor,
            mutation_id=mutation,
            trusted_dispatch=trusted_dispatch,
        )
    except Exception:
        # 孤儿防护：commit 失败（CAS/表达式拒绝）不得留下无引用 GTiff
        # （review P2-8 —— DATA_DIR/<session>/raster/ 无界累积）。
        try:
            Path(tif_path).unlink(missing_ok=True)
        except OSError:
            logger.warning("[cube-freeze] orphan cleanup failed: %s", tif_path)
        raise
    receipt["freeze"] = {
        "mutation_id": mutation,
        "layer_id": layer,
        "derived_ref": ref_id,
        "source_ref": ref,
        "operation": operation,
        "times": [str(time_a), str(time_b)],
        "comparison_scale": (compare.get("grid") or {}).get("comparison_scale"),
    }
    return receipt


def default_expression_request_from(compare: Mapping[str, Any]) -> Dict[str, Any]:
    """冻结单变量比较产物 → G20 单波段默认表达（gray/viridis 可换）。"""
    return {
        "schema_version": "raster_expression.v1",
        "mode": "single",
        "bands": [1],
        "stretch": "auto",
        "colormap": "viridis",
        "opacity": 1.0,
        "resampling": "nearest",
        "classification": "continuous",
    }


def _materialize_comparison_tif(session_id: str, compare: Mapping[str, Any]):
    """比较回执 → 有界 GTiff（session raster 域；事件循环外执行）。"""
    import rasterio
    from rasterio.transform import Affine

    grid = next(iter((compare.get("data") or {}).values()))
    arr = np.asarray(grid, dtype="float64")
    grid_meta = compare.get("grid") or {}
    transform = grid_meta.get("transform")
    gt = None
    if transform and len(transform) == 6:
        gt = Affine(
            float(transform[0]), float(transform[1]), float(transform[2]),
            float(transform[3]), float(transform[4]), float(transform[5]),
        )
    # 源分辨率物化（不重采样）；NaN 区 = nodata 哨兵。
    out = arr.astype("float32")
    nodata_value = float(np.finfo("float32").min)  # NaN → 极小哨兵（诚实掩膜）
    out = np.where(np.isfinite(out), out, nodata_value).astype("float32")
    from app.core.config import settings
    from pathlib import Path

    raster_dir = Path(str(settings.DATA_DIR)) / session_id / "raster"
    raster_dir.mkdir(parents=True, exist_ok=True)
    freeze_id = uuid.uuid4().hex[:16]
    path = raster_dir / f"freeze-{freeze_id}.tif"
    with rasterio.open(
        path, "w", driver="GTiff", width=out.shape[1], height=out.shape[0],
        count=1, dtype="float32", nodata=nodata_value,
        crs=grid_meta.get("crs") or "EPSG:4326",
        transform=gt if gt is not None else Affine.identity(),
    ) as dst:
        dst.write(out, 1)
        dst.update_tags(
            **{"CUBE_FREEZE": "1",
               "COMPARISON_SCALE": str(grid_meta.get("comparison_scale") or "")}
        )
    return path
