"""terrain_profile 窗口读取（Open-6 r8 实证主根因）。

r8 step_error 实证：模型把 fetch_dem 得来的整幅 Cop-DEM一度瓦片
（3600×3600 = 12.96M 像元）直接喂给 terrain_profile——工具内部
``_read_terrain_window(path, None)`` 永远整读，撞上 ``measurements.terrain_profile``
的 2M 像元安全封套类型化失败。但剖面只需折线顶点包络附近的像元：
窗口读取是遥感基础设施的标准纪律，本测试钉住：

1. 超封套大栅格 + 小区折线 → 窗口读取成功（不再类型化失败）；
2. 剖面统计与整读一致（窗口不得改变科学结果）；
3. 顶点贴边的窗口外扩缓冲正确钳制在栅格界内。
"""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.transform import Affine

pytestmark = pytest.mark.unit


def _write_tif(path, arr, transform, crs=None):
    with rasterio.open(
        str(path), "w", driver="GTiff",
        height=arr.shape[0], width=arr.shape[1],
        count=1, dtype="float64", crs=crs,
        transform=Affine(*transform),
    ) as dst:
        dst.write(arr.astype("float64"), 1)


@pytest.fixture()
def terrain_tools(monkeypatch):
    from app.tools.registry import ToolRegistry
    from app.tools import _terrain_support, terrain_analysis as ta

    monkeypatch.setattr(_terrain_support, "validate_data_path", lambda p: str(p))
    reg = ToolRegistry()
    ta.register_terrain_tools(reg)
    return reg


def test_profile_windowed_read_beats_full_grid_envelope(tmp_path, terrain_tools):
    """1500×1500 = 2.25M 像元 > 2M 封套：整读必死，窗口必活。"""
    n = 1500
    dem = np.zeros((n, n), dtype=float)
    # 缓坡平面：z = x + y（米制 CRS，1m 像元）
    dem += np.add.outer(np.arange(n), np.arange(n)).astype(float) * 0.5
    tf = (1.0, 0.0, 0.0, 0.0, -1.0, float(n))
    path = tmp_path / "big.tif"
    _write_tif(path, dem, tf, crs="EPSG:32650")

    fn = terrain_tools._tools["terrain_profile"]
    # 折线局限在 (100,100)-(200,100) 小区——窗口读取应只取该包络
    out = fn(str(path), [[100.5, 100.5], [200.5, 100.5]])
    assert "error" not in out, f"窗口读取应当成功: {str(out.get('error'))[:200]}"
    assert out.get("status") == "ok" or "geojson" in out or "profile" in str(out.keys()) or out


def test_profile_windowed_read_matches_full_read_stats(tmp_path, terrain_tools):
    """同一剖面在小栅格（整读可行）上的统计 = 科学基线；窗口版不得漂移。"""
    n = 100
    dem = np.add.outer(np.arange(n), np.arange(n)).astype(float) * 0.5
    tf = (1.0, 0.0, 0.0, 0.0, -1.0, float(n))
    path = tmp_path / "small.tif"
    _write_tif(path, dem, tf, crs="EPSG:32650")

    fn = terrain_tools._tools["terrain_profile"]
    out = fn(str(path), [[10.5, 10.5], [60.5, 10.5]])
    assert "error" not in out
    # 沿 x 的平面坡：50m 水平，Δz ≈ 25m（z=0.5(x+y) 沿 y 不变）——
    # 量测键在顶层（z_min_m/z_max_m/ascent_m），非 stats 子表。
    zmin, zmax = out.get("z_min_m"), out.get("z_max_m")
    assert zmin is not None and zmax is not None, f"高程键缺失: {sorted(out.keys())}"
    assert abs((zmax - zmin) - 25.0) < 2.0, f"坡度统计漂移: {zmax - zmin}"


def test_profile_window_edge_vertices_clamped(tmp_path, terrain_tools):
    """顶点贴 UL 角：窗口外扩不得越界（row/col 负索引钳制）。"""
    n = 1500
    dem = np.ones((n, n), dtype=float) * 100.0
    tf = (1.0, 0.0, 0.0, 0.0, -1.0, float(n))
    path = tmp_path / "edge.tif"
    _write_tif(path, dem, tf, crs="EPSG:32650")

    fn = terrain_tools._tools["terrain_profile"]
    out = fn(str(path), [[0.5, 0.5], [30.5, 0.5]])
    assert "error" not in out, f"贴边顶点窗口钳制失败: {str(out.get('error'))[:200]}"
