"""跨时相/变量定量比较契约测试（GOAL-20261129-05 WP3 / J1 oracle 后半）。

已知值立方手算：difference / relative_change / ratio 逐值对照；
nodata 联合掩膜、除零 NaN 诚实、单位声明披露、未知时相/变量 typed、
点序列全时相（缺步 null 不补值）。
"""
from __future__ import annotations

import numpy as np
import pytest

from app.services.lakehouse.cube_compare import (
    cube_point_series,
    compare_cube_times,
)
from app.services.lakehouse.cube_window import (
    CubeWindowError,
    invalidate_cube_window_cache,
)

pytestmark = pytest.mark.asyncio

# fixture 立方值：temp[t] = 100*t + r*10 + c；quality_mask = 1 (nodata 255)


async def test_compare_difference_oracle(cube_labeled):
    invalidate_cube_window_cache()
    receipt = await compare_cube_times(
        "sess-win", cube_labeled["ref"],
        time_a="2024-01", time_b="2024-02",
        bbox=[100.0, 48.0, 103.0, 50.0],
        variables=["temp"],
        operation="difference",
    )
    assert receipt["operation"] == "difference"
    arr = np.asarray(receipt["data"]["temp"])
    # 手算：B - A = 100（同网格步进 100）逐像元恒 100
    np.testing.assert_allclose(arr, np.full((2, 3), 100.0))
    var = receipt["variables"]["temp"]
    assert var["valid_pixels"] == 6
    assert var["nan_pixels"] == 0
    assert var["units"] == "K"
    assert var["unit_of_result"] == "delta K"
    assert receipt["grid"]["comparison_scale"].startswith("source-native")
    assert receipt["selection"]["touched_chunks"] >= 1


async def test_compare_relative_change_oracle(cube_v6):
    invalidate_cube_window_cache()
    # V6 梯度：r*10+c（步 0/100/200）→ 相对变化 (B-A)/|A| = 100/A
    receipt = await compare_cube_times(
        "sess-win", cube_v6["ref"],
        time_a="2024-01", time_b="2024-02",
        bbox=[100.0, 48.0, 103.0, 50.0],
        operation="relative_change",
    )
    arr = np.asarray(receipt["data"]["b1"])
    a = (np.add.outer(np.arange(2) * 10.0, np.arange(3))).astype("float64")
    expect = np.where(a != 0, 100.0 / np.where(a == 0, np.nan, a), np.nan)
    np.testing.assert_allclose(arr, expect, rtol=1e-6)


async def test_compare_ratio_zero_baseline_nan_honest(cube_labeled):
    """零基像元 → NaN（绝不补 0/1）并在回执披露。"""
    invalidate_cube_window_cache()
    receipt = await compare_cube_times(
        "sess-win", cube_labeled["ref"],
        time_a="2024-01", time_b="2024-02",
        bbox=[100.0, 48.0, 103.0, 50.0],
        variables=["temp"], operation="ratio",
    )
    arr = np.asarray(receipt["data"]["temp"])
    a = np.add.outer(np.arange(2) * 10.0, np.arange(3)).astype("float64") + 0.0
    expect = np.where(a != 0, (a + 100.0) / np.where(a == 0, np.nan, a), np.nan)
    np.testing.assert_allclose(arr, expect)
    assert receipt["variables"]["temp"]["nan_pixels"] == int(
        np.isnan(expect).sum()
    )
    print("WARNINGS:", receipt["warnings"])
    assert any("NaN" in w for w in receipt["warnings"])


async def test_compare_time_unknown_typed(cube_labeled):
    with pytest.raises(CubeWindowError) as ei:
        await compare_cube_times(
            "sess-win", cube_labeled["ref"],
            time_a="2024-01", time_b="2024-13",
            bbox=[100.0, 48.0, 103.0, 50.0],
        )
    assert ei.value.code == "CUBE_COMPARE_TIME_UNKNOWN"


async def test_compare_same_step_degenerate_typed(cube_labeled):
    with pytest.raises(CubeWindowError) as ei:
        await compare_cube_times(
            "sess-win", cube_labeled["ref"],
            time_a="2024-02", time_b="2024-02",
            bbox=[100.0, 48.0, 103.0, 50.0],
        )
    assert ei.value.code == "CUBE_COMPARE_TIME_UNKNOWN"


async def test_compare_operation_unknown_typed(cube_labeled):
    with pytest.raises(CubeWindowError) as ei:
        await compare_cube_times(
            "sess-win", cube_labeled["ref"],
            time_a="2024-01", time_b="2024-02",
            bbox=[100.0, 48.0, 103.0, 50.0], operation="divide",
        )
    assert ei.value.code == "CUBE_COMPARE_OPERATION_UNKNOWN"


async def test_compare_cross_cube_typed(cube_labeled):
    with pytest.raises(CubeWindowError) as ei:
        await compare_cube_times(
            "sess-win", cube_labeled["ref"],
            time_a="2024-01", time_b="2024-02",
            bbox=[100.0, 48.0, 103.0, 50.0],
            ref_b="ref:cube/other00000000001",
        )
    assert ei.value.code == "CUBE_COMPARE_GRID_MISMATCH"


async def test_compare_undeclared_units_honest_warning(cube_v6):
    receipt = await compare_cube_times(
        "sess-win", cube_v6["ref"],
        time_a="2024-01", time_b="2024-02",
        bbox=[100.0, 48.0, 103.0, 50.0],
        operation="difference",
    )
    assert receipt["variables"]["b1"]["units_declared"] is False
    assert any("undeclared" in w for w in receipt["warnings"])


async def test_point_series_full_axis_oracle(cube_v6):
    invalidate_cube_window_cache()
    receipt = await cube_point_series(
        "sess-win", cube_v6["ref"], lon=101.5, lat=48.5,
    )
    # cell(1,1)：全时相 = r*10+c + 100*k → [11, 111, 211]
    assert receipt["cell"]["row"] == 1 and receipt["cell"]["col"] == 1
    assert receipt["cell"]["method"] == "nearest_source_cell_extent"
    assert receipt["variables"]["b1"]["values"] == pytest.approx(
        [11.0, 111.0, 211.0]
    )
    assert receipt["times"] == ["2024-01", "2024-02", "2024-03"]
    assert receipt["grid"]["resolution"]["x"] == 1.0


async def test_point_series_nodata_surfaces_null(tmp_path, data_dir):
    """nodata 步 → null（不补值），逐变量 nodata 披露。"""

    from app.services.artifact_registry import cube_store_path, register_artifact
    from app.services.lakehouse.cube_store import write_labeled_cube

    h, w, t = 4, 4, 3
    ref = "ref:cube/gapseq00000000001"
    store = cube_store_path("sess-win", ref)
    store.parent.mkdir(parents=True, exist_ok=True)
    times = ["2024-01", "2024-02", "2024-03"]
    vals = np.full((t, h, w), 7.0, dtype="float32")
    vals[1, 2, 2] = -9999.0  # 中间步 nodata（typed 缺口）
    ys = [50.0 - (i + 0.5) for i in range(h)]
    xs = [100.0 + (j + 0.5) for j in range(w)]
    write_labeled_cube(
        {"temp": (["time", "y", "x"], vals)},
        {"time": times, "y": ys, "x": xs},
        str(store),
        crs="EPSG:4326",
        transform=[1.0, 0.0, 100.0, 0.0, -1.0, 50.0],
        chunks={"time": 1, "y": 2, "x": 2},
        nodata_per_variable={"temp": -9999.0},
    )
    await register_artifact(
        "sess-win", artifact_id=ref, artifact_type="lakehouse_cube",
        producer_capability="lakehouse.cube_build",
        producer_tool="write_labeled_cube",
        descriptor={"feature_count": t},
        metadata={"title": "gap-seq", "times": times, "cube_id": "gapseq00000000001"},
    )
    receipt = await cube_point_series("sess-win", ref, lon=102.5, lat=47.5)
    assert receipt["variables"]["temp"]["values"] == [7.0, None, 7.0]
    assert receipt["variables"]["temp"]["nodata"] == -9999.0
    assert any("null" in w for w in receipt["warnings"])


async def test_point_series_crs_transform(cube_v6):
    """3857 点 → 4326 cell 命中（CRS 换算 typed 通道）。"""
    from rasterio.warp import transform as warp_transform

    xs, ys = warp_transform("EPSG:4326", "EPSG:3857", [101.5], [48.5])
    receipt = await cube_point_series(
        "sess-win", cube_v6["ref"], lon=float(xs[0]), lat=float(ys[0]),
        crs="EPSG:3857",
    )
    assert receipt["cell"]["row"] == 1 and receipt["cell"]["col"] == 1
    assert receipt["point"]["crs"] == "EPSG:3857"
