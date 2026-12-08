"""
Temporal Raster Engine.
Performs windowed raster time series analysis (selecting time slices, zonal statistics over AOI,
raster difference, and raster trend analysis) without loading full rasters into memory.
"""

import math
import os
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Union

import numpy as np

from app.lib.cancellation import checkpoint
from app.services.temporal.models import TemporalRasterResult
from app.services.temporal.profiler import parse_value_to_instant

logger = logging.getLogger(__name__)

_MAX_INLINE_CELLS = 1_000_000


def _bounded_inline_array(data: Any) -> np.ndarray:
    """Bound inline values before NumPy may allocate a second large array."""
    if isinstance(data, np.ndarray):
        if data.size > _MAX_INLINE_CELLS:
            raise ValueError("inline temporal raster exceeds cell budget")
    else:
        stack = [(iter([data]), 0)]
        cells = 0
        while stack:
            iterator, depth = stack[-1]
            try:
                value = next(iterator)
            except StopIteration:
                stack.pop()
                continue
            if isinstance(value, (list, tuple)):
                if depth >= 32 or len(value) > _MAX_INLINE_CELLS:
                    raise ValueError("inline temporal raster exceeds cell/depth budget")
                stack.append((iter(value), depth + 1))
            else:
                cells += 1
                if cells > _MAX_INLINE_CELLS:
                    raise ValueError("inline temporal raster exceeds cell budget")
    return np.asarray(data, dtype=float)


def _nodata_valid_mask(arr: np.ndarray, nodata) -> np.ndarray:
    """Boolean mask of *valid* (non-nodata) pixels.

    Handles the NaN-nodata case correctly: ``arr != NaN`` is all-True
    (``NaN != NaN``), so a naive value comparison would treat every pixel as
    valid. Float arrays also exclude *undeclared* NaN pixels. Mirrors
    ``app/lib/geo_analysis/raster_math.py::_nodata_valid_mask`` — the in-repo
    reference implementation (issue #523).
    """
    if nodata is None:
        base = np.ones(arr.shape, dtype=bool)
    elif isinstance(nodata, float) and np.isnan(nodata):
        base = ~np.isnan(arr)
    elif isinstance(nodata, str) and nodata.strip().lower() == "nan":
        # Dict-contract nodata may arrive as the string "nan".
        base = ~np.isnan(arr)
    else:
        base = arr != nodata
    if np.issubdtype(arr.dtype, np.floating):
        base = base & ~np.isnan(arr)
    return base


class TemporalRasterEngine:
    """
    Executes windowed raster time series operations.
    """

    def select_time_slice(
        self,
        raster_series: List[Dict[str, object]],
        start_time: Optional[Union[str, datetime]] = None,
        end_time: Optional[Union[str, datetime]] = None,
        time_field: str = "timestamp",
    ) -> List[Dict[str, object]]:
        """
        Filters a list of raster metadata objects by time range.
        """
        if not raster_series:
            return []

        start_epoch = None
        if start_time is not None:
            if isinstance(start_time, str):
                start_time = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
            if start_time.tzinfo is None:
                start_time = start_time.replace(tzinfo=timezone.utc)
            start_epoch = start_time.timestamp()

        end_epoch = None
        if end_time is not None:
            if isinstance(end_time, str):
                end_time = datetime.fromisoformat(end_time.replace("Z", "+00:00"))
            if end_time.tzinfo is None:
                end_time = end_time.replace(tzinfo=timezone.utc)
            end_epoch = end_time.timestamp()

        selected = []
        for item in raster_series:
            t_val = item.get(time_field) or item.get("time") or item.get("datetime") or item.get("date")
            if t_val is None:
                if start_epoch is None and end_epoch is None:
                    selected.append(item)
                continue

            inst = parse_value_to_instant(t_val, field_name_hint=time_field)
            if inst is None:
                if start_epoch is None and end_epoch is None:
                    selected.append(item)
                continue

            t_epoch = inst[0].epoch_seconds

            match = True
            if start_epoch is not None and t_epoch < start_epoch:
                match = False
            if end_epoch is not None and t_epoch > end_epoch:
                match = False

            if match:
                selected.append(item)

        def epoch(item: Dict[str, object]) -> float:
            value = next((item.get(key) for key in (time_field, "time", "datetime", "date") if item.get(key) is not None), None)
            parsed = parse_value_to_instant(value)
            return parsed[0].epoch_seconds if parsed else float("inf")
        return sorted(selected, key=epoch)

    def temporal_raster_statistics(
        self,
        raster_series: List[Dict[str, object]],
        metrics: Optional[List[str]] = None,
        aoi_geometry: Optional[Dict[str, object]] = None,
        raster_path_field: str = "path",
    ) -> Dict[str, object]:
        """
        Calculates windowed zonal statistics for raster series over an AOI.
        """
        metrics = metrics or ["mean", "min", "max", "std"]
        series_stats = []

        for item in raster_series:
            rpath = item.get(raster_path_field) or item.get("raster_path") or item.get("file")
            t_val = item.get("timestamp") or item.get("time") or item.get("datetime") or item.get("date")

            stats_res: Dict[str, object] = {}

            if rpath and isinstance(rpath, str) and os.path.exists(rpath):
                # Use windowed rasterstats zonal_stats. Issue #541: without an
                # AOI the analysis must cover the raster's OWN extent (a
                # scene-covering polygon in the raster's CRS), not a fixed
                # unit square at (0,0)-(1,1) — the square misses most rasters
                # and rasterstats returned all-zero fabricated stats that were
                # fed to the trend as if real. A user-supplied AOI that does
                # not intersect the raster is treated as missing (stats stay
                # empty and the trend step skips the slice) instead of
                # producing zero-value statistics.
                try:
                    from app.lib.geo_analysis.raster_ops import zonal_statistics
                    if aoi_geometry is None:
                        polys = self._scene_aoi(rpath)
                    elif self._aoi_intersects_raster(aoi_geometry, rpath):
                        polys = aoi_geometry
                    else:
                        polys = None
                    if polys is not None:
                        z_res = zonal_statistics(polys, rpath, stats=metrics)
                        if z_res and len(z_res) > 0:
                            stats_res = z_res[0]
                except Exception as e:
                    logger.warning(f"Error computing zonal stats on {rpath}: {e}")

            # Fallback or mock data embedded in item for testing / in-memory raster series.
            # Issue #523: honor the declared nodata sentinel (and NaN) instead of
            # feeding raw sentinels into nanmean/nanmin/nanmax/nanstd; an all-invalid
            # array leaves stats_res empty (same shape as a failed file-path slice,
            # which the trend step skips).
            if not stats_res and "data" in item:
                arr = _bounded_inline_array(item["data"])
                if arr.size > 0:
                    valid = arr[_nodata_valid_mask(arr, item.get("nodata"))]
                    if valid.size > 0:
                        stats_res = {
                            "mean": float(np.mean(valid)),
                            "min": float(np.min(valid)),
                            "max": float(np.max(valid)),
                            "std": float(np.std(valid)),
                        }

            series_stats.append({
                "timestamp": str(t_val) if t_val else None,
                "path": rpath,
                "statistics": stats_res,
            })

        return {
            "total_rasters": len(raster_series),
            "series_statistics": series_stats,
        }

    @staticmethod
    def _scene_aoi(rpath: str) -> Optional[Dict[str, object]]:
        """Scene-covering AOI polygon for a raster, in the raster's own CRS.

        Issue #541: when no AOI is supplied the statistics must cover the
        whole scene. The polygon's CRS is declared so ``zonal_statistics``'
        reprojection is an identity instead of interpreting scene bounds as
        EPSG:4326.
        """
        try:
            import rasterio

            from app.lib.geo_raster.env import rasterio_env

            # Env held for the open's lifetime (runtime property, see
            # geo_raster.env). Raw header-only open kept on purpose: routing
            # through RasterReader.metadata() would add fingerprint block
            # reads to a per-raster hot path — an IO-characteristics change
            # for zero numerical gain.
            with rasterio_env(), rasterio.open(rpath) as src:
                b = src.bounds
                crs = str(src.crs) if src.crs is not None else "EPSG:4326"
        except Exception:
            return None
        ring = [[b.left, b.bottom], [b.right, b.bottom],
                [b.right, b.top], [b.left, b.top], [b.left, b.bottom]]
        return {
            "type": "Feature",
            "properties": {},
            "crs": {"type": "name", "properties": {"name": crs}},
            "geometry": {"type": "Polygon", "coordinates": [ring]},
        }

    def _aoi_intersects_raster(self, aoi_geometry: Dict[str, object], rpath: str) -> bool:
        """True when the AOI (in its own CRS) intersects the raster extent.

        Guards against a non-intersecting AOI producing all-zero zonal
        statistics that get treated as real data (issue #541). On any CRS
        ambiguity, returns True (let ``zonal_statistics`` decide/raise).
        """
        try:
            import rasterio

            from app.lib.geo_raster.env import rasterio_env

            # Env held for the open's lifetime; raw header-only open kept
            # (same rationale as _scene_aoi — no pixel IO today, and
            # RasterReader.metadata() would add fingerprint block reads).
            with rasterio_env(), rasterio.open(rpath) as src:
                aoi_bounds = self._aoi_bounds_in_crs(src, aoi_geometry)
                if aoi_bounds is None:
                    return True
                rb = src.bounds
                return not (
                    aoi_bounds[2] <= rb[0] or aoi_bounds[0] >= rb[2]
                    or aoi_bounds[3] <= rb[1] or aoi_bounds[1] >= rb[3]
                )
        except Exception:
            return True

    def raster_difference(
        self,
        raster_t1: Union[str, Dict[str, object]],
        raster_t2: Union[str, Dict[str, object]],
        aoi_geometry: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        """
        Performs pixel/zonal raster difference (T2 - T1).

        The comparison window is derived from the AOI (or, without an AOI, the
        overlapping bounds of the two rasters) and covers that window in FULL —
        statistics are accumulated block-by-block (bounded memory, #448), never
        by truncating large windows. The two rasters must be CRS/transform
        aligned — otherwise the subtraction would silently compare
        misregistered pixels (previously it read the top-left megapixel of
        src1 only, ignoring both the AOI and src2's grid).
        """
        p1 = raster_t1 if isinstance(raster_t1, str) else raster_t1.get("path", "")
        p2 = raster_t2 if isinstance(raster_t2, str) else raster_t2.get("path", "")

        d1 = raster_t1.get("data") if isinstance(raster_t1, dict) else None
        d2 = raster_t2.get("data") if isinstance(raster_t2, dict) else None

        if d1 is not None and d2 is not None:
            arr1 = _bounded_inline_array(d1)
            arr2 = _bounded_inline_array(d2)
            # Issue #523: the in-memory contract optionally carries declared
            # nodata per side ("nodata" key); mask those sentinels so a nodata
            # pixel cannot masquerade as diff=0 or pollute min/max with
            # (nodata - value) garbage. Pure-NaN inputs behave as before.
            nodata1 = raster_t1.get("nodata") if isinstance(raster_t1, dict) else None
            nodata2 = raster_t2.get("nodata") if isinstance(raster_t2, dict) else None
            diff = arr2 - arr1
            valid = diff[
                _nodata_valid_mask(arr1, nodata1)
                & _nodata_valid_mask(arr2, nodata2)
                & ~np.isnan(diff)
            ]
            if valid.size == 0:
                nan = float("nan")
                return {
                    "mean_difference": nan,
                    "min_difference": nan,
                    "max_difference": nan,
                    "std_difference": nan,
                    "pixel_count": int(diff.size),
                }
            return {
                "mean_difference": float(np.mean(valid)),
                "min_difference": float(np.min(valid)),
                "max_difference": float(np.max(valid)),
                "std_difference": float(np.std(valid)),
                "pixel_count": int(diff.size),
            }

        if p1 and p2 and os.path.exists(p1) and os.path.exists(p2):
            try:
                import rasterio

                from app.lib.geo_raster.env import rasterio_env

                # Env held for the lifetime of BOTH opens (runtime property,
                # ADR-0089). Raw opens kept on purpose — routing through
                # RasterReader/ read_window is NOT numerics-neutral here:
                # read_window's bounds guard raises RasterReaderError (a
                # ValueError) where today an edge sub-window surfaces as a
                # rasterio error caught below → empty difference; converting
                # that into a re-raised ValueError would change results for
                # boundary AOIs. The streamed block loop stays byte-identical.
                with rasterio_env():
                    with rasterio.open(p1) as src1, rasterio.open(p2) as src2:
                        self._validate_alignment(src1, src2)
                        window = self._difference_window(src1, src2, aoi_geometry)
                        if window is None or window.width <= 0 or window.height <= 0:
                            # AOI / overlap does not intersect either raster.
                            return self._empty_difference()
                        result = self._streamed_difference_stats(src1, src2, window)
                        result["analyzed_window"] = {
                            "col_off": int(window.col_off),
                            "row_off": int(window.row_off),
                            "width": int(window.width),
                            "height": int(window.height),
                        }
                        return result
            except ValueError:
                raise
            except Exception as e:
                logger.warning(f"Error computing raster difference: {e}")

        return self._empty_difference()

    # Per-side block size for difference reads (#448): the FULL AOI∩overlap
    # window is processed block-by-block so peak memory stays
    # O(_DIFF_BLOCK_SIZE²) even for windows far larger than 1024×1024 —
    # no silent truncation of large windows.
    _DIFF_BLOCK_SIZE = 1024

    @classmethod
    def _streamed_difference_stats(cls, src1, src2, window) -> Dict[str, object]:
        """Nodata-aware difference statistics over the full window, accumulated
        over fixed-size rasterio sub-windows (bounded memory, #448).

        A pixel counts only when both sides hold real data: the declared
        nodata sentinels of either raster (``src*.nodata``) and any NaN are
        excluded from the difference statistics (issue #523) — previously only
        NaN was masked, so a two-nodata pixel contributed diff=0 and a
        one-nodata pixel contributed ``nodata - value`` garbage to
        mean/min/max/std. ``pixel_count`` stays the total analyzed pixels.

        Moments are combined with Chan's parallel algorithm so the streamed
        mean/std match a brute-force full-window masked np.mean/np.std; an
        entirely-invalid window yields NaN stats (same as the previous
        full-array behavior) without per-block RuntimeWarnings.
        """
        from rasterio.windows import Window

        # Nodata is raster-wide; read it once per file, not per block.
        nodata1 = src1.nodata
        nodata2 = src2.nodata

        bs = cls._DIFF_BLOCK_SIZE
        row0, col0 = int(window.row_off), int(window.col_off)
        width, height = int(window.width), int(window.height)

        total = 0
        n = 0
        mean = 0.0
        m2 = 0.0  # Σ (x − running_mean)²
        mn: Optional[float] = None
        mx: Optional[float] = None

        for r in range(row0, row0 + height, bs):
            for c in range(col0, col0 + width, bs):
                # 协作式取消/deadline 检查点（ADR-0101 D9 §24：长循环必须
                # 可中断；无 token 绑定时这是廉价 no-op）。
                checkpoint()
                w = Window(c, r, min(bs, col0 + width - c), min(bs, row0 + height - r))
                b1 = src1.read(1, window=w).astype(float)
                b2 = src2.read(1, window=w).astype(float)
                diff = b2 - b1
                total += diff.size
                valid = diff[
                    _nodata_valid_mask(b1, nodata1)
                    & _nodata_valid_mask(b2, nodata2)
                    & ~np.isnan(diff)
                ]
                if valid.size == 0:
                    continue
                b_n = int(valid.size)
                b_mean = float(valid.mean())
                b_m2 = float(((valid - b_mean) ** 2).sum())
                # Chan et al. parallel combine of (n, mean, m2) with this block.
                delta = b_mean - mean
                combined = n + b_n
                mean += delta * (b_n / combined)
                m2 += b_m2 + delta * delta * (n * b_n / combined)
                n = combined
                b_mn = float(valid.min())
                b_mx = float(valid.max())
                mn = b_mn if mn is None or b_mn < mn else mn
                mx = b_mx if mx is None or b_mx > mx else mx

        if n == 0:
            nan = float("nan")
            return {
                "mean_difference": nan,
                "min_difference": nan,
                "max_difference": nan,
                "std_difference": nan,
                "pixel_count": total,
            }
        variance = max(m2 / n, 0.0)
        return {
            "mean_difference": float(mean),
            "min_difference": float(mn),
            "max_difference": float(mx),
            "std_difference": float(math.sqrt(variance)),
            "pixel_count": total,
        }

    @staticmethod
    def _empty_difference() -> Dict[str, object]:
        return {
            "mean_difference": None,
            "min_difference": None,
            "max_difference": None,
            "std_difference": None,
            "pixel_count": 0,
            "status": "unavailable",
            "reason": "source_unreadable_or_no_overlap",
        }

    @staticmethod
    def _validate_alignment(src1, src2) -> None:
        """Rejects CRS/transform-mismatched raster pairs with a clear error.

        Runtime V3/V5：判定全部来自对齐权威模块 ``raster_grid``——
        ``decide_alignment``（内部即 ``grids_align``）做主裁决，本地零自制
        比较。差值是"交集窗口"运算，所以权威模块为其定义的接受边界是弱判定
        ``same_georeferencing``（CRS+仿射一致，宽高可不同——交集窗口逐像元
        仍然配准；纯逐像元运算必须用强判定 ``grids_align``）。语义保持：
        CRS 不同、或仿射六参数超出 1e-6 相对容差 → 结构化拒绝，绝不静默
        减去错位的像元。
        """
        from app.lib.geo_analysis.raster_grid import (
            RasterGridProfile,
            decide_alignment,
            same_georeferencing,
        )

        g1 = RasterGridProfile.from_dataset(src1)
        g2 = RasterGridProfile.from_dataset(src2)

        decision = decide_alignment(g1, g2)
        if decision.aligned:
            return
        aligned_weak, weak_reason = same_georeferencing(g1, g2)
        if aligned_weak:
            # 同 CRS+仿射、仅宽高不同（或足迹无交集）：窗口交集推导
            # （_difference_window）会收敛为合法窗口或空结果，不在此拒绝。
            return
        if weak_reason.startswith("crs") or decision.status == "needs_reproject":
            raise ValueError(
                f"Raster CRS mismatch in difference: {src1.crs} vs {src2.crs}. "
                "Refusing to subtract misaligned rasters."
            )
        raise ValueError(
            f"Raster transform mismatch in difference: {tuple(src1.transform)} "
            f"vs {tuple(src2.transform)}. "
            "Refusing to subtract rasters with different pixel grids."
        )

    @staticmethod
    def _aoi_bounds_in_crs(src, aoi_geometry: Optional[Dict[str, object]]) -> Optional[tuple]:
        """Returns AOI bounds in the raster's CRS (or None when not usable)."""
        if not aoi_geometry:
            return None
        try:
            from rasterio.features import bounds as geom_bounds
            geom = aoi_geometry.get("geometry") if aoi_geometry.get("type") == "Feature" else aoi_geometry
            if geom.get("type") == "FeatureCollection":
                boxes = [geom_bounds(f) for f in geom.get("features", []) if f.get("geometry")]
                if not boxes:
                    return None
                aoi_bounds = (
                    min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes),
                )
            else:
                aoi_bounds = geom_bounds(geom)
        except Exception:
            return None
        if src.crs is not None:
            aoi_crs = (
                aoi_geometry.get("crs", {}).get("properties", {}).get("name", "EPSG:4326")
                if isinstance(aoi_geometry, dict) else "EPSG:4326"
            )
            if str(src.crs) != aoi_crs:
                try:
                    from rasterio.warp import transform_bounds
                    aoi_bounds = transform_bounds(aoi_crs, str(src.crs), *aoi_bounds, densify_pts=21)
                except Exception:
                    return None
        return aoi_bounds

    def _difference_window(self, src1, src2, aoi_geometry) -> Any:
        """Pixel window covering AOI ∩ raster bounds (both rasters, aligned).

        Without an AOI, falls back to the overlap of the two rasters' bounds.
        Both rasters share one window because alignment is validated first.
        """
        from rasterio.windows import Window

        if aoi_geometry:
            bounds = self._aoi_bounds_in_crs(src1, aoi_geometry)
        else:
            b1, b2 = src1.bounds, src2.bounds
            bounds = (
                max(b1[0], b2[0]), max(b1[1], b2[1]),
                min(b1[2], b2[2]), min(b1[3], b2[3]),
            )
        if bounds is None:
            return None
        minx, miny, maxx, maxy = bounds
        if maxx <= minx or maxy <= miny:
            return None

        inv = ~src1.transform
        corners = [
            inv * (minx, miny), inv * (minx, maxy),
            inv * (maxx, miny), inv * (maxx, maxy),
        ]
        col_min = min(c[0] for c in corners)
        row_min = min(c[1] for c in corners)
        col_max = max(c[0] for c in corners)
        row_max = max(c[1] for c in corners)

        # Clip to the raster extent.
        col_min = max(0.0, col_min)
        row_min = max(0.0, row_min)
        col_max = min(float(src1.width), col_max)
        row_max = min(float(src1.height), row_max)
        if col_max <= col_min or row_max <= row_min:
            return None

        # #448: the FULL window — no size cap. Memory is bounded instead by
        # block-looped reads in _streamed_difference_stats; truncating here
        # silently reported statistics for a top-left megapixel crop of large
        # AOIs.
        width = int(math.ceil(col_max - col_min))
        height = int(math.ceil(row_max - row_min))
        return Window(int(math.floor(col_min)), int(math.floor(row_min)), width, height)

    def raster_trend_over_aoi(
        self,
        raster_series: List[Dict[str, object]],
        aoi_geometry: Optional[Dict[str, object]] = None,
        raster_path_field: str = "path",
        stats_info: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        """
        Computes trend line (slope, intercept, direction) of AOI zonal mean across raster time series.

        ``stats_info`` may carry a precomputed ``temporal_raster_statistics``
        result (as produced by ``execute_raster_analysis``) so the zonal
        statistics pass is not re-run for the trend step — previously every
        raster was opened and statistically summarized twice per request.
        """
        if stats_info is None:
            stats_info = self.temporal_raster_statistics(
                raster_series=raster_series,
                metrics=["mean"],
                aoi_geometry=aoi_geometry,
                raster_path_field=raster_path_field,
            )

        timestamps = []
        means = []
        skipped: List[Dict[str, object]] = []

        for idx, entry in enumerate(stats_info["series_statistics"]):
            # #458: a missing/failed raster yields empty statistics — it must
            # be SKIPPED and reported, not contribute a fabricated mean 0.0
            # that drags the trend toward a confident "stable" verdict.
            m_val = (entry.get("statistics") or {}).get("mean")
            if m_val is None:
                skipped.append({
                    "index": idx,
                    "timestamp": entry.get("timestamp"),
                    "path": entry.get("path"),
                    "reason": "missing_or_failed_statistics",
                })
                continue
            try:
                m_val = float(m_val)
            except (TypeError, ValueError):
                skipped.append({
                    "index": idx,
                    "timestamp": entry.get("timestamp"),
                    "path": entry.get("path"),
                    "reason": "non_numeric_mean",
                })
                continue
            if not math.isfinite(m_val):
                skipped.append({
                    "index": idx,
                    "timestamp": entry.get("timestamp"),
                    "path": entry.get("path"),
                    "reason": "non_finite_mean",
                })
                continue
            t_val = entry.get("timestamp") or f"t_{idx}"
            timestamps.append(str(t_val))
            means.append(m_val)

        from app.services.temporal.trend import TemporalTrendEngine
        trend_eng = TemporalTrendEngine()
        # Issue #541: zero data points must not produce a confident "stable"
        # verdict (slope 0.0, r_squared 1.0 for fabricated zeros). Report
        # direction "unknown" instead — the analysis had nothing to fit.
        if not means:
            return {
                "timestamps": timestamps,
                "means": means,
                "slope": 0.0,
                "intercept": 0.0,
                "r_squared": 0.0,
                "direction": "unknown",
                "skipped_slices": skipped,
            }
        trend_res = trend_eng.analyze_trend(
            data=means, metric_name="raster_mean", timestamps=timestamps
        )

        result = {
            "timestamps": timestamps,
            "means": means,
            "slope": trend_res.slope,
            "intercept": trend_res.intercept,
            "r_squared": trend_res.r_squared,
            "direction": trend_res.direction,
            # #594: slope is fit on real time (per year) when the slice
            # timestamps parse — never a bare per-step number without a unit.
            "slope_unit": trend_res.slope_unit,
        }
        if skipped:
            result["skipped_slices"] = skipped
        return result

    # #454: the temporal_raster tool's `operation` argument selects the
    # analysis branches. "all" (the previous unconditional pipeline) stays the
    # default so existing callers keep their result shape.
    _RASTER_OPERATIONS = ("all", "difference", "mean", "trend")

    def execute_raster_analysis(
        self,
        raster_series: List[Dict[str, object]],
        start_time: Optional[Union[str, datetime]] = None,
        end_time: Optional[Union[str, datetime]] = None,
        aoi_geometry: Optional[Dict[str, object]] = None,
        operation: str = "all",
    ) -> TemporalRasterResult:
        """
        High-level raster analysis pipeline.

        ``operation`` selects the branches (#454): "all" (default) runs the
        full statistics + trend + difference pipeline; "difference", "trend"
        and "mean" run only the requested analysis (statistics are always
        computed — the trend branch reuses them).
        """
        op = (operation or "all").strip().lower()
        if op not in self._RASTER_OPERATIONS:
            raise ValueError(
                f"Unsupported temporal raster operation '{operation}'. "
                f"Available operations: {list(self._RASTER_OPERATIONS)}"
            )

        selected_slices = self.select_time_slice(raster_series, start_time, end_time)
        # Single statistics pass; the trend step reuses these results instead of
        # re-opening every raster and recomputing the zonal statistics.
        stats = self.temporal_raster_statistics(selected_slices, aoi_geometry=aoi_geometry)

        trend = None
        if op in ("all", "trend"):
            trend = self.raster_trend_over_aoi(
                selected_slices, aoi_geometry=aoi_geometry, stats_info=stats
            )

        diff = None
        if op in ("all", "difference") and len(selected_slices) >= 2:
            diff = self.raster_difference(selected_slices[0], selected_slices[-1], aoi_geometry)

        # ADR-0101 D9（V6 §21）：结果 metadata 显式披露对齐/时间序事实 ——
        # 此前 TemporalRasterResult.metadata 从未被填充。
        # 诚实披露：select_time_slice 只过滤、保持输入顺序（不排序）——
        # 「first/last slice」是输入序端点，不必然是时间极值（评审 MAJOR）。
        from datetime import datetime as _dt
        from datetime import timezone as _tz

        def _ts(item):
            if not isinstance(item, dict):
                return None
            for key in ("timestamp", "time", "datetime", "date"):
                v = item.get(key)
                if v is not None:
                    return str(v)
            return None

        return TemporalRasterResult(
            selected_slices=selected_slices,
            raster_statistics=stats,
            raster_difference=diff,
            raster_trend=trend,
            metadata={
                "time_order": "timestamp_ascending_unknown_last",
                "excluded_slice_count": len(raster_series) - len(selected_slices),
                "slice_count": len(selected_slices),
                "first_slice_ts": _ts(selected_slices[0]) if selected_slices else None,
                "last_slice_ts": _ts(selected_slices[-1]) if selected_slices else None,
                "alignment_authority": "app.lib.geo_analysis.raster_grid",
                "nodata_policy": "declared_nodata_and_nan_excluded",
                "generated_at": _dt.now(_tz.utc).isoformat(),
            },
        )
