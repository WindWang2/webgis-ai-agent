"""cube 活窗口 — 地理视口有界交付 adapter（GOAL-20261129-05, ADR-0312）。

多维 cube 的**活图层**读路径：以真实数据身份、地理 bbox、声明精度为
权威的视口请求 → 有界窗口读 + typed 回执。与既有
``read_session_cube_window``（V6 索引切片）和
``read_session_labeled_window``（V7 标签选择）的分工：

- 那两个入口保持**索引/标签语义**（数据面原语），零改动；
- 本模块只做 **viewport 翻译层**：请求 CRS bbox → cube CRS 四至 →
  像元范围索引窗口（范围相交，绝不插值）→ 经既有入口读取 → 组装
  receipt（实际读到的范围/网格/分辨率/nodata/版本/触达块/字节/截断）。

红线：

- **绝不静默重采样**：bbox CRS 换算只作用于四至；数据保持 cube 原生
  网格与分辨率。降采样（decimate）是请求里的**显式声明**，method ∈
  ``nearest|mean``；整型（分类语义）dtype 拒绝 mean，除非显式
  ``assume_continuous`` —— 回执永远带 decimated/method/source_shape。
- **反经线不支持**：bbox 跨 ±180 typed 拒绝（诚实拒绝优于错误结果；
  整个栅格栈无跨经线读原语）。
- **有界**：max_cells 预算经既有 ``plan_selection`` 预检 + 既有读入口
  的闸（本模块不新增读取原语、不触碰 chunk 权威）。
- **数据/表达分层**：缓存键只含数据身份（scope/ref/窗口/精度），不含
  色阶/透明度等表达；ref 失效经 ref_lifecycle 既有观察者协议清缓存。
- **units 走 additivity**：cube 契约原无 units；写入方经
  ``write_labeled_cube(extra_attrs={"units": ...} /
  {"units_per_variable": {...}})`` 声明，本模块只透传
  ``units_declared`` + 值 —— 无声明 = ``units_declared=false``，绝不臆造。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import threading
import warnings
from collections import OrderedDict
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger(__name__)

#: 视口请求时间/变量预算（视口是高频面，比标签闸更紧）。
MAX_TIME_LABELS = 64
MAX_VARIABLES = 16
#: decimate 目标单边界（渲染面预算；源侧预算仍由 max_cells 把守）。
MIN_DECIMATE_SIDE = 2
MAX_DECIMATE_SIDE = 2048

#: 进程内字节有界窗口缓存（数据网格形态；表达零参与）。
CUBE_WINDOW_CACHE_MAX_BYTES = max(0, int(
    os.environ.get("CUBE_WINDOW_CACHE_MAX_BYTES", str(96 * 1024 * 1024))
))
_WINDOW_CACHE: "OrderedDict[str, Tuple[int, Dict[str, Any]]]" = OrderedDict()
_WINDOW_CACHE_LOCK = threading.Lock()
_WINDOW_CACHE_TOTAL_BYTES = 0


class CubeWindowError(ValueError):
    """活窗口视口交付失败（typed；诚实拒绝绝不伪装成功）。"""

    code = "CUBE_WINDOW_FAILED"

    def __init__(self, message: str, *, code: Optional[str] = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code

    def to_dict(self) -> dict:
        return {"success": False, "code": self.code, "message": self.message}


#: typed 拒绝 → HTTP 状态（routes 层消费；与既有错误词表同风格）。
STATUS_BY_CODE = {
    "CUBE_WINDOW_REF_MISSING": 404,
    "CUBE_WINDOW_BBOX_INVALID": 422,
    "CUBE_WINDOW_CRS_UNKNOWN": 422,
    "CUBE_WINDOW_CRS_TRANSFORM_FAILED": 422,
    "CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED": 422,
    "CUBE_WINDOW_NO_INTERSECTION": 404,
    "CUBE_WINDOW_TIME_LABEL_UNKNOWN": 422,
    "CUBE_WINDOW_VARIABLE_UNKNOWN": 422,
    "CUBE_WINDOW_DECIMATE_INVALID": 422,
    "CUBE_WINDOW_TOO_LARGE": 413,
}


# ── 缓存（数据身份 only；ref 失效观察者清 (session, ref) 前缀）────────


def _cache_key(canonical: Mapping[str, Any]) -> str:
    text = json.dumps(canonical, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def _cache_get(key: str) -> Optional[Dict[str, Any]]:
    if CUBE_WINDOW_CACHE_MAX_BYTES <= 0:
        return None
    with _WINDOW_CACHE_LOCK:
        entry = _WINDOW_CACHE.get(key)
        if entry is None:
            return None
        _WINDOW_CACHE.move_to_end(key)
        return entry[1]


def _cache_put(key: str, weight: int, value: Dict[str, Any]) -> None:
    if CUBE_WINDOW_CACHE_MAX_BYTES <= 0 or weight > CUBE_WINDOW_CACHE_MAX_BYTES:
        return
    global _WINDOW_CACHE_TOTAL_BYTES
    with _WINDOW_CACHE_LOCK:
        existing = _WINDOW_CACHE.pop(key, None)
        if existing is not None:
            _WINDOW_CACHE_TOTAL_BYTES -= existing[0]
        _WINDOW_CACHE[key] = (weight, value)
        _WINDOW_CACHE_TOTAL_BYTES += weight
        while _WINDOW_CACHE and _WINDOW_CACHE_TOTAL_BYTES > CUBE_WINDOW_CACHE_MAX_BYTES:
            _, (evicted, _) = _WINDOW_CACHE.popitem(last=False)
            _WINDOW_CACHE_TOTAL_BYTES -= evicted


def _on_ref_invalidation(session_id: str, ref_id: str, reason: Any) -> None:
    """ref_lifecycle 观察者（best-effort，绝不 raise）。"""
    global _WINDOW_CACHE_TOTAL_BYTES
    try:
        prefix = f"{session_id}|{ref_id}|"
        with _WINDOW_CACHE_LOCK:
            stale = [k for k in _WINDOW_CACHE if str(k).startswith(prefix)]
            for k in stale:
                _, (weight, _) = _WINDOW_CACHE.pop(k)
                _WINDOW_CACHE_TOTAL_BYTES -= weight
    except Exception:  # noqa: BLE001 — 观察者绝不影响失效权威
        logger.debug("[cube-window] invalidation hook failed session=%s ref=%s",
                     session_id, ref_id, exc_info=True)


def _ensure_lifecycle_hook_registered() -> None:
    try:
        from app.services.ref_lifecycle import register_ref_invalidation_hook

        register_ref_invalidation_hook(_on_ref_invalidation)
    except Exception:  # noqa: BLE001 — 注册失败仅失去主动失效（TTL/重启兜底）
        logger.debug("[cube-window] lifecycle hook registration failed",
                     exc_info=True)


_ensure_lifecycle_hook_registered()


def invalidate_cube_window_cache() -> int:
    """全量清空（tests/observability）；返回清除条数。"""
    global _WINDOW_CACHE_TOTAL_BYTES
    with _WINDOW_CACHE_LOCK:
        n = len(_WINDOW_CACHE)
        _WINDOW_CACHE.clear()
        _WINDOW_CACHE_TOTAL_BYTES = 0
    return n


# ── 既有 typed 错误 → 本层词表（404 族保持 fail-closed）────────────────

_CUBE_CODE_MAP = {
    "CUBE_REF_MISSING": "CUBE_WINDOW_REF_MISSING",
    "CUBE_WINDOW_TOO_LARGE": "CUBE_WINDOW_TOO_LARGE",
    "CUBE_WINDOW_UNBOUNDED": "CUBE_WINDOW_BBOX_INVALID",
    "CUBE_WINDOW_INVALID": "CUBE_WINDOW_BBOX_INVALID",
    "CUBE_SCHEMA_V1": "CUBE_WINDOW_FAILED",
}


def _positive_or(value: Any, fallback: Any) -> int:
    """有界证据优先取权威值；降级形态（-1/缺席）回退本模块计划值。"""
    try:
        v = int(value)
    except (TypeError, ValueError):
        v = -1
    return v if v >= 0 else int(fallback)


def _reraise_as_window_error(e: Exception) -> None:
    """既有 CubeServiceError/CubeSchemaError → typed CubeWindowError。"""
    if isinstance(e, CubeWindowError):
        raise e
    mapped = _CUBE_CODE_MAP.get(str(getattr(e, "code", "") or ""))
    if mapped:
        raise CubeWindowError(f"{type(e).__name__}: {e}", code=mapped) from e
    raise CubeWindowError(f"{type(e).__name__}: {e}") from e


# ── bbox / CRS 翻译（本层唯一的坐标运算 —— 只动四至，不动数据）────────


def _normalize_bbox(bbox: Sequence[float]) -> Tuple[float, float, float, float]:
    if len(bbox) != 4:
        raise CubeWindowError(
            "bbox must be [minx, miny, maxx, maxy]",
            code="CUBE_WINDOW_BBOX_INVALID",
        )
    try:
        minx, miny, maxx, maxy = (float(v) for v in bbox)
    except (TypeError, ValueError) as e:
        raise CubeWindowError(
            f"bbox values must be numeric: {e}", code="CUBE_WINDOW_BBOX_INVALID",
        ) from e
    if not all(math.isfinite(v) for v in (minx, miny, maxx, maxy)):
        raise CubeWindowError(
            "bbox values must be finite", code="CUBE_WINDOW_BBOX_INVALID",
        )
    # 轴序校验延后 —— 4326 的 minx>maxx 是反经线 crossing 语义，由
    # _reject_antimeridian 以专属 typed 码拒绝（先于 degenerate）。
    return minx, miny, maxx, maxy


def _require_ordered_bbox(
    minx: float, miny: float, maxx: float, maxy: float,
) -> None:
    if minx >= maxx or miny >= maxy:
        raise CubeWindowError(
            f"degenerate bbox [{minx}, {miny}, {maxx}, {maxy}] — "
            "strict min < max per axis",
            code="CUBE_WINDOW_BBOX_INVALID",
        )


def _reject_antimeridian(minx: float, maxx: float) -> None:
    """请求 bbox 跨 ±180 typed 拒绝（栅格栈无跨经线读原语 —— ADR-0312）。"""
    if minx > maxx:
        raise CubeWindowError(
            f"bbox crosses the antimeridian (minx {minx} > maxx {maxx}) — "
            "split into two east/west windows (no cross-meridian reads)",
            code="CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED",
        )
    if minx < -180.0 or maxx > 180.0:
        raise CubeWindowError(
            f"bbox longitude out of [-180, 180]: [{minx}, {maxx}]",
            code="CUBE_WINDOW_BBOX_INVALID",
        )


def _normalize_crs(crs: str) -> str:
    """CRS 别名归一（裸 "4326" → "EPSG:4326" —— rasterio 的
    ``CRS.from_string`` 不接受无命名空间的数字串，直接传会得到误导性的
    transform-failed 422）。"""
    text = str(crs).strip()
    if text and text[0].isdigit():
        return f"EPSG:{text}"
    return text


def _transform_bbox(
    bbox: Tuple[float, float, float, float], src_crs: str, dst_crs: str,
) -> Tuple[float, float, float, float]:
    """bbox 四至 CRS 换算（rasterio.warp.transform_bounds；数据零重投影）。"""
    from rasterio.crs import CRS
    from rasterio.warp import transform_bounds

    try:
        left, bottom, right, top = transform_bounds(
            CRS.from_string(_normalize_crs(src_crs)),
            CRS.from_string(_normalize_crs(dst_crs)),
            bbox[0], bbox[1], bbox[2], bbox[3],
        )
    except Exception as e:  # noqa: BLE001 — rasterio 异常族归一 typed
        raise CubeWindowError(
            f"bbox CRS transform {src_crs} -> {dst_crs} failed: {e}",
            code="CUBE_WINDOW_CRS_TRANSFORM_FAILED",
        ) from e
    if not all(math.isfinite(float(v)) for v in (left, bottom, right, top)):
        raise CubeWindowError(
            "bbox CRS transform produced non-finite bounds",
            code="CUBE_WINDOW_CRS_TRANSFORM_FAILED",
        )
    return float(left), float(bottom), float(right), float(top)


# ── 像元范围（extent）窗口：视口必须被返回像元完整覆盖 ─────────────────


def _extent_slices_from_transform(
    transform: Sequence[float], height: int, width: int,
    bbox: Tuple[float, float, float, float],
) -> Tuple[slice, slice]:
    """cube CRS bbox → (y_slice, x_slice)：**像元范围相交**（视口覆盖
    语义 —— 边界像元纳入，避免平移时边缘闪空）。transform 为 GDAL
    6-affine（北-up 轴对齐；b/d≠0 旋转网格 typed 拒绝）。"""
    a, b, c, d, e, f = (float(v) for v in transform[:6])
    if b != 0.0 or d != 0.0 or a == 0.0 or e == 0.0:
        raise CubeWindowError(
            "rotated/skewed cube grids are not supported by viewport "
            "windowing (axis-aligned north-up only)",
            code="CUBE_WINDOW_BBOX_INVALID",
        )
    minx, miny, maxx, maxy = bbox
    # 原始（未钳制）像元窗 —— bbox 与网格完全不相交 = typed 拒绝
    #（钳制只对**部分**越界窗口生效，绝不把不相交伪装成空读）。
    raw_x_start = int(math.floor((minx - c) / a))
    raw_x_stop = int(math.ceil((maxx - c) / a))
    if raw_x_stop <= 0 or raw_x_start >= int(width):
        raise CubeWindowError(
            "bbox does not intersect the cube grid (x axis)",
            code="CUBE_WINDOW_NO_INTERSECTION",
        )
    row_top = (f - maxy) / (-e)
    row_bottom = (f - miny) / (-e)
    raw_y_start = int(math.floor(row_top))
    raw_y_stop = int(math.ceil(row_bottom))
    if raw_y_stop <= 0 or raw_y_start >= int(height):
        raise CubeWindowError(
            "bbox does not intersect the cube grid (y axis)",
            code="CUBE_WINDOW_NO_INTERSECTION",
        )
    x_start = max(0, min(raw_x_start, int(width) - 1))
    x_stop = max(1, min(raw_x_stop, int(width)))
    y_start = max(0, min(raw_y_start, int(height) - 1))
    y_stop = max(1, min(raw_y_stop, int(height)))
    return slice(y_start, y_stop), slice(x_start, x_stop)


def _coords_from_summary(
    projection: Mapping[str, Any],
) -> Optional[Tuple[List[float], List[float]]]:
    """coords_summary（n/start/end 等距合成）→ 完整 y/x 中心序列。"""
    summary = projection.get("coords_summary") or {}
    y_s, x_s = summary.get("y"), summary.get("x")
    if not (isinstance(y_s, Mapping) and isinstance(x_s, Mapping)):
        return None

    def _axis(axis: Mapping[str, Any]) -> Optional[List[float]]:
        try:
            if str(axis.get("kind")) != "grid":
                return None
            n = int(axis["n"])
            start, end = float(axis["start"]), float(axis["end"])
        except (KeyError, TypeError, ValueError):
            return None
        if n <= 0:
            return None
        if n == 1:
            return [start]
        step = (end - start) / (n - 1)
        return [start + i * step for i in range(n)]

    ys, xs = _axis(y_s), _axis(x_s)
    if ys is None or xs is None:
        return None
    return ys, xs


def _resolve_grid(
    projection: Mapping[str, Any], attrs: Mapping[str, Any],
) -> Tuple[List[float], str, str]:
    """→ (transform6, crs, bbox_match)。显式 transform 优先（extent 匹配）；
    等距中心坐标可逆推导次之；不可逆 = center 匹配降级（回执披露）。"""
    crs = str(projection.get("crs") or attrs.get("crs") or "")
    tf = attrs.get("transform")
    if tf:
        tfl = [float(v) for v in list(tf)[:6]]
        if len(tfl) == 6 and tfl[1] == 0.0 and tfl[3] == 0.0 and tfl[0] != 0.0 and tfl[4] != 0.0:
            return tfl, crs, "extent"
    coords = _coords_from_summary(projection)
    if coords is not None:
        from app.services.lakehouse.cube_schema import transform_from_coords

        derived = transform_from_coords(coords[0], coords[1])
        if derived is not None:
            return derived, crs, "extent"
    return [], crs, "center"


def _center_match_slices(
    y_centers: Sequence[float], x_centers: Sequence[float],
    bbox: Tuple[float, float, float, float],
) -> Tuple[slice, slice]:
    """降级：像元中心相交（与 labeled_selection 同语义）—— 回执披露
    ``bbox_match=center``（bbox 边缘像元可能缺席）。"""
    minx, miny, maxx, maxy = bbox
    y_pos = [i for i, v in enumerate(y_centers) if miny <= float(v) <= maxy]
    x_pos = [i for i, v in enumerate(x_centers) if minx <= float(v) <= maxx]
    if not y_pos or not x_pos:
        raise CubeWindowError(
            "bbox does not intersect the cube grid (center match)",
            code="CUBE_WINDOW_NO_INTERSECTION",
        )
    return slice(min(y_pos), max(y_pos) + 1), slice(min(x_pos), max(x_pos) + 1)


# ── 请求解析（time / variables / decimate 的 typed 校验）───────────────


def _resolve_time_slice(
    time_labels: Optional[Sequence[str]],
    time_index_range: Optional[Sequence[int]],
    axis_labels: Sequence[str],
) -> Optional[slice]:
    if time_labels is not None and time_index_range is not None:
        raise CubeWindowError(
            "time_labels and time_index_range are mutually exclusive",
            code="CUBE_WINDOW_BBOX_INVALID",
        )
    if time_labels is not None:
        if not 1 <= len(time_labels) <= MAX_TIME_LABELS:
            raise CubeWindowError(
                f"time_labels must hold 1..{MAX_TIME_LABELS} entries",
                code="CUBE_WINDOW_BBOX_INVALID",
            )
        index = {str(v): i for i, v in enumerate(axis_labels)}
        positions: List[int] = []
        for label in time_labels:
            key = str(label)
            if key not in index:
                raise CubeWindowError(
                    f"unknown time label {key[:64]!r} — labels must match "
                    "the cube time axis exactly (no nearest guessing)",
                    code="CUBE_WINDOW_TIME_LABEL_UNKNOWN",
                )
            positions.append(index[key])
        lo, hi = min(positions), max(positions)
        if len(positions) > 1 and len(positions) != hi - lo + 1:
            raise CubeWindowError(
                f"non-contiguous time selection spans {hi - lo + 1} positions "
                f"for {len(positions)} labels — split into contiguous windows",
                code="CUBE_WINDOW_BBOX_INVALID",
            )
        return slice(lo, hi + 1)
    if time_index_range is not None:
        if len(time_index_range) != 2:
            raise CubeWindowError(
                "time_index_range must be [start, stop]",
                code="CUBE_WINDOW_BBOX_INVALID",
            )
        start, stop = int(time_index_range[0]), int(time_index_range[1])
        if start < 0 or stop < start:
            raise CubeWindowError(
                "time_index_range must satisfy 0 <= start <= stop",
                code="CUBE_WINDOW_BBOX_INVALID",
            )
        return slice(start, stop)
    return None


def _resolve_decimate(
    decimate: Optional[Mapping[str, Any]],
    variable_dtypes: Mapping[str, str],
) -> Optional[Tuple[str, int]]:
    if decimate is None:
        return None
    if not isinstance(decimate, Mapping):
        raise CubeWindowError(
            "decimate must be an object {method, out_size}",
            code="CUBE_WINDOW_DECIMATE_INVALID",
        )
    method = str(decimate.get("method") or "").strip()
    if method not in ("nearest", "mean"):
        raise CubeWindowError(
            "decimate.method must be 'nearest' or 'mean' (declared, never silent)",
            code="CUBE_WINDOW_DECIMATE_INVALID",
        )
    raw_out = decimate.get("out_size")
    try:
        out_size = int(raw_out)  # type: ignore[arg-type]
    except (TypeError, ValueError) as e:
        raise CubeWindowError(
            f"decimate.out_size must be an integer: {e}",
            code="CUBE_WINDOW_DECIMATE_INVALID",
        ) from e
    if not MIN_DECIMATE_SIDE <= out_size <= MAX_DECIMATE_SIDE:
        raise CubeWindowError(
            f"decimate.out_size must be within [{MIN_DECIMATE_SIDE}, "
            f"{MAX_DECIMATE_SIDE}], got {out_size}",
            code="CUBE_WINDOW_DECIMATE_INVALID",
        )
    if method == "mean":
        integer_vars = sorted(
            str(name) for name, dt in variable_dtypes.items()
            if dt and np.dtype(dt).kind in "iub"
        )
        if integer_vars and not bool(decimate.get("assume_continuous")):
            raise CubeWindowError(
                "integer/categorical variables refuse mean decimation — pass "
                "decimate.assume_continuous=true only when values are "
                "physically continuous (never average category codes)",
                code="CUBE_WINDOW_DECIMATE_INVALID",
            )
    return method, out_size


def _decimate_grid(arr: np.ndarray, method: str, out_size: int) -> np.ndarray:
    """声明式降采样（内存内；IO 有界性由 max_cells 预算保证 —— zarr 无
    金字塔，降采样发生在已读窗口上，绝不动读取原语）。"""
    h, w = int(arr.shape[-2]), int(arr.shape[-1])
    if method == "nearest":
        sy = int(math.ceil(h / out_size))
        sx = int(math.ceil(w / out_size))
        return arr[..., ::sy, ::sx]
    # mean：nodata 感知块均值（非有限值跳过；全缺块 = NaN，绝不补 0）。
    work = np.asarray(arr, dtype="float64")
    work = np.where(np.isfinite(work), work, np.nan)
    ys = max(1, int(math.ceil(h / out_size)))
    xs = max(1, int(math.ceil(w / out_size)))
    pad_h = (-h) % ys
    pad_w = (-w) % xs
    if pad_h or pad_w:
        work = np.pad(
            work,
            ((0, 0),) * (work.ndim - 2) + ((0, int(pad_h)), (0, int(pad_w))),
            constant_values=np.nan,
        )
    th, tw = int(work.shape[-2]) // ys, int(work.shape[-1]) // xs
    blocks = work.reshape(work.shape[:-2] + (th, ys, tw, xs))
    axes = (-3, -1)
    with np.errstate(invalid="ignore"), warnings.catch_warnings():
        # 全缺块触发 numpy "Mean of empty slice" RuntimeWarning —— 语义
        # 即 NaN 输出（期望行为），抑制噪声（-W error 下不误伤）。
        warnings.simplefilter("ignore", RuntimeWarning)
        out = np.nanmean(blocks, axis=axes)
    return out


# ── store 元数据（元数据级；零 chunk 读）───────────────────────────────


def _cube_store_path(session_id: str, ref: str):
    from app.services.artifact_registry import (
        cube_ref_exists,
        cube_store_path,
        is_cube_ref,
    )

    if not is_cube_ref(ref):
        raise CubeWindowError(
            f"not a cube ref: {str(ref)[:64]!r}", code="CUBE_WINDOW_REF_MISSING",
        )
    path = cube_store_path(session_id, ref)
    if path is None or not cube_ref_exists(session_id, ref):
        raise CubeWindowError(
            f"cube not alive: {ref}", code="CUBE_WINDOW_REF_MISSING",
        )
    return path


def _open_projection(path):
    """store → (labeled 投影, group attrs, root)（V6 合成投影同样适用）。"""
    from app.services.lakehouse.cube_store import open_cube
    from app.services.lakehouse.xarray_adapter import labeled_projection_from_store

    root = open_cube(path)
    attrs = dict(root.attrs or {})
    projection = labeled_projection_from_store(path)
    return projection, attrs, root


def _axis_time_labels(attrs: Mapping[str, Any], root: Any) -> List[str]:
    if attrs.get("times"):
        return [str(t) for t in attrs.get("times")]
    if "time" in root:
        try:
            return [str(v) for v in np.asarray(root["time"]).tolist()]
        except Exception:  # noqa: BLE001 — 时间轴缺席 = 空表（诚实）
            return []
    return []


def _variable_units(
    name: str, attrs: Mapping[str, Any],
) -> Tuple[bool, Optional[str]]:
    units_map = attrs.get("units_per_variable")
    unit = None
    if isinstance(units_map, Mapping):
        unit = units_map.get(str(name))
    if unit is None:
        unit = attrs.get("units")
    return unit is not None, (str(unit) if unit is not None else None)


# ── describe（视口元数据面）───────────────────────────────────────────


def _describe_chunks(
    projection: Mapping[str, Any], attrs: Mapping[str, Any], root: Any,
) -> Optional[Dict[str, int]]:
    """chunk 布局投影：显式声明优先；缺席回退 zarr 数组元数据（零数据读）。"""
    declared = projection.get("chunks")
    dims = [str(d) for d in (projection.get("dims") or [])]
    if isinstance(declared, Mapping):
        return {str(k): int(v) for k, v in declared.items()}
    if isinstance(declared, (list, tuple)) and len(declared) == len(dims):
        return dict(zip(dims, (int(v) for v in declared)))
    # 回退：锚变量数组的 zarr chunk 元数据（元数据级；维度标记经既有
    # _array_dims 协议 —— v3 dimension_names / v2 _ARRAY_DIMENSIONS）。
    from app.services.lakehouse.cube_store import _array_dims

    if not attrs.get("labeled"):
        # V6：band 数组 (time,y,x) 无维度标记；band 轴不进 zarr 形状
        #（每 band 独立数组 —— band 维 chunk 恒 1）。投影 dims 是
        # time,band,y,x —— 注入需覆盖全部维度（plan_selection 硬契约）。
        bands = [str(b) for b in (attrs.get("bands") or [])]
        if bands:
            try:
                anchor = root[bands[0]]
                v6_chunks = getattr(anchor, "chunks", None)
                if v6_chunks and int(getattr(anchor, "ndim", 0)) == 3:
                    injected = {"time": int(v6_chunks[0]),
                                "y": int(v6_chunks[1]), "x": int(v6_chunks[2])}
                    return {**injected,
                            **{d: 1 for d in dims if d not in injected}}
            except Exception:  # noqa: BLE001 — 元数据缺席 = 诚实 None
                pass
    for name in root.array_keys():
        arr = root[name]
        adims = [str(d) for d in _array_dims(arr)]
        if adims and adims == dims:
            chunks = getattr(arr, "chunks", None)
            if chunks and len(chunks) == len(dims):
                return dict(zip(dims, (int(c) for c in chunks)))
        if not adims and len(dims) == 3:
            # V6 band 数组 (time,y,x) 无维度标记 —— 形状对齐即锚。
            if tuple(int(v) for v in arr.shape) == tuple(
                int(v) for v in (projection.get("shape") or ())
            )[-3:]:
                chunks = getattr(arr, "chunks", None)
                if chunks and len(chunks) == 3:
                    return dict(zip(dims[-3:], (int(c) for c in chunks)))
    return None



async def describe_cube_viewport(session_id: str, ref: str) -> Dict[str, Any]:
    """cube 活视口描述（元数据级零 chunk 读）：

    dims/shape/变量（dims/dtype/nodata/units 声明态）/时间轴/CRS/
    transform/分辨率/边界（cube CRS；WGS84 可换算时附）/chunk 布局/
    schema 版本。UI 据此做视口数学与变量/时相选择，不必再读全轴。
    """
    from app.services.artifact_registry import get_artifact

    path = _cube_store_path(session_id, ref)
    projection, attrs, root = await asyncio.to_thread(_open_projection, path)
    dims = [str(d) for d in (projection.get("dims") or [])]
    shape = [int(v) for v in (projection.get("shape") or [])]
    size_of = dict(zip(dims, shape))
    n_y, n_x = int(size_of.get("y", 0)), int(size_of.get("x", 0))
    transform, crs, bbox_match = _resolve_grid(projection, attrs)
    resolution: Optional[Dict[str, Any]] = None
    bounds_cube: Optional[List[float]] = None
    bounds_wgs84: Optional[List[float]] = None
    if transform:
        resolution = {
            "x": abs(transform[0]), "y": abs(transform[4]),
            "units": "cube CRS units",
        }
        bounds_cube = [
            float(transform[2]), float(transform[5] + transform[4] * n_y),
            float(transform[2] + transform[0] * n_x), float(transform[5]),
        ]
        if crs and str(crs).upper() not in ("EPSG:4326", "4326"):
            try:
                bounds_wgs84 = [
                    round(float(v), 7)
                    for v in _transform_bbox(tuple(bounds_cube), crs, "EPSG:4326")
                ]
            except CubeWindowError:
                bounds_wgs84 = None  # 换算失败 = 诚实缺席
    else:
        coords = _coords_from_summary(projection)
        if coords is not None and crs.upper() in ("EPSG:4326", "4326"):
            ys, xs = coords
            bounds_cube = [min(xs), min(ys), max(xs), max(ys)]

    variables: Dict[str, Any] = {}
    if not attrs.get("labeled"):
        for band in [str(b) for b in (attrs.get("bands") or [])]:
            try:
                dtype = str(root[band].dtype)
            except Exception:  # noqa: BLE001 — band 缺席 = 诚实空 dtype
                dtype = str(projection.get("dtype") or "")
            var_meta: Dict[str, Any] = {"dims": ["time", "y", "x"], "dtype": dtype}
            # V6 nodata 写在 band 数组 attrs（write_cube 契约），group 兜底
            band_attrs = {}
            try:
                band_attrs = dict(root[band].attrs or {})
            except Exception:  # noqa: BLE001
                band_attrs = {}
            nd = band_attrs.get("nodata", attrs.get("nodata"))
            if nd is not None:
                var_meta["nodata"] = float(nd)
            declared, unit = _variable_units(band, attrs)
            var_meta["units_declared"] = declared
            if declared:
                var_meta["units"] = unit
            variables[band] = var_meta
    else:
        for name, spec in (projection.get("variables") or {}).items():
            vd = spec.get("dims") if isinstance(spec, Mapping) else (spec or [])
            var_meta = {
                "dims": [str(d) for d in vd],
                "dtype": str(spec.get("dtype") if isinstance(spec, Mapping)
                             else (projection.get("dtype") or "")),
            }
            per_var_nodata = attrs.get("nodata_per_variable")
            nd = (per_var_nodata.get(str(name))
                  if isinstance(per_var_nodata, Mapping) else None)
            if nd is None and attrs.get("nodata") is not None:
                nd = attrs.get("nodata")
            if nd is not None:
                var_meta["nodata"] = float(nd)
            declared, unit = _variable_units(str(name), attrs)
            var_meta["units_declared"] = declared
            if declared:
                var_meta["units"] = unit
            variables[str(name)] = var_meta

    data_object_id = None
    try:
        record = await get_artifact(session_id, ref)
        metadata = (record.metadata if record is not None else {}) or {}
        data_object_id = metadata.get("data_object_id") or None
    except Exception:  # noqa: BLE001 — 台账缺席不阻塞 describe
        data_object_id = None

    return {
        "success": True,
        "ref": ref,
        "cube_schema_version": projection.get("cube_schema_version"),
        "labeled": bool(attrs.get("labeled")),
        "dims": dims,
        "shape": shape,
        "crs": crs or None,
        "transform": transform or None,
        "resolution": resolution,
        "bounds_cube_crs": bounds_cube,
        "bounds_wgs84": bounds_wgs84,
        "bbox_match": bbox_match,
        "chunks": _describe_chunks(projection, attrs, root),
        "variables": variables,
        "time_labels": _axis_time_labels(attrs, root) if "time" in dims else [],
        "data_object_id": data_object_id,
        "cache_policy": {
            "max_bytes": CUBE_WINDOW_CACHE_MAX_BYTES,
            "scope": "process-local, session-scoped keys, data identity only",
        },
    }


# ── open（视口窗口读 + 回执）──────────────────────────────────────────


async def open_cube_viewport(
    session_id: str,
    ref: str,
    *,
    bbox: Sequence[float],
    bbox_crs: str = "EPSG:4326",
    time_labels: Optional[Sequence[str]] = None,
    time_index_range: Optional[Sequence[int]] = None,
    variables: Optional[Sequence[str]] = None,
    decimate: Optional[Mapping[str, Any]] = None,
    max_cells: int = 8_000_000,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """活视口窗口读（async 门面；GDAL/zarr 同步核在线程池执行）。

    返回 receipt + ``data``（``{变量名: ndarray}`` —— 路由层负责 JSON
    化与 413 闸；缓存命中时数组从缓存层还原，IO 零触达）。
    """
    return await asyncio.to_thread(
        _open_viewport_sync,
        session_id, ref,
        bbox=bbox, bbox_crs=bbox_crs, time_labels=time_labels,
        time_index_range=time_index_range, variables=variables,
        decimate=decimate, max_cells=max_cells, use_cache=use_cache,
    )


def _open_viewport_sync(
    session_id: str,
    ref: str,
    *,
    bbox: Sequence[float],
    bbox_crs: str = "EPSG:4326",
    time_labels: Optional[Sequence[str]] = None,
    time_index_range: Optional[Sequence[int]] = None,
    variables: Optional[Sequence[str]] = None,
    decimate: Optional[Mapping[str, Any]] = None,
    max_cells: int = 8_000_000,
    use_cache: bool = True,
) -> Dict[str, Any]:
    from app.services.lakehouse.cube_service import CUBE_WINDOW_MAX_CELLS

    if not 1 <= int(max_cells) <= CUBE_WINDOW_MAX_CELLS:
        raise CubeWindowError(
            f"max_cells must be within [1, {CUBE_WINDOW_MAX_CELLS}]",
            code="CUBE_WINDOW_BBOX_INVALID",
        )
    minx, miny, maxx, maxy = _normalize_bbox(bbox)
    if str(bbox_crs).upper() in ("EPSG:4326", "4326"):
        _reject_antimeridian(minx, maxx)  # 4326：minx>maxx = 跨经线专属码
        _require_ordered_bbox(minx, miny, maxx, maxy)
    else:
        _require_ordered_bbox(minx, miny, maxx, maxy)

    path = _cube_store_path(session_id, ref)
    projection, attrs, root = _open_projection(path)
    dims = [str(d) for d in (projection.get("dims") or [])]
    shape = [int(v) for v in (projection.get("shape") or [])]
    size_of = dict(zip(dims, shape))
    n_y, n_x = int(size_of.get("y", 0)), int(size_of.get("x", 0))
    labeled = bool(attrs.get("labeled"))

    transform, crs, bbox_match = _resolve_grid(projection, attrs)
    if not crs:
        raise CubeWindowError(
            "cube attrs lack CRS — georeferenced viewport reads are refused",
            code="CUBE_WINDOW_CRS_UNKNOWN",
        )
    bbox_cube = (
        _transform_bbox((minx, miny, maxx, maxy), str(bbox_crs), str(crs))
        if str(bbox_crs).upper() != str(crs).upper()
        else (minx, miny, maxx, maxy)
    )

    # y/x 索引窗口
    if bbox_match == "extent" and transform:
        y_sl, x_sl = _extent_slices_from_transform(transform, n_y, n_x, bbox_cube)
    else:
        coords = _coords_from_summary(projection)
        if coords is None:
            raise CubeWindowError(
                "cube grid lacks invertible transform/coordinates — viewport "
                "bbox cannot be resolved (no guessing)",
                code="CUBE_WINDOW_CRS_UNKNOWN",
            )
        y_sl, x_sl = _center_match_slices(coords[0], coords[1], bbox_cube)

    # time 切片 + 钳制（无时间轴却传时相参数 = typed 拒绝，绝不静默忽略）
    if (time_labels or time_index_range) and "time" not in dims:
        raise CubeWindowError(
            "cube has no time axis — time_labels/time_index_range are "
            "invalid for this cube",
            code="CUBE_WINDOW_BBOX_INVALID",
        )
    slices: Dict[str, slice] = {"y": y_sl, "x": x_sl}
    if "time" in dims:
        t_sl = _resolve_time_slice(time_labels, time_index_range,
                                   _axis_time_labels(attrs, root))
        if t_sl is not None:
            slices["time"] = t_sl
    clamped = {
        d: slice(max(0, int(s.start)), min(int(s.stop), size_of.get(d, 0)))
        for d, s in slices.items()
    }
    if any(int(s.stop) - int(s.start) <= 0 for s in clamped.values()):
        raise CubeWindowError(
            "viewport does not intersect the cube grid",
            code="CUBE_WINDOW_NO_INTERSECTION",
        )
    # 索引越界钳制如实披露（请求回显保留原值 —— 两者并列可辨）。
    clamp_notes = [
        f"{d} index slice clamped to [{int(s.start)}, {int(s.stop)}) "
        f"of {int(size_of.get(d, 0))}"
        for d, s in clamped.items()
        if int(s.start) != int(slices[d].start)
        or int(s.stop) != int(slices[d].stop)
    ]

    # 变量请求（typed；V6 = band 名，labeled = 投影变量名）
    var_names = (
        [str(b) for b in (attrs.get("bands") or [])]
        if not labeled
        else list((projection.get("variables") or {}).keys())
    )
    wanted_vars: Optional[List[str]] = None
    if variables:
        wanted_vars = [str(v) for v in list(variables)[:MAX_VARIABLES]]
        unknown = sorted({v for v in wanted_vars if v not in var_names})
        if unknown:
            raise CubeWindowError(
                f"unknown variables {unknown} — cube declares {sorted(var_names)}",
                code="CUBE_WINDOW_VARIABLE_UNKNOWN",
            )
    if labeled:
        var_dtypes = {
            str(name): str(
                spec.get("dtype") if isinstance(spec, Mapping)
                else (projection.get("dtype") or "")
            )
            for name, spec in (projection.get("variables") or {}).items()
        }
    else:
        # V6：dtype 以 band 数组为准（投影变量键是匿名 "data"）。
        var_dtypes = {}
        for band in var_names:
            try:
                var_dtypes[str(band)] = str(root[str(band)].dtype)
            except Exception:  # noqa: BLE001 — band 缺席 = 诚实空 dtype
                var_dtypes[str(band)] = str(projection.get("dtype") or "")
    dec = _resolve_decimate(decimate, var_dtypes)

    # 预算预检（既有 chunk planner 权威；全变量计入 —— 保守有界）
    from app.services.lakehouse.cube_schema import CubeSchemaError
    from app.services.lakehouse.labeled_selection import plan_selection

    try:
        plan = plan_selection(
            # 回读投影缺 chunks 声明（store 写入器不回填）—— 注入 zarr
            # 元数据的真实 chunk 布局，触达块证据才有界可披露（-1 只允许
            # 出现在投影真实无 chunk 布局的降级形态）。
            projection={**projection,
                        "chunks": _describe_chunks(projection, attrs, root)},
            coordinates={},
            selection={"index_slices": {
                d: [int(s.start), int(s.stop)] for d, s in clamped.items()
            }},
            max_cells=max_cells,
        )
    except CubeSchemaError as e:
        raise CubeWindowError(
            f"viewport plan rejected: {e}",
            code=("CUBE_WINDOW_TOO_LARGE" if "budget" in str(e).lower()
                  else "CUBE_WINDOW_BBOX_INVALID"),
        ) from e

    # 缓存键（数据身份 only —— 表达零参与；含请求 bbox 原样以便回执复原）
    key_payload = {
        "scope": session_id, "ref": ref,
        "bbox_cube": [bbox_cube[0], bbox_cube[1], bbox_cube[2], bbox_cube[3]],
        "bbox_request": [minx, miny, maxx, maxy], "bbox_crs": str(bbox_crs),
        "slices": {d: [int(s.start), int(s.stop)] for d, s in clamped.items()},
        "variables": sorted(wanted_vars) if wanted_vars else None,
        "decimate": ({"method": dec[0], "out_size": dec[1]} if dec else None),
        "max_cells": int(max_cells),
    }
    key = f"{session_id}|{ref}|{_cache_key(key_payload)}"
    if use_cache:
        cached = _cache_get(key)
        if cached is not None:
            receipt = dict(cached["receipt"])
            receipt["cache"] = {"hit": True, "key": key}
            receipt["data"] = dict(cached["payload"])
            return receipt

    # 读取（复用既有入口 —— 零新读取原语；async 入口经专用 loop 桥接）
    payload: Dict[str, np.ndarray]
    sel_plan: Dict[str, Any] = {}
    try:
        if labeled:
            from app.services.lakehouse.cube_service import (
                read_session_labeled_window,
            )

            result = asyncio.run(read_session_labeled_window(
                session_id, ref,
                selection={"index_slices": {
                    d: [int(s.start), int(s.stop)] for d, s in clamped.items()
                }},
                max_cells=max_cells,
            ))
            payload = {
                k: np.asarray(v)
                for k, v in (result.get("variables") or {}).items()
            }
            sel_plan = result.get("selection_plan") or {}
        else:
            from app.services.lakehouse.cube_service import (
                read_session_cube_window,
            )

            t_slice = (clamped["time"] if "time" in clamped else None)
            result = asyncio.run(read_session_cube_window(
                session_id, ref, time=t_slice,
                y=slice(int(clamped["y"].start), int(clamped["y"].stop)),
                x=slice(int(clamped["x"].start), int(clamped["x"].stop)),
            ))
            payload = {
                k: np.asarray(v)
                for k, v in (result.get("bands") or {}).items()
            }
    except Exception as e:  # noqa: BLE001 — 既有 typed 错误归一本层词表
        _reraise_as_window_error(e)
    if wanted_vars:
        payload = {k: v for k, v in payload.items() if k in set(wanted_vars)}
    if not payload:
        raise CubeWindowError(
            "viewport read returned no variables",
            code="CUBE_WINDOW_NO_INTERSECTION",
        )

    # decimate（显式声明 —— 已读窗口上的内存降采样）
    decimated_info: Optional[Dict[str, Any]] = None
    if dec is not None:
        method, out_size = dec
        first = next(iter(payload.values()))
        src_h, src_w = int(first.shape[-2]), int(first.shape[-1])
        if src_h > out_size or src_w > out_size:
            payload = {
                k: _decimate_grid(v, method, out_size) for k, v in payload.items()
            }
            decimated_info = {
                "method": method, "out_size": out_size,
                "source_shape": [src_h, src_w],
            }

    # 回执网格（窗口局部 transform：原点平移到切片起点）
    out_y = int(clamped["y"].stop - clamped["y"].start)
    out_x = int(clamped["x"].stop - clamped["x"].start)
    window_transform: Optional[List[float]] = None
    if transform:
        window_transform = [
            transform[0], 0.0,
            transform[2] + transform[0] * int(clamped["x"].start),
            0.0, transform[4],
            transform[5] + transform[4] * int(clamped["y"].start),
        ]
    actual_bbox: Optional[List[float]] = None
    if window_transform:
        actual_bbox = [
            float(window_transform[2]),
            float(window_transform[5] + window_transform[4] * out_y),
            float(window_transform[2] + window_transform[0] * out_x),
            float(window_transform[5]),
        ]
    bbox_request_crs: Optional[List[float]] = None
    if actual_bbox and str(bbox_crs).upper() != str(crs).upper():
        try:
            bbox_request_crs = [
                round(float(v), 7)
                for v in _transform_bbox(tuple(actual_bbox), crs, str(bbox_crs))
            ]
        except CubeWindowError:
            bbox_request_crs = None

    sliced_times: List[str] = []
    if "time" in clamped:
        axis_time = _axis_time_labels(attrs, root)
        sliced_times = axis_time[int(clamped["time"].start):int(clamped["time"].stop)]

    variables_receipt: Dict[str, Any] = {}
    for name, arr in payload.items():
        meta: Dict[str, Any] = {
            "shape": [int(v) for v in arr.shape], "dtype": str(arr.dtype),
        }
        per_var_nodata = attrs.get("nodata_per_variable")
        nd = (per_var_nodata.get(str(name))
              if isinstance(per_var_nodata, Mapping) else None)
        if nd is None:
            # V6：nodata 写在 band 数组 attrs（write_cube 契约）—— 与
            # describe 同构回退（group attrs 兜底）。
            try:
                band_attrs = dict(root[str(name)].attrs or {})
                nd = band_attrs.get("nodata")
            except Exception:  # noqa: BLE001 — band 缺席 = 维持 None
                nd = None
        if nd is None and attrs.get("nodata") is not None:
            nd = attrs.get("nodata")
        if nd is not None:
            meta["nodata"] = float(nd)
        declared, unit = _variable_units(str(name), attrs)
        meta["units_declared"] = declared
        if declared:
            meta["units"] = unit
        variables_receipt[str(name)] = meta

    approx_bytes = int(sum(int(arr.nbytes) for arr in payload.values()))
    receipt_warnings: List[str] = list(clamp_notes)
    if wanted_vars and len(payload) != len(var_names):
        receipt_warnings.append("variable post-filter applied after a "
                                "full-scope budget read")
    if bbox_match == "center":
        receipt_warnings.append(
            "bbox matched by cell centers (grid not invertible to extents) — "
            "viewport edges may lack boundary cells"
        )

    receipt: Dict[str, Any] = {
        "success": True,
        "ref": ref,
        "cube_schema_version": projection.get("cube_schema_version"),
        "labeled": labeled,
        "request": {
            "bbox": [minx, miny, maxx, maxy],
            "bbox_crs": str(bbox_crs),
            "time_labels": [str(t) for t in time_labels] if time_labels else None,
            "time_index_range": ([int(time_index_range[0]), int(time_index_range[1])]
                                 if time_index_range else None),
            "variables": wanted_vars,
            "decimate": ({"method": dec[0], "out_size": dec[1]}
                         if dec else (dict(decimate) if decimate else None)),
            "max_cells": int(max_cells),
        },
        "grid": {
            "crs": crs,
            "bbox_cube_crs": ([round(float(v), 7) for v in actual_bbox]
                              if actual_bbox else None),
            "bbox_request_crs": bbox_request_crs,
            "bbox_match": bbox_match,
            "transform": window_transform,
            "shape": [int(v) for v in next(iter(payload.values())).shape],
            "source_shape": [out_y, out_x],
            "resolution": ({"x": abs(transform[0]), "y": abs(transform[4]),
                            "units": "cube CRS units"} if transform else None),
            "decimated": decimated_info,
            "times": sliced_times,
        },
        "variables": variables_receipt,
        "selection": {
            "cells": int(plan["cells"]),
            "cells_returned": int(sum(int(v.size) for v in payload.values())),
            # 触达块证据：读路径的 selection_plan 权威；其投影无 chunk
            # 布局时（-1 降级形态）回退到本模块注入的真实 chunk 计划。
            "touched_chunks": _positive_or(
                sel_plan.get("touched_chunks"), plan["plan"]["touched_chunks"]),
            "total_chunks": _positive_or(
                sel_plan.get("total_chunks"), plan["plan"]["total_chunks"]),
            "chunk_bytes": plan["plan"].get("touched_bytes"),
            "approx_bytes": approx_bytes,
        },
        "warnings": receipt_warnings,
        "cache": {"hit": False, "key": key},
    }
    if use_cache:
        _cache_put(key, approx_bytes, {
            "receipt": {k: v for k, v in receipt.items() if k != "cache"},
            "payload": dict(payload),
        })
    receipt["data"] = dict(payload)
    return receipt
