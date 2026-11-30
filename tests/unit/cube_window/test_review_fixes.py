"""R1 review 修复回归（GOAL-20261129-05）。

P0-1：V6 cube nodata 必须进掩膜（compare/point-series）—— 绝不当数据；
P1-2：compare 按变量自身 dims 定位 time 轴（(band,time,y,x) 不错位）；
P1-3：point-series 对无 time 轴变量 typed 拒绝（不 500）；
P1-4：freeze 多变目 typed 拒绝（单波段表达契约，不静默丢弃）。
"""
from __future__ import annotations

import uuid

import numpy as np
import pytest

from app.services.lakehouse.cube_compare import (
    compare_cube_times,
    cube_point_series,
)
from app.services.lakehouse.cube_freeze import freeze_cube_comparison
from app.services.lakehouse.cube_window import (
    CubeWindowError,
    invalidate_cube_window_cache,
)
from tests.unit.cube_window.conftest import build_labeled_cube

pytestmark = pytest.mark.asyncio


@pytest.fixture()
def store_root(tmp_path, monkeypatch):
    import app.services.mapspec.store as store_module

    root = tmp_path / "mapspec_store"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(store_module, "BASE_STORAGE_DIR", root, raising=False)
    return root


@pytest.fixture()
def owner_root(tmp_path, monkeypatch):
    root = tmp_path / "raster_owner"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "app.services.scoped_raster_paths.scoped_raster_roots",
        lambda **kwargs: [root, tmp_path],
    )
    monkeypatch.setattr(
        "app.services.session_data_protocol._conversation_owner_kind",
        lambda sid: "none",
    )
    return root


# ── P0-1：V6 nodata 掩膜 ─────────────────────────────────────────────


async def test_v6_nodata_masked_in_compare(data_dir):
    """V6 cube（band attrs 携带 nodata）含 nodata 像元 → 比较掩膜，
    回执 nodata_masked_pixels > 0，差值里绝不出现哨兵值。"""
    from app.services.lakehouse.cube_service import build_session_cube

    sess = "sess-r1-nodata-" + uuid.uuid4().hex[:8]
    src = data_dir / "src"
    src.mkdir(parents=True, exist_ok=True)
    h = w = 8
    slices = []
    for step in (0.0, 100.0, 200.0):
        path = src / f"n{int(step)}.tif"
        arr = (np.add.outer(np.arange(h) * 10.0, np.arange(w)) + step)
        arr[3, 3] = -9999.0  # nodata 哨兵像元（每步同一位置）
        import rasterio
        from rasterio.transform import from_origin

        with rasterio.open(
            path, "w", driver="GTiff", width=w, height=h, count=1,
            dtype="float32", crs="EPSG:4326",
            transform=from_origin(100.0, 50.0, 1.0, 1.0), nodata=-9999.0,
        ) as dst:
            dst.write(arr.astype("float32"), 1)
        slices.append({"time": f"2024-0{int(step / 100) + 1}",
                       "source": str(path)})
    cube = await build_session_cube(sess, time_sources=slices, title="nodata-cube")
    invalidate_cube_window_cache()
    receipt = await compare_cube_times(
        sess, cube["ref"],
        time_a="2024-01", time_b="2024-02",
        bbox=[100.0, 42.0, 108.0, 50.0], operation="difference",
    )
    var = receipt["variables"]["b1"]
    assert var["nodata_masked_pixels"] >= 1, var
    assert var["valid_pixels"] < var["total_pixels"]
    arr = np.asarray(receipt["data"]["b1"])
    # 掩膜像元 = NaN，其余 = 100（步进差）
    assert np.isnan(arr[3, 3])
    finite = arr[np.isfinite(arr)]
    assert finite.size > 0 and np.allclose(finite, 100.0)
    # 哨兵值绝不作为数据出现在差值里
    assert not np.any(arr == -9999.0)


async def test_v6_nodata_masked_in_series(data_dir):
    """point-series：nodata 步 → null（不是 -9999 测量值）。"""
    import rasterio
    from rasterio.transform import from_origin

    from app.services.lakehouse.cube_service import build_session_cube

    sess = "sess-r1-series-" + uuid.uuid4().hex[:8]
    src = data_dir / "src"
    src.mkdir(parents=True, exist_ok=True)
    h = w = 8
    slices = []
    for step in (0.0, 100.0, 200.0):
        path = src / f"s{int(step)}.tif"
        arr = (np.add.outer(np.arange(h) * 10.0, np.arange(w)) + step)
        if step == 100.0:
            arr[1, 1] = -9999.0  # 中间步缺测
        with rasterio.open(
            path, "w", driver="GTiff", width=w, height=h, count=1,
            dtype="float32", crs="EPSG:4326",
            transform=from_origin(100.0, 50.0, 1.0, 1.0), nodata=-9999.0,
        ) as dst:
            dst.write(arr.astype("float32"), 1)
        slices.append({"time": f"2024-0{int(step / 100) + 1}",
                       "source": str(path)})
    cube = await build_session_cube(sess, time_sources=slices, title="gap-cube")
    receipt = await cube_point_series(sess, cube["ref"], lon=101.5, lat=48.5)
    values = receipt["variables"]["b1"]["values"]
    # cell(1,1)：步 0 → 11；步 1 → nodata → null；步 2 → 211
    assert values[0] == pytest.approx(11.0)
    assert values[1] is None
    assert values[2] == pytest.approx(211.0)
    assert receipt["variables"]["b1"]["nodata"] == -9999.0


# ── P1-2：time 轴按变量 dims 定位 ────────────────────────────────────


async def test_compare_time_axis_by_variable_dims(data_dir):
    """(band, time, y, x) 变量：compare 必须沿 time 轴（第 1 轴）切帧，
    绝不是把 band 0/1 当两期。"""
    from app.services.artifact_registry import cube_store_path, register_artifact
    from app.services.lakehouse.cube_store import write_labeled_cube

    sess = "sess-r1-axis-" + uuid.uuid4().hex[:8]
    h, w, t, b = 4, 4, 2, 2
    ref = "ref:cube/axiscube00000001"
    store = cube_store_path(sess, ref)
    store.parent.mkdir(parents=True, exist_ok=True)
    ys = [50.0 - (i + 0.5) for i in range(h)]
    xs = [100.0 + (j + 0.5) for j in range(w)]
    times = ["2024-01", "2024-02"]
    # (band, time, y, x)：band0 = 1，band1 = 2（常量）；time 步进 +100
    # → 沿 time 轴的差值恒 100。time 是第 1 轴（非 0）—— 旧实现按第 0
    # 轴切片会错拿 band 0/1 当两期（差 -1），此即回归目标。
    arr = np.stack([
        np.full((h, w), 1.0 + 0.0 * j) for j in range(b)
    ])  # (band, y, x) 基体
    arr = np.stack([arr + 100.0 * i for i in range(t)], axis=1)  # (band, time, y, x)
    write_labeled_cube(
        {"temp": (["band", "time", "y", "x"], arr)},
        {"time": times, "band": ["b0", "b1"], "y": ys, "x": xs},
        str(store),
        crs="EPSG:4326",
        transform=[1.0, 0.0, 100.0, 0.0, -1.0, 50.0],
        chunks={"time": 1, "band": 1, "y": 2, "x": 2},
    )
    await register_artifact(
        sess, artifact_id=ref, artifact_type="lakehouse_cube",
        producer_capability="lakehouse.cube_build",
        producer_tool="write_labeled_cube",
        descriptor={"feature_count": t},
        metadata={"title": "axis", "times": times, "cube_id": "axiscube00000001"},
    )
    invalidate_cube_window_cache()
    receipt = await compare_cube_times(
        sess, ref, time_a="2024-01", time_b="2024-02",
        bbox=[100.0, 48.0, 103.0, 50.0], variables=["temp"],
        operation="difference",
    )
    out = np.asarray(receipt["data"]["temp"])
    # 沿 time 轴差：band0 → 100，band1 → 100（错位语义会给出 1-2=-1）。
    # 输出形状 = (band, y, x) = (2, 2, 3)（bbox [100,48,103,50] 的 extent 窗）。
    assert out.shape == (2, 2, 3)
    np.testing.assert_allclose(out, 100.0)
    assert receipt["variables"]["temp"]["valid_pixels"] == 12


# ── P1-3：无 time 轴变量 typed 拒绝 ──────────────────────────────────


async def test_point_series_time_less_variable_typed(data_dir):
    """静态变量（dims=(y,x)）→ typed 拒绝（不是 500/假常数序列）。"""
    from app.services.artifact_registry import cube_store_path, register_artifact
    from app.services.lakehouse.cube_store import write_labeled_cube

    sess = "sess-r1-static-" + uuid.uuid4().hex[:8]
    h, w = 4, 4
    ref = "ref:cube/staticvar0000001"
    store = cube_store_path(sess, ref)
    store.parent.mkdir(parents=True, exist_ok=True)
    ys = [50.0 - (i + 0.5) for i in range(h)]
    xs = [100.0 + (j + 0.5) for j in range(w)]
    times = ["2024-01", "2024-02"]
    write_labeled_cube(
        {"mask": (["y", "x"], np.ones((h, w), dtype="uint8")),
         "temp": (["time", "y", "x"],
                  np.full((2, h, w), 5.0, dtype="float32"))},
        {"time": times, "y": ys, "x": xs},
        str(store),
        crs="EPSG:4326",
        transform=[1.0, 0.0, 100.0, 0.0, -1.0, 50.0],
        chunks={"time": 1, "y": 2, "x": 2},
    )
    await register_artifact(
        sess, artifact_id=ref, artifact_type="lakehouse_cube",
        producer_capability="lakehouse.cube_build",
        producer_tool="write_labeled_cube",
        descriptor={"feature_count": 2},
        metadata={"title": "static-var", "times": times,
                  "cube_id": "staticvar0000001"},
    )
    with pytest.raises(CubeWindowError) as ei:
        await cube_point_series(sess, ref, lon=101.5, lat=48.5,
                                variables=["mask"])
    assert ei.value.code == "CUBE_WINDOW_BBOX_INVALID"
    # 有时相的变量仍可正常读（显式选变量 —— 缺省全集会含 mask 而拒绝）
    receipt = await cube_point_series(sess, ref, lon=101.5, lat=48.5,
                                      variables=["temp"])
    assert receipt["variables"]["temp"]["values"] == [5.0, 5.0]


# ── P1-4：freeze 多变目 typed 拒绝 ───────────────────────────────────


async def test_freeze_multi_variable_typed_refusal(data_dir, store_root, owner_root):
    """两变量 freeze → typed 拒绝（单波段表达契约；不静默丢弃）。"""
    sess = "sess-r1-freeze-" + uuid.uuid4().hex[:8]
    cube = await build_labeled_cube(sess, data_dir)
    with pytest.raises(CubeWindowError) as ei:
        await freeze_cube_comparison(
            sess, cube["ref"],
            time_a="2024-01", time_b="2024-02",
            bbox=[100.0, 48.0, 103.0, 50.0],
            variables=["temp", "quality_mask"],
            operation="difference",
        )
    assert ei.value.code == "CUBE_WINDOW_VARIABLE_UNKNOWN"
    # 单变量照常冻结
    receipt = await freeze_cube_comparison(
        sess, cube["ref"],
        time_a="2024-01", time_b="2024-02",
        bbox=[100.0, 48.0, 103.0, 50.0],
        variables=["temp"],
        operation="difference",
        mutation_id="r1-freeze-0001",
    )
    assert receipt["committed"] is True


# ── R2 补充：P3-2 CRS 别名 / P3-3 多 band 序列披露 ──────────────────


async def test_point_series_crs_alias(data_dir):
    """point-series 的 crs 别名归一（裸 "4326" 不再得到误导性 422）。"""
    sess = "sess-r2-alias-" + uuid.uuid4().hex[:8]
    cube = await build_labeled_cube(sess, data_dir)
    receipt = await cube_point_series(sess, cube["ref"], lon=101.5, lat=48.5,
                                      crs="4326")
    assert receipt["variables"]["temp"]["values"] == pytest.approx(
        [11.0, 111.0])


async def test_point_series_multi_band_typed(data_dir):
    """(band,time,y,x) 变量 → typed 拒绝（不静默读 band0 —— R2 P3-3）。"""
    from app.services.artifact_registry import cube_store_path, register_artifact
    from app.services.lakehouse.cube_store import write_labeled_cube

    sess = "sess-r2-band-" + uuid.uuid4().hex[:8]
    h, w, t, b = 4, 4, 2, 2
    ref = "ref:cube/bandseries000001"
    store = cube_store_path(sess, ref)
    store.parent.mkdir(parents=True, exist_ok=True)
    ys = [50.0 - (i + 0.5) for i in range(h)]
    xs = [100.0 + (j + 0.5) for j in range(w)]
    times = ["2024-01", "2024-02"]
    arr = np.stack([np.full((h, w), 1.0 + j) for j in range(b)])
    arr = np.stack([arr + 100.0 * i for i in range(t)], axis=1)
    write_labeled_cube(
        {"temp": (["band", "time", "y", "x"], arr)},
        {"time": times, "band": ["b0", "b1"], "y": ys, "x": xs},
        str(store),
        crs="EPSG:4326",
        transform=[1.0, 0.0, 100.0, 0.0, -1.0, 50.0],
        chunks={"time": 1, "band": 1, "y": 2, "x": 2},
    )
    await register_artifact(
        sess, artifact_id=ref, artifact_type="lakehouse_cube",
        producer_capability="lakehouse.cube_build",
        producer_tool="write_labeled_cube",
        descriptor={"feature_count": t},
        metadata={"title": "band-series", "times": times,
                  "cube_id": "bandseries000001"},
    )
    with pytest.raises(CubeWindowError) as ei:
        await cube_point_series(sess, ref, lon=101.5, lat=48.5,
                                variables=["temp"])
    assert ei.value.code == "CUBE_WINDOW_BBOX_INVALID"
    assert "band" in str(ei.value)
