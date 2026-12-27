"""STAC Client 异步数据拉取与 COG 栅格 IO 原语

包装 pystac_client 与 rasterio_env()，负责从 STAC Catalog
搜索 Sentinel-2 / Landsat 影像并读取对应波段阵列。
"""
import asyncio
import logging
import os
import time
import weakref
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple, Union

if TYPE_CHECKING:
    from pystac_client import Client
import numpy as np

logger = logging.getLogger(__name__)

_STAC_CATALOG_URL = "https://earth-search.aws.element84.com/v1"

#: STAC 目录检索的 HTTP 超界（秒；env 可调）。此前 ``Client.open`` +
#: ``catalog.search`` + ``list(search.items())`` 全程无超时 —— 与栅格读取
#: 的 ``GDAL_HTTP_TIMEOUT=5``（``app/lib/geo_raster/env.py``）硬化形成明显
#: 缺口；catalog 又被 ``lru_cache(maxsize=1)`` 缓存，一次挂死会毒化整个
#: 进程（review #1744-6）。pystac-client 的 ``Client.open(timeout=...)`` 会
#: 把上界传播到该 client 的 ``StacApiIO`` 会话 —— 后续 search / items 的
#: 每个请求都带超时；打开失败（APIError）不被 lru_cache 缓存，下轮可重试。
_STAC_HTTP_TIMEOUT_S = max(1.0, float(os.environ.get("WEBGIS_STAC_HTTP_TIMEOUT_S", "30") or 30))


def _catalog_url() -> str:
    """STAC API 基地址：settings.STAC_API_URL 可配置（Wave 8/9），
    缺省回退 earth-search 默认目录（此前硬编码在此）。"""
    try:
        from app.core.config import settings

        return getattr(settings, "STAC_API_URL", None) or _STAC_CATALOG_URL
    except Exception:  # noqa: BLE001 — 配置缺席按保守默认
        return _STAC_CATALOG_URL


def stac_asset_https_href(href: str) -> str:
    """公开 STAC 资产的 ``s3://bucket/key`` → 匿名虚拟托管 HTTPS。

    Element84 Earth Search 等公开目录以原生 ``s3://`` 发布资产；而本系统
    按设计阻断 GDAL 原生云 scheme（机房凭证链不过连接级 SSRF 校验）。
    重写为 ``https://bucket.s3.amazonaws.com/key`` 后，每一次连接都经统一
    SSRF 门禁（私网/元数据 fail-closed 不变），匿名公开桶可直接读取，
    私有桶 403 是诚实错误。非 s3 href 原样穿透。
    """
    if not isinstance(href, str) or not href.lower().startswith("s3://"):
        return href
    rest = href[5:]
    bucket, _, key = rest.partition("/")
    if not bucket or not key:
        return href
    return f"https://{bucket}.s3.amazonaws.com/{key}"


def _validate_asset_href(href: str) -> str:
    """SSRF 门禁：STAC asset href 在打开/下载前必须通过统一校验。

    复用 geo_raster 门禁入口（内部委托 data_fabric.security.validate_url，
    绝不另写 SSRF 判定）：私网/回环/云元数据 IP 一律拒绝，本地路径与非
    http(s) scheme 原样放行。失败抛 ``DataFabricSecurityError``
    （ValueError 子类）。模块级函数，测试可 monkeypatch 注入。"""
    from app.lib.geo_raster.env import validate_remote_href

    return validate_remote_href(stac_asset_https_href(href))

# DEM elevation sentinels used by spectral_engine.compute_terrain's nodata
# mask; legitimate elevations never reach this depth (Dead Sea shore ≈ −430 m).
DEM_SENTINEL_NODATA = -9999.0


def _mean_cos_latitude(south: float, north: float) -> float:
    """F281：纬度区间上 cos(lat) 的积分平均。

    单点中心纬度只在窄纬度带近似正确；大纬度跨度窗口（如 30°–70°）用
    中心纬度会把东西向像元尺寸系统性高估，导致派生坡度偏差数度。对纬度
    取平均 cos 是该区间经度地面尺寸的更好单一标量近似。
    """
    south = max(-90.0, min(90.0, float(south)))
    north = max(-90.0, min(90.0, float(north)))
    if north < south:
        south, north = north, south
    if north - south > 1e-9:
        rad_s = np.radians(south)
        rad_n = np.radians(north)
        mean_cos = (np.sin(rad_n) - np.sin(rad_s)) / (rad_n - rad_s)
    else:
        mean_cos = np.cos(np.radians((south + north) / 2.0))
    return max(1e-6, abs(float(mean_cos)))


def _asset_scale_offset(item: Any, asset: Any) -> Tuple[float, float]:
    """Physical-unit linear transform ``value = DN * scale + offset`` (review R1).

    Prefers the STAC ``raster:bands`` extension on the asset. Earth Search
    Sentinel-2 L2A (processing baseline ≥ 04.00, i.e. all scenes since
    2022-01-25) declares ``scale=0.0001, offset=-0.1`` — the additive offset
    (BOA_ADD_OFFSET = −1000 DN) does NOT cancel in ratio indices
    ((N−R)/(N+R) on DN equals (n−r)/(n+r+0.2) on reflectance). When the
    extension is missing but the item says baseline ≥ 04.00, apply the
    −1000 DN offset (staying in DN units). Returns ``(1.0, 0.0)`` (identity)
    when nothing is declared.
    """
    extra = getattr(asset, "extra_fields", None) or {}
    rb = extra.get("raster:bands") if hasattr(extra, "get") else None
    if isinstance(rb, list) and rb and isinstance(rb[0], dict):
        try:
            scale = rb[0].get("scale")
            offset = rb[0].get("offset")
            return (
                1.0 if scale is None else float(scale),
                0.0 if offset is None else float(offset),
            )
        except (TypeError, ValueError):
            logger.debug("[stac] malformed raster:bands scale/offset; falling back", exc_info=True)
    props = getattr(item, "properties", None) or {}
    baseline = props.get("s2:processing_baseline") if hasattr(props, "get") else None
    if baseline is not None:
        try:
            if float(str(baseline)) >= 4.0:
                return 1.0, -1000.0
        except ValueError:
            logger.debug("[stac] unparseable s2:processing_baseline %r", baseline)
    return 1.0, 0.0


def _apply_scale_offset(
    data: np.ndarray, nodata: Optional[float], scale: float, offset: float
) -> np.ndarray:
    """Mask declared nodata to NaN *before* the offset (otherwise nodata 0
    becomes a valid −0.1 reflectance), then apply ``DN*scale+offset``."""
    if scale == 1.0 and offset == 0.0:
        return data
    out = data.astype(float, copy=True)
    if nodata is not None and not (isinstance(nodata, float) and np.isnan(nodata)):
        out[out == nodata] = np.nan
    return out * scale + offset


def _align_to_reference(ds: Any, ref_ds: Any, ref_bounds: Any, own_win: Any) -> Any:
    """Window on ``ds``'s grid covering exactly the reference window bounds.

    Review R2: each band used to snap its own window outward on its own grid
    (10 m vs 20 m), so after resampling to the reference shape a coarse band
    could be shifted/scaled by up to half a coarse pixel. Rasterio reads
    fractional windows (GDAL resampled RasterIO), so the reference footprint
    is used without re-snapping. Falls back to ``own_win`` when CRS differ
    or the reference footprint is not fully inside ``ds``.
    """
    from rasterio.windows import from_bounds

    try:
        if ds.crs != ref_ds.crs:
            return own_win
        win = from_bounds(*ref_bounds, transform=ds.transform)
    except Exception:  # noqa: BLE001 — 对齐失败退回原窗口（行为不变）
        return own_win
    eps = 1e-6
    if (win.col_off < -eps or win.row_off < -eps
            or win.col_off + win.width > ds.width + eps
            or win.row_off + win.height > ds.height + eps
            or win.width <= 0 or win.height <= 0):
        return own_win
    # 浮点噪声（亚 1e-6 像素）吸附到整数，避免对已对齐的同网格波段引入
    # 无谓的重采样插值。
    from rasterio.windows import Window

    vals = [win.col_off, win.row_off, win.width, win.height]
    snapped = [round(v) if abs(v - round(v)) < eps else v for v in vals]
    return Window(*snapped)


def _nan_block_mean(src: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    """Average-resample ``src`` to (out_h, out_w), excluding NaN pixels (#1002).

    Pure-numpy stand-in for GDAL's nodata-aware ``average`` resampling on
    datasets that declare no nodata: each destination pixel is the mean of its
    source block's valid (non-NaN) pixels. Blocks are contiguous index ranges
    (sizes differ by at most 1 when the ratio is not integer, so every source
    row/column is used); blocks with no valid pixel stay NaN for the
    downstream mask.
    """
    h, w = src.shape
    out_h = min(out_h, h)
    out_w = min(out_w, w)
    row_starts = np.arange(out_h) * h // out_h
    col_starts = np.arange(out_w) * w // out_w
    valid = np.isfinite(src)
    filled = np.where(valid, src, 0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        sums = np.add.reduceat(
            np.add.reduceat(filled, row_starts, axis=0), col_starts, axis=1)
        counts = np.add.reduceat(
            np.add.reduceat(valid.astype(np.int64), row_starts, axis=0),
            col_starts, axis=1,
        )
        return sums / counts


# Wave 6（audit 05 §2 整读隐患 #2）：DEM 哨兵掩膜路径的原生分辨率窗口读
# 上限（单条 strip 的原生像元字节预算，float64 记账）。大 AOI × 30 m DEM
# 的整窗原生读不再被允许 —— 分条流式处理，峰值 O(strip)。
DEM_SENTINEL_STRIP_BYTES = 64 * 1024 * 1024


def _read_sentinel_masked_decimated(
    ds,
    win,
    out_h: int,
    out_w: int,
    *,
    sentinel: float = DEM_SENTINEL_NODATA,
    strip_bytes: int = DEM_SENTINEL_STRIP_BYTES,
) -> np.ndarray:
    """#1002/#578 语义（降采样**前**剔除哨兵）+ 有界原生读。

    旧实现 ``ds.read(1, window=win)`` 一次性物化整个原生分辨率窗口再
    ``_nan_block_mean`` —— 大 AOI 下无字节护栏（同函数其余两个分支都在
    read 内 out_shape 降采样，但哨兵必须先掩膜，不能照搬 out_shape：
    GDAL average 不感知未声明的 -9999，会平均出"看似合法"的中间值）。
    本实现按行分条（每条 ≤ ``strip_bytes``）流式读取，逐条掩膜后用与
    ``_nan_block_mean`` 完全相同的全局块划分公式累加 sums/counts ——
    结果与旧实现逐位一致（strip 边界即块边界，块绝不跨条）。
    """
    from rasterio.windows import Window

    H, W = int(win.height), int(win.width)
    out_h = max(1, min(int(out_h), H))
    out_w = max(1, min(int(out_w), W))
    row_starts = (np.arange(out_h) * H) // out_h
    row_ends = np.append(row_starts[1:], H)
    col_starts = (np.arange(out_w) * W) // out_w
    # 每条 strip 的原生行数下限 = 一个输出块（否则退化成逐行读）。
    min_block_rows = max(1, H // out_h)
    rows_per_strip = max(min_block_rows, int(strip_bytes // max(1, W * 16)))
    sums = np.zeros((out_h, out_w), dtype=np.float64)
    counts = np.zeros((out_h, out_w), dtype=np.int64)
    j = 0
    while j < out_h:
        j1 = min(out_h, j + rows_per_strip)
        r0 = int(row_starts[j])
        r1 = int(row_ends[j1 - 1])
        strip_win = Window(
            float(win.col_off), float(win.row_off) + r0, float(win.width), r1 - r0
        )
        strip = ds.read(1, window=strip_win).astype(float)
        strip[strip <= sentinel] = np.nan
        valid = np.isfinite(strip)
        filled = np.where(valid, strip, 0.0)
        local_starts = row_starts[j:j1] - r0
        with np.errstate(invalid="ignore", divide="ignore"):
            sums[j:j1] = np.add.reduceat(
                np.add.reduceat(filled, local_starts, axis=0), col_starts, axis=1)
            counts[j:j1] = np.add.reduceat(
                np.add.reduceat(valid.astype(np.int64), local_starts, axis=0),
                col_starts, axis=1,
            )
        j = j1
    with np.errstate(invalid="ignore", divide="ignore"):
        return sums / counts




@lru_cache(maxsize=1)
def _catalog_for_url(url: str, ttl_bucket: int) -> "Client":
    """URL-keyed one-minute cache; never retains a primitive instance."""
    import pystac_client
    from pystac_client.stac_api_io import StacApiIO

    from app.services.data_fabric.security import make_safe_session

    # Catalog discovery, search links, pagination and redirects all reuse
    # this IO session, so each actual destination passes the same egress,
    # SSRF and connection-local DNS policy as other data sources.
    stac_io = StacApiIO(timeout=_STAC_HTTP_TIMEOUT_S, max_retries=None)
    stac_io.session.close()
    stac_io.session = make_safe_session()
    # review #1744-6：timeout 覆盖 open 本身与该 client 的所有后续
    # 请求（search / items 走同一 StacApiIO 会话；pystac-client ≥0.8
    # 支持该形参，见 requirements 下限）。挂死从此有界。
    try:
        catalog = pystac_client.Client.open(
            url, timeout=_STAC_HTTP_TIMEOUT_S, stac_io=stac_io,
        )
        weakref.finalize(catalog, stac_io.session.close)
        return catalog
    except BaseException:
        stac_io.session.close()
        raise



class StacClientPrimitive:
    """STAC 检索与波段读取服务"""

    def _get_catalog(self) -> "Client":
        return _catalog_for_url(_catalog_url(), int(time.monotonic() // 60))

    async def open_catalog(self) -> "Client":
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self._get_catalog)

    async def fetch_stac_items_and_bands(
        self,
        collection: str,
        bbox: List[float],
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        max_items: int = 1,
        bands_needed: Optional[Union[Dict[str, str], List[str]]] = None,
        ds_factor: int = 4,
        empty_error_msg: str = "No data found",
        mask_sentinel_nodata: bool = False,
    ) -> Dict[str, Any]:
        """从 STAC Catalog 检索 item 并按需要读取波段 NumPy 数组

        读取波段时按 bbox ∩ 影像足迹做窗口化读取 (crop)，返回结果附带
        "bounds": 实际读取窗口的 WGS84 范围 [w, s, e, n] (非请求 bbox，
        统计与栅格叠加配准到真实数据 footprint)。

        mask_sentinel_nodata: 未声明 nodata 的数据集 (如部分 DEM) 在降采样前
        先做 <=DEM_SENTINEL_NODATA→NaN 掩膜再 average 重采样 (#1002)。仅
        DEM/单波段高程路径应开启 —— 反射率波段不存在该哨兵约定。"""
        try:
            catalog = await self.open_catalog()
            datetime_param = f"{date_from}/{date_to}" if date_from and date_to else None

            def _cloud_cover(item) -> float:
                props = getattr(item, "properties", None) or {}
                cc = props.get("eo:cloud_cover") if hasattr(props, "get") else None
                try:
                    return float(cc) if cc is not None else float("inf")
                except (TypeError, ValueError):
                    return float("inf")

            def _do_search():
                from pystac_client.exceptions import APIError

                # #618-18: ask the catalog for the least-cloudy scene; fall
                # back to a local sort when the client rejects sortby.
                kwargs: Dict[str, Any] = {
                    "collections": [collection],
                    "bbox": bbox,
                    "datetime": datetime_param,
                    "max_items": max_items,
                    "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}],
                }
                try:
                    search = catalog.search(**kwargs)
                except TypeError:
                    kwargs.pop("sortby", None)
                    search = catalog.search(**kwargs)
                try:
                    found = list(search.items())
                except APIError:
                    # Open-6 r1 证据：服务端（OpenSearch 索引）对无
                    # eo:cloud_cover 字段映射的集合（DEM 全家）在迭代时才
                    # 返回 400 —— TypeError 回退只覆盖客户端拒绝。摘掉
                    # sortby 重试；本地 _cloud_cover 排序本就把缺失字段
                    # 兜底为 inf，语义不损。第二次失败原样上抛（诚实错误）。
                    if "sortby" not in kwargs:
                        raise
                    kwargs.pop("sortby", None)
                    found = list(catalog.search(**kwargs).items())
                found.sort(key=_cloud_cover)
                return found

            items = await asyncio.to_thread(_do_search)
            if not items:
                return {"error": empty_error_msg, "items": []}

            cc = _cloud_cover(items[0])
            result: Dict[str, Any] = {
                "items": items,
                "first_item": items[0],
                "bands": {},
                "cloud_cover": None if cc == float("inf") else cc,
            }

            if bands_needed:
                item = items[0]

                if isinstance(bands_needed, list):
                    band_mapping = {b: b for b in bands_needed}
                else:
                    band_mapping = bands_needed

                def _read_bands():
                    import math
                    from rasterio.crs import CRS
                    from rasterio.enums import Resampling
                    from rasterio.warp import transform_bounds
                    from rasterio.windows import Window, from_bounds
                    from app.lib.geo_analysis.raster_math import rasterio_env

                    bands_dict: Dict[str, np.ndarray] = {}
                    cell_size_m = None
                    cell_size_x_m = None
                    data_bounds = None  # 实际读取窗口的地理范围 [w,s,e,n] (WGS84)
                    first_crs = None

                    def _crop_window(ds):
                        """请求 bbox ∩ 影像足迹 -> 像素窗口 (在影像 CRS 中)。

                        #381: 旧实现整景读取 (仅 out_shape 抽稀)，却把请求 AOI
                        的 bbox 贴到整 tile 数组上 —— 统计描述整个景幅、渲染的
                        栅格叠加被挤压/位移到错误 footprint。bbox 是 WGS84，
                        影像可能是投影 CRS (Sentinel-2 L2A 为 UTM)，先把 bbox
                        变换到影像 CRS 求交，再 snap 到像素网格并裁剪到景幅。
                        """
                        xmin, ymin, xmax, ymax = bbox
                        if ds.crs is not None:
                            try:
                                xmin, ymin, xmax, ymax = transform_bounds(
                                    CRS.from_epsg(4326), ds.crs,
                                    bbox[0], bbox[1], bbox[2], bbox[3],
                                    densify_pts=21,
                                )
                            except Exception:
                                logger.warning(
                                    f"无法将 bbox 变换到影像 CRS {ds.crs}，按同 CRS 处理")
                        left = max(xmin, ds.bounds.left)
                        bottom = max(ymin, ds.bounds.bottom)
                        right = min(xmax, ds.bounds.right)
                        top = min(ymax, ds.bounds.top)
                        if left >= right or bottom >= top:
                            raise ValueError(
                                f"bbox {bbox} 与影像 {item.id} 足迹无重叠，无法裁剪")
                        win = from_bounds(left, bottom, right, top, ds.transform)
                        # offsets 向下取整、长度向上取整：保证窗口覆盖 bbox。
                        # 加浮点容差 (亚像元) 避免 (x - origin)/px 的二进制舍入
                        # 噪声把恰好落在像素边界的 bbox 扩出 1 像素。
                        snap_eps = 1e-9
                        win = Window(math.floor(win.col_off + snap_eps),
                                     math.floor(win.row_off + snap_eps),
                                     math.ceil(win.width - snap_eps),
                                     math.ceil(win.height - snap_eps))
                        win = win.intersection(Window(0, 0, ds.width, ds.height))
                        if win.width <= 0 or win.height <= 0:
                            raise ValueError(
                                f"bbox {bbox} 与影像 {item.id} 无重叠像素，无法裁剪")
                        return win

                    with rasterio_env():
                        # #577: 单次计算的多波段必须落在统一的目标网格上 —— NBR
                        # 混合 10m B08 与 20m B12,若逐波段按各自窗口推导
                        # out_shape,两数组形状不同 (或形状偶合但网格错位),波段
                        # 代数必然失败。第一遍开全部波段求裁剪窗口与原生像元大小,
                        # 以最高分辨率波段为参考网格;第二遍所有波段读取时统一
                        # 重采样到该网格。
                        opened: List[Tuple[str, Any]] = []
                        opened_readers: List[Any] = []
                        try:
                            band_windows: Dict[str, Any] = {}
                            band_scale_offset: Dict[str, Tuple[float, float]] = {}
                            ref_name: Optional[str] = None
                            ref_px_area: Optional[float] = None
                            for name, asset_key in band_mapping.items():
                                if asset_key not in item.assets:
                                    logger.warning(f"Asset '{asset_key}' not found in STAC item {item.id}")
                                    continue
                                href = item.assets[asset_key].href
                                band_scale_offset[name] = _asset_scale_offset(
                                    item, item.assets[asset_key])
                                # SSRF 门禁（Wave 8/9）：asset href 在交给
                                # GDAL (/vsicurl) 之前必须过统一校验。
                                href = _validate_asset_href(href)
                                # V4 runtime entry: RasterReader.open routes
                                # through the shared rasterio_env (HTTP
                                # timeout/retry hardening) and wraps remote
                                # open failures as structured errors instead
                                # of a bare RasterioError.
                                from app.lib.geo_raster.reader import RasterReader

                                reader = RasterReader.open(href)
                                opened_readers.append(reader)
                                ds = reader.dataset
                                # Image overlays use an axis-aligned WGS84 rectangle.
                                # Reproject the pixels themselves, not just the bounds.
                                if ds.crs is not None and not ds.crs.is_geographic:
                                    from rasterio.vrt import WarpedVRT

                                    ds = WarpedVRT(ds, crs="EPSG:4326", resampling=Resampling.bilinear)
                                    opened_readers.append(ds)
                                opened.append((name, ds))
                                if ds.crs is not None:
                                    crs_s = ds.crs.to_string()
                                    if first_crs is None:
                                        first_crs = crs_s
                                    elif crs_s != first_crs:
                                        # 同景各波段应同 CRS;不同时按各自窗口读取
                                        logger.warning(
                                            f"Band '{name}' CRS {crs_s} 与首波段 "
                                            f"{first_crs} 不同，按各自窗口读取")
                                win = _crop_window(ds)
                                band_windows[name] = win
                                # 参考网格 = 原生像元面积最小的 (最高分辨率) 波段;
                                # 缺 transform 元数据时退回首波段。
                                if ds.transform.a:
                                    px_area = abs(ds.transform.a * ds.transform.e)
                                    if ref_px_area is None or px_area < ref_px_area:
                                        ref_name, ref_px_area = name, px_area
                                elif ref_name is None:
                                    ref_name = name

                            if ref_name is not None:
                                ref_win = band_windows[ref_name]
                                out_h = max(1, int(ref_win.height) // ds_factor)
                                out_w = max(1, int(ref_win.width) // ds_factor)
                                ref_ds = dict(opened)[ref_name]
                                ref_bounds = ref_ds.window_bounds(ref_win)
                                for name, ds in opened:
                                    win = band_windows[name]
                                    # 哨兵掩膜分条读取路径要求整数窗口 —— 不对齐
                                    if name != ref_name and not mask_sentinel_nodata:
                                        win = _align_to_reference(
                                            ds, ref_ds, ref_bounds, win)
                                    # #578: nodata 哨兵必须在重采样之前剔除 ——
                                    # bilinear 会把 -9999 与相邻有效高程平均成
                                    # "看似合法" 的中间值,重采样后才做 <= 哨兵掩码
                                    # 拦不住 (如 -1599.75 通过 -9999 判定)。数据集
                                    # 声明 nodata 时改用 GDAL nodata-aware 的
                                    # average 重采样 (只对有效像元加权平均;整窗全
                                    # nodata 时输出哨兵值供下游掩膜);未声明且调用
                                    # 方开启 mask_sentinel_nodata (DEM 路径, #1002)
                                    # 时读取原生窗口先 <= 哨兵→NaN 掩膜,再用
                                    # NaN 感知的块均值 average 降采样;其余退回
                                    # bilinear 保持原行为。
                                    if ds.nodata is not None:
                                        data = ds.read(
                                            1,
                                            window=win,
                                            out_shape=(out_h, out_w),
                                            resampling=Resampling.average,
                                        ).astype(float)
                                    elif mask_sentinel_nodata:
                                        # Wave 6：哨兵必须先掩膜再降采样
                                        # (#578)，但原生整窗读无字节护栏
                                        # (audit 05 §2 隐患 #2) —— 分条
                                        # 流式：掩膜语义逐位保持，读上界
                                        # O(strip)。
                                        data = _read_sentinel_masked_decimated(
                                            ds, win, out_h, out_w)
                                    else:
                                        data = ds.read(
                                            1,
                                            window=win,
                                            out_shape=(out_h, out_w),
                                            resampling=Resampling.bilinear,
                                        ).astype(float)
                                    _sc, _off = band_scale_offset.get(name, (1.0, 0.0))
                                    data = _apply_scale_offset(data, ds.nodata, _sc, _off)
                                    bands_dict[name] = data
                                    if name == ref_name:
                                        # 输出网格足迹 = 参考窗口 transform 按
                                        # out_shape 比例缩放后的外边界 (非请求 bbox)。
                                        wt = ds.window_transform(win)
                                        raw_bounds = [
                                            wt.c, wt.f + wt.e * win.height,
                                            wt.c + wt.a * win.width, wt.f,
                                        ]
                                        if ds.crs is not None and not ds.crs.is_geographic:
                                            raw_bounds = transform_bounds(
                                                ds.crs, CRS.from_epsg(4326),
                                                *raw_bounds, densify_pts=21)
                                        data_bounds = [float(v) for v in raw_bounds]
                                        # Effective pixel size after windowed
                                        # downsampling, in metres (R-F02): terrain
                                        # derivatives (compute_slope/hillshade) need
                                        # the *actual* pixel size of the array they
                                        # receive (window width / out_w, not ds_factor
                                        # outright, so flooring of out_shape stays
                                        # exact). Geographic DEMs report pixel size in
                                        # degrees -> convert at the equator rate
                                        # (~111320 m/deg, matching the Copernicus
                                        # GLO-30 "30 m" label convention).
                                        if ds.transform.a:
                                            px_y = abs(ds.transform.e) * (win.height / out_h)
                                            px_x = abs(ds.transform.a) * (win.width / out_w)
                                            if ds.crs is not None and ds.crs.is_geographic:
                                                # #379 + F281: 地理 CRS 下经度向地面尺寸
                                                # 随 cos(lat) 收缩 —— 赤道比例会把东西向
                                                # 坡度低估 ~cos(lat)。用窗口纬度区间的
                                                # 平均 cos(lat) 校正（中心纬度只对窄纬度
                                                # 带近似；大跨度会系统性偏差）；y（经线）
                                                # 不受纬度影响。投影 CRS 两方向同为米，
                                                # 不设置 cell_size_x_m（派生函数回退
                                                # cell_size）。
                                                south_lat, north_lat = sorted((
                                                    float(data_bounds[1]),
                                                    float(data_bounds[3]),
                                                ))
                                                px_y *= 111320.0
                                                px_x *= 111320.0 * _mean_cos_latitude(
                                                    south_lat, north_lat)
                                                cell_size_x_m = float(px_x)
                                            cell_size_m = float(px_y)
                        finally:
                            for reader in reversed(opened_readers):
                                reader.close()
                    return bands_dict, cell_size_m, cell_size_x_m, data_bounds

                bands_dict, cell_size_m, cell_size_x_m, data_bounds = await asyncio.to_thread(_read_bands)
                result["bands"] = bands_dict
                if cell_size_m is not None:
                    result["cell_size_m"] = cell_size_m
                if cell_size_x_m is not None:
                    result["cell_size_x_m"] = cell_size_x_m
                if data_bounds is not None:
                    result["bounds"] = data_bounds

            return result
        except Exception as e:
            logger.error(f"STAC fetch error for collection={collection} bbox={bbox}: {e}")
            return {"error": str(e), "items": []}


stac_primitive = StacClientPrimitive()
