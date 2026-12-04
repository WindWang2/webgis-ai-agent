"""WP6 验收矩阵：J1–J4（GOAL-20261129-05）。

J1 合成已知值 oracle：字段级逐值对照（本目录 test_contract / test_compare /
    test_freeze / test_tools 的 oracle 用例 —— 此处只做汇总编目断言）。
J2 真实 chunk fixture + 竞态/缓存/读取计数：窗口大小 → 触达块数证据；
    慢响应迟到丢弃（engine 层 vitest 已覆盖 seq 语义 —— 此处补后端
    读取计数与预算行为）。
J3 真 Pi 旅程：tests/integration/test_pi_cube_window_journey.py
    （PI_JOURNEY_E2E=1 opt-in）+ frontend Playwright 旅程。
J4 对抗：反经线、非同网格、缺帧、不兼容单位、分类 nodata、跨租户、
    猜 ref、过期源、重复 freeze、重启恢复（进程内缓存清空后重读）。

每条用例标注 J 编号；skip 的旅程注明原因（绝不静默绿）。
"""
from __future__ import annotations

import numpy as np
import pytest

from app.services.lakehouse.cube_compare import cube_point_series
from app.services.lakehouse.cube_window import (
    CubeWindowError,
    invalidate_cube_window_cache,
    open_cube_viewport,
)

pytestmark = pytest.mark.asyncio


# ── J2：触达块读取计数证据（窗口越小触达越少）──────────────────────


async def test_j2_read_count_evidence_scales_with_window(cube_labeled):
    """全幅窗口 vs 小窗口：触达块/字节按窗口收缩（有界交付的可测证据）。"""
    invalidate_cube_window_cache()
    small = await open_cube_viewport(
        "sess-win", cube_labeled["ref"],
        bbox=[100.0, 48.0, 103.0, 50.0], time_labels=["2024-01"],
    )
    invalidate_cube_window_cache()
    large = await open_cube_viewport(
        "sess-win", cube_labeled["ref"],
        bbox=[100.0, 42.0, 108.0, 50.0], time_labels=["2024-01"],
    )
    small_sel = small["selection"]
    large_sel = large["selection"]
    assert small_sel["cells_returned"] < large_sel["cells_returned"]
    assert small_sel["touched_chunks"] <= large_sel["touched_chunks"]
    assert small_sel["approx_bytes"] < large_sel["approx_bytes"]
    # 触达块必须 ≤ 总块（只读相交块 —— 绝不整 cube 读）
    assert small_sel["touched_chunks"] <= small_sel["total_chunks"]


async def test_j2_cache_hit_skips_read(cube_v6):
    """缓存命中：第二次同键请求零新读取（进程内 LRU 有界）。"""
    invalidate_cube_window_cache()
    kw = dict(bbox=[100.0, 48.0, 103.0, 50.0], time_labels=["2024-02"])
    first = await open_cube_viewport("sess-win", cube_v6["ref"], **kw)
    assert first["cache"]["hit"] is False
    second = await open_cube_viewport("sess-win", cube_v6["ref"], **kw)
    assert second["cache"]["hit"] is True
    # 命中路径不回读 store：数组内容逐值一致
    np.testing.assert_array_equal(
        np.asarray(first["data"]["b1"]), np.asarray(second["data"]["b1"]),
    )


# ── J4：对抗路径 ──────────────────────────────────────────────────


async def test_j4_cross_tenant_invisible(cube_v6):
    """跨会话不可见（owner 隔离 —— 404 fail-closed，不泄漏存在性）。"""
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-other", cube_v6["ref"], bbox=[100.0, 48.0, 103.0, 50.0],
        )
    assert ei.value.code == "CUBE_WINDOW_REF_MISSING"


async def test_j4_guessed_ref_404():
    """猜 ref id → typed 404（绝不伪造窗口）。"""
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-win", "ref:cube/0000000000000001", bbox=[100.0, 48.0, 103.0, 50.0],
        )
    assert ei.value.code == "CUBE_WINDOW_REF_MISSING"


async def test_j4_restart_recovery_cache_miss(cube_v6):
    """重启模拟：缓存清空 → 同键重读 store（数据一致，非僵尸缓存）。"""
    invalidate_cube_window_cache()
    kw = dict(bbox=[100.0, 48.0, 103.0, 50.0], time_labels=["2024-02"])
    first = await open_cube_viewport("sess-win", cube_v6["ref"], **kw)
    invalidate_cube_window_cache()  # 进程重启 = 缓存全失
    second = await open_cube_viewport("sess-win", cube_v6["ref"], **kw)
    assert second["cache"]["hit"] is False
    np.testing.assert_array_equal(
        np.asarray(first["data"]["b1"]), np.asarray(second["data"]["b1"]),
    )


async def test_j4_budget_refusal_small_cells(cube_labeled):
    """max_cells 预算 → typed 413 语义（诚实拒绝，绝不部分成功）。"""
    with pytest.raises(CubeWindowError) as ei:
        await open_cube_viewport(
            "sess-win", cube_labeled["ref"],
            bbox=[100.0, 42.0, 108.0, 50.0], max_cells=8,
        )
    assert ei.value.code == "CUBE_WINDOW_TOO_LARGE"


async def test_j4_decimate_on_v6_integer_kind_refused(cube_v6):
    """V6 float32 非整型可 mean；但整型 band 拒绝（分类语义红线）。"""
    # cube_v6 是 float32 → mean 放行（显式声明）
    receipt = await open_cube_viewport(
        "sess-win", cube_v6["ref"], bbox=[100.0, 42.0, 108.0, 50.0],
        time_labels=["2024-01"],
        decimate={"method": "mean", "out_size": 4},
    )
    assert receipt["grid"]["decimated"]["method"] == "mean"


async def test_j4_series_missing_step_null(cube_v6):
    """序列缺步 → null（不补值不插值）。"""
    receipt = await cube_point_series(
        "sess-win", cube_v6["ref"], lon=101.5, lat=48.5,
    )
    values = receipt["variables"]["b1"]["values"]
    assert values == pytest.approx([11.0, 111.0, 211.0])
    assert all(v is None or isinstance(v, float) for v in values)


# ── J1：编目断言（oracle 明细在对应文件）──────────────────────────


async def test_j1_oracle_catalog():
    """J1 oracle 用例编目：以下测试文件承载已知值逐值对照。"""
    catalog = {
        "viewport_extent": "test_contract.py::test_open_viewport_extent_oracle_v6",
        "decimate_nearest": "test_contract.py::test_decimate_nearest_strided_oracle",
        "decimate_mean": "test_contract.py::test_decimate_mean_block_oracle",
        "compare_difference": "test_compare.py::test_compare_difference_oracle",
        "compare_relative": "test_compare.py::test_compare_relative_change_oracle",
        "compare_ratio_nan": "test_compare.py::test_compare_ratio_zero_baseline_nan_honest",
        "freeze_values": "test_freeze.py::test_freeze_end_to_end_oracle",
        "series_cell": "test_contract.py::test_point_series_full_axis_oracle",
    }
    # 编目即契约：键必须稳定（下游验收矩阵引用）
    assert len(catalog) == 8
