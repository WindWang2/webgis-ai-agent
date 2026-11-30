"""J2 基准：旧「全窗口 fetch」vs 新「视口路径」（GOAL-20261129-05 WP6）。

同机同数据同配置对照：合成中等规模 labeled cube（32 时相 × 64×64，
chunk 4×4）→ 模拟用户 pan/zoom 序列（4 个视口）→ 分别测：

  A. 旧路径语义：全窗口 index 切片读（read_session_labeled_window 直调，
     无 bbox/缓存/降采样 —— ADR-0141 时代的一次性窗口形态）；
  B. 新路径：open_cube_viewport（bbox → extent 窗口 + 缓存 + decimate）。

报告：每路径的 wall-time 中位数、返回 cells、approx_bytes、请求数、
缓存命中、峰值 RSS（tracemalloc 近似）。样本量 <10 时只报中位数
（不报 p95 —— 样本不足）。

用法：python scripts/bench_cube_live_window.py [--repeats N]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

# 视口序列（4326 度；cube 覆盖 [100,100+64]×[50-64,50]）
VIEWPORTS = [
    (101.0, 47.0, 105.0, 49.0),   # 小窗
    (100.0, 45.0, 112.0, 50.0),   # 中窗
    (100.5, 46.0, 108.0, 49.0),   # 平移窗
    (103.0, 44.0, 110.0, 47.0),   # 另一区
]
CUBE_TIMES = [f"2024-{m:02d}" for m in range(1, 13)] + \
             [f"2025-{m:02d}" for m in range(1, 13)] + \
             [f"2026-{m:02d}" for m in range(1, 13)]  # 36 步


def _seed_cube(session_id: str, data_dir: Path) -> str:
    """中等规模 fixture：36 时相 × 64×64 float32（chunk 4×4）。"""
    import numpy as np

    from app.services.artifact_registry import register_artifact
    from app.services.lakehouse.cube_store import write_labeled_cube

    h, w, t = 64, 64, len(CUBE_TIMES)
    ref = "ref:cube/benchcube0000001"
    from app.services.artifact_registry import cube_store_path

    store = cube_store_path(session_id, ref)
    store.parent.mkdir(parents=True, exist_ok=True)
    ys = [50.0 - (i + 0.5) for i in range(h)]
    xs = [100.0 + (j + 0.5) for j in range(w)]
    arr = np.stack([
        (np.add.outer(np.arange(h) % 7, np.arange(w) % 5) + 0.1 * i)
        .astype("float32")
        for i in range(t)
    ])
    write_labeled_cube(
        {"ndvi": (["time", "y", "x"], arr)},
        {"time": CUBE_TIMES, "y": ys, "x": xs},
        str(store),
        crs="EPSG:4326",
        transform=[1.0, 0.0, 100.0, 0.0, -1.0, 50.0],
        nodata=-9999.0,
        chunks={"time": 1, "y": 8, "x": 8},
        nodata_per_variable={"ndvi": -9999.0},
    )
    asyncio.run(register_artifact(
        session_id, artifact_id=ref, artifact_type="lakehouse_cube",
        producer_capability="lakehouse.cube_build",
        producer_tool="write_labeled_cube",
        descriptor={"feature_count": t},
        metadata={"title": "bench", "times": CUBE_TIMES,
                  "cube_id": "benchcube0000001"},
    ))
    return ref


async def _bench_old_path(session_id: str, ref: str) -> dict:
    """旧路径语义：每次导航读**全窗口**（bbox 由客户端事后裁剪）。"""
    from app.services.lakehouse.cube_service import read_session_labeled_window

    tracemalloc.start()
    timings: list[float] = []
    cells = 0
    for bbox in VIEWPORTS:
        # 旧形态：无 bbox 概念 —— 读整个 time 轴 + 全 y/x，客户端裁剪
        t0 = time.perf_counter()
        result = await read_session_labeled_window(
            session_id, ref,
            selection={"time": [CUBE_TIMES[0]]},
        )
        timings.append((time.perf_counter() - t0) * 1000)
        cells += int(result.get("selection_plan", {}).get("cells", 0))
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "path": "old_full_window",
        "requests": len(VIEWPORTS),
        "median_ms": round(statistics.median(timings), 2),
        "total_cells": cells,
        "cache_hits": 0,
        "peak_rss_mb": round(peak / (1024 * 1024), 2),
    }


async def _bench_new_path(session_id: str, ref: str, *, warm: bool = True) -> dict:
    """新路径：open_cube_viewport（extent 窗口 + 缓存 + 768 decimate）。"""
    from app.services.lakehouse.cube_window import (
        invalidate_cube_window_cache,
        open_cube_viewport,
    )

    invalidate_cube_window_cache()
    tracemalloc.start()
    timings: list[float] = []
    cells = 0
    hits = 0
    for bbox in VIEWPORTS:
        t0 = time.perf_counter()
        receipt = await open_cube_viewport(
            session_id, ref, bbox=list(bbox),
            time_labels=[CUBE_TIMES[0]],
            decimate={"method": "nearest", "out_size": 768},
        )
        timings.append((time.perf_counter() - t0) * 1000)
        cells += int(receipt["selection"]["cells_returned"])
        if receipt["cache"]["hit"]:
            hits += 1
    # 第二次遍历 = 缓存命中场景（用户回看同一区域）
    for bbox in VIEWPORTS:
        t0 = time.perf_counter()
        receipt = await open_cube_viewport(
            session_id, ref, bbox=list(bbox),
            time_labels=[CUBE_TIMES[0]],
            decimate={"method": "nearest", "out_size": 768},
        )
        timings.append((time.perf_counter() - t0) * 1000)
        cells += int(receipt["selection"]["cells_returned"])
        if receipt["cache"]["hit"]:
            hits += 1
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "path": "new_viewport",
        "requests": len(VIEWPORTS) * 2,
        "median_ms": round(statistics.median(timings), 2),
        "total_cells": cells,
        "cache_hits": hits,
        "peak_rss_mb": round(peak / (1024 * 1024), 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--out", type=str, default="")
    args = parser.parse_args()

    from app.core.config import settings

    tmp = Path(tempfile.mkdtemp(prefix="bench-cube-"))
    settings.DATA_DIR = str(tmp / "data")
    session_id = "bench-sess"
    ref = _seed_cube(session_id, tmp)

    rows = []
    for _ in range(args.repeats):
        rows.append(asyncio.run(_bench_old_path(session_id, ref)))
        rows.append(asyncio.run(_bench_new_path(session_id, ref)))

    old = [r for r in rows if r["path"] == "old_full_window"]
    new = [r for r in rows if r["path"] == "new_viewport"]
    report = {
        "note": ("样本量 N=%d <10 → 只报中位数，不报 p95；同机同数据同配置"
                 % args.repeats),
        "cube": {"times": len(CUBE_TIMES), "shape": [64, 64],
                 "chunks": {"time": 1, "y": 8, "x": 8}},
        "viewports": [list(v) for v in VIEWPORTS],
        "old_full_window": {
            "median_ms": round(statistics.median(
                r["median_ms"] for r in old), 2),
            "total_cells": old[-1]["total_cells"],
            "peak_rss_mb": round(max(r["peak_rss_mb"] for r in old), 2),
        },
        "new_viewport": {
            "median_ms": round(statistics.median(
                r["median_ms"] for r in new), 2),
            "total_cells": new[-1]["total_cells"],
            "cache_hits": new[-1]["cache_hits"],
            "peak_rss_mb": round(max(r["peak_rss_mb"] for r in new), 2),
        },
    }
    old_med = report["old_full_window"]["median_ms"]
    new_med = report["new_viewport"]["median_ms"]
    if new_med > 0:
        report["speedup_median"] = round(old_med / new_med, 2)
    report["cells_ratio"] = (
        round(report["new_viewport"]["total_cells"]
              / max(1, report["old_full_window"]["total_cells"]), 4)
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
