"""cube 跨时相/变量定量比较 — 活图层分析面（GOAL-20261129-05, ADR-0311）。

在既有 viewport 交付（``cube_window``）之上的**定量比较**层：

- **比较永远发生在源分辨率**（显示可另行声明式降采样，回执披露比较
  尺度）—— 可视热力不冒充物理量；
- **对齐红线**：同 cube 内 A/B 时相天然同网格（同一 transform）；跨
  cube 仅接受 labeled 投影 ``require_aligned`` 通过的对 —— V6 双 cube
  无对齐入口，typed 拒绝（提示先经既有 revise/重建通道），错位像元
  永不相减；
- **单位纪律**：units 未声明 → warning 诚实 unknown（不臆造）；
  调用方显式 ``assume_compatible`` 放行并永久披露（跨变量单位的自动
  mismatch **检测不存在** —— 不冒充能做物理量纲校验）；
- **除零诚实**：ratio / relative_change 的零基 / nodata 基 → NaN 掩膜
  （绝不补 0 / 补 1），回执披露 NaN 像元数与缺失率；
- **有界**：变量数 ≤4、cells ≤ 既有窗口预算；结果随 receipt 返回
  （路由层走 cube_json_response 同闸）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from app.services.lakehouse.cube_window import (
    CubeWindowError,
    _axis_time_labels,
    _normalize_crs,
    _center_match_slices,
    _coords_from_summary,
    _cube_store_path,
    _describe_chunks,
    _extent_slices_from_transform,
    _normalize_bbox,
    _open_projection,
    _reject_antimeridian,
    _require_ordered_bbox,
    _resolve_grid,
    _reraise_as_window_error,
    _transform_bbox,
    _variable_units,
)

logger = logging.getLogger(__name__)

#: 单次比较的变量上限（回执 + JSON 体积双界）。
MAX_COMPARE_VARIABLES = 4

#: 单次点序列的时间步上限（与 cube_window 视口请求同时相预算同源 ——
#: 工具描述对 LLM 承诺的 ≤64 步在此强制）。
MAX_SERIES_STEPS = 64

#: 比较域 typed 拒绝 → HTTP 状态（routes 层与窗口域词表合并消费）。
STATUS_BY_CODE = {
    "CUBE_COMPARE_GRID_MISMATCH": 422,
    "CUBE_COMPARE_UNITS_INCOMPATIBLE": 422,
    "CUBE_COMPARE_TIME_UNKNOWN": 422,
    "CUBE_COMPARE_OPERATION_UNKNOWN": 422,
}

#: 除零/无效基的诚实措辞（进回执 warnings）。
NAN_DISCLOSURE = (
    "zero/invalid baselines surface as NaN (never filled with 0 or 1)"
)


def _valid_mask(
    arr: np.ndarray,
    attrs: Mapping[str, Any],
    name: str,
    projection: Optional[Mapping[str, Any]] = None,
) -> np.ndarray:
    """有效像元掩膜：nodata（逐变量 → 全局 → V6 投影）+ 非有限值。

    V6 cube 的 nodata 写在**每 band 数组 attrs**（write_cube 契约）且
    group attrs 不携带 —— 与 cube_window.open/describe 同构回退：
    逐变量 → root attrs → labeled 投影（V6 合成投影已投影 nodata，
    见 xarray_adapter.labeled_projection_from_store）。
    """
    work = np.asarray(arr, dtype="float64")
    mask = np.isfinite(work)
    per_var = attrs.get("nodata_per_variable")
    nd = per_var.get(str(name)) if isinstance(per_var, Mapping) else None
    if nd is None:
        nd = attrs.get("nodata")
    if nd is None and projection is not None:
        # V6 合成投影的 nodata（labeled_projection_from_store 已回填）。
        nd = projection.get("nodata")
    if nd is not None:
        tol = max(1e-6, abs(float(nd)) * 1e-6)
        mask &= np.abs(work - float(nd)) > tol
    return mask


def _resolve_window(
    projection: Mapping[str, Any], attrs: Mapping[str, Any], root: Any, *,
    bbox: Tuple[float, float, float, float], bbox_crs: str,
) -> Tuple[Dict[str, slice], Tuple[float, float, float, float], List[float], str, str]:
    """共享窗口解析（与 cube_window.open 同语义：extent 优先）。"""
    dims = [str(d) for d in (projection.get("dims") or [])]
    shape = [int(v) for v in (projection.get("shape") or [])]
    size_of = dict(zip(dims, shape))
    n_y, n_x = int(size_of["y"]), int(size_of["x"])
    transform, crs, bbox_match = _resolve_grid(projection, attrs)
    if not crs:
        raise CubeWindowError(
            "cube attrs lack CRS — georeferenced compare is refused",
            code="CUBE_WINDOW_CRS_UNKNOWN",
        )
    bbox_cube = (
        _transform_bbox(bbox, str(bbox_crs), str(crs))
        if str(bbox_crs).upper() != str(crs).upper() else bbox
    )
    if bbox_match == "extent" and transform:
        y_sl, x_sl = _extent_slices_from_transform(transform, n_y, n_x, bbox_cube)
    else:
        coords = _coords_from_summary(projection)
        if coords is None:
            raise CubeWindowError(
                "cube grid lacks invertible transform/coordinates",
                code="CUBE_WINDOW_CRS_UNKNOWN",
            )
        y_sl, x_sl = _center_match_slices(coords[0], coords[1], bbox_cube)
    clamped = {
        "y": slice(max(0, int(y_sl.start)), min(int(y_sl.stop), n_y)),
        "x": slice(max(0, int(x_sl.start)), min(int(x_sl.stop), n_x)),
    }
    if any(int(s.stop) - int(s.start) <= 0 for s in clamped.values()):
        raise CubeWindowError(
            "viewport does not intersect the cube grid",
            code="CUBE_WINDOW_NO_INTERSECTION",
        )
    return clamped, bbox_cube, transform, str(crs), bbox_match


async def compare_cube_times(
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
) -> Dict[str, Any]:
    """A/B 时相在相同地理窗上的定量比较（源分辨率；typed 契约）。

    ``operation ∈ difference|relative_change|ratio``；跨 cube（``ref_b``）
    仅接受 labeled 对齐对（否则 typed 拒绝）。返回 receipt + ``data =
    {变量: 网格}``（nodata 联合掩膜；除零 NaN 掩膜）。
    """
    from app.services.lakehouse.cube_service import (
        CUBE_WINDOW_MAX_CELLS,
        read_session_cube_window,
        read_session_labeled_window,
    )
    from app.services.lakehouse.labeled_selection import plan_selection

    if operation not in ("difference", "relative_change", "ratio"):
        raise CubeWindowError(
            f"operation must be difference|relative_change|ratio, got {operation!r}",
            code="CUBE_COMPARE_OPERATION_UNKNOWN",
        )
    if not 1 <= int(max_cells) <= CUBE_WINDOW_MAX_CELLS:
        raise CubeWindowError(
            f"max_cells must be within [1, {CUBE_WINDOW_MAX_CELLS}]",
            code="CUBE_WINDOW_BBOX_INVALID",
        )
    minx, miny, maxx, maxy = _normalize_bbox(bbox)
    if str(bbox_crs).upper() in ("EPSG:4326", "4326"):
        _reject_antimeridian(minx, maxx)
    _require_ordered_bbox(minx, miny, maxx, maxy)

    if ref_b is not None and ref_b != ref:
        raise CubeWindowError(
            "cross-cube comparison requires two labeled aligned cubes "
            "(require_aligned); V6 pairs have no alignment entry — rebuild "
            "as one labeled cube or via the revise channel first",
            code="CUBE_COMPARE_GRID_MISMATCH",
        )

    try:
        path = _cube_store_path(session_id, ref)
        projection, attrs, root = await asyncio.to_thread(_open_projection, path)
        dims = [str(d) for d in (projection.get("dims") or [])]
        if "time" not in dims:
            raise CubeWindowError(
                "cube has no time axis — A/B time comparison is undefined",
                code="CUBE_WINDOW_BBOX_INVALID",
            )
        axis_times = _axis_time_labels(attrs, root)
        index = {str(v): i for i, v in enumerate(axis_times)}
        for label in (time_a, time_b):
            if str(label) not in index:
                raise CubeWindowError(
                    f"unknown time label {str(label)[:64]!r}",
                    code="CUBE_COMPARE_TIME_UNKNOWN",
                )
        ia, ib = index[str(time_a)], index[str(time_b)]
        if ia == ib:
            raise CubeWindowError(
                "time_a and time_b resolve to the same step — degenerate",
                code="CUBE_COMPARE_TIME_UNKNOWN",
            )
        clamped, bbox_cube, transform, crs, bbox_match = _resolve_window(
            projection, attrs, root,
            bbox=(minx, miny, maxx, maxy), bbox_crs=str(bbox_crs),
        )
        var_names = list((projection.get("variables") or {}).keys())
        if not attrs.get("labeled"):
            var_names = [str(b) for b in (attrs.get("bands") or [])]
        wanted = [str(v) for v in list(variables or [])[:MAX_COMPARE_VARIABLES]]
        unknown = [v for v in wanted if v not in var_names]
        if unknown:
            raise CubeWindowError(
                f"unknown variables {sorted(set(unknown))} — cube declares "
                f"{sorted(var_names)}",
                code="CUBE_WINDOW_VARIABLE_UNKNOWN",
            )
        if not wanted:
            wanted = var_names[:MAX_COMPARE_VARIABLES]

        lo, hi = min(ia, ib), max(ia, ib) + 1
        probe = {"time": slice(lo, hi), **clamped}
        plan = plan_selection(
            projection={**projection,
                        "chunks": _describe_chunks(projection, attrs, root)},
            coordinates={},
            selection={"index_slices": {
                d: [int(s.start), int(s.stop)] for d, s in probe.items()
            }},
            max_cells=max_cells,
        )

        # 一次窗口读拿 A..B 区间（少一趟 IO）；切片取两步。
        if attrs.get("labeled"):
            result = await read_session_labeled_window(
                session_id, ref,
                selection={"index_slices": {
                    d: [int(s.start), int(s.stop)] for d, s in probe.items()
                }},
            )
            raw = result.get("variables") or {}
        else:
            result = await read_session_cube_window(
                session_id, ref, time=probe["time"],
                y=clamped["y"], x=clamped["x"],
            )
            raw = result.get("bands") or {}
        if wanted:
            raw = {k: v for k, v in raw.items() if k in set(wanted)}
        if not raw:
            raise CubeWindowError(
                "comparison read returned no variables",
                code="CUBE_WINDOW_NO_INTERSECTION",
            )
        pos_a, pos_b = ia - lo, ib - lo
        # 变量维度表（labeled 投影）：time 轴位置按变量自身 dims 定位
        # —— 变量维度只需以 (y,x) 结尾（cube_schema 契约），time 可以
        # 不在第 0 轴（如 (band, time, y, x)）。V6 合成投影的变量 dims
        # 恒为 (time, band, y, x)（per-band 数组 (time,y,x)）。
        var_dims: Dict[str, List[str]] = {}
        for name, spec in (projection.get("variables") or {}).items():
            vd = spec.get("dims") if isinstance(spec, Mapping) else (spec or [])
            var_dims[str(name)] = [str(d) for d in vd]
        if not attrs.get("labeled"):
            # V6：每 band 一个 (time,y,x) 数组 —— band 是跨数组维，不在
            # 单数组 dims 里（投影的 "data" 变量键与 band 名不一致）。
            for name in raw:
                var_dims.setdefault(str(name), ["time", "y", "x"])

        units_warnings: List[str] = []
        data: Dict[str, Any] = {}
        per_var: Dict[str, Any] = {}
        for name in raw:
            arr = np.asarray(raw[name])
            dims = var_dims.get(str(name)) or []
            if "time" not in dims:
                raise CubeWindowError(
                    f"variable {name!r} has dims {dims} without a time axis — "
                    "cross-time comparison is undefined for it",
                    code="CUBE_COMPARE_TIME_UNKNOWN",
                )
            # time 轴位置（该变量的第几轴）；切两步帧。
            t_axis = dims.index("time")
            n_t = int(arr.shape[t_axis]) if t_axis < arr.ndim else 0
            if n_t <= max(pos_a, pos_b):
                raise CubeWindowError(
                    f"variable {name!r} lacks the requested time steps "
                    f"(has {n_t})",
                    code="CUBE_COMPARE_TIME_UNKNOWN",
                )
            a = np.asarray(
                np.take(arr, pos_a, axis=t_axis), dtype="float64")
            b = np.asarray(
                np.take(arr, pos_b, axis=t_axis), dtype="float64")
            mask_a = _valid_mask(a, attrs, str(name), projection)
            mask_b = _valid_mask(b, attrs, str(name), projection)
            both = mask_a & mask_b
            valid = int(both.sum())
            total = int(both.size)
            if operation == "difference":
                out = np.where(both, b - a, np.nan)
            elif operation == "ratio":
                with np.errstate(divide="ignore", invalid="ignore"):
                    out = np.where(both & (a != 0), b / np.where(a == 0, np.nan, a), np.nan)
            else:  # relative_change
                with np.errstate(divide="ignore", invalid="ignore"):
                    out = np.where(both & (a != 0), (b - a) / np.abs(np.where(a == 0, np.nan, a)), np.nan)
            nan_pixels = int(np.isnan(out).sum())
            declared, unit = _variable_units(str(name), attrs)
            if not declared:
                units_warnings.append(
                    f"units for {name} are undeclared — comparison assumes "
                    "same-source semantics (honest unknown)"
                )
            elif assume_compatible:
                units_warnings.append(
                    f"units for {name} ({unit}) assumed compatible without "
                    "verification"
                )
            var_meta: Dict[str, Any] = {
                "valid_pixels": valid,
                "total_pixels": total,
                "missing_rate": round(1.0 - (valid / total if total else 0.0), 6),
                "nodata_masked_pixels": int(total - valid),
                "nan_pixels": nan_pixels,
                "units_declared": declared,
            }
            if declared:
                var_meta["units"] = unit
            if operation in ("relative_change", "ratio"):
                var_meta["unit_of_result"] = "dimensionless"
            elif declared:
                var_meta["unit_of_result"] = f"delta {unit}"
            data[str(name)] = np.asarray(out, dtype="float64")
            per_var[str(name)] = var_meta

        receipt: Dict[str, Any] = {
            "success": True,
            "ref": ref,
            "operation": operation,
            "request": {
                "time_a": str(time_a), "time_b": str(time_b),
                "bbox": [minx, miny, maxx, maxy], "bbox_crs": str(bbox_crs),
                "variables": sorted(data.keys()), "max_cells": int(max_cells),
            },
            "grid": {
                "crs": crs,
                "bbox_cube_crs": [round(float(v), 7) for v in bbox_cube],
                "bbox_match": bbox_match,
                "shape": [int(s) for s in next(iter(data.values())).shape],
                # 窗口局部 affine（冻结物化 / 复现专题图必需 —— 原点平移
                # 到窗口首像元；与 open 回执同语义）。
                "transform": ([
                    transform[0], 0.0,
                    transform[2] + transform[0] * int(clamped["x"].start),
                    0.0, transform[4],
                    transform[5] + transform[4] * int(clamped["y"].start),
                ] if transform else None),
                "resolution": ({"x": abs(transform[0]), "y": abs(transform[4]),
                                "units": "cube CRS units"} if transform else None),
                "comparison_scale": "source-native pixels (never display-resampled)",
            },
            "variables": per_var,
            "selection": {
                "cells": int(plan["cells"]),
                "cells_returned": int(sum(int(v.size) for v in data.values())),
                # 投影无 chunk 布局时 planner 回 -1（降级形态）—— 与
                # cube_window.open 的 _positive_or 同纪律，绝不把 -1 当
                # 块数上报。
                "touched_chunks": max(0, int(plan["plan"]["touched_chunks"])),
                "total_chunks": max(0, int(plan["plan"]["total_chunks"])),
                "chunk_bytes": plan["plan"].get("touched_bytes"),
                "approx_bytes": int(sum(int(v.nbytes) for v in data.values())),
            },
            "warnings": [*(  [NAN_DISCLOSURE] if operation != "difference" else []),
                         *units_warnings],
        }
        receipt["data"] = data
        return receipt
    except (ValueError,) as e:
        # CubeServiceError/CubeSchemaError 都是 ValueError 族 —— 归一本层词表
        if isinstance(e, CubeWindowError):
            raise
        _reraise_as_window_error(e)
        raise  # pragma: no cover — reraise always raises


async def cube_point_series(
    session_id: str,
    ref: str,
    *,
    lon: float,
    lat: float,
    variables: Optional[Sequence[str]] = None,
    crs: str = "EPSG:4326",
) -> Dict[str, Any]:
    """锚点全时相序列（源像元最近邻；单 cell 读）。

    缺时相（nodata / 非有限）如实呈现 null —— 不补值、不插值；nodata
    哨兵值也映射为 null 并披露。
    """
    try:
        return await _cube_point_series_inner(
            session_id, ref, lon=lon, lat=lat,
            variables=variables, crs=crs,
        )
    except CubeWindowError:
        raise
    except (ValueError, KeyError, IndexError) as e:
        # typed 防线：结构异常（轴/形状/维度不符）→ 422 语义，绝不 500
        raise CubeWindowError(
            f"{type(e).__name__}: {e}",
            code="CUBE_WINDOW_BBOX_INVALID",
        ) from e


async def _cube_point_series_inner(
    session_id: str,
    ref: str,
    *,
    lon: float,
    lat: float,
    variables: Optional[Sequence[str]],
    crs: str,
) -> Dict[str, Any]:
    from app.services.lakehouse.cube_service import (
        read_session_cube_window,
        read_session_labeled_window,
    )

    if str(crs).upper() in ("EPSG:4326", "4326"):
        _reject_antimeridian(float(lon), float(lon))
    path = _cube_store_path(session_id, ref)
    projection, attrs, root = await asyncio.to_thread(_open_projection, path)
    dims = [str(d) for d in (projection.get("dims") or [])]
    shape = [int(v) for v in (projection.get("shape") or [])]
    size_of = dict(zip(dims, shape))
    if "time" not in dims:
        raise CubeWindowError(
            "cube has no time axis — point series is undefined",
            code="CUBE_WINDOW_BBOX_INVALID",
        )
    n_y, n_x = int(size_of["y"]), int(size_of["x"])
    transform, crs_cube, bbox_match = _resolve_grid(projection, attrs)
    if not crs_cube:
        raise CubeWindowError(
            "cube attrs lack CRS", code="CUBE_WINDOW_CRS_UNKNOWN",
        )
    point = (float(lon), float(lat))
    if str(crs).upper() != str(crs_cube).upper():
        from rasterio.warp import transform as _warp_transform

        try:
            xs, ys = _warp_transform(
                _normalize_crs(str(crs)), _normalize_crs(str(crs_cube)),
                [float(lon)], [float(lat)],
            )
        except Exception as e:  # noqa: BLE001 — rasterio 异常归一
            raise CubeWindowError(
                f"point CRS transform failed: {e}",
                code="CUBE_WINDOW_CRS_TRANSFORM_FAILED",
            ) from e
        point = (float(xs[0]), float(ys[0]))
    if transform and bbox_match == "extent":
        y_sl, x_sl = _extent_slices_from_transform(
            transform, n_y, n_x,
            (point[0], point[1], point[0], point[1]),
        )
        row, col = int(y_sl.start), int(x_sl.start)
    else:
        coords = _coords_from_summary(projection)
        if coords is None:
            raise CubeWindowError(
                "cube grid lacks coordinates for point lookup",
                code="CUBE_WINDOW_CRS_UNKNOWN",
            )
        row = int(np.argmin(np.abs(np.asarray(coords[0]) - point[1])))
        col = int(np.argmin(np.abs(np.asarray(coords[1]) - point[0])))

    var_names = list((projection.get("variables") or {}).keys())
    if not attrs.get("labeled"):
        var_names = [str(b) for b in (attrs.get("bands") or [])]
    wanted = [str(v) for v in list(variables or [])[:MAX_COMPARE_VARIABLES]]
    unknown = [v for v in wanted if v not in var_names]
    if unknown:
        raise CubeWindowError(
            f"unknown variables {sorted(set(unknown))}",
            code="CUBE_WINDOW_VARIABLE_UNKNOWN",
        )
    if not wanted:
        wanted = var_names[:MAX_COMPARE_VARIABLES]

    times = _axis_time_labels(attrs, root)
    n_t = len(times) or 1
    if n_t > MAX_SERIES_STEPS:
        raise CubeWindowError(
            f"cube declares {n_t} time steps — point series is bounded to "
            f"{MAX_SERIES_STEPS} per request (split the axis or use compare)",
            code="CUBE_WINDOW_BBOX_INVALID",
        )
    slices = {"time": slice(0, n_t), "y": slice(row, row + 1),
              "x": slice(col, col + 1)}
    if attrs.get("labeled"):
        result = await read_session_labeled_window(
            session_id, ref,
            selection={"index_slices": {
                d: [int(s.start), int(s.stop)] for d, s in slices.items()
            }},
        )
        raw = result.get("variables") or {}
    else:
        result = await read_session_cube_window(
            session_id, ref, time=slices["time"], y=slices["y"], x=slices["x"],
        )
        raw = result.get("bands") or {}
    series: Dict[str, Any] = {}
    # 变量维度表（time 轴按变量自身 dims 定位 —— 与 compare 同纪律）。
    var_dims: Dict[str, List[str]] = {}
    for name, spec in (projection.get("variables") or {}).items():
        vd = spec.get("dims") if isinstance(spec, Mapping) else (spec or [])
        var_dims[str(name)] = [str(d) for d in vd]
    if not attrs.get("labeled"):
        # V6：每 band 一个 (time,y,x) 数组（band 是跨数组维）。
        for name in wanted:
            var_dims.setdefault(str(name), ["time", "y", "x"])
    for name in wanted:
        if name not in raw:
            continue
        dims = var_dims.get(str(name)) or []
        if "time" not in dims:
            raise CubeWindowError(
                f"variable {name!r} has dims {dims} without a time axis — "
                "point series is undefined for it",
                code="CUBE_WINDOW_BBOX_INVALID",
            )
        extra_axes = [d for d in dims if d not in ("time", "y", "x")]
        if extra_axes:
            # 单 cell 序列无法同时呈现多 band/polarization —— typed 拒绝
            # 而非静默读 band0（review R2 P3-3：诚实失败优于伪造）。
            raise CubeWindowError(
                f"variable {name!r} has extra axes {extra_axes} — point "
                "series reads one (time,y,x) cell; select a single band "
                "variable or use compare",
                code="CUBE_WINDOW_BBOX_INVALID",
            )
        arr = np.asarray(raw[name], dtype="float64")
        t_axis = dims.index("time")
        # 沿 time 轴取该 cell 的全时相序列（其余轴恰为 1）。
        axis_values = np.take(arr, indices=range(n_t), axis=t_axis) \
            if t_axis < arr.ndim else arr
        flat = np.reshape(axis_values, (n_t, -1))[:, 0]
        per_nd = attrs.get("nodata_per_variable")
        nd = per_nd.get(str(name)) if isinstance(per_nd, Mapping) else None
        if nd is None:
            nd = attrs.get("nodata")
        if nd is None:
            # V6：nodata 在合成投影（labeled_projection_from_store 回填）。
            nd = projection.get("nodata")
        values: List[Optional[float]] = []
        for v in flat:
            if not np.isfinite(v) or (nd is not None
                                      and abs(v - float(nd)) <= max(1e-6, abs(float(nd)) * 1e-6)):
                values.append(None)
            else:
                values.append(float(v))
        meta: Dict[str, Any] = {"values": values}
        declared, unit = _variable_units(str(name), attrs)
        meta["units_declared"] = declared
        if declared:
            meta["units"] = unit
        if nd is not None:
            meta["nodata"] = float(nd)
        series[str(name)] = meta
    return {
        "success": True,
        "ref": ref,
        "point": {"lon": float(lon), "lat": float(lat), "crs": str(crs)},
        "cell": {
            "row": row, "col": col,
            "method": ("nearest_source_cell_extent" if bbox_match == "extent"
                       else "nearest_source_cell_center"),
        },
        "grid": {
            "crs": crs_cube,
            "resolution": ({"x": abs(transform[0]), "y": abs(transform[4]),
                            "units": "cube CRS units"} if transform else None),
        },
        "times": times,
        "variables": series,
        "warnings": ["missing steps surface as null (never filled/interpolated)"],
    }
