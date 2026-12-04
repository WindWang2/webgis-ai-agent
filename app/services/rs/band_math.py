"""遥感波段计算与地形表面模型纯函数 (Band Math)

提供 NDVI, NDWI, EVI, NBR 纯 NumPy 波段代数计算，
Horn 方法 3x3 坡度/坡向/山体阴影计算，以及基于 Mask 的安全统计指标生成。
"""
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
import numpy as np


@dataclass
class RasterAnalysisResult:
    """遥感与栅格分析结果统一 Domain 值对象"""
    index_type: str
    array: Optional[np.ndarray] = None
    bounds: Optional[List[float]] = None  # [west, south, east, north] WGS84
    stats: Dict[str, Any] = field(default_factory=dict)
    is_error: bool = False
    error_msg: str = ""
    correction_hint: str = ""
    # #444: multi-product terrain requests carry every requested product's
    # array here (array/stats above stay the PRIMARY product for backwards
    # compatibility with emit_raster_layer and single-product consumers).
    product_arrays: Dict[str, np.ndarray] = field(default_factory=dict)
    # V9 P7（真 TODO 清偿）：连续色带图例规范 —— live UI overlay 的图例
    # 挂接面（tool_dispatch_service / chat 白名单 / project_memory 均已消费
    # 该键；此前 spectral_engine 算出后丢弃）。
    # 注记闭环（G11）：to_llm_response 透传/缺省回归守护见
    # tests/unit/test_rs_legend_spec_closure.py
    # （test_to_llm_response_passes_legend_spec_through /
    #  test_to_llm_response_omits_legend_spec_when_absent）。
    legend_spec: Optional[Dict[str, Any]] = None

    def to_llm_response(self) -> Dict[str, Any]:
        """格式化供 LLM 上下文阅读的精简响应 payload"""
        if self.is_error:
            res = {"success": False, "error": self.error_msg}
            if self.correction_hint:
                res["correction_hint"] = self.correction_hint
            return res

        res = {
            "success": True,
            "index_type": self.index_type,
            "bounds": self.bounds,
            "stats": self.stats,
            "summary": (
                f"完成 {self.index_type.upper()} 栅格分析。"
                f"范围: {self.bounds}, 均值: {self.stats.get('mean', 'N/A')}, "
                f"极值: [{self.stats.get('min', 'N/A')}, {self.stats.get('max', 'N/A')}], "
                f"有效像素率: {self.stats.get('valid_pixel_pct', '100%')}"
            ),
        }
        if self.legend_spec:
            res["legend_spec"] = self.legend_spec
        return res


# Pure index formulas for Sentinel-2 bands.
# Where-guarded divide: pixels where the denominator is <= 0 (notably
# Sentinel-2 L2A nodata, where bands are 0) are left at NaN, not 0, so they
# are excluded by compute_raster_stats instead of diluting vegetation/water
# coverage as plausible-looking 0.0 indices (audit B-F09).
#
# NDWI 同名异式拆名（审计 §3.2）：本表（在线 STAC 路径）与
# raster_windowed.INDEX_BAND_ROLES（本地 TIFF 路径）中的裸名 `ndwi`
# 一律是 McFeeters (1996) 开放水体 (green−nir)/(green+nir)；
# Gao (1996) 植被水分 (nir−swir1)/(nir+swir1) 一律叫 `ndwi_gao`；
# `ndwi_water` 是 McFeeters 版的显式别名（语义自明，推荐外部调用方
# 使用）。两个公式**不可互换**——同名裸 ndwi 在历史 typed 层
# （geo_analysis/spectral.py）曾指 Gao 式，现也统一为 McFeeters。
INDEX_FORMULAS: Dict[str, Tuple[List[str], Callable[..., np.ndarray]]] = {
    "ndvi": (["red", "nir"], lambda r, nir: np.divide(
        nir - r, nir + r,
        out=np.full_like(nir - r, np.nan, dtype=float),
        where=(nir + r) > 0,
    )),
    "ndwi": (["green", "nir"], lambda g, nir: np.divide(
        g - nir, g + nir,
        out=np.full_like(g - nir, np.nan, dtype=float),
        where=(g + nir) > 0,
    )),
    "ndwi_water": (["green", "nir"], lambda g, nir: np.divide(
        g - nir, g + nir,
        out=np.full_like(g - nir, np.nan, dtype=float),
        where=(g + nir) > 0,
    )),
    "ndwi_gao": (["nir", "swir11"], lambda nir, swir11: np.divide(
        nir - swir11, nir + swir11,
        out=np.full_like(nir - swir11, np.nan, dtype=float),
        where=(nir + swir11) > 0,
    )),
    "nbr": (["nir", "swir12"], lambda nir, swir: np.divide(
        nir - swir, nir + swir,
        out=np.full_like(nir - swir, np.nan, dtype=float),
        where=(nir + swir) > 0,
    )),
    "evi": (["blue", "red", "nir"], lambda b, r, nir: 2.5 * np.divide(
        nir - r, nir + 6 * r - 7.5 * b + 1,
        out=np.full_like(nir - r, np.nan, dtype=float),
        # Issue #537: the +1 constant makes the guard pass for all-zero bands
        # (denominator 1 > 0) where every other index yields NaN — Sentinel-2
        # L2A nodata bands are 0, so those pixels must stay NaN, not become
        # plausible-looking 0.0 indices. Explicitly exclude the all-zero input.
        where=((nir + 6 * r - 7.5 * b + 1) > 0) & ~((b == 0) & (r == 0) & (nir == 0)),
    )),
}


# 人类可读公式描述（工具面/parity 测试共用；NDWI 家族条目必须写明
# 「与另一名不可互换」——同一 ndwi 缩写在文献中有两个不兼容公式）。
INDEX_DESCRIPTIONS: Dict[str, str] = {
    "ndwi": (
        "NDWI (McFeeters 1996 开放水体) = (green − nir) / (green + nir)；"
        "与 ndwi_gao（Gao 1996 植被水分）同名异式，不可互换"),
    "ndwi_water": (
        "ndwi_water = ndwi（McFeeters 1996 开放水体）的显式别名 = "
        "(green − nir) / (green + nir)；与 ndwi_gao（Gao 1996 植被水分）"
        "同名异式，不可互换"),
    "ndwi_gao": (
        "NDWI (Gao 1996 植被液态水) = (nir − swir1) / (nir + swir1)；"
        "与 ndwi/ndwi_water（McFeeters 1996 开放水体）同名异式，不可互换"),
}


# Sentinel-2 L2A reflectance spans ~[0, 1] but bright cloud/snow pixels
# legitimately exceed 1 (up to 65535·1e-4−0.1 ≈ 6.4); DN assets span
# [0, 10000+]. stac_client now delivers physical reflectance when the
# asset declares raster:bands scale/offset (review R1), so the threshold
# must sit above the whole reflectance range — 1.5 would divide a cloudy
# reflectance array by 1e4 a second time.
_DN_SCALE_THRESHOLD = 10.0


def _maybe_dn_to_reflectance(arr: np.ndarray) -> np.ndarray:
    """#382: EVI 的 +1 与 -7.5·b 项只在反射率单位下物理成立。

    Sentinel-2 L2A 常以 DN (0-10000) 下发。比值型指数 (NDVI/NDWI/NBR)
    对线性缩放不变，EVI 不是 —— DN 输入会让 EVI ~3.5× 虚高、超出物理
    [-1,1] 区间。对 DN 状输入除以 10000 归一化。
    """
    finite = arr[np.isfinite(arr)]
    if finite.size and float(finite.max()) > _DN_SCALE_THRESHOLD:
        return arr / 10000.0
    return arr


def compute_index_array(index_type: str, **bands: np.ndarray) -> np.ndarray:
    """按预设公式计算光谱指数数组"""
    idx = index_type.lower()
    if idx not in INDEX_FORMULAS:
        raise ValueError(f"Unsupported index type '{index_type}'")
    bands_needed, formula = INDEX_FORMULAS[idx]
    args = [bands[b] for b in bands_needed]
    if idx == "evi":
        scales = []
        for array in args:
            finite = array[np.isfinite(array)]
            if finite.size and np.max(np.abs(finite)) > 0:
                scales.append(float(np.max(finite)) > _DN_SCALE_THRESHOLD)
        if scales and any(scales) and not all(scales):
            raise ValueError("EVI input bands use mixed or ambiguous DN/reflectance scales; normalize all bands explicitly")
        if scales and all(scales):
            args = [array / 10000.0 for array in args]
    return formula(*args)


def _horn_gradients(
    dem: np.ndarray,
    cell_size: float,
    cell_size_x: Optional[float] = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """Horn 3x3 梯度 (dz/dx, dz/dy)，坡度/坡向/山体阴影的唯一梯度场。

    权重为中心行/列 2/8、四角 1/8，与 compute_slope 的历史展开等价。
    坡向与山体阴影不得改用四邻中心差分，否则同一 DEM 上的坡度与
    坡向/阴影不是同一梯度场。
    """
    pad = np.pad(dem, 1, mode="edge")
    dx = cell_size_x if cell_size_x is not None else cell_size
    dzdx = ((pad[1:-1, 2:] - pad[1:-1, :-2]) / (2 * dx) +
             (pad[:-2, 2:] - pad[:-2, :-2]) / (4 * dx) +
             (pad[2:, 2:] - pad[2:, :-2]) / (4 * dx)) / 2
    dzdy = ((pad[2:, 1:-1] - pad[:-2, 1:-1]) / (2 * cell_size) +
             (pad[2:, :-2] - pad[:-2, :-2]) / (4 * cell_size) +
             (pad[2:, 2:] - pad[:-2, 2:]) / (4 * cell_size)) / 2
    return dzdx, dzdy


def compute_slope(dem: np.ndarray, cell_size: float,
                  cell_size_x: Optional[float] = None) -> np.ndarray:
    """使用 Horn 方法 (3x3 窗口) 计算坡度 (单位: 度)

    cell_size_x: 可选 —— 东西 (x) 方向的像元地面尺寸 (米)。地理坐标
    DEM (如 Copernicus GLO-30, EPSG:4326) 的经度向地面距离随纬度收缩
    ~cos(lat)，若 x/y 用同一赤道比例会低估东西向坡度；由调用方 (stac_client)
    传入经纬度向校正后的值，默认 None 时回退 cell_size (行为不变)。
    """
    dzdx, dzdy = _horn_gradients(dem, cell_size, cell_size_x)
    slope_rad = np.arctan(np.sqrt(dzdx ** 2 + dzdy ** 2))
    return np.degrees(slope_rad)


def compute_aspect(dem: np.ndarray, cell_size: float,
                   cell_size_x: Optional[float] = None) -> np.ndarray:
    """计算坡向 (0-360 度，顺时针自正北) —— 下坡方位 (aspect = 水流方向)。

    梯度与 compute_slope / compute_hillshade 共用同一 Horn 3x3 场。

    #379: 旧实现 arctan2(-dzdy, dzdx) 返回的是数学角 (自东逆时针)，
    与文档承诺的罗盘角 (顺时针自正北) 相反：东抬升得 0° (真 270°)、
    北抬升得 90° (真 180°)。ESRI 等价式 aspect = degrees(atan2(-dzdx, dzdy))
    % 360：东抬升 -> 270° (下坡西)，北抬升 -> 180° (下坡南)，南抬升 -> 0°，
    西抬升 -> 90°。cell_size_x 语义同 compute_slope。
    """
    dzdx, dzdy = _horn_gradients(dem, cell_size, cell_size_x)
    aspect = np.mod(np.degrees(np.arctan2(-dzdx, dzdy)), 360.0)
    flat = (dzdx == 0) & (dzdy == 0)
    aspect[flat] = np.nan
    return aspect


def compute_hillshade(dem: np.ndarray, cell_size: float,
                      azimuth: float = 315, altitude: float = 45,
                      cell_size_x: Optional[float] = None) -> np.ndarray:
    """计算山体阴影照度 (0-255)

    梯度与 compute_slope / compute_aspect 共用同一 Horn 3x3 场。

    #379: 旧实现把数学角 aspect 喂给 cos(az_rad - aspect_rad) 并镜像
    radians(360 - azimuth)，导致光照相对配置的太阳方位旋转 ~90°
    (如太阳 315° 时北向坡被算成暗面)。修正后 aspect 为罗盘角，
    太阳方位直接使用罗盘 azimuth、不再镜像：两角同为顺时针自正北，
    同坐标系相减。推导 (南北半球一致，仅依赖局部梯度符号)：
    照度 = sin(alt)·cos(θ) + cos(alt)·sin(θ)·cos(az - aspect)。
    cell_size_x 语义同 compute_slope。
    """
    dzdx, dzdy = _horn_gradients(dem, cell_size, cell_size_x)
    slope_rad = np.arctan(np.sqrt(dzdx ** 2 + dzdy ** 2))
    aspect_rad = np.arctan2(-dzdx, dzdy)  # 罗盘坡向 (顺时针自正北) 弧度
    az_rad = np.radians(azimuth)          # 罗盘太阳方位，与 aspect 同基准，不镜像
    alt_rad = np.radians(altitude)
    hs = (np.sin(alt_rad) * np.cos(slope_rad) +
          np.cos(alt_rad) * np.sin(slope_rad) * np.cos(az_rad - aspect_rad))
    return np.clip(hs * 255, 0, 255)


def _circular_mean_deg(values: np.ndarray) -> float:
    """Circular mean of compass degrees (0-360). 350° and 10° → 0°, not 180°."""
    rad = np.radians(values.astype(float))
    mean_rad = np.arctan2(np.mean(np.sin(rad)), np.mean(np.cos(rad)))
    deg = float(np.mod(np.degrees(mean_rad), 360.0))
    # Tiny negative atan2 residuals wrap to 360; compass 360° == 0°.
    return 0.0 if deg >= (360.0 - 1e-6) else deg


def compute_raster_stats(array: np.ndarray, circular: bool = False) -> Dict[str, Any]:
    """忽略 NaN / Mask 计算安全统计指标与有效像素比率

    circular=True uses the atan2(mean sin, mean cos) mean for 0-360°
    quantities such as aspect (#618-17). min/max/std stay linear.
    """
    # #712: ±Inf pixels (DEM/co-registration artifacts) are not valid data —
    # ~np.isnan keeps them and yields inf/nan stats narrated as real values,
    # diverging from the renderer which masks all non-finite pixels.
    valid_mask = np.isfinite(array)
    total_cells = array.size
    valid_cells = int(np.sum(valid_mask))
    if valid_cells == 0 or total_cells == 0:
        return {
            "min": None, "max": None, "mean": None, "std": None,
            "total_pixels": total_cells, "valid_pixels": 0, "valid_pixel_pct": "0.0%"
        }

    valid_vals = array[valid_mask]
    v_min = float(np.min(valid_vals))
    v_max = float(np.max(valid_vals))
    v_mean = _circular_mean_deg(valid_vals) if circular else float(np.mean(valid_vals))
    v_std = float(np.std(valid_vals))
    pct_str = f"{round((valid_cells / total_cells) * 100, 1)}%"

    mean_out = round(v_mean, 4)
    if circular and mean_out == 360.0:
        mean_out = 0.0
    return {
        "min": round(v_min, 4),
        "max": round(v_max, 4),
        "mean": mean_out,
        "std": round(v_std, 4),
        "total_pixels": total_cells,
        "valid_pixels": valid_cells,
        "valid_pixel_pct": pct_str,
    }
