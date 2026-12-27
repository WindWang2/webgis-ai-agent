"""Raster math operations: reclassify, calculator, resample."""
import logging
import math
import sys
from pathlib import Path
from typing import Optional, Tuple, Union

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.windows import Window
from rasterio.warp import reproject, calculate_default_transform, transform_bounds

# ADR-0052: 窗口写入循环现在（a）在窗口边界检查取消，（b）写临时文件再原子
# os.replace —— 取消/崩溃不再留下半个 GeoTIFF（规范 §12 raster window / §23）。
from app.lib.artifacts import atomic_output
from app.lib.cancellation import checkpoint
from app.lib.geo_analysis.raster_grid import (
    RasterAlignmentError,
    RasterGridProfile,
    aligned_reader,
    decide_alignment,
    iter_bounded_windows,
    window_side_from_budget,
)
from app.lib.geo_analysis.raster_windowed import (
    WindowedRasterWriter,
    build_output_profile,
)


# ─── Shared GDAL environment ────────────────────────────────────


def rasterio_env():
    """Shared GDAL env for all raster reads/writes (兼容导入路径)。

    Runtime V5 起 env 的规范归属是 ``app.lib.geo_raster.env``（env 是运行时
    属性——任何栅格 open 路径都必须持有它，而不是某个 reader 的实现细节）；
    本函数仅委托保留原导入路径（SpatialAnalyzer/STAC client 等既有调用方）。
    Knobs 语义（ADR-0037 Win 2 + ADR-0089：GDAL_CACHEMAX 上限 + 单线程 warp）
    见 canonical 模块 docstring。
    """
    from app.lib.geo_raster.env import rasterio_env as _canonical

    return _canonical()


RESAMPLING_MAP = {
    "nearest": Resampling.nearest,
    "bilinear": Resampling.bilinear,
    "cubic": Resampling.cubic,
    "mode": Resampling.mode,
    "average": Resampling.average,
    "lanczos": Resampling.lanczos,
    "med": Resampling.med,
    "min": Resampling.min,
    "max": Resampling.max,
    "sum": Resampling.sum,
    "q1": Resampling.q1,
    "q3": Resampling.q3,
}

# OOM/disk guard for resample output grids: a unit-confusion request
# (e.g. target_resolution=1 meaning 1 m on a 3°×3° EPSG:4326 source warped
# to EPSG:3857) would create a ~334k×334k grid — ~111 billion pixels,
# ~400 GiB uncompressed — and hang or OOM the worker. Mirrors the
# _MAX_GRID_CELLS guard pattern in density.py.
MAX_OUTPUT_PIXELS = 250_000_000   # ≈1 GiB float32, single band
MAX_OUTPUT_DIMENSION = 100_000    # per side, catches extreme aspect ratios
MAX_OUTPUT_UPSCALE_RATIO = 10_000  # out px / in px, catches unit confusion on small inputs

# Pixel budgets used to suggest coarser target_resolution values in errors.
_SUGGESTION_BUDGETS = (1_000_000, 10_000_000, MAX_OUTPUT_PIXELS)

# Windowed processing: windows are derived from the raster processing memory
# budget (RASTER_PROCESSING_MEMORY_MB, see raster_grid.window_side_from_budget)
# — memory is O(window) even when the source file has a single giant block —
# instead of O(full raster) with several full-size temporaries.
_WINDOW_SIZE = 512  # legacy constant: budget 推导的缺省在 256MB 下与 2048 重合；
# 保留只为 reclassify 的窗口语义兼容，计算器/指数/变化检测已走预算推导窗口。



# ─── Shared helpers ──────────────────────────────────────────────


def _gtiff_profile(src_profile: dict, nodata: Optional[float] = None, count: int = 1) -> dict:
    """Build a compressed, tiled GTiff write profile from a source raster profile.

    P7：委托共享 ``build_output_profile``（driver/tiled/compression/count/
    nodata 统一设置一次），源 profile 只贡献网格字段（crs/transform/宽高）
    与缺省 nodata（未显式覆盖时继承 —— resample 等保持源 nodata 声明）。
    """
    effective_nodata = nodata if nodata is not None else src_profile.get("nodata")
    profile = build_output_profile(
        width=int(src_profile.get("width", 0)),
        height=int(src_profile.get("height", 0)),
        count=count,
        dtype=str(src_profile.get("dtype") or "float32"),
        crs=src_profile.get("crs"),
        transform=src_profile.get("transform"),
        nodata=effective_nodata,
    )
    return profile


def _suffix_output_path(raster_path: str, suffix: str,
                        params: Optional[dict] = None) -> str:
    """Append a suffix before the file extension.

    ``params`` 非空时追加参数短哈希（blake2s/4，8 hex）——输出名由
    输入名 + 操作参数共同决定：同一输入不同 expression/scheme/分辨率
    的再次调用不再原子覆盖先前产物，并发调用也不共享同一输出路径
    （#2132）。params 为 None 保持旧命名（向后兼容直接调用方）。
    """
    p = Path(raster_path)
    stem = f"{p.stem}{suffix}"
    if params:
        import hashlib
        import json as _json

        canonical = _json.dumps(params, sort_keys=True, default=str)
        digest = hashlib.blake2s(canonical.encode("utf-8"),
                                 digest_size=4).hexdigest()
        stem = f"{p.stem}_{digest}{suffix}"
    return str(p.parent / stem)


def _validate_raster_expression(expression: str) -> None:
    import ast

    functions = {"where", "sqrt", "abs", "log", "log10", "exp", "sin", "cos", "tan",
                 "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "minimum", "maximum"}
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Call,
               ast.Name, ast.Load, ast.Constant, ast.Add, ast.Sub, ast.Mult,
               ast.Div, ast.Pow, ast.Mod, ast.USub, ast.UAdd, ast.Invert,
               ast.BitAnd, ast.BitOr, ast.BitXor, ast.Eq, ast.NotEq, ast.Lt,
               ast.LtE, ast.Gt, ast.GtE)
    if not isinstance(expression, str) or len(expression) > 4096:
        raise ValueError("raster expression exceeds length budget")
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("invalid raster expression") from exc
    nodes = list(ast.walk(tree))
    if len(nodes) > 512:
        raise ValueError("raster expression exceeds complexity budget")
    for node in nodes:
        if not isinstance(node, allowed):
            raise ValueError("unsupported raster expression syntax")
        if isinstance(node, ast.Name) and node.id not in {"A", "B", *functions}:
            raise ValueError(f"unknown raster expression name: {node.id}")
        if isinstance(node, ast.Call) and (
            not isinstance(node.func, ast.Name) or node.func.id not in functions or node.keywords
        ):
            raise ValueError("unsupported raster expression function")
        if isinstance(node, ast.Constant) and type(node.value) not in (int, float, bool):
            raise ValueError("raster expression constants must be numeric")


def _validate_scheme(scheme: list[dict]) -> None:
    """Validate reclassify scheme items. Raises ValueError on invalid input."""
    if not scheme:
        raise ValueError("scheme must contain at least one rule")
    for i, rule in enumerate(scheme):
        if "value" not in rule:
            raise ValueError(f"scheme[{i}] missing required 'value' key")
        value = rule["value"]
        if isinstance(value, bool) or not isinstance(
                value, (int, float, np.integer, np.floating)):
            raise ValueError(
                f"scheme[{i}] 'value' must be numeric, got {value!r}")
        if "min" not in rule and "max" not in rule:
            raise ValueError(f"scheme[{i}] must have 'min' and/or 'max'")
        if "min" in rule and "max" in rule and rule["min"] > rule["max"]:
            raise ValueError(f"scheme[{i}] 'min' ({rule['min']}) cannot be greater than 'max' ({rule['max']})")


from app.lib.geo_analysis.raster_guard import RasterResourceGuard
from app.lib.gis.scientific_errors import InvalidUnits


_METRES_PER_DEGREE = 111320.0


def _crs_is_geographic(crs) -> bool:
    """True iff ``crs`` is a geographic (degree) CRS."""
    if crs is None:
        return False
    try:
        flag = getattr(crs, "is_geographic", None)
        if flag is not None:
            return bool(flag)
    except Exception:
        logging.getLogger(__name__).warning('CRS flag lookup failed; reparsing the CRS declaration', exc_info=True)
    try:
        from rasterio.crs import CRS

        parsed = CRS.from_user_input(crs)
        return bool(parsed.is_geographic)
    except Exception:
        from app.lib.gis.crs_safety import classify_crs

        return classify_crs(str(crs)) == "geographic"


def _bounds_look_geographic(bounds) -> bool:
    try:
        left, bottom, right, top = (float(bounds[0]), float(bounds[1]),
                                    float(bounds[2]), float(bounds[3]))
    except (TypeError, ValueError, IndexError):
        return False
    if not all(math.isfinite(v) for v in (left, bottom, right, top)):
        return False
    return (
        abs(left) <= 180.0 + 1e-6
        and abs(right) <= 180.0 + 1e-6
        and abs(bottom) <= 90.0 + 1e-6
        and abs(top) <= 90.0 + 1e-6
    )


def _metres_to_degree_resolution(metres: float, bounds) -> Tuple[float, float]:
    """Convert a metre GSD to (x_res, y_res) degrees at the raster's center lat."""
    bottom, top = float(bounds[1]), float(bounds[3])
    center_lat = max(-89.9, min(89.9, 0.5 * (bottom + top)))
    cos_lat = max(abs(math.cos(math.radians(center_lat))), 0.01)
    x_res = metres / (_METRES_PER_DEGREE * cos_lat)
    y_res = metres / _METRES_PER_DEGREE
    if not (math.isfinite(x_res) and math.isfinite(y_res) and x_res > 0 and y_res > 0):
        raise InvalidUnits(
            f"could not convert target_resolution={metres} m to degrees "
            f"at latitude {center_lat:.4f}",
            correction_hint=(
                "pass a degree resolution (< 1) or reproject to a metric CRS"
            ),
        )
    return (x_res, y_res)


def resolve_geographic_resolution(
    target_resolution: float,
    dst_crs,
    bounds,
) -> Union[float, Tuple[float, float]]:
    """If ``dst_crs`` is geographic and ``target_resolution`` looks like metres,
    convert m→degrees using the raster's center latitude.

    LLM callers routinely pass 30 (meaning 30 m DEM). Consumed as degrees that
    collapses a city raster to one pixel. Values that still produce several
    pixels as degrees (e.g. 2° on a 3° source) are left alone.

    Ambiguous values in ``[0.01, 1]`` that would collapse the grid raise
    ``InvalidUnits`` with a correction hint rather than guessing.
    """
    if target_resolution <= 0 or not _crs_is_geographic(dst_crs):
        return target_resolution
    if not _bounds_look_geographic(bounds):
        return target_resolution

    width_deg = abs(float(bounds[2]) - float(bounds[0]))
    height_deg = abs(float(bounds[3]) - float(bounds[1]))
    min_span = min(width_deg, height_deg)
    pixels = min_span / target_resolution if target_resolution else 0.0

    if target_resolution > 1.0 and (pixels < 1.0 or target_resolution >= 10.0):
        return _metres_to_degree_resolution(target_resolution, bounds)

    if 0.01 <= target_resolution <= 1.0 and pixels < 1.0:
        hint_deg = target_resolution / _METRES_PER_DEGREE
        raise InvalidUnits(
            f"target_resolution={target_resolution} on geographic CRS would "
            f"yield a {pixels:.2f}-pixel grid (extent {min_span:.4f}°)",
            correction_hint=(
                f"Geographic CRS uses degrees. If you meant {target_resolution} "
                f"metres, pass approximately {hint_deg:.8f} degrees "
                f"(metres/111320), or reproject to a metric CRS first."
            ),
        )
    return target_resolution


def _guard_output_grid(
    width: int,
    height: int,
    src_pixels: int,
    target_resolution: float,
    bands: int = 1,
    dtype: str = "float32",
) -> None:
    """Reject resample outputs that exceed the resource budget."""
    bytes_per_pixel = np.dtype(dtype).itemsize
    RasterResourceGuard.check_grid(
        width=width,
        height=height,
        bytes_per_pixel=bytes_per_pixel,
        num_bands=bands,
    )


def _nodata_valid_mask(arr: np.ndarray, nodata) -> np.ndarray:
    """Boolean mask of *valid* (non-nodata) pixels.

    Handles the NaN-nodata case correctly: ``arr != NaN`` is all-True
    (``NaN != NaN``), so a naive value comparison would treat every pixel as
    valid. Mirrors reclassify's ``_valid_mask``. (R-F03)

    Float arrays also exclude *undeclared* NaN pixels — where the declared
    nodata is a scalar (or None) but the data still contains NaN — so a
    ``where(A > 0, A, 0)``-style expression cannot turn an undeclared NaN into
    a valid-looking 0 (review B). Integer arrays cannot hold NaN.
    """
    if nodata is None:
        base = np.ones(arr.shape, dtype=bool)
    elif isinstance(nodata, float) and np.isnan(nodata):
        base = ~np.isnan(arr)
    else:
        base = arr != nodata
    if np.issubdtype(arr.dtype, np.floating):
        base = base & ~np.isnan(arr)
    return base


def _compute_dtype(arr: np.ndarray) -> np.ndarray:
    """Return ``arr`` promoted to float64 when it is integer, else unchanged.

    numexpr evaluates integer expressions in int32 and silently wraps on
    overflow — e.g. ``uint16 * uint16`` with values >~46340 yields large
    negative numbers written as valid data (R-F01). Promoting integer inputs
    to float64 before evaluation makes arithmetic overflow impossible for any
    realistic raster value range. Float inputs are left as-is (float32 overflow
    to inf is caught downstream by the ``np.isfinite`` guard).
    """
    if np.issubdtype(arr.dtype, np.integer):
        return arr.astype(np.float64)
    return arr


# ─── Operations ──────────────────────────────────────────────────


def _default_out_nodata(scheme_values: list) -> tuple:
    """无 nodata 源 + 未显式指定时的输出哨兵（#2133）。

    返回 (nodata, disclosure)。浮点 scheme → NaN；整型 scheme → dtype 值域
    内未被 scheme 占用的最小哨兵（合法零值类别不被吞），值域耗尽则 typed
    拒绝。绝不默认 0——0 是常见合法类别值。
    """
    dtype0 = np.dtype(np.result_type(*scheme_values))
    if np.issubdtype(dtype0, np.floating):
        return float("nan"), "out_nodata=NaN（源未声明 nodata）"
    info = np.iinfo(dtype0)
    used = {int(v) for v in scheme_values}
    # 哨兵选取约束：① 落在输出 dtype 值域内（不隐式加宽 dtype）；②
    # |哨兵| ≤ 2**31-1——GDAL 的 GTiff nodata 标记对 int64 极值不
    # roundtrip（实测 GDAL 3.12 把 int64 min 读回 -9.0），int32 安全子集
    # 保证声明与读回一致；③ 扫描 O(|scheme|)（只跳过 scheme 实际占用的值）。
    inner_lo = max(info.min, -(2 ** 31))
    inner_hi = min(info.max, 2 ** 31 - 1)
    domains = [(inner_lo, inner_hi)]
    if info.min < inner_lo:
        domains.append((info.min, inner_lo - 1))
    if info.max > inner_hi:
        domains.append((inner_hi + 1, info.max))
    for lo, hi in domains:
        cand = lo
        while cand <= hi and cand in used:
            cand += 1
        if cand <= hi:
            return np.array(cand, dtype=dtype0).item(), (
                f"out_nodata={cand}（源未声明 nodata；dtype {dtype0} 值域内"
                " 未被 scheme 占用的最小哨兵）")
    raise ValueError(
        f"reclassify scheme 占满 dtype {dtype0} 值域，无法选取 nodata "
        "哨兵——请显式传 nodata= 或改用浮点 scheme value")


def reclassify(
    raster_path: str,
    scheme: list[dict],
    nodata: Optional[float] = None,
) -> dict:
    """Reclassify raster pixel values into categories.

    Args:
        raster_path: Path to input raster (validated by caller).
        scheme: List of {min, max, value, label?} dicts. Applied in order;
            first match wins. Unmatched pixels become nodata.
        nodata: Output nodata value（默认：输入栅格的 nodata；源与参数
            均未声明时按 scheme 取值域选哨兵——浮点 NaN / 整型取未被
            scheme 占用的最小值，绝不默认 0（#2133），选择进 meta 披露）。

    Returns:
        dict with output_path, stats, and metadata.
    """
    _validate_scheme(scheme)
    # #2391 G-M3：lib 公共入口纵深校验（输入 + 同目录派生输出均在 DATA_DIR）。
    from app.utils.path import validate_raster_input_path
    raster_path = validate_raster_input_path(raster_path)
    out_path = _suffix_output_path(
        raster_path, "_reclassified.tif",
        params={"scheme": [
            {k: (float(v) if isinstance(v, float) else v) for k, v in r.items()}
            for r in scheme
        ]})

    with rasterio.open(raster_path) as src:
        # F357：与相邻计算路径同一 250M 像元/尺寸/输出字节资源闸（开窗循环前拦截）。
        RasterResourceGuard.check_grid(
            width=src.width,
            height=src.height,
            bytes_per_pixel=np.dtype(src.dtypes[0]).itemsize,
            num_bands=1,
            input_pixels=src.width * src.height,
            bounds=src.bounds,
        )
        src_nodata = src.nodata if src.nodata is not None else src.profile.get("nodata")

        if nodata is not None:
            out_nodata = nodata
            nodata_disclosure = None
        elif src_nodata is not None:
            out_nodata = src_nodata
            nodata_disclosure = None
        else:
            scheme_values = [r.get("value", 0) for r in scheme]
            out_nodata, nodata_disclosure = _default_out_nodata(scheme_values)

        scheme_values = [r.get("value", 0) for r in scheme]
        out_dtype = np.result_type(*scheme_values, out_nodata) if scheme_values else np.result_type(out_nodata)

        profile = _gtiff_profile(src.profile, nodata=out_nodata, count=1)
        profile["dtype"] = out_dtype

        # Windowed: fixed grid so memory stays O(_WINDOW_SIZE²) even for
        # single-block sources; stats accumulate across windows and are
        # re-uniqued at the end (identical to the full-array np.unique).
        pixel_count = 0
        per_window_uniques: list[np.ndarray] = []

        def _valid_mask(arr: np.ndarray) -> np.ndarray:
            if isinstance(out_nodata, float) and np.isnan(out_nodata):
                return ~np.isnan(arr)
            return arr != out_nodata

        with atomic_output(out_path) as _tmp_out, rasterio.open(_tmp_out, "w", **profile) as dst:
            for row0 in range(0, src.height, _WINDOW_SIZE):
                for col0 in range(0, src.width, _WINDOW_SIZE):
                    checkpoint()
                    win = Window(
                        col0, row0,
                        min(_WINDOW_SIZE, src.width - col0),
                        min(_WINDOW_SIZE, src.height - row0),
                    )
                    data = src.read(1, window=win)
                    out_data = np.full_like(data, fill_value=out_nodata, dtype=out_dtype)

                    assigned = np.zeros(data.shape, dtype=bool)
                    if src_nodata is not None:
                        assigned[data == src_nodata] = True

                    for rule in scheme:
                        rmin = rule.get("min", -float("inf"))
                        rmax = rule.get("max", float("inf"))
                        rval = rule["value"]
                        rule_mask = (data >= rmin) & (data <= rmax)
                        if src_nodata is not None:
                            rule_mask = rule_mask & (data != src_nodata)

                        match_mask = rule_mask & (~assigned)
                        out_data[match_mask] = rval
                        assigned[match_mask] = True

                    dst.write(out_data, 1, window=win)
                    valid = out_data[_valid_mask(out_data)]
                    pixel_count += int(valid.size)
                    if valid.size:
                        per_window_uniques.append(np.unique(valid))

    if per_window_uniques:
        unique_vals = np.unique(np.concatenate(per_window_uniques))
    else:
        unique_vals = np.array([], dtype=out_dtype)

    label_map = {rule["value"]: rule.get("label", str(rule["value"])) for rule in scheme}

    if np.issubdtype(out_dtype, np.integer):
        unique_value_list = [int(v) for v in unique_vals]
    else:
        unique_value_list = [float(v) for v in unique_vals]

    stats = {
        "output_path": out_path,
        "pixel_count": pixel_count,
        "unique_values": unique_value_list,
        "labels": {str(k): v for k, v in label_map.items() if k in unique_vals},
    }
    if nodata_disclosure:
        stats["nodata_disclosure"] = nodata_disclosure
    return stats


def raster_calculator(
    raster_a: str,
    raster_b: Optional[str] = None,
    expression: str = "A + B",
    constant: Optional[float] = None,
    nodata: Optional[float] = None,
    resampling: Optional[str] = None,
) -> dict:
    """Pixel-wise raster math.

    Args:
        raster_a: Primary raster path (the REFERENCE grid — B is aligned to it).
        raster_b: Optional secondary raster path. If None, `constant` is used.
        expression: Numexpr-compatible expression using A (raster_a) and B (raster_b).
            Examples: "A + B", "A * 2", "(A - B) / (A + B)", "where(A > 0, A, 0)".
        constant: Scalar value used when raster_b is None.
        nodata: Output nodata value（默认：输入 A 的 nodata；源与参数均未
            声明时默认 NaN——合法零值结果不被当作缺失（#2133），进
            quality_evidence 披露）。
        resampling: B→A 对齐重采样方法。缺省 bilinear（连续量）；输入是
            分类栅格（土地覆盖等）时必须传 "nearest"——bilinear 会混合出
            不存在的类别（§10）。

    Returns:
        dict with output_path, stats, alignment decision, quality evidence,
        descriptor and content_fingerprint.

    Runtime V3 (ADR-0089): execution is ``alignment decision → windowed read
    A → windowed aligned read B (WarpedVRT, never a whole-raster in-RAM
    reproject) → nodata mask → expression → windowed atomic write``. A is the
    reference grid by contract; a B with no footprint overlap raises
    ``RasterAlignmentError`` instead of producing an empty garbage raster.
    """
    import numexpr as ne

    _validate_raster_expression(expression)
    # #2391 G-M3：lib 公共入口纵深校验（A/B 输入 + 同目录派生输出）。
    from app.utils.path import validate_raster_input_path
    raster_a = validate_raster_input_path(raster_a)
    if raster_b is not None:
        raster_b = validate_raster_input_path(raster_b)
    out_path = _suffix_output_path(
        raster_a, "_calc.tif",
        params={"expression": expression,
                "constant": constant,
                "raster_b": raster_b or ""})

    with rasterio.open(raster_a) as src_a:
        grid_a = RasterGridProfile.from_dataset(src_a, raster_a)
        nodata_a = src_a.nodata if src_a.nodata is not None else src_a.profile.get("nodata")
        RasterResourceGuard.check_grid(
            width=src_a.width,
            height=src_a.height,
            bytes_per_pixel=np.dtype(src_a.dtypes[0]).itemsize,
            num_bands=1,
            input_pixels=src_a.width * src_a.height,
            bounds=src_a.bounds,
        )

        if nodata is None:
            # 源未声明 nodata 时默认 NaN（输出恒为浮点）——旧默认 0 会把
            # 合法的零值结果（A−B 相等、where(...,0)）静默写成 nodata
            # （#2133）。显式 nodata 参数优先，不受此影响。
            out_nodata = nodata_a if nodata_a is not None else float("nan")
            out_nodata_defaulted_nan = nodata_a is None
        else:
            out_nodata = nodata
            out_nodata_defaulted_nan = False

        window_side = window_side_from_budget()

        # B 输入准备（P3/P6）：对齐裁决先行。aligned → 原文件窗口读；
        # needs_resample/needs_reproject → WarpedVRT 虚拟对齐（窗口读即对齐
        # 读，零整幅重投影、零临时栅格）；incompatible → 结构化拒绝。
        decision = None
        b_ctx = None
        src_b_reader = None
        eff_nodata_b: Optional[float] = None
        if raster_b:
            src_b_raw = rasterio.open(raster_b)
            try:
                grid_b = RasterGridProfile.from_dataset(src_b_raw, raster_b)
                if resampling is not None and resampling not in RESAMPLING_MAP:
                    raise ValueError(
                        f"Unsupported resampling method: '{resampling}'. "
                        f"Valid options: {list(RESAMPLING_MAP.keys())}"
                    )
                decision = decide_alignment(grid_a, grid_b, resampling=resampling)
                if decision.incompatible:
                    raise RasterAlignmentError(
                        f"raster B cannot be aligned to A: {decision.reason}",
                        decision,
                    )
                if not decision.aligned and grid_b.has_gcps:
                    # R4 F179（与 raster_change 同闸）：GCP-only B 走不了
                    # WarpedVRT（恒等仿射 → 足迹全 NaN，#2239），aligned_reader
                    # 会回退成**原始未对齐**数据集；此时仍按 A 的网格窗口读 B
                    # 就是拿错位像元做运算并返回成功（静默错误）。结构化拒绝：
                    # 先对 B 做显式 reproject（GDAL GCP warp）再来做栅格运算。
                    raise RasterAlignmentError(
                        "raster B is GCP-georeferenced and not aligned to A's grid; "
                        "reproject B explicitly (GDAL GCP-based warp) before "
                        "raster calculation",
                        decision,
                    )
                # Guard raster B's own footprint before any warped reads: a
                # huge B paired with a small A must still fit the resource
                # budget (R-F04).
                RasterResourceGuard.check_grid(
                    width=src_b_raw.width,
                    height=src_b_raw.height,
                    bytes_per_pixel=np.dtype(src_b_raw.dtypes[0]).itemsize,
                    num_bands=1,
                    input_pixels=grid_b.width * grid_b.height,
                    bounds=src_b_raw.bounds,
                )
            finally:
                src_b_raw.close()
            b_cm = aligned_reader(raster_b, decision)
            src_b_reader, eff_nodata_b = b_cm.__enter__()
            b_ctx = b_cm  # 仅在成功进入后才交给 finally 清理
        else:
            const_val = constant if constant is not None else 0

        try:
            def _get_b_window(win: Window, data_a_win: np.ndarray) -> np.ndarray:
                if src_b_reader is not None:
                    return src_b_reader.read(1, window=win)
                # 常量 B 不得继承 A 的 dtype：整型 A + 小数常量会被
                # full_like 截断（uint16 + 0.5 → 0），A*B/A/B 静默错误
                # （#2131）。float64 常量面与下方 _compute_dtype 提升一致。
                return np.full(data_a_win.shape, float(const_val),
                               dtype=np.float64)

            def _mask_b_window(data_b_win: np.ndarray) -> np.ndarray:
                if src_b_reader is not None:
                    nd = eff_nodata_b if eff_nodata_b is not None else src_b_reader.nodata
                    if nd is not None:
                        return _nodata_valid_mask(data_b_win, nd)
                    return np.ones(data_b_win.shape, dtype=bool)
                return np.ones(data_b_win.shape, dtype=bool)

            def _compute_window(data_a_win: np.ndarray, data_b_win: np.ndarray, mask_b: np.ndarray) -> np.ndarray:
                mask_a = _nodata_valid_mask(data_a_win, nodata_a)
                mask = mask_a & mask_b

                valid_a = np.where(mask, data_a_win, 0)
                valid_b = np.where(mask, data_b_win, 0)
                # Promote integer rasters to float64 before numexpr: integer
                # arithmetic wraps on overflow (uint16*uint16 -> negative
                # garbage), and the NaN-nodata mask above is now correct so
                # genuine nodata pixels are zeroed before evaluation. (R-F01)
                valid_a = _compute_dtype(valid_a)
                valid_b = _compute_dtype(valid_b)
                result = ne.evaluate(expression, local_dict={"A": valid_a, "B": valid_b})

                result = np.where(np.isfinite(result), result, out_nodata)
                return np.where(mask, result, out_nodata)

            # 窗口化：预算推导的窗口网格，内存 O(window)。首个窗口先算
            # dtype，再建 profile 写文件。统计/证据/摘要由 writer 在写循环
            # 内顺路累计（§36：零二次扫描）。
            windows = list(
                iter_bounded_windows(
                    src_a.width, src_a.height, window_side=window_side, src=src_a
                )
            )

            first_win = windows[0]
            data_a0 = src_a.read(1, window=first_win)
            b0 = _get_b_window(first_win, data_a0)
            result0 = _compute_window(data_a0, b0, _mask_b_window(b0))

            profile = build_output_profile(
                width=src_a.width,
                height=src_a.height,
                count=1,
                dtype=result0.dtype,
                crs=src_a.crs,
                transform=src_a.transform,
                nodata=out_nodata,
            )

            with WindowedRasterWriter(
                out_path, profile=profile, grid=grid_a, window_side=window_side,
            ) as writer:
                writer.write(first_win, result0)
                for win in windows[1:]:
                    checkpoint()
                    data_a_win = src_a.read(1, window=win)
                    b_win = _get_b_window(win, data_a_win)
                    res = _compute_window(data_a_win, b_win, _mask_b_window(b_win))
                    writer.write(win, res)
            finalized = writer.finalize()
        finally:
            if b_ctx is not None:
                b_ctx.__exit__(*sys.exc_info())

    # 质量证据（§35，有界）：对齐事实 + 输入/输出网格 + 有效/nodata 计数。
    evidence: dict = {
        "algorithm": "raster_calculator",
        "parameters": {"expression": expression[:64], "constant": constant},
        "input_width": grid_a.width,
        "input_height": grid_a.height,
        "input_crs": grid_a.crs,
        "output_width": grid_a.width,
        "output_height": grid_a.height,
        "output_crs": grid_a.crs,
        "valid_pixel_count": finalized["stats"]["valid_pixel_count"],
        "nodata_pixel_count": finalized["stats"]["nodata_pixel_count"],
    }
    if out_nodata_defaulted_nan:
        evidence["nodata_disclosure"] = (
            "out_nodata=NaN（源未声明 nodata）——合法零值结果不被当作缺失")
    if decision is not None:
        evidence["alignment"] = decision.to_dict()
        if decision.other_bounds and decision.reference_bounds:
            ob, rb = decision.other_bounds, decision.reference_bounds
            evidence["cropped"] = bool(
                ob[0] < rb[0] or ob[1] < rb[1] or ob[2] > rb[2] or ob[3] > rb[3]
            )

    stats_dict = {
        "output_path": out_path,
        "expression": expression,
        "min": finalized["stats"]["min"] or 0.0,
        "max": finalized["stats"]["max"] or 0.0,
        "mean": finalized["stats"]["mean"] or 0.0,
        "pixel_count": finalized["stats"]["valid_pixel_count"] or 0,
        "descriptor": finalized["descriptor"].to_dict(),
        "content_fingerprint": finalized["content_fingerprint"],
        "quality_evidence": evidence,
    }
    if decision is not None:
        stats_dict["alignment"] = decision.to_dict()
    return stats_dict


def resample_raster(
    raster_path: str,
    target_resolution: float,
    target_crs: Optional[str] = None,
    resampling: str = "bilinear",
    *, resolution_unit: str = "auto",
) -> dict:
    """Resample raster to a new resolution and/or CRS.

    Args:
        raster_path: Path to input raster.
        target_resolution: Target pixel size. With resolution_unit='crs',
            interpreted strictly in the destination CRS units.
        target_crs: Optional target CRS (e.g., "EPSG:3857"). If None, keeps source CRS.
        resampling: Resampling method: bilinear, cubic, nearest, mode, average.
        resolution_unit: 'crs' uses destination CRS units; 'auto' preserves
            the legacy geographic meter/degree inference.

    Returns:
        dict with output_path, new_shape, new_transform, and metadata.

    Raises:
        ValueError: if target_resolution is not positive, or if the output
            grid would exceed the resource guard (see _guard_output_grid).
    """
    res_key = resampling.lower()
    if res_key not in RESAMPLING_MAP:
        raise ValueError(f"Unsupported resampling method: '{resampling}'. Valid options: {list(RESAMPLING_MAP.keys())}")
    resampling_method = RESAMPLING_MAP[res_key]

    if resolution_unit not in ("auto", "crs"):
        raise ValueError("resolution_unit must be auto or crs")
    if not np.isfinite(target_resolution) or target_resolution <= 0:
        raise ValueError(f"target_resolution must be positive, got {target_resolution}")

    params = {
        "target_resolution": target_resolution,
        "target_crs": target_crs,
        "resampling": resampling,
        "resolution_unit": resolution_unit,
    }
    # #2391 G-M3：lib 公共入口纵深校验（输入 + 同目录派生输出）。
    from app.utils.path import validate_raster_input_path
    raster_path = validate_raster_input_path(raster_path)
    out_path = _suffix_output_path(raster_path, "_resampled.tif",
                                   params=params)

    # Artifact cache (ADR-0048): resample is the most expensive file-producing
    # op and fully deterministic. A cache hit returns the stored GeoTIFF path
    # without recomputing the warp. The compute closure runs only on a miss;
    # concurrent misses are still singleflighted at the tool_cache layer.
    from app.lib.artifact_cache import make_artifact_key, publish_artifact
    cache_key = make_artifact_key(raster_path, "resample", params)

    def _compute() -> str:
        with rasterio.open(raster_path) as src:
            gcps, gcps_crs = src.gcps if src.gcps else (None, None)
            src_crs = gcps_crs or src.crs
            dst_crs = target_crs if target_crs else src_crs

            if gcps:
                xs = [g.x for g in gcps]
                ys = [g.y for g in gcps]
                geo_bounds = (min(xs), min(ys), max(xs), max(ys))
            else:
                geo_bounds = tuple(src.bounds)

            try:
                if src_crs is not None and dst_crs is not None and src_crs != dst_crs:
                    geo_bounds = transform_bounds(src_crs, dst_crs, *geo_bounds)
            except Exception:
                raise ValueError("Cannot transform raster bounds into the target CRS")

            resolution = (target_resolution if resolution_unit == "crs" else
                          resolve_geographic_resolution(target_resolution, dst_crs, geo_bounds))

            if gcps:
                transform, width, height = calculate_default_transform(
                    src_crs, dst_crs, src.width, src.height, gcps=gcps, resolution=resolution
                )
            else:
                transform, width, height = calculate_default_transform(
                    src_crs, dst_crs, src.width, src.height, *src.bounds, resolution=resolution
                )

            _guard_output_grid(
                width, height, src.width * src.height, target_resolution,
                bands=src.count, dtype=src.dtypes[0],
            )

            profile = _gtiff_profile(src.profile, count=src.count)
            profile.update({
                "crs": dst_crs,
                "transform": transform,
                "width": width,
                "height": height,
            })
            src_nodata = src.nodata if src.nodata is not None else src.profile.get("nodata")
            dst_nodata = profile.get("nodata")

            # 原子写：失败/并发不得留半个 GeoTIFF 在原定输出路径（#2132）
            with atomic_output(out_path) as _tmp_out, rasterio.open(
                    _tmp_out, "w", **profile) as dst:
                for i in range(1, src.count + 1):
                    reproject_kwargs = {
                        "source": rasterio.band(src, i),
                        "destination": rasterio.band(dst, i),
                        "src_crs": src_crs,
                        "dst_transform": transform,
                        "dst_crs": dst_crs,
                        "resampling": resampling_method,
                        "src_nodata": src_nodata,
                        "dst_nodata": dst_nodata,
                    }
                    if gcps:
                        reproject_kwargs["gcps"] = gcps
                        reproject_kwargs["gcps_crs"] = gcps_crs
                    else:
                        reproject_kwargs["src_transform"] = src.transform

                    reproject(**reproject_kwargs)

            return out_path

    final_path = publish_artifact(cache_key, raster_path, _compute)

    # Read shape back from the (possibly cached) output for the response.
    with rasterio.open(final_path) as out:
        cached_height, cached_width = out.height, out.width
        cached_crs = str(out.crs)

    return {
        "output_path": final_path,
        "target_crs": cached_crs,
        "target_resolution": target_resolution,
        "resolution_unit": resolution_unit,
        "new_shape": [cached_height, cached_width],
        "resampling": resampling,
    }

