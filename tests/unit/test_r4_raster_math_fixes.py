"""R4 评审修复（package F —— raster numerics）：F179 回归。

``raster_calculator`` 的 B 栅格若只有 GCP 地理参考且未对齐到 A 的网格，
``aligned_reader`` 会回退成**原始未重投影**数据集；此前调用方仍按 A 的窗口
读 B —— 输出空间错位却返回成功。必须与 ``raster_change`` 同款结构化拒绝
（``RasterAlignmentError``），而普通仿射 B（对齐 / 需重采样）照常工作。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.control import GroundControlPoint
from rasterio.transform import from_origin

from app.lib.geo_analysis.raster_grid import RasterAlignmentError
from app.lib.geo_analysis.raster_math import raster_calculator

# A：2×2、1° 像元，足迹 lon/lat ∈ [0.5, 2.5]²。GCP-only GeoTIFF 经 rasterio 读回
# 时 crs=None、仿射为恒等（GDAL 默认 geotransform）—— 对齐裁决因 CRS 无法
# 换算而“足迹不可判定”（视作重叠），落到 needs_reproject 而非 incompatible，
# 恰好进入 aligned_reader 的 GCP 回退分支。
_A = np.array([[1.0, 2.0], [3.0, 4.0]], dtype="float32")
_A_TRANSFORM = from_origin(0.5, 2.5, 1.0, 1.0)


def _write_affine(path: Path, arr: np.ndarray, transform, crs: str = "EPSG:4326") -> str:
    with rasterio.open(
        str(path), "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1],
        count=1, dtype="float32", transform=transform, crs=crs,
    ) as dst:
        dst.write(arr.astype("float32"), 1)
    return str(path)


def _write_gcp_only(path: Path, arr: np.ndarray, gcps, crs: str = "EPSG:4326") -> str:
    """仅 GCP 地理参考的 GeoTIFF（无仿射变换；GDAL 默认 geotransform 为恒等）。"""
    with rasterio.open(
        str(path), "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1],
        count=1, dtype="float32",
    ) as dst:
        dst.write(arr.astype("float32"), 1)
        # 写模式 setter 取 (gcps, crs) 二元组；读模式 src.gcps 同样返回二元组。
        dst.gcps = (gcps, crs)
    return str(path)


@pytest.fixture()
def raster_a(tmp_path: Path) -> str:
    return _write_affine(tmp_path / "a.tif", _A, _A_TRANSFORM)


def test_f179_gcp_only_b_is_rejected_before_any_output(raster_a: str, tmp_path: Path):
    """B 的真实位置在 lon 10..11 / lat 39..40（距 A 上千公里），但 GDAL 默认
    恒等仿射让它的足迹“看起来”覆盖 A —— 旧实现据此按 A 的窗口读原始 B。"""
    b = _write_gcp_only(
        tmp_path / "b_gcp.tif",
        np.full((3, 3), 100.0, dtype="float32"),
        [
            GroundControlPoint(row=0, col=0, x=10.0, y=40.0, z=0.0),
            GroundControlPoint(row=0, col=2, x=11.0, y=40.0, z=0.0),
            GroundControlPoint(row=2, col=0, x=10.0, y=39.0, z=0.0),
        ],
    )
    # 夹具自证：B 确实是 GCP-only，且裁决是“需重投影”（非 aligned、非
    # incompatible）—— 即旧实现会走进 GCP 回退、按 A 的窗口读原始 B。
    with rasterio.open(b) as src:
        assert bool(src.gcps[0]) is True
        assert src.transform == rasterio.Affine.identity()
    from app.lib.geo_analysis.raster_grid import RasterGridProfile, decide_alignment

    with rasterio.open(raster_a) as sa, rasterio.open(b) as sb:
        grid_a = RasterGridProfile.from_dataset(sa)
        grid_b = RasterGridProfile.from_dataset(sb)
    decision = decide_alignment(grid_a, grid_b)
    assert decision.status == "needs_reproject"
    assert decision.aligned is False and decision.incompatible is False
    assert grid_b.has_gcps is True

    with pytest.raises(RasterAlignmentError, match="GCP"):
        raster_calculator(raster_a=raster_a, raster_b=b, expression="A + B")
    assert list(tmp_path.glob("*_calc.tif")) == [], "结构化拒绝不得留下错位产物"


def test_f179_rejection_carries_the_alignment_decision(raster_a: str, tmp_path: Path):
    b = _write_gcp_only(
        tmp_path / "b_gcp.tif", np.ones((3, 3), dtype="float32"),
        [GroundControlPoint(0, 0, 10.0, 40.0), GroundControlPoint(2, 2, 11.0, 39.0)],
    )
    with pytest.raises(RasterAlignmentError) as ei:
        raster_calculator(raster_a=raster_a, raster_b=b, expression="A - B")
    assert ei.value.decision is not None
    assert ei.value.decision.aligned is False
    assert ei.value.decision.status == "needs_reproject"


def test_f179_aligned_affine_b_still_works(raster_a: str, tmp_path: Path):
    """普通仿射 B：同网格 → aligned，逐像元精确。"""
    b = _write_affine(tmp_path / "b.tif", np.full((2, 2), 10.0, dtype="float32"), _A_TRANSFORM)
    stats = raster_calculator(raster_a=raster_a, raster_b=b, expression="A + B")
    assert stats["alignment"]["status"] == "aligned"
    with rasterio.open(stats["output_path"]) as out:
        np.testing.assert_allclose(out.read(1), _A + 10.0)


def test_f179_resampled_affine_b_still_works(raster_a: str, tmp_path: Path):
    """普通仿射 B：不同分辨率 → needs_resample（WarpedVRT 虚拟对齐）照常成功。"""
    # 3×3、0.5° 像元：像元中心 (0.75..2.25) —— A 的像元中心 (1.0/2.0) 落在
    # B 像元中心之间，bilinear 取四邻均值；B 为常数 → 输出恒为 A + 7。
    b = _write_affine(
        tmp_path / "b.tif", np.full((4, 4), 7.0, dtype="float32"),
        from_origin(0.5, 2.5, 0.5, 0.5),
    )
    stats = raster_calculator(raster_a=raster_a, raster_b=b, expression="A + B")
    assert stats["alignment"]["status"] == "needs_resample"
    assert stats["pixel_count"] == 4
    with rasterio.open(stats["output_path"]) as out:
        assert out.shape == (2, 2)
        np.testing.assert_allclose(out.read(1), _A + 7.0, atol=1e-6)
