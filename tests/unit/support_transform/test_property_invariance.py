"""支撑转换性质不变性测试（seeded random 100 用例 + 20k×20k 规模）。

hypothesis 不在依赖里 → 手写 seeded random（random.Random(42)）确定性生成
随机矩形拼图（抖动网格线，两层同一外框、各自独立内剖分），每用例断言：

- 守恒恒等式：Σtarget + Σresidual = Σsource（fsum 内严格）；
- mass_conserving=True；full-coverage 源的权重和=1（容差 1e-9）；
- 重排不变：features 打乱（ids/几何不变）→ 交叉表指纹不变 + target_values
  逐位相等；
- 退化对（边界接触）不产生面积行：所有行 intersection_area > tolerance，
  且退化对只进丢弃计数。

规模/内存：20k 源 × 20k 目标随机网格用例跑通且 <8s、tracemalloc 峰值
<500MB（有界红线）。
"""
from __future__ import annotations

import math
import random
import time
import tracemalloc

import geopandas as gpd
import pytest
from shapely.geometry import box

from app.lib.geo_analysis.support_transform import (
    apply_crosswalk,
    build_area_crosswalk,
)

CRS = "EPSG:32648"


def _jittered_mosaic(rng: random.Random, cols: int, rows: int,
                     width: float, height: float) -> list[tuple[float, float, float, float]]:
    """抖动网格线的矩形拼图（同一网格线数组 → 严格分区、共享边）。"""
    xs = [0.0] + [width * i / cols + rng.uniform(-0.2, 0.2) * width / cols
                  for i in range(1, cols)] + [width]
    xs.sort()
    ys = [0.0] + [height * i / rows + rng.uniform(-0.2, 0.2) * height / rows
                  for i in range(1, rows)] + [height]
    ys.sort()
    cells = []
    for j in range(rows):
        for i in range(cols):
            cells.append((xs[i], ys[j], xs[i + 1], ys[j + 1]))
    return cells


def _layer_from_cells(cells, prefix: str, values: list[float] | None,
                      shuffle_rng: random.Random | None = None) -> gpd.GeoDataFrame:
    rows = []
    for pos, (x0, y0, x1, y1) in enumerate(cells):
        row: dict = {"id": f"{prefix}{pos}", "geometry": box(x0, y0, x1, y1)}
        if values is not None:
            row["pop"] = values[pos]
        rows.append(row)
    if shuffle_rng is not None:
        shuffle_rng.shuffle(rows)
    return gpd.GeoDataFrame(rows, crs=CRS)


def _one_case(rng: random.Random) -> float:
    cols_s, rows_s = rng.randint(2, 5), rng.randint(2, 4)
    cols_t, rows_t = rng.randint(2, 4), rng.randint(2, 3)
    src_cells = _jittered_mosaic(rng, cols_s, rows_s, 4000.0, 3000.0)
    tgt_cells = _jittered_mosaic(rng, cols_t, rows_t, 4000.0, 3000.0)
    values = {f"S{i}": round(rng.uniform(-5.0, 1000.0), 3)
              for i in range(len(src_cells))}

    src = _layer_from_cells(src_cells, "S", [values[f"S{i}"] for i in range(len(src_cells))])
    tgt = _layer_from_cells(tgt_cells, "T", None)
    table = build_area_crosswalk(src, tgt)
    alloc = apply_crosswalk(table, values, allow_negative=True)

    # 守恒恒等式（fsum 内严格；负值保号）
    total = math.fsum(values.values())
    lhs = math.fsum(alloc.target_values.values()) + math.fsum(
        alloc.source_residual.values())
    assert lhs == pytest.approx(total, abs=1e-6), (lhs, total)
    assert alloc.mass_conserving is True
    # 两层同一外框 → 每个源全覆盖 → 权重和=1
    for sid in table.source_ids:
        rows = table.rows_for_source(sid)
        assert rows, sid
        assert math.fsum(r.weight for r in rows) == pytest.approx(1.0, abs=1e-9)
        assert math.fsum(r.intersection_area_m2 for r in rows) == pytest.approx(
            table.source_areas_m2[sid], rel=1e-9)
    # 退化对不产生面积行
    assert all(r.intersection_area_m2 > table.tolerance_m2 for r in table.rows)

    # 重排不变：打乱两层 features（ids/几何不变）→ 指纹不变 + 逐位一致
    perm_rng = random.Random(rng.randint(0, 2 ** 30))
    src2 = _layer_from_cells(src_cells, "S",
                             [values[f"S{i}"] for i in range(len(src_cells))],
                             shuffle_rng=perm_rng)
    tgt2 = _layer_from_cells(tgt_cells, "T", None, shuffle_rng=perm_rng)
    table2 = build_area_crosswalk(src2, tgt2)
    alloc2 = apply_crosswalk(table2, values, allow_negative=True)
    assert table2.source_fingerprint == table.source_fingerprint
    assert table2.target_fingerprint == table.target_fingerprint
    assert alloc2.target_values == alloc.target_values  # 逐位
    assert alloc2.source_residual == alloc.source_residual
    assert sorted((r.source_id, r.target_id, r.weight) for r in table2.rows) == \
        sorted((r.source_id, r.target_id, r.weight) for r in table.rows)
    return total  # 守恒总量（供种批循环断言有限性）


def test_seeded_random_100_cases_invariants():
    """random.Random(42) 100 用例：守恒/重排不变/权重和/退化对。"""
    rng = random.Random(42)
    totals = [_one_case(rng) for _ in range(100)]
    # 100 用例全部产出了有限守恒总量（_one_case 内部断言守恒/重排/权重和）
    assert len(totals) == 100
    assert all(math.isfinite(c) for c in totals)


def test_seeded_random_20k_grid_scale_and_memory():
    """20k 源 × 20k 目标：跑通且 <8s、tracemalloc 峰值 <500MB。

    计时与内存断言分两个 pass：tracemalloc 本身对分配敏感（tracing 会把
    2s 级工作放大数倍），混测会把内存账本计进时间预算 —— 两个承诺都按
    各自口径诚实测量。
    """
    nx_s, ny_s = 140, 141        # 19,740 源
    nx_t, ny_t = 141, 140        # 19,740 目标
    width, height = 7000.0, 7000.0
    src_cells = [(i * width / nx_s, j * height / ny_s,
                  (i + 1) * width / nx_s, (j + 1) * height / ny_s)
                 for j in range(ny_s) for i in range(nx_s)]
    offset = width / nx_s / 2.0   # 半格错位 → 相交非平凡
    tgt_cells = [(offset + i * width / nx_t, j * height / ny_t,
                  offset + (i + 1) * width / nx_t, (j + 1) * height / ny_t)
                 for j in range(ny_t) for i in range(nx_t)]
    src = gpd.GeoDataFrame(
        [{"id": f"S{p}", "pop": float((p % 97) + 1),
          "geometry": box(*c)} for p, c in enumerate(src_cells)], crs=CRS)
    tgt = gpd.GeoDataFrame(
        [{"id": f"T{p}", "geometry": box(*c)}
         for p, c in enumerate(tgt_cells)], crs=CRS)

    # pass 1：纯计时（无 tracing）
    start = time.perf_counter()
    table = build_area_crosswalk(src, tgt)
    values = {sid: 10.0 for sid in table.source_ids}
    alloc = apply_crosswalk(table, values)
    elapsed = time.perf_counter() - start
    assert elapsed < 8.0, f"20k grid took {elapsed:.2f}s"

    # pass 2：内存峰值（tracemalloc 口径）
    tracemalloc.start()
    table2 = build_area_crosswalk(src, tgt)
    alloc2 = apply_crosswalk(table2, values)
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert peak < 500 * 1024 * 1024, f"peak {peak / 1e6:.0f}MB"
    assert len(table.source_ids) == nx_s * ny_s
    assert len(table.target_ids) == nx_t * ny_t
    assert len(table.rows) >= 70_000  # 半格错位 → 每源 ~4 目标
    total = math.fsum(values.values())
    lhs = math.fsum(alloc.target_values.values()) + math.fsum(
        alloc.source_residual.values())
    assert lhs == pytest.approx(total, rel=1e-9)
    assert alloc.mass_conserving is True
    assert alloc2.mass_conserving is True
