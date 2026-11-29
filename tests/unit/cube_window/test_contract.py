"""Cube live-window 契约测试（GOAL-20261129-05 WP1）。

J1 oracle 前半：已知值立方 → 视口读取的窗口/变换/回值/分辨率逐字段
对照独立手算；typed 拒绝路径（反经线/退化/未知标签/未知变量/预算/
跨会话不可见/静态 cube 时相拒绝/声明式降采样 oracle）。
"""
from __future__ import annotations

import numpy as np
import pytest

from app.services.lakehouse.cube_window import (
    CubeWindowError,
    describe_cube_viewport,
    invalidate_cube_window_cache,
    open_cube_viewport,
)

pytestmark = pytest.mark.asyncio


# ── describe（元数据面）───────────────────────────────────────────────


async def test_describe_reports_grid_variables_units(cube_v6, cube_labeled):
    d = await describe_cube_viewport("sess-win", cube_v6["ref"])
    assert d["success"] is True
    assert d["labeled"] is False
    assert d["dims"] == ["time", "band", "y", "x"]
    assert d["shape"] == [3, 1, 8, 8]
    assert d["crs"] == "EPSG:4326"
    assert d["transform"] == [1.0, 0.0, 100.0, 0.0, -1.0, 50.0]
    assert d["resolution"] == {"x": 1.0, "y": 1.0, "units": "cube CRS units"}
    assert d["bounds_cube_crs"] == pytest.approx([100.0, 42.0, 108.0, 50.0])
    assert d["time_labels"] == ["2024-01", "2024-02", "2024-03"]
    b1 = d["variables"]["b1"]
    assert b1["dtype"] == "float32"
    assert b1["nodata"] == -9999.0
    assert b1["units_declared"] is False  # 无声明 = 诚实缺席，绝不臆造

    dl = await describe_cube_viewport("sess-win", cube_labeled["ref"])
    assert dl["labeled"] is True
    temp = dl["variables"]["temp"]
    assert temp["units_declared"] is True
    assert temp["units"] == "K"
    assert temp["nodata"] == -9999.0
    qmask = dl["variables"]["quality_mask"]
    assert qmask["nodata"] == 255.0
    assert qmask["units_declared"] is False
    assert dl["chunks"] == {"time": 1, "y": 4, "x": 4}


async def test_describe_cross_session_invisible(cube_v6):
    with pytest.raises(CubeWindowError) as ei:
        await describe_cube_viewport("sess-other", cube_v6["ref"])
    assert ei.value.code == "CUBE_WINDOW_REF_MISSING"


async def test_describe_rejects_non_cube_ref():
    with pytest.raises(CubeWindowError) as ei:
        await describe_cube_viewport("sess-win", "ref:raster/notacube")
    assert ei.value.code == "CUBE_WINDOW_REF_MISSING"


# ── open：extent 语义 oracle（J1 已知值手算对照）──────────────────────


async def test_open_viewport_extent_oracle_v6(cube_v6):
    """bbox [100,48]–[103,50]（4326）→ 列 [0,3)（[100,103) 恰覆盖）、
    行 [0,2)（顶边 50 恰在行 0 上沿）。extent 语义：请求窗口被返回像元
    **精确覆盖**，边界整数 bbox 不产生超读。cell(r,c) = r*10 + c + 100·k。"""
    invalidate_cube_window_cache()
    receipt = await open_cube_viewport(
        "sess-win", cube_v6["ref"],
        bbox=[100.0, 48.0, 103.0, 50.0],
        time_labels=["2024-02"],
    )
    g = receipt["grid"]
    assert g["crs"] == "EPSG:4326"
    assert g["bbox_match"] == "extent"
    assert g["source_shape"] == [2, 3]
    assert g["transform"] == [1.0, 0.0, 100.0, 0.0, -1.0, 50.0]
    assert g["bbox_cube_crs"] == pytest.approx([100.0, 48.0, 103.0, 50.0])
    assert g["times"] == ["2024-02"]
    arr = np.asarray(receipt["data"]["b1"])
    assert arr.shape == (1, 2, 3)
    # 已知值：cube 步进 100（第二时间步）+ r*10 + c
    assert arr[0, 0, 0] == pytest.approx(100.0)   # (r0,c0)
    assert arr[0, 1, 2] == pytest.approx(112.0)   # (r1,c2)
    assert receipt["selection"]["cells_returned"] == 6
    assert receipt["selection"]["touched_chunks"] >= 1
    assert receipt["cache"]["hit"] is False
    var = receipt["variables"]["b1"]
    assert var["units_declared"] is False
    assert var["nodata"] == -9999.0


async def test_open_viewport_time_index_range(cube_v6):
    invalidate_cube_window_cache()
    receipt = await open_cube_viewport(
        "sess-win", cube_v6["ref"],
        bbox=[100.0, 48.0, 103.0, 50.0], time_index_range=[1, 3],
    )
    assert receipt["grid"]["times"] == ["2024-02", "2024-03"]
    arr = np.asarray(receipt["data"]["b1"])
    assert arr.shape[0] == 2
    assert arr[0, 0, 0] == pytest.approx(100.0)
    assert arr[1, 0, 0] == pytest.approx(200.0)


async def test_open_viewport_labeled_units_and_post_filter(cube_labeled):
    invalidate_cube_window_cache()
    receipt = await open_cube_viewport(
        "sess-win", cube_labeled["ref"],
        bbox=[100.0, 48.0, 103.0, 50.0],
        time_labels=["2024-02"], variables=["temp"],
    )
    assert receipt["labeled"] is True
    assert set(receipt["data"].keys()) == {"temp"}
    assert receipt["variables"]["temp"]["units"] == "K"
    assert receipt["variables"]["temp"]["units_declared"] is True
    arr = np.asarray(receipt["data"]["temp"])
    assert arr.shape == (1, 2, 3)
    # 手算：temp[t=1] = 100 + r*10 + c（写入器数值直通）
    assert arr[0, 0, 0] == pytest.approx(100.0)
    assert arr[0, 1, 2] == pytest.approx(112.0)
    assert any("post-filter" in w for w in receipt["warnings"])
    assert receipt["selection"]["touched_chunks"] >= 1


async def test_open_viewport_time_index_clamped(cube_labeled):
    """索引超界钳制到实际步数（诚实截断不报错）。"""
    receipt = await open_cube_viewport(
        "sess-win", cube_labeled["ref"],
        bbox=[100.0, 48.0, 103.0, 50.0], time_index_range=[0, 99],
    )
    assert len(receipt["grid"]["times"]) == 2


async def test_open_viewport_bbox_crs_roundtrip(cube_v6):
    """3857 内部 bbox → cube 4326 网格：回执 bbox_request_crs 恰为
    实读范围（[101,47]–[103,49]）换算回 3857 的边界 —— 覆盖请求。"""
    from rasterio.warp import transform_bounds

    request = list(transform_bounds(
        "EPSG:4326", "EPSG:3857", 101.5, 47.5, 102.5, 48.5,
    ))
    invalidate_cube_window_cache()
    receipt = await open_cube_viewport(
        "sess-win", cube_v6["ref"], bbox=request, bbox_crs="EPSG:3857",
        time_labels=["2024-02"],
    )
    assert receipt["request"]["bbox_crs"] == "EPSG:3857"
    # 实读范围 [101,47]–[103,49]（像元边界对齐）→ 3857：
    expected = transform_bounds(
        "EPSG:4326", "EPSG:3857", 101.0, 47.0, 103.0, 49.0,
    )
    assert receipt["grid"]["bbox_request_crs"] == pytest.approx(
        list(expected), rel=1e-6,
    )
    # 覆盖性：实读范围包住请求（4326 侧比较）
    got_4326 = receipt["grid"]["bbox_cube_crs"]
    assert got_4326[0] <= 101.5 and got_4326[1] <= 47.5
    assert got_4326[2] >= 102.5 and got_4326[3] >= 48.5
    # 像元窗：列 [1,3) 行 [1,3) → arr[0,0,0] = r1c1 = 111（2024-02 步进 100）
    arr = np.asarray(receipt["data"]["b1"])[0]
    assert arr.shape == (2, 2)
    assert arr[0, 0] == pytest.approx(111.0)


# ── typed 拒绝路径（J4 前半）─────────────────────────────────────────


@pytest.mark.parametrize(
    "bbox,code",
    [
        ([103.0, 48.0, 100.0, 50.0], "CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED"),
        ([181.0, 48.0, 182.0, 50.0], "CUBE_WINDOW_BBOX_INVALID"),
        ([100.0, 48.0, 100.0, 50.0], "CUBE_WINDOW_BBOX_INVALID"),
        ([100.0, 48.0, 103.0], "CUBE_WINDOW_BBOX_INVALID"),
    ],
)
async def test_open_viewport_bbox_typed_rejections(cube_v6, bbox, code):
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport("sess-win", cube_v6["ref"], bbox=bbox)
    assert ei.value.code == code


async def test_open_viewport_no_intersection_typed(cube_v6):
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-win", cube_v6["ref"], bbox=[0.0, 0.0, 1.0, 1.0],
        )
    assert ei.value.code == "CUBE_WINDOW_NO_INTERSECTION"


async def test_open_viewport_unknown_time_label_typed(cube_v6):
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-win", cube_v6["ref"],
            bbox=[100.0, 48.0, 103.0, 50.0], time_labels=["2024-13"],
        )
    assert ei.value.code == "CUBE_WINDOW_TIME_LABEL_UNKNOWN"


async def test_open_viewport_noncontiguous_time_labels_typed(cube_v6):
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-win", cube_v6["ref"],
            bbox=[100.0, 48.0, 103.0, 50.0],
            time_labels=["2024-01", "2024-03"],
        )
    assert ei.value.code == "CUBE_WINDOW_BBOX_INVALID"


async def test_open_viewport_unknown_variable_typed(cube_v6):
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-win", cube_v6["ref"],
            bbox=[100.0, 48.0, 103.0, 50.0], variables=["chlorophyll"],
        )
    assert ei.value.code == "CUBE_WINDOW_VARIABLE_UNKNOWN"


async def test_open_viewport_time_on_static_cube_typed(data_dir):
    """静态 labeled cube（仅 y/x 轴）+ 时相选择 → typed 拒绝；
    store 落 registry 派生路径（与发布同构），无时相参数可正常读。"""
    from app.services.artifact_registry import (
        cube_store_path,
        register_artifact,
    )
    from app.services.lakehouse.cube_store import write_labeled_cube

    h, w = 4, 4
    ref = "ref:cube/static01"
    store = cube_store_path("sess-win", ref)
    store.parent.mkdir(parents=True, exist_ok=True)
    ys = [50.0 - (i + 0.5) for i in range(h)]
    xs = [100.0 + (j + 0.5) for j in range(w)]
    write_labeled_cube(
        {"temp": (["y", "x"], np.arange(h * w, dtype="float32").reshape(h, w))},
        {"y": ys, "x": xs},
        str(store),
        crs="EPSG:4326",
        transform=[1.0, 0.0, 100.0, 0.0, -1.0, 50.0],
        chunks={"y": 2, "x": 2},
    )
    await register_artifact(
        "sess-win", artifact_id=ref, artifact_type="lakehouse_cube",
        producer_capability="lakehouse.cube_build",
        producer_tool="write_labeled_cube",
        descriptor={"feature_count": 0},
        metadata={"title": "static", "cube_id": "static01"},
    )
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-win", ref,
            bbox=[100.0, 48.0, 103.0, 50.0], time_labels=["2024-01"],
        )
    assert ei.value.code == "CUBE_WINDOW_BBOX_INVALID"
    # 无时相参数可正常读（静态 2D：窗口即 (y,x)）
    receipt = await open_cube_viewport(
        "sess-win", ref, bbox=[100.0, 48.0, 103.0, 50.0],
    )
    assert np.asarray(receipt["data"]["temp"]).shape[-2:] == (2, 3)


async def test_open_viewport_budget_refusal(cube_labeled):
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-win", cube_labeled["ref"],
            bbox=[100.0, 42.0, 108.0, 50.0], max_cells=4,
        )
    assert ei.value.code == "CUBE_WINDOW_TOO_LARGE"


async def test_open_viewport_decimate_mean_on_integer_refused(cube_labeled):
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-win", cube_labeled["ref"],
            bbox=[100.0, 42.0, 108.0, 50.0],
            variables=["quality_mask"],
            decimate={"method": "mean", "out_size": 4},
        )
    assert ei.value.code == "CUBE_WINDOW_DECIMATE_INVALID"
    # 显式 assume_continuous 放行（回执披露声明）
    receipt = await open_cube_viewport(
        "sess-win", cube_labeled["ref"],
        bbox=[100.0, 42.0, 108.0, 50.0],
        variables=["quality_mask"],
        decimate={"method": "mean", "out_size": 4, "assume_continuous": True},
    )
    assert receipt["grid"]["decimated"]["method"] == "mean"


async def test_open_viewport_cross_session_invisible(cube_v6):
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-other", cube_v6["ref"], bbox=[100.0, 48.0, 103.0, 50.0],
        )
    assert ei.value.code == "CUBE_WINDOW_REF_MISSING"


# ── 缓存（数据身份键；ref 失效观察者）─────────────────────────────────


async def test_cache_hit_then_bbox_miss(cube_v6):
    invalidate_cube_window_cache()
    kw = dict(bbox=[100.0, 48.0, 103.0, 50.0], time_labels=["2024-02"])
    first = await open_cube_viewport("sess-win", cube_v6["ref"], **kw)
    assert first["cache"]["hit"] is False
    second = await open_cube_viewport("sess-win", cube_v6["ref"], **kw)
    assert second["cache"]["hit"] is True
    np.testing.assert_array_equal(
        np.asarray(first["data"]["b1"]), np.asarray(second["data"]["b1"]),
    )
    third = await open_cube_viewport(
        "sess-win", cube_v6["ref"], bbox=[101.0, 48.0, 103.0, 50.0],
        time_labels=["2024-02"],
    )
    assert third["cache"]["hit"] is False  # 不同 bbox = 不同数据身份


async def test_cache_use_cache_false_bypasses(cube_v6):
    invalidate_cube_window_cache()
    kw = dict(bbox=[100.0, 48.0, 103.0, 50.0], time_labels=["2024-02"],
              use_cache=False)
    first = await open_cube_viewport("sess-win", cube_v6["ref"], **kw)
    assert first["cache"]["hit"] is False
    second = await open_cube_viewport("sess-win", cube_v6["ref"], **kw)
    assert second["cache"]["hit"] is False  # use_cache=False 不读也不写


# ── decimate oracle（声明式降采样逐值对照）────────────────────────────


async def test_decimate_nearest_strided_oracle(cube_v6):
    invalidate_cube_window_cache()
    receipt = await open_cube_viewport(
        "sess-win", cube_v6["ref"], bbox=[100.0, 42.0, 108.0, 50.0],
        time_labels=["2024-01"],
        decimate={"method": "nearest", "out_size": 4},
    )
    g = receipt["grid"]
    assert g["decimated"] == {"method": "nearest", "out_size": 4,
                              "source_shape": [8, 8]}
    assert g["source_shape"] == [8, 8]
    arr = np.asarray(receipt["data"]["b1"])[0]
    full = np.add.outer(np.arange(8) * 10.0, np.arange(8)).astype("float32")
    np.testing.assert_allclose(arr, full[::2, ::2])


async def test_decimate_mean_block_oracle(cube_v6):
    invalidate_cube_window_cache()
    receipt = await open_cube_viewport(
        "sess-win", cube_v6["ref"], bbox=[100.0, 42.0, 108.0, 50.0],
        time_labels=["2024-01"],
        decimate={"method": "mean", "out_size": 4},
    )
    arr = np.asarray(receipt["data"]["b1"])[0]
    full = np.add.outer(np.arange(8) * 10.0, np.arange(8)).astype("float32")
    expect = full.reshape(4, 2, 4, 2).mean(axis=(1, 3))
    np.testing.assert_allclose(arr, expect, rtol=1e-6)
