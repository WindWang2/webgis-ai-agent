"""P3 出版链地形晕渲窗口：预渲染 Horn 晕渲的地理对齐冻结栅格嵌入。

与 ``publication_window.render_publication_window``（G26 数值栅格）同构：
目标网格 = 出版画布窗口（EPSG:3857 仿射），部分相交只渲染交集，stat_key
冻结身份。差异面（诚实纪律）：

- **Horn 晕渲在 DEM 原生网格上计算**（``hillshade_array``，与
  ``raster_cartography_converter._render_hillshade_png`` 分析侧同组合：
  cell_size = DEM 高程单位水平像元间距，来自摄入 receipt 的
  ``ground_sample_distance_m``，绑定冻结期固化），**灰度 shade 场再重投影**
  到目标网格 —— 斜率保真优于「先重投影 DEM 再算坡度」（Web Mercator 网格
  不承载米制 cell_size 语义）。
- DEM 数据面纪律沿 ``render_terrarium_tile``：非单波段
  ``TERRAIN_REQUIRES_SINGLE_BAND``、无 CRS ``TERRAIN_REQUIRES_CRS``
  （硬拒，不沿用可视化路径的「假定 3857」—— 地形放错位置是证据完整性
  问题）。
- nodata/NaN 像元 → shade NaN → 透明（alpha 0），绝不编码为 0 灰度
  （与 terrarium 编码 fail-closed 同源）。
"""
from __future__ import annotations

import hashlib
import io
import logging
import threading
from typing import Sequence, Tuple

import numpy as np

from app.schemas.raster_spec import (
    RasterExpressionError,
)
from app.services.raster_authoring.publication_window import (
    MAX_DECODE_PIXELS,
    MAX_PUBLICATION_WINDOW_SIDE,
    WindowRenderResult,
)

logger = logging.getLogger(__name__)

#: 晕渲窗口缓存（键含 cell_size/azimuth/altitude —— 表达参数进键）。
_HILLSHADE_CACHE: dict[str, WindowRenderResult] = {}
_HILLSHADE_CACHE_LOCK = threading.Lock()
_HILLSHADE_CACHE_MAX = 8


def _hillshade_cache_key(path: str, stat_key: Tuple[int, int],
                         view_bounds: Sequence[float], out_w: int, out_h: int,
                         cell_size: float, azimuth: float, altitude: float,
                         max_side: int, decode_budget_px: int) -> str:
    raw = "|".join([
        path, str(stat_key[0]), str(stat_key[1]),
        ",".join(f"{float(v):.7f}" for v in view_bounds),
        str(int(out_w)), str(int(out_h)),
        f"{float(cell_size):.6f}", f"{float(azimuth):.3f}", f"{float(altitude):.3f}",
        str(int(max_side)), str(int(decode_budget_px)),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def invalidate_publication_hillshade_cache() -> int:
    """失效全部晕渲窗口缓存（测试隔离/低内存止损用；G26 同款助手）。"""
    with _HILLSHADE_CACHE_LOCK:
        dropped = len(_HILLSHADE_CACHE)
        _HILLSHADE_CACHE.clear()
        return dropped


def render_hillshade_publication_window(
    path: str,
    stat_key: Tuple[int, int],
    view_bounds_wsen: Sequence[float],
    out_w: int,
    out_h: int,
    *,
    cell_size: float,
    azimuth: float = 315.0,
    altitude: float = 45.0,
    max_side: int = MAX_PUBLICATION_WINDOW_SIDE,
    decode_budget_px: int = MAX_DECODE_PIXELS,
) -> WindowRenderResult:
    """DEM 文件 → 帧范围对应的 Horn 晕渲灰度 PNG（地理对齐；见模块 docstring）。

    ``cell_size`` 必填（米制水平像元间距；绑定冻结期从 receipt 固化），
    缺失/非正 = typed 拒绝 —— WGS84 度不能猜成米（``_hillshade_cell_size``
    分析侧同纪律：瞎猜 1 m/px 会静默夸张坡度）。
    """
    import os

    try:
        stat = os.stat(path)
    except OSError as exc:
        raise RasterExpressionError(
            "SOURCE_UNAVAILABLE", "frozen DEM file is no longer readable",
            status_code=404,
        ) from exc
    if (stat.st_mtime_ns, stat.st_size) != (int(stat_key[0]), int(stat_key[1])):
        raise RasterExpressionError(
            "STALE_BINDING",
            "the DEM file changed after the export snapshot was frozen",
            status_code=409,
            correction_hint="Re-freeze the export from the current data revision.",
        )
    if isinstance(cell_size, bool) or not np.isfinite(float(cell_size)) \
            or float(cell_size) <= 0:
        raise RasterExpressionError(
            "HILLSHADE_CELL_SIZE_REQUIRED",
            "hillshade publication window requires a positive metric cell_size",
        )
    try:
        view = [float(v) for v in view_bounds_wsen]
    except (TypeError, ValueError) as exc:
        raise RasterExpressionError(
            "RENDER_FAILED", "invalid publication view bounds for hillshade window",
        ) from exc
    if len(view) != 4 or not all(np.isfinite(view)) or view[0] >= view[2] \
            or view[1] >= view[3]:
        raise RasterExpressionError(
            "RENDER_FAILED", "invalid publication view bounds for hillshade window",
        )

    key = _hillshade_cache_key(
        path, (stat.st_mtime_ns, stat.st_size), view, out_w, out_h,
        float(cell_size), float(azimuth), float(altitude), int(max_side),
        int(decode_budget_px))
    with _HILLSHADE_CACHE_LOCK:
        hit = _HILLSHADE_CACHE.get(key)
    if hit is not None:
        return hit

    notes: list[str] = []
    out_w = max(1, int(out_w))
    out_h = max(1, int(out_h))
    scale = min(1.0, max_side / float(max(out_w, out_h)))
    eff_w = max(1, int(round(out_w * scale)))
    eff_h = max(1, int(round(out_h * scale)))
    truncated = scale < 1.0

    try:
        result = _render_hillshade_window(
            path, view, eff_w, eff_h, float(cell_size),
            float(azimuth), float(altitude), truncated, notes, decode_budget_px,
            max_side)
    except RasterExpressionError:
        raise
    except Exception as exc:  # noqa: BLE001 - 渲染失败不缓存、不伪装
        logger.warning("[p3-hillshade] window render failed for %s: %s", path, exc)
        raise RasterExpressionError(
            "RENDER_FAILED", "publication hillshade window could not be rendered",
            status_code=502,
        ) from exc

    with _HILLSHADE_CACHE_LOCK:
        if len(_HILLSHADE_CACHE) >= _HILLSHADE_CACHE_MAX:
            _HILLSHADE_CACHE.clear()
        _HILLSHADE_CACHE[key] = result
    return result


def _render_hillshade_window(
    path: str,
    view: list[float],
    out_w: int,
    out_h: int,
    cell_size: float,
    azimuth: float,
    altitude: float,
    truncated: bool,
    notes: list[str],
    decode_budget_px: int,
    max_side: int,
) -> WindowRenderResult:
    import rasterio
    from rasterio.enums import Resampling
    from rasterio import warp as rio_warp
    from rasterio.windows import Window, from_bounds

    from app.lib.cartography.raster_render import hillshade_array
    from app.lib.geo_raster.env import open_raster, rasterio_env

    with rasterio_env(), open_raster(path) as src:
        # 地形数据面 fail-closed（render_terrarium_tile 同语义）：晕渲是
        # 证据产物，无 CRS / 多波段一律拒绝，绝不猜投影、绝不猜高程波段。
        if src.crs is None:
            raise RasterExpressionError(
                "TERRAIN_REQUIRES_CRS",
                "DEM source has no CRS; hillshade publication embedding refuses "
                "to guess a projection",
            )
        src_crs = str(src.crs)
        if src.count != 1:
            raise RasterExpressionError(
                "TERRAIN_REQUIRES_SINGLE_BAND",
                f"DEM source has {src.count} bands; hillshade requires a "
                "single-band elevation grid",
            )

        # 窗口数学与 _render_window 同构（视图 4326 → 3857 包络 → 源窗口 ∩
        # 源栅格；旋转 affine 走角点包络）。
        view_3857 = rio_warp.transform_bounds(
            "EPSG:4326", "EPSG:3857", view[0], view[1], view[2], view[3])
        win_src_bounds = rio_warp.transform_bounds("EPSG:3857", src_crs, *view_3857)

        rotated = bool(getattr(src.transform, "b", 0.0)) or \
            bool(getattr(src.transform, "d", 0.0))
        if rotated:
            notes.append("rotated_affine_envelope")
            corners = [
                src.transform * (0, 0), src.transform * (src.width, 0),
                src.transform * (src.width, src.height),
                src.transform * (0, src.height),
            ]
            xs = [c[0] for c in corners]
            ys = [c[1] for c in corners]
            win_src_bounds = (min(xs), min(ys), max(xs), max(ys))

        win_raw = from_bounds(*win_src_bounds, transform=src.transform)
        try:
            _rounded = Window(
                col_off=round(win_raw.col_off), row_off=round(win_raw.row_off),
                width=max(1, round(win_raw.width)),
                height=max(1, round(win_raw.height)))
            win = _rounded.intersection(Window(0, 0, src.width, src.height))
        except rasterio.errors.WindowError:
            return _transparent_hillshade_result(("no_overlap_with_view",))
        if win.width <= 0 or win.height <= 0:
            return _transparent_hillshade_result(("no_overlap_with_view",))

        eps = 0.5
        is_partial = (
            win_raw.col_off < -eps or win_raw.row_off < -eps
            or win_raw.col_off + win_raw.width > src.width + eps
            or win_raw.row_off + win_raw.height > src.height + eps
        )
        overlap = "partial" if (is_partial or rotated) else "full"

        # 解码降采样（有界；分析侧预渲染同样运行在有限网格上）。有效
        # cell_size 随降采样放大 —— 坡度语义在**实际被晕渲的网格**上成立。
        win_bounds = rasterio.windows.bounds(win, src.transform)
        dec_scale = min(
            1.0,
            (decode_budget_px ** 0.5) / float(max(win.width, win.height)),
            max_side / float(max(win.width, win.height)),
        )
        dec_w = max(3, int(round(win.width * dec_scale)))
        dec_h = max(3, int(round(win.height * dec_scale)))
        dem = src.read(indexes=1, window=win, out_shape=(dec_h, dec_w),
                       resampling=Resampling.average, masked=True)
        # masked 读 + 填充 NaN：nodata/掩膜像元不进入 average 聚合
        #（哨兵值混入会污染边缘坡度）；无效 → NaN → 晕渲输出 NaN → 透明。
        dem = np.asarray(np.ma.filled(dem, np.nan), dtype=float)
        from rasterio.transform import Affine as _Affine

        win_transform = src.window_transform(win) * _Affine.scale(
            win.width / dec_w, win.height / dec_h)
        nodata_val = src.nodata
        valid_src = np.isfinite(dem)
        if nodata_val is not None and not np.isnan(float(nodata_val)):
            tol = max(1e-3, abs(float(nodata_val)) * 1e-6)
            valid_src &= np.abs(dem - float(nodata_val)) > tol
        if not valid_src.any():
            return _transparent_hillshade_result(("all_nodata_or_no_overlap_in_view",))
        dem = np.where(valid_src, dem, np.nan)

        # Horn 晕渲在（降采样后的）原生网格上计算；cell_size 随降采样
        # 同步放大（x/y 近各向同性时取 x 间距；显著各向异性如实披露）。
        eff_cell = float(cell_size) * (win.width / dec_w)
        cell_y = float(cell_size) * (win.height / dec_h)
        if abs(cell_y - eff_cell) > 0.25 * max(eff_cell, 1e-9):
            notes.append("anisotropic_cell_size")
        shade = hillshade_array(dem, cell_size=eff_cell,
                                azimuth=azimuth, altitude=altitude)
        notes.append("horn_native_grid")

        # 目标网格 = 交集窗口的 3857 包络 @ (out_w, out_h)；灰度 shade 场
        # 重投影（斜率已在原生网格算好 —— 重投影只搬运强度场）。
        dst_bounds_3857 = rio_warp.transform_bounds(src_crs, "EPSG:3857", *win_bounds)
        dst_transform = rasterio.transform.from_bounds(*dst_bounds_3857, out_w, out_h)
        shade_dst = np.full((out_h, out_w), np.nan, dtype=float)
        rio_warp.reproject(
            source=shade, destination=shade_dst,
            src_transform=win_transform, src_crs=src_crs,
            dst_transform=dst_transform, dst_crs="EPSG:3857",
            resampling=Resampling.bilinear,
            src_nodata=np.nan, dst_nodata=np.nan,
        )
        # Coverage mask：源真实覆盖（部分相交/旋转包络的空角透明）。
        if is_partial or rotated:
            win_mask = np.ones((dec_h, dec_w), dtype=np.uint8) * 255
            coverage = np.zeros((out_h, out_w), dtype=np.uint8)
            rio_warp.reproject(
                source=win_mask, destination=coverage,
                src_transform=win_transform, src_crs=src_crs,
                dst_transform=dst_transform, dst_crs="EPSG:3857",
                resampling=Resampling.nearest, src_nodata=0, dst_nodata=0,
            )
            valid_dst = (coverage > 0) & np.isfinite(shade_dst)
        else:
            valid_dst = np.isfinite(shade_dst)

    all_nodata = not bool(valid_dst.any())
    if all_nodata:
        notes.append("all_nodata_or_no_overlap_in_view")
        return _transparent_hillshade_result(tuple(notes))

    gray = np.clip(np.nan_to_num(shade_dst, nan=0.0), 0.0, 255.0).astype(np.uint8)
    alpha = np.where(valid_dst, 255, 0).astype(np.uint8)
    rgb = np.dstack([gray, gray, gray])
    rgba = np.dstack([rgb, alpha])

    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, format="PNG", compress_level=6)

    try:
        bounds_wsen = rio_warp.transform_bounds(
            "EPSG:3857", "EPSG:4326", *dst_bounds_3857)
    except Exception:  # noqa: BLE001 - 3857→4326 数值稳健
        bounds_wsen = (dst_bounds_3857[0], dst_bounds_3857[1],
                       dst_bounds_3857[2], dst_bounds_3857[3])
        notes.append("bounds_fallback_3857")
    if truncated:
        notes.append("resolution_capped_no_extra_remote_sensing_detail")
    return WindowRenderResult(
        png_bytes=buf.getvalue(),
        bounds_wsen=tuple(float(v) for v in bounds_wsen),
        bounds_3857=tuple(float(v) for v in dst_bounds_3857),
        width=out_w, height=out_h,
        overlap=overlap,
        all_nodata=False,
        truncated=truncated,
        grid="hillshade-window",
        notes=tuple(notes),
    )


def _transparent_hillshade_result(notes: Tuple[str, ...]) -> WindowRenderResult:
    """完全不相交/全 nodata → 透明 1×1 + overlap=none（复用 G26 形状）。"""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGBA", (1, 1), (0, 0, 0, 0)).save(buf, format="PNG")
    return WindowRenderResult(
        png_bytes=buf.getvalue(), bounds_wsen=(0.0, 0.0, 0.0, 0.0),
        bounds_3857=(0.0, 0.0, 0.0, 0.0), width=1, height=1,
        overlap="none", all_nodata=True, grid="hillshade-window", notes=notes,
    )


__all__ = [
    "render_hillshade_publication_window",
    "invalidate_publication_hillshade_cache",
]
