"""R6 P2 #2531 GIS 数值/新鲜度/存储并发 6 项回归测试（F342/F347/F331/F351/F325/F349）。"""
from __future__ import annotations

import asyncio
import json
import multiprocessing as mp
import threading
from types import SimpleNamespace

import pytest

from app.services.data_fabric.arrow_ops import (
    arrow_bbox_filter,
    bbox_filter_expression,
)
from app.services.data_fabric.query.predicates import (
    bbox_intersects_bounds,
    split_antimeridian_bbox,
)
from app.services.spatial_decision.mcda import MultiCriteriaDecisionEngine
from app.services.spatial_decision.models_v3 import (
    Alternative,
    Criterion,
    CriterionDirection,
    DecisionProblem,
    MissingPolicy,
    TargetAreaSpec,
)


# ── F342 GeoParquet 跨反子午线 bbox 拆分 ──────────────────────────────────────


def test_f342_antimeridian_dict_pruning_and_arrow_paths(tmp_path):
    bq = [170.0, -10.0, -170.0, 10.0]
    assert split_antimeridian_bbox(bq) == [
        [170.0, -10.0, 180.0, 10.0],
        [-180.0, -10.0, -170.0, 10.0],
    ]
    # 175° 与 -175° 均命中，0° 不命中
    assert bbox_intersects_bounds([174.0, -2.0, 176.0, 2.0], bq) is True
    assert bbox_intersects_bounds([-176.0, -2.0, -174.0, 2.0], bq) is True
    assert bbox_intersects_bounds([-5.0, -2.0, 5.0, 2.0], bq) is False
    # 非跨线普通 bbox 行为不变
    assert bbox_intersects_bounds([1.0, 1.0, 2.0, 2.0], [0.0, 0.0, 10.0, 10.0]) is True
    assert bbox_intersects_bounds([11.0, 1.0, 12.0, 2.0], [0.0, 0.0, 10.0, 10.0]) is False

    from app.services.data_fabric.adapters.geoparquet_adapter import GeoParquetAdapter

    adapter = GeoParquetAdapter.__new__(GeoParquetAdapter)
    v2 = SimpleNamespace(filter=None, temporal=None)
    geom_175 = {
        "type": "Point",
        "coordinates": [175.0, 0.0],
    }
    geom_m175 = {"type": "Point", "coordinates": [-175.0, 0.0]}
    geom_0 = {"type": "Point", "coordinates": [0.0, 0.0]}
    assert adapter._row_passes(v2, {}, geom_175, bq) is True
    assert adapter._row_passes(v2, {}, geom_m175, bq) is True
    assert adapter._row_passes(v2, {}, geom_0, bq) is False

    geo_meta = {
        "columns": {
            "geometry": {
                "covering": {
                    "bbox": {"xmin": "xmin", "ymin": "ymin", "xmax": "xmax", "ymax": "ymax"}
                }
            }
        }
    }

    # 行组剪枝（不依赖 pyarrow）：组 0 在 175° 附近（保留），组 1 在 0° 附近（剪掉）
    class _Stat:
        has_min_max = True

        def __init__(self, lo, hi):
            self.min, self.max = lo, hi

    def _make_rg(minx, xmax):
        cols = [
            SimpleNamespace(path_in_schema="xmin", statistics=_Stat(minx, minx)),
            SimpleNamespace(path_in_schema="ymin", statistics=_Stat(-2.0, -1.0)),
            SimpleNamespace(path_in_schema="xmax", statistics=_Stat(xmax, xmax)),
            SimpleNamespace(path_in_schema="ymax", statistics=_Stat(1.0, 2.0)),
        ]
        return SimpleNamespace(num_columns=len(cols), column=lambda j, _c=cols: _c[j])

    fake_pf = SimpleNamespace(
        metadata=SimpleNamespace(
            num_row_groups=2,
            row_group=lambda i: _make_rg(175.0, 175.0) if i == 0 else _make_rg(0.0, 1.0),
        )
    )
    keep, pruned = adapter._row_group_plan(fake_pf, geo_meta, "geometry", bq)
    assert keep == [0] and pruned == 1, (keep, pruned)


def test_f342_arrow_covering_filter_antimeridian():
    pa = pytest.importorskip("pyarrow")
    geo_meta = {
        "columns": {
            "geometry": {
                "covering": {
                    "bbox": {"xmin": "xmin", "ymin": "ymin", "xmax": "xmax", "ymax": "ymax"}
                }
            }
        }
    }
    bq = [170.0, -10.0, -170.0, 10.0]
    table = pa.table(
        {
            "id": ["east_w", "west_e", "mid"],
            "xmin": [174.0, -176.0, -5.0],
            "ymin": [-2.0, -2.0, -2.0],
            "xmax": [176.0, -174.0, 5.0],
            "ymax": [2.0, 2.0, 2.0],
        }
    )
    table = table.replace_schema_metadata({b"geo": json.dumps(geo_meta).encode("utf-8")})
    expr = bbox_filter_expression(
        {"xmin": "xmin", "ymin": "ymin", "xmax": "xmax", "ymax": "ymax"}, bq
    )
    got = table.filter(expr)["id"].to_pylist()
    assert sorted(got) == ["east_w", "west_e"]
    got2 = arrow_bbox_filter(table, bq)["id"].to_pylist()
    assert sorted(got2) == ["east_w", "west_e"]


# ── F347 TOPSIS inf 不得污染向量归一化分母 ────────────────────────────────────


def test_f347_topsis_inf_excluded_from_normalization_and_engine():
    eng = MultiCriteriaDecisionEngine()
    crit = Criterion(
        id="cost",
        name="cost",
        direction=CriterionDirection.MINIMIZE,
        missing_policy=MissingPolicy.IGNORE,
        is_core=False,
    )
    scores = eng.evaluate_topsis(
        raw_matrix={"cost": {"a": 1.0, "b": 2.0, "c": float("inf")}},
        criteria=[crit],
        weights={"cost": 1.0},
        feasible_mask={"a": True, "b": True, "c": True},
    )
    # inf 方案不进入分母，a 与 b 拉开差距，绝不并列满分 1.0
    assert scores["a"] > scores["b"]
    assert scores["b"] < 1.0

    # 字符串 "inf" 直接经 DecisionEngineV3 求解也按缺失处理，有限方案正常区分
    from app.services.spatial_decision.decision_engine_v3 import DecisionEngineV3

    problem = DecisionProblem(
        problem_id="p347",
        goal="minimize cost",
        target_area=TargetAreaSpec(query="test area"),
        alternatives=[
            Alternative(id="a", name="A", attributes={"cost": "1"}),
            Alternative(id="b", name="B", attributes={"cost": "2"}),
            Alternative(id="c", name="C", attributes={"cost": "inf"}),
        ],
        criteria=[crit],
        mcda_method="topsis",
    )
    res = DecisionEngineV3()._solve_problem_math(problem)
    assert res.recommendation.recommended_alternative_id == "a", res.recommendation


# ── F331 time_series 多画幅保留 time_format_hint（+08:00）──────────────────────


def test_f331_time_series_preserves_plus08_format_hint_in_where_and_window():
    from app.services.gis_harness.frame_products.service import plan_from_data
    from app.services.gis_harness.temporal_products.time_filter import (
        apply_time_window_to_doc,
    )

    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"t": "2024-01-01T00:30:00+08:00", "v": 1},
                "geometry": {"type": "Point", "coordinates": [116.0, 39.0]},
            },
            {
                "type": "Feature",
                "properties": {"t": "2024-01-02T00:30:00+08:00", "v": 2},
                "geometry": {"type": "Point", "coordinates": [117.0, 39.0]},
            },
        ],
    }
    plan = plan_from_data(
        fc,
        product_kind="time_series",
        layer_id="lyr",
        ref_id="ref1",
        content_revision=1,
        time_field="t",
    )
    assert plan["ok"] is True, plan
    frames = plan["frames"]
    assert len(frames) == 2
    for f in frames:
        tw = f["time_window"]
        assert tw["time_format_hint"] and tw["time_format_hint"].endswith("+08:00")
        terms = f["binding_where"]["terms"]
        assert all(str(t["value"]).endswith("+08:00") for t in terms), terms
        # 共享分级过滤应命中本帧 1 条（而非空集）
        assert len(f["shared_fc"]["features"]) == 1, (f["frame_id"], f["binding_where"])

    # resolver 步骤 3 的 apply_time_window_to_doc 也使用同一 hint 保留本帧要素
    f0 = frames[0]
    doc = {
        "layers": [{"id": "lyr", "type": "circle", "source": "src1"}],
        "sources": {"src1": {"type": "geojson", "data": fc}},
    }
    out = apply_time_window_to_doc(doc, f0["time_window"])
    kept = out["sources"]["src1"]["data"]["features"]
    assert len(kept) == 1, kept


# ── F351 站位层父属性不得覆盖权威 sample_id 等字段 ────────────────────────────


def test_f351_station_layer_parent_attrs_cannot_spoof_reserved_fields():
    from app.services.raster_sampling.contracts import SampleRow
    from app.services.raster_sampling.publish import build_station_layer
    from app.services.raster_sampling.stations import Station

    st = Station(
        sample_id="s-real-0",
        station_index=0,
        x=120.0,
        y=30.0,
        parent_locator="pt-1",
        parent_attrs={
            "sample_id": "spoofed-id",
            "station_index": "999",
            "invalid_cells": "999",
            "v1_1": "888",
            "name": "keep-me",
        },
    )
    row = SampleRow(
        sample_id=st.sample_id,
        station_index=0,
        source_ref="rs1",
        band=1,
        station_x=120.0,
        station_y=30.0,
        station_crs="EPSG:4326",
        raw_value=42.0,
        valid=True,
    )
    fc = build_station_layer(SimpleNamespace(stations=[st]), [row])
    feat = fc["features"][0]
    p = feat["properties"]
    assert feat["id"] == "s-real-0"
    assert p["sample_id"] == "s-real-0"
    assert p["station_index"] == 0
    assert p["invalid_cells"] == 0
    assert p["name"] == "keep-me"
    assert p["v1_1"] == 42.0


# ── F325 ModelLineageStore 跨进程追加锁与唯一 seq ─────────────────────────────


def _lineage_proc_worker(root: str, worker_id: int, n: int) -> None:
    from pathlib import Path
    from app.services.modelops.lineage import (
        EVENT_PROVENANCE_NOTE,
        ModelLineageStore,
    )

    store = ModelLineageStore(Path(root))
    for i in range(n):
        store.append(
            "m1", "1.0.0",
            event_type=EVENT_PROVENANCE_NOTE,
            payload={"worker": worker_id, "i": i},
        )


def test_f325_lineage_cross_process_concurrent_unique_seq(tmp_path):
    root = str(tmp_path / "lineage")
    procs = [mp.Process(target=_lineage_proc_worker, args=(root, w, 8)) for w in range(4)]
    for pr in procs:
        pr.start()
    for pr in procs:
        pr.join(timeout=60)
        assert pr.exitcode == 0, pr.exitcode

    from pathlib import Path
    from app.services.modelops.lineage import ModelLineageStore

    store = ModelLineageStore(Path(root))
    events = store.history("m1", "1.0.0")
    seqs = [int(e["seq"]) for e in events]
    assert len(seqs) == 32
    assert seqs == list(range(1, 33)), seqs

    # 多实例线程交错 promotion/retirement：seq 严格唯一且状态由最新 seq 决定
    results = []
    lock = threading.Lock()

    def _promote(i: int) -> None:
        s = ModelLineageStore(Path(root))
        ev = s.append(
            "m2", "1.0.0",
            event_type="promotion" if i % 2 == 0 else "retirement",
            payload={"stage": "production"},
        )
        with lock:
            results.append(ev["seq"])

    ts = [threading.Thread(target=_promote, args=(i,)) for i in range(20)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(results) == list(range(1, 21))


# ── F349 RedisSessionStore 跨 loop 并发使用各自 loop 的客户端 ─────────────────


async def test_f349_redis_get_uses_local_loop_client_across_await_pause(monkeypatch):
    import fakeredis.aioredis

    from app.services.session_data_redis import RedisSessionStore

    store = RedisSessionStore(redis_url="redis://mock-f349:6379/0")
    loop_a = asyncio.get_running_loop()

    class _LoopAffineWrapper:
        """包装 fakeredis：跨 loop 使用抛 RuntimeError，并在 hget 后插入可控暂停。"""

        def __init__(self, inner):
            self._inner = inner
            self.bound_loop = None

        def _check(self):
            lp = asyncio.get_running_loop()
            if self.bound_loop is None:
                self.bound_loop = lp
            if lp is not self.bound_loop:
                raise RuntimeError(f"client attached to different loop: {self.bound_loop} vs {lp}")

        async def hget(self, *a, **kw):
            self._check()
            out = await self._inner.hget(*a, **kw)
            # 在 loop A 的 hget 返回后、下一次 get 之前暂停，让 loop B 抢占绑定
            if self.bound_loop is loop_a:
                ev = asyncio.get_event_loop()._f349_gate
                if ev is not None and not ev.is_set():
                    await ev.wait()
            return out

        def __getattr__(self, name):
            attr = getattr(self._inner, name)
            if not callable(attr):
                return attr

            def wrapper(*args, **kwargs):
                self._check()
                return attr(*args, **kwargs)

            return wrapper

    import fakeredis as _fakeredis_mod

    shared_server = _fakeredis_mod.FakeServer()
    clients = []

    def _from_url(*a, **kw):
        c = _LoopAffineWrapper(
            fakeredis.aioredis.FakeRedis(server=shared_server, decode_responses=False)
        )
        clients.append(c)
        return c

    monkeypatch.setattr("redis.asyncio.Redis.from_url", _from_url)

    loop_a._f349_gate = None
    # 直接用 Redis 底层写入 alias/data 键（与 get 读取布局一致）：
    r_a = await store._ensure_connected()
    data_key = store._data_key("sess-f349", "ref-1")
    await r_a.set(data_key, b'{"v": 1}')
    await r_a.hset(store._aliases_key("sess-f349"), "ref-1", "ref-1")
    await r_a.zadd(store._refs_order_key("sess-f349"), {"ref-1": 1.0})
    # get() 还会 bump recency（zadd）→ 确认 fakeredis 支持
    gate = asyncio.Event()
    loop_a._f349_gate = gate

    results = {}

    async def _task_a():
        try:
            results["a"] = await store.get("sess-f349", "ref-1")
        except BaseException as exc:  # noqa: BLE001
            results["a_err"] = repr(exc)

    ta = asyncio.create_task(_task_a())
    await asyncio.sleep(0.05)  # 让 loop A 停在 hget 后的 gate 上

    # 在另一个线程的 loop B 并发物化同一 store（会改写共享 self._r 为 loop B 的客户端）
    box = {}

    def _run_b():
        lp = asyncio.new_event_loop()
        asyncio.set_event_loop(lp)
        try:
            box["b"] = lp.run_until_complete(store.get("sess-f349", "ref-1"))
        except BaseException as exc:  # noqa: BLE001
            box["b_err"] = repr(exc)
        finally:
            lp.close()
            asyncio.set_event_loop(None)

    tb = threading.Thread(target=_run_b)
    tb.start()
    tb.join(timeout=10)
    gate.set()
    await asyncio.wait_for(ta, timeout=5)

    assert "b" in box, box
    assert box["b"] == {"v": 1}, box
    assert "a" in results, results
    assert results["a"] == {"v": 1}, results
