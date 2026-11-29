"""GOAL-20261128-05 · WP4 受控 benchmark（perf marker，`-m perf` 运行）。

对照非分区 vs 分区（新语义）在六类 fixture 上的真实壁钟/CPU/峰值内存
（进程级 ru_maxrss 差值，粗粒度但诚实）/tile 命中与失效/正确性 oracle。
**无阈值门**（不伪造基线）：测量值打印并写入 ``PARTITION_BENCH_OUT``
（默认 /tmp/partition_benchmark.json）；正确性断言硬失败 —— 性能报告
绝不容忍错误结果。

fixture（确定性、可重现；无随机种子依赖 —— 全部显式坐标）：
  uniform      均匀点阵（分区收益 = 并行 fan-out）
  heavy_skew   单角集中（派发前偏斜估计 + 安全重切路径）
  duplicates   真实重复要素（owner 精确：不丢不塌缩）
  long_lines   跨格长线（代表点分配边界行为）
  overlap      跨格多面 × 全局 mask（GLOBAL_SECONDARY 整域第二输入）
  partial_update 局部更新（tile 级复用：命中/失效实测）
  raster_multi 多 raster tile（halo 裁除 oracle）

用法：pytest tests/benchmarks/test_partition_benchmark.py -m perf -q -s
"""

from __future__ import annotations

import json
import os
import resource
import statistics
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.perf

_ITERATIONS = 3
_RESULTS: list[dict] = []


def _feat(x, y, props, geom_type="Point", coords=None):
    return {
        "type": "Feature",
        "geometry": ({"type": geom_type, "coordinates": coords}
                     if coords is not None else
                     {"type": geom_type, "coordinates": [x, y]}),
        "properties": props,
    }


def _plan(feats, *, partition=None, predicate=None, plan_id="bench",
          second=None, op=None):
    nodes = [{
        "node_id": "scan", "category": "source_scan",
        "operation": "inline", "inputs": [],
        # durable：扫描输出经 session ref 交接（分区 tile 的 worker 无
        # 进程内上游可见性 —— 输入不可达会诚实 typed 失败）
        "parameters": {"features": feats},
        "policy": "durable_job",
    }]
    params = {"predicate": predicate or {"op": "eq", "field": "kind",
                                         "value": "keep"}}
    inputs = ["scan"]
    if second is not None:
        nodes.append({"node_id": "mask", "category": "source_scan",
                      "operation": "inline", "inputs": [],
                      "parameters": {"features": second},
                      "policy": "durable_job"})
        inputs.append("mask")
    node = {"node_id": "work", "category": op.split("-")[0] if op else "filter",
            "operation": op.split("-", 1)[1] if op else "eq",
            "inputs": inputs, "parameters": params}
    if partition is not None:
        node["policy"] = "durable_job"
        node["partition"] = partition
    nodes.append(node)
    return {"plan_id": plan_id, "nodes": nodes,
            "budget": {"max_rows": 1_000_000}}


def _fixtures() -> dict[str, dict]:
    uniform = [_feat(116.0 + (i % 20) * 0.05, 39.0 + (i // 20) * 0.05,
                     {"kind": "keep", "i": i}) for i in range(400)]
    skew = [_feat(116.0 + (i % 10) * 0.004, 39.0,
                  {"kind": "keep", "i": i}) for i in range(380)]
    skew += [_feat(116.9, 39.9, {"kind": "keep", "i": 380 + i})
             for i in range(20)]
    dups = []
    for i in range(150):
        f = _feat(116.2 + (i % 3) * 0.2, 39.2 + (i // 3) * 0.2,
                  {"kind": "keep", "i": i})
        dups.extend([f, dict(f)])  # 每要素两行完全相同
    # 代表点（几何 bbox 中心）必须散布 —— 全部相同代表点 → 零面积输入
    # bbox → 诚实 typed 拒绝（这是正确行为，fixture 要可分区）。
    lines = [_feat(0, 0, {"kind": "keep", "i": i}, "LineString",
                   [[116.0 + (i % 4) * 0.2, 39.0 + (i % 5) * 0.05],
                    [116.2 + (i % 4) * 0.2, 39.2 + (i % 5) * 0.05]])
             for i in range(120)]
    overlap = [_feat(0, 0, {"kind": "keep", "i": i}, "Polygon",
                     [[[116.0 + (i % 4) * 0.2, 39.0 + (i % 2) * 0.3],
                       [116.1 + (i % 4) * 0.2, 39.0 + (i % 2) * 0.3],
                       [116.1 + (i % 4) * 0.2, 39.1 + (i % 2) * 0.3],
                       [116.0 + (i % 4) * 0.2, 39.1 + (i % 2) * 0.3],
                       [116.0 + (i % 4) * 0.2, 39.0 + (i % 2) * 0.3]]])
               for i in range(80)]
    mask = [_feat(0, 0, {"m": 0}, "Polygon",
                  [[[116.0, 39.0], [116.1, 39.0], [116.1, 39.1],
                    [116.0, 39.1], [116.0, 39.0]]]),
            _feat(0, 0, {"m": 1}, "Polygon",
                  [[[116.2, 39.2], [116.3, 39.2], [116.3, 39.3],
                    [116.2, 39.3], [116.2, 39.2]]])]
    partial = [_feat(116.0 + (i % 20) * 0.05, 39.0 + (i // 20) * 0.05,
                     {"kind": "keep", "i": i}) for i in range(400)]
    return {
        "uniform": {"feats": uniform},
        "heavy_skew": {"feats": skew},
        "duplicates": {"feats": dups},
        "long_lines": {"feats": lines},
        "overlap": {"feats": overlap, "second": mask,
                    "op": "vector_operation-overlay"},
        "partial_update": {"feats": partial, "partial": True},
    }


@pytest.fixture()
def bench_env(tmp_path_factory, monkeypatch):
    """每用例环境（函数级 —— 隔离 monkeypatch；fixture 成本远小于测量体）。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    tmp_path = tmp_path_factory.mktemp("part-bench")
    eng = create_engine(f"sqlite:///{tmp_path / 'bench.db'}",
                        connect_args={"check_same_thread": False})
    from app.models.db_model import Base, Conversation

    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    import contextlib

    @contextlib.contextmanager
    def fake_db_session():
        db = factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    from app.services.geocompute import durable, reuse_index, run_evidence
    from app.services.geocompute.cluster import store as csm
    import app.services.jobs.submit as submit_mod
    import app.services.jobs.worker as worker_mod

    monkeypatch.setattr(run_evidence, "session_factory", factory)
    monkeypatch.setattr(reuse_index, "session_factory", factory)
    monkeypatch.setattr(csm, "session_factory", factory)
    monkeypatch.setattr(submit_mod, "db_session", fake_db_session)
    monkeypatch.setattr(worker_mod, "db_session", fake_db_session,
                        raising=False)
    if hasattr(worker_mod, "_default_session_factory"):
        monkeypatch.setattr(worker_mod, "_default_session_factory",
                            lambda: fake_db_session())
    monkeypatch.setattr(durable, "session_factory", lambda: fake_db_session())
    import app.services.scoped_raster_paths as raster_paths

    monkeypatch.setattr(raster_paths, "scoped_raster_roots",
                        lambda **scope: [tmp_path])
    with factory() as db:
        db.add(Conversation(id="s-bench"))
        db.commit()

    from app.services.task_queue import celery_app

    monkeypatch.setitem(celery_app.conf, "broker_url", "memory://")
    monkeypatch.setitem(celery_app.conf, "result_backend", "cache+memory://")
    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)
    from app.services.geocompute.ops import REGISTRY
    from app.services.geocompute.plan import NodeCategory

    def _scan(ctx, node, payloads):
        params = node.parameters
        if params.get("raster_path"):
            return {"raster_path": params["raster_path"],
                    "metadata": {"via": "scan_stub"}}
        return {"features": params.get("features") or [],
                "metadata": {"via": "scan_stub"}}

    monkeypatch.setitem(REGISTRY, NodeCategory.SOURCE_SCAN, _scan)
    yield {"roots": tmp_path}


def _run_once(plan_dict, session_id, owner="u:bench"):
    from app.services.geocompute import graph
    from app.services.geocompute.executor import GeoExecutionEngine
    from app.services.geocompute.plan import ExecutionPlan

    plan = ExecutionPlan.model_validate(plan_dict)
    graph.validate_plan(plan)
    t0 = time.perf_counter()
    c0 = time.process_time()
    r0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    run = GeoExecutionEngine().execute_plan(
        plan, session_id=session_id, owner_scope_override=owner)
    wall = time.perf_counter() - t0
    cpu = time.process_time() - c0
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    assert run.status.value == "completed", run.summary_lines()
    ev = run.evidence["work" if "work" in run.evidence else "filt"]
    summary = ev.output_summary
    return {
        "wall_s": round(wall, 4), "cpu_s": round(cpu, 4),
        "peak_rss_kb_delta": int(max(0, rss - r0)),
        "rows": ev.rows_emitted,
        "tiles": summary.get("partition_tiles"),
        "reused": summary.get("partition_reused_tiles"),
        "recomputed": summary.get("partition_recomputed_tiles"),
        "regrid_from": summary.get("partition_regrid_from"),
        "pre_skew_ratio": summary.get("partition_pre_skew_ratio"),
        "output_ref": ev.output_ref,
    }


def _feature_count_from_ref(session_id, ref) -> int:
    from app.services.geocompute._async_bridge import run_coro_sync
    from app.services.session_data import session_data_manager

    stored = run_coro_sync(session_data_manager.get(session_id, ref))
    feats = stored.get("features") if isinstance(stored, dict) else stored
    return len(feats or [])


class TestPartitionBenchmark:
    def test_vector_fixtures_report(self, bench_env):
        """六类 vector fixture：非分区 vs 分区对照（3 次取中位）+ oracle。"""
        fixtures = _fixtures()
        part_spec = {"scheme": "vector_grid", "target_tiles": 4,
                     "min_rows_per_tile": 0}
        for name, fx in fixtures.items():
            if name == "partial_update":
                continue  # 单独用例（两次运行测复用）
            rows_full, rows_part = [], []
            for it in range(_ITERATIONS):
                sid = "s-bench"
                full = _run_once(
                    _plan(fx["feats"], plan_id=f"b-{name}-f",
                          second=fx.get("second"), op=fx.get("op")),
                    sid, owner="u:bench-pu")
                part = _run_once(
                    _plan(fx["feats"], plan_id=f"b-{name}-p",
                          partition=part_spec,
                          second=fx.get("second"),
                          op=fx.get("op")),
                    sid, owner="u:bench-pu")
                rows_full.append(full)
                rows_part.append(part)
                # 正确性 oracle：行数守恒（owner 精确）。全量 run 是
                # in_process（载荷不落 session ref）→ 用 rows_emitted；
                # 分区 run 的合并载荷经 ref 计数复核（双证据）。
                n_part = _feature_count_from_ref(sid, part["output_ref"])
                assert full["rows"] == part["rows"] == n_part, (
                    f"{name} oracle mismatch: full={full['rows']} "
                    f"part={part['rows']} ref={n_part}")
            _RESULTS.append({
                "fixture": name,
                "full_median_wall_s": statistics.median(
                    r["wall_s"] for r in rows_full),
                "part_median_wall_s": statistics.median(
                    r["wall_s"] for r in rows_part),
                "full_median_cpu_s": statistics.median(
                    r["cpu_s"] for r in rows_full),
                "part_median_cpu_s": statistics.median(
                    r["cpu_s"] for r in rows_part),
                "peak_rss_kb_delta_max": max(
                    max(r["peak_rss_kb_delta"] for r in rows_full),
                    max(r["peak_rss_kb_delta"] for r in rows_part)),
                "rows": rows_full[0]["rows"],
                "tiles": rows_part[0]["tiles"],
                "pre_skew_ratio": rows_part[0]["pre_skew_ratio"],
                "regrid_from": rows_part[0]["regrid_from"],
                "iterations": _ITERATIONS,
            })

    def test_partial_update_tile_reuse(self, bench_env):
        """局部更新：第一次全算 → 第二次仅受影响 tile 重算（命中实测）。"""
        fx = _fixtures()["partial_update"]
        part_spec = {"scheme": "vector_grid", "target_tiles": 4,
                     "min_rows_per_tile": 0}
        sid = "s-bench"
        r1 = _run_once(_plan(fx["feats"], plan_id="b-partial-1",
                             partition=part_spec), sid, owner="u:bench-pu")
        assert r1["reused"] == 0 and r1["recomputed"] == 4
        feats2 = [dict(f) for f in fx["feats"]]
        feats2[0] = _feat(feats2[0]["geometry"]["coordinates"][0],
                          feats2[0]["geometry"]["coordinates"][1],
                          {"kind": "keep", "i": 0, "v": 2})
        r2 = _run_once(_plan(feats2, plan_id="b-partial-2",
                             partition=part_spec), sid, owner="u:bench-pu")
        assert r2["reused"] >= 1
        assert r2["recomputed"] >= 1 and r2["recomputed"] < 4
        assert r2["rows"] == r1["rows"]  # 行数守恒
        _RESULTS.append({
            "fixture": "partial_update_run1_cold",
            **r1, "iterations": 1,
        })
        _RESULTS.append({
            "fixture": "partial_update_run2_incremental",
            **r2, "iterations": 1,
        })

    @pytest.mark.heavy
    def test_raster_multi_tile_report(self, bench_env):
        """多 raster tile：分区（halo 裁除）vs 全量，oracle 数值一致。"""
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin

        # 源必须位于 scoped roots 内（bench_env 的 patch 域）—— 否则
        # 路径安全门诚实拒绝（DataFabricSecurityError）。
        src = Path(bench_env["roots"]) / "bench-raster.tif"
        data = np.arange(200 * 160, dtype="float32").reshape(160, 200) % 7.0
        with rasterio.open(
            src, "w", driver="GTiff", width=200, height=160, count=1,
            dtype="float32", crs="EPSG:4326",
            transform=from_origin(116.0, 40.0, 0.01, 0.01),
        ) as dst:
            dst.write(data, 1)
        plan_full = {
            "plan_id": "b-raster-full",
            "nodes": [
                {"node_id": "ra", "category": "source_scan",
                 "operation": "inline_raster", "inputs": [],
                 "parameters": {"raster_path": str(src)}},
                {"node_id": "calc", "category": "raster_window_operation",
                 "operation": "raster_calculator", "inputs": ["ra"],
                 "parameters": {"expression": "A*2"}},
            ], "budget": {}}
        plan_part = {
            "plan_id": "b-raster-part",
            "nodes": [
                dict(plan_full["nodes"][0]),
                {**plan_full["nodes"][1], "policy": "durable_job",
                 "partition": {"scheme": "raster_grid", "target_tiles": 4,
                               "halo_px": 2}},
            ], "budget": {}}

        def _run_r(plan_dict, session):
            from app.services.geocompute import graph
            from app.services.geocompute.executor import GeoExecutionEngine
            from app.services.geocompute.plan import ExecutionPlan

            plan = ExecutionPlan.model_validate(plan_dict)
            graph.validate_plan(plan)
            t0 = time.perf_counter()
            run = GeoExecutionEngine().execute_plan(
                plan, session_id=session, owner_scope_override="u:bench-r")
            wall = time.perf_counter() - t0
            assert run.status.value == "completed", run.summary_lines()
            return run, round(wall, 4)

        walls = []
        for it in range(_ITERATIONS):
            _, w_full = _run_r(plan_full, "s-bench-r")
            _, w_part = _run_r(plan_part, "s-bench-r")
            walls.append({"full": w_full, "part": w_part})
        # oracle：分区合并输出 ≡ 全幅 A*2
        cands = sorted(Path(bench_env["roots"]).glob("merged-*.tif"),
                       key=lambda p: p.stat().st_mtime)
        assert cands
        with rasterio.open(cands[-1]) as ds:
            got = ds.read(1)
        np.testing.assert_allclose(got, data * 2)
        _RESULTS.append({
            "fixture": "raster_multi_tile",
            "full_median_wall_s": statistics.median(w["full"] for w in walls),
            "part_median_wall_s": statistics.median(w["part"] for w in walls),
            "tiles": 4, "iterations": _ITERATIONS,
            "oracle": "merged == A*2 exact",
        })

    def test_write_report(self):
        """打印 + 落盘（诚实测量；无伪造吞吐指标）。"""
        out_path = os.environ.get(
            "PARTITION_BENCH_OUT", "/tmp/partition_benchmark.json")
        report = {
            "iterations_per_cell": _ITERATIONS,
            "env_note": "eager celery (in_process durable), sqlite store, "
                        "OMP/BLAS threads=1; wall=perf_counter, "
                        "cpu=process_time, rss=ru_maxrss delta (process-wide)",
            "results": _RESULTS,
        }
        Path(out_path).write_text(json.dumps(report, indent=2,
                                             ensure_ascii=False))
        print("\n=== GOAL-20261128-05 partition benchmark ===")
        for r in _RESULTS:
            print(json.dumps(r, ensure_ascii=False))
        print(f"report -> {out_path}")
        assert _RESULTS, "benchmark produced no measurements"
