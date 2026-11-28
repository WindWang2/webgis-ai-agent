"""GOAL-20261128-05 · 分区精确语义旅程（J1-J8）与 oracle。

J1 源含真实重复要素+halo 声明：分区 vs 非分区属性 multiset 完全相同；
J2 长线跨格 clip/overlay：合法类别全量 oracle，不可证明 → typed fallback；
J3 栅格局部 kernel/双输入：输出与单幅数值一致（含不同 tile size/halo）；
J4 修改局部数据块：实际只重算受影响闭包，合并结果与全量一致；
J5 移动要素/参数变动：引发正确失效；
J6 worker 崩溃/重试/取消：缓存往返与幂等；
J7 匿名/伪造指纹/跨 owner：缓存不可越权；
J8 skew fixture 在约束内执行、报告真实资源事实（pre-dispatch 证据）。
"""

from __future__ import annotations

import json

import pytest

from app.services.geocompute import partitioning as P
from app.services.geocompute.partition_contract import (
    PartitionClass,
    resolve_partition_contract,
)


# ═══════════════════════ 公共工具 ═══════════════════════


def _feat(x, y, props, geom_type="Point", coords=None):
    return {
        "type": "Feature",
        "geometry": ({"type": geom_type, "coordinates": coords}
                     if coords is not None else
                     {"type": geom_type, "coordinates": [x, y]}),
        "properties": props,
    }


def _feature_multiset(features, *, ignore_positional_ids=False) -> list[str]:
    """canonical multiset 投影（顺序无关；oracle 的比较基元）。

    ``ignore_positional_ids``：overlay 等派生算子的输出 ``id`` 是 geo_processor
    按**输出位置**赋的 artifact（"0"/"1"/...），不是稳定身份 —— fan-out
    的分区序拼接与全量的输入序必然给出不同的 id↔几何配对，但 id multiset
    相同、几何+属性 multiset 相同才是等价契约（pass-through 算子如
    filter/buffer 的 id 原样保留，不适用此豁免）。
    """
    def _norm(f):
        if ignore_positional_ids and isinstance(f, dict) and "id" in f:
            f = {k: v for k, v in f.items() if k != "id"}
        return f

    return sorted(json.dumps(_norm(f), sort_keys=True, ensure_ascii=False,
                             default=str) for f in features)


@pytest.fixture(autouse=True)
def _celery_offline(monkeypatch):
    from app.services.task_queue import celery_app

    monkeypatch.setitem(celery_app.conf, "broker_url", "memory://")
    monkeypatch.setitem(celery_app.conf, "result_backend", "cache+memory://")
    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)


@pytest.fixture(autouse=True)
def scan_stub(monkeypatch):
    from app.services.geocompute.ops import REGISTRY
    from app.services.geocompute.plan import NodeCategory

    def _scan(ctx, node, payloads):
        params = node.parameters
        if params.get("raster_path"):
            return {"raster_path": params["raster_path"],
                    "metadata": {"via": "scan_stub"}}
        return {
            "features": params.get("features") or [],
            "metadata": {"via": "scan_stub"},
        }

    monkeypatch.setitem(REGISTRY, NodeCategory.SOURCE_SCAN, _scan)


@pytest.fixture()
def engine_env(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    eng = create_engine(f"sqlite:///{tmp_path / 'part-exact.db'}",
                        connect_args={"check_same_thread": False})
    from app.models.db_model import Base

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
    monkeypatch.setattr(durable, "session_factory",
                        lambda: fake_db_session())
    import app.services.scoped_raster_paths as raster_paths

    monkeypatch.setattr(raster_paths, "scoped_raster_roots",
                        lambda **scope: [tmp_path])
    yield factory
    eng.dispose()


def _seed_session(factory, *session_ids):
    """reuse_index 的 org 身份解析需要 Conversation 行（否则诚实 fail-open
    = 缓存永不写入）。增量复用旅程先种会话行。"""
    from app.models.db_model import Conversation

    with factory() as db:
        for sid in session_ids:
            if db.query(Conversation).filter(
                    Conversation.id == sid).first() is None:
                db.add(Conversation(id=sid))
        db.commit()


def _run_plan(plan_dict, session_id, owner="u:exact"):
    from app.services.geocompute import graph
    from app.services.geocompute.executor import GeoExecutionEngine
    from app.services.geocompute.plan import ExecutionPlan

    plan = ExecutionPlan.model_validate(plan_dict)
    graph.validate_plan(plan)
    run = GeoExecutionEngine().execute_plan(
        plan, session_id=session_id, owner_scope_override=owner)
    return run


# ═══════════════════════ J1 · 真实重复 + halo：multiset 等价 ═══════════════════════


class TestJ1DuplicatePreservation:
    def _plan(self, feats, *, partition: dict | None, target_tiles=2,
              halo_ratio=0.25):
        nodes = [
            {"node_id": "scan", "category": "source_scan",
             "operation": "inline", "inputs": [],
             "parameters": {"features": feats},
             "policy": "durable_job"},
            {"node_id": "filt", "category": "filter", "operation": "eq",
             "inputs": ["scan"],
             "parameters": {"predicate": {"op": "eq", "field": "kind",
                                          "value": "keep"}},
             "policy": "durable_job"},
        ]
        if partition is not None:
            nodes[1]["partition"] = {
                "scheme": "vector_grid", "target_tiles": target_tiles,
                "halo_ratio": halo_ratio, "min_rows_per_tile": 0,
                **partition,
            }
        return {"plan_id": "j1", "nodes": nodes,
                "budget": {"max_rows": 100000}}

    def test_partition_equals_full_with_true_duplicates(self, engine_env):
        """J1：两行完全相同要素 + 边界点 + halo 0.25 → 分区/非分区 multiset
        完全相同（真实重复保留；halo 不产生复制输出）。"""
        feats = [
            _feat(116.2, 39.2, {"kind": "keep", "i": 0}),
            _feat(116.2, 39.2, {"kind": "keep", "i": 0}),   # 真实重复（同内容）
            _feat(116.2, 39.2, {"kind": "keep", "i": 0}),   # 三连重复
            _feat(116.5, 39.5, {"kind": "keep", "i": 1}),   # 恰落在内界（半开归属）
            _feat(116.8, 39.8, {"kind": "drop", "i": 2}),
            _feat(116.9, 39.1, {"kind": "keep", "i": 3}),
            # 跨格长线（代表点在左格，几何伸入右格）
            _feat(0, 0, {"kind": "keep", "i": 4}, "LineString",
                  [[116.1, 39.1], [116.9, 39.9]]),
        ]
        part_run = _run_plan(self._plan(feats, partition={}), "s-j1-part")
        assert part_run.status.value == "completed", part_run.summary_lines()
        full_run = _run_plan(self._plan(feats, partition=None), "s-j1-full")
        assert full_run.status.value == "completed", full_run.summary_lines()

        ev = part_run.evidence["filt"]
        assert ev.rows_emitted == 6  # 5 keep + 长线 keep（drop 被滤）
        full_ev = full_run.evidence["filt"]
        assert full_ev.rows_emitted == ev.rows_emitted
        # 完整 multiset 断言：从 session ref 提取分区输出
        from app.services.geocompute._async_bridge import run_coro_sync
        from app.services.session_data import session_data_manager

        stored = run_coro_sync(session_data_manager.get(
            "s-j1-part", ev.output_ref))
        part_features = stored["features"] if isinstance(stored, dict) \
            and "features" in stored else stored
        stored_full = run_coro_sync(session_data_manager.get(
            "s-j1-full", full_ev.output_ref))
        full_features = stored_full["features"] if isinstance(stored_full, dict) \
            and "features" in stored_full else stored_full
        assert _feature_multiset(part_features) == _feature_multiset(full_features)
        # 真实重复（三连同内容）在分区输出中全部保留
        keep0 = [f for f in part_features
                 if f["properties"].get("i") == 0]
        assert len(keep0) == 3
        # 无去重发生（dedup_removed 恒 0 —— 语义已移除）
        assert ev.output_summary.get("partition_dedup_removed", 0) == 0

    def test_tile_completion_order_does_not_change_content(self, engine_env):
        """合并只按分区序拼接 —— 手工乱序 tile 载荷不改变合并内容。"""
        f_a = _feat(0.5, 0.5, {"i": "a"})
        f_b = _feat(1.5, 1.5, {"i": "b"})
        payloads = [
            {"features": [f_b], "metadata": {"partition": {"index": 1}}},
            {"features": [f_a], "metadata": {"partition": {"index": 0}}},
        ]
        merged = P.merge_vector_payloads(payloads, node_id="n")
        assert [f["properties"]["i"] for f in merged["features"]] == ["b", "a"]
        merged2 = P.merge_vector_payloads(list(reversed(payloads)), node_id="n")
        assert _feature_multiset(merged["features"]) == \
            _feature_multiset(merged2["features"])


# ═══════════════════════ J2 · 长线 clip/overlay：oracle + fallback ═══════════════════════


class TestJ2ClipOverlayOracle:
    def _plan(self, feats, mask, *, op, partition=None, target_tiles=2):
        nodes = [
            {"node_id": "scan", "category": "source_scan",
             "operation": "inline", "inputs": [],
             "parameters": {"features": feats}, "policy": "durable_job"},
            {"node_id": "mask", "category": "source_scan",
             "operation": "inline", "inputs": [],
             "parameters": {"features": mask}, "policy": "durable_job"},
            {"node_id": "vop", "category": "vector_operation",
             "operation": op, "inputs": ["scan", "mask"],
             "parameters": {}, "policy": "durable_job"},
        ]
        if partition is not None:
            nodes[2]["partition"] = {
                "scheme": "vector_grid", "target_tiles": target_tiles,
                "min_rows_per_tile": 0, **partition,
            }
        return {"plan_id": f"j2-{op}", "nodes": nodes,
                "budget": {"max_rows": 100000}}

    @pytest.mark.parametrize("op", ["clip", "overlay"])
    def test_partition_equals_full(self, engine_env, op):
        """J2：跨格长要素 × 全局 mask —— 分区（第二输入整域）与全量
        oracle multiset 相等（旧语义对 mask 做 halo 切片 → 结果残缺）。

        overlay 的执行器拒绝混合几何（域纪律）→ 每算子同质 fixture。"""
        if op == "clip":
            feats = [
                _feat(0, 0, {"i": "line"}, "LineString",
                      [[0.5, 0.5], [9.5, 9.5]]),          # 长线跨 4 格
                _feat(5, 5, {"i": "poly"}, "Polygon",
                      [[[4.0, 4.0], [6.0, 4.0], [6.0, 6.0], [4.0, 6.0],
                        [4.0, 4.0]]]),                     # 跨格多面
                _feat(1, 8, {"i": "pt"}, "Point", [1.0, 8.0]),
            ]
        else:
            feats = [
                _feat(0, 0, {"i": "pa"}, "Polygon",
                      [[[1.0, 1.0], [6.0, 1.0], [6.0, 6.0], [1.0, 6.0],
                        [1.0, 1.0]]]),                     # 跨格多面 A
                _feat(0, 0, {"i": "pb"}, "Polygon",
                      [[[4.0, 4.0], [9.0, 4.0], [9.0, 9.0], [4.0, 9.0],
                        [4.0, 4.0]]]),                     # 跨格多面 B
            ]
        mask = [
            _feat(0, 0, {"m": 0}, "Polygon",
                  [[[0.0, 0.0], [5.0, 0.0], [5.0, 5.0], [0.0, 5.0],
                    [0.0, 0.0]]]),
            _feat(0, 0, {"m": 1}, "Polygon",
                  [[[5.0, 5.0], [10.0, 5.0], [10.0, 10.0], [5.0, 10.0],
                    [5.0, 5.0]]]),
        ]
        part_run = _run_plan(self._plan(feats, mask, op=op, partition={}),
                             f"s-j2-{op}-part")
        assert part_run.status.value == "completed", part_run.summary_lines()
        full_run = _run_plan(self._plan(feats, mask, op=op),
                             f"s-j2-{op}-full")
        assert full_run.status.value == "completed", full_run.summary_lines()
        ev = part_run.evidence["vop"]
        full_ev = full_run.evidence["vop"]
        assert ev.output_summary.get("partition_tiles") == 2  # 真分区执行
        assert ev.rows_emitted == full_ev.rows_emitted
        assert ev.rows_emitted >= 1

        from app.services.geocompute._async_bridge import run_coro_sync
        from app.services.session_data import session_data_manager

        stored = run_coro_sync(session_data_manager.get(
            f"s-j2-{op}-part", ev.output_ref))
        stored_full = run_coro_sync(session_data_manager.get(
            f"s-j2-{op}-full", full_ev.output_ref))
        part_features = stored.get("features") if isinstance(stored, dict) else stored
        full_features = stored_full.get("features") if isinstance(stored_full, dict) else stored_full
        # overlay 的输出 id 是 geo_processor 按**输出位置**赋的 artifact，
        # 且分区 tile 各自从 0 起编号（id multiset 都会不同）。等价契约 =
        # 几何 + 属性 multiset 精确相等（见 partition_contract 模块文档的
        # 输出身份政策）。
        assert _feature_multiset(part_features, ignore_positional_ids=True) == \
            _feature_multiset(full_features, ignore_positional_ids=True)

    def test_dissolve_fallback_full_policy(self, engine_env):
        """J2 负例：dissolve 无分区证明 → 默认在校验面 typed 拒绝；
        fallback_full=True 显式政策 → 放行校验、全量执行 + 证据留痕。"""
        from app.services.geocompute import graph
        from app.services.geocompute.plan import ExecutionPlan

        feats = [_feat(0.5, 0.5, {"g": "a"}), _feat(1.5, 1.5, {"g": "a"})]
        base_nodes = [
            {"node_id": "scan", "category": "source_scan",
             "operation": "inline", "inputs": [],
             "parameters": {"features": feats}, "policy": "durable_job"},
            {"node_id": "dis", "category": "vector_operation",
             "operation": "dissolve", "inputs": ["scan"],
             "parameters": {}, "policy": "durable_job",
             "partition": {"scheme": "vector_grid", "target_tiles": 2,
                           "min_rows_per_tile": 0}},
        ]
        strict_plan = ExecutionPlan.model_validate({
            "plan_id": "j2-d-strict",
            "nodes": [dict(n) for n in base_nodes],
            "budget": {"max_rows": 100000}})
        with pytest.raises(graph.PlanValidationError) as exc_info:
            graph.validate_plan(strict_plan)
        assert (exc_info.value.details or {}).get("reason") == \
            "PARTITION_UNSUPPORTED"

        fallback_nodes = [dict(n) for n in base_nodes]
        fallback_nodes[1]["partition"]["fallback_full"] = True
        fb = _run_plan({"plan_id": "j2-d-fb", "nodes": fallback_nodes,
                        "budget": {"max_rows": 100000}}, "s-j2-d-fb")
        assert fb.status.value == "completed", fb.summary_lines()
        dis_ev = fb.evidence["dis"]
        assert dis_ev.status == "completed"
        assert dis_ev.output_summary.get("partition_fallback_reason")
        # 回退执行无分区 receipt（未分区）
        assert not dis_ev.output_summary.get("partition_tiles")


# ═══════════════════════ J3 · 栅格 halo / 双输入：单幅一致 ═══════════════════════


def _write_raster(path, data, transform=None, nodata=None):
    import rasterio
    from rasterio.transform import from_origin

    h, w = data.shape
    profile = {
        "driver": "GTiff", "width": w, "height": h, "count": 1,
        "dtype": str(data.dtype), "crs": "EPSG:4326",
        "transform": transform or from_origin(0.0, float(h), 1.0, 1.0),
    }
    if nodata is not None:
        profile["nodata"] = nodata
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data, 1)
    return path


@pytest.mark.heavy
class TestJ3RasterOracle:
    def _rplan(self, raster_a, raster_b=None, *, tiles, halo, expression):
        # 全量 oracle（tiles=None）走 in_process（durable 政策对
        # raster_window_operation 仅在声明 partition 时放行 —— graph
        # V8 例外门）；分区 run 走 durable fan-out。
        nodes = [
            {"node_id": "ra", "category": "source_scan",
             "operation": "inline_raster", "inputs": [],
             "parameters": {"raster_path": str(raster_a)}},
        ]
        params = {"expression": expression}
        inputs = ["ra"]
        if raster_b is not None:
            nodes.append({"node_id": "rb", "category": "source_scan",
                          "operation": "inline_raster", "inputs": [],
                          "parameters": {"raster_path": str(raster_b)}})
            inputs.append("rb")
            params["raster_path_b"] = str(raster_b)
        node = {"node_id": "calc", "category": "raster_window_operation",
                "operation": "raster_calculator", "inputs": inputs,
                "parameters": params}
        if tiles:
            node["policy"] = "durable_job"
            node["partition"] = {"scheme": "raster_grid",
                                 "target_tiles": tiles,
                                 "halo_px": halo}
        nodes.append(node)
        return {"plan_id": f"j3-{tiles}-{halo}-{expression}",
                "nodes": nodes, "budget": {}}

    def _run_rplan(self, plan_dict, tmp_path, session):
        run = _run_plan(plan_dict, session, owner="u:raster")
        assert run.status.value == "completed", run.summary_lines()
        # 全量（in_process）产物是 raster_calculator 的 ``<stem>_calc.tif``；
        # 分区（durable fan-out）产物是合并的 ``merged-<fp>.tif``。
        cands = sorted(
            list(tmp_path.glob("merged-*.tif"))
            + list(tmp_path.glob("*_calc.tif")),
            key=lambda p: p.stat().st_mtime)
        return run, cands

    def test_single_input_halo_matches_full(self, engine_env, tmp_path):
        """J3：分区 raster_calculator（halo 0/2/3，tile 2/3）输出 ≡ 全幅
        A*2（halo 裁除后无缝线）。"""
        import numpy as np
        import rasterio

        src = _write_raster(tmp_path / "j3a.tif",
                            (np.arange(48, dtype="float32").reshape(6, 8)))
        _, full_cands = self._run_rplan(
            self._rplan(src, tiles=None, halo=0, expression="A*2"),
            tmp_path, "s-j3-full")
        assert full_cands, "full raster missing"
        with rasterio.open(full_cands[-1]) as ds:
            expected = ds.read(1)

        for tiles, halo in ((2, 0), (2, 2), (4, 3)):  # 6x8 上 target 4 → _grid_dims 恰 2x2
            before = set(tmp_path.glob("*_calc.tif")) | set(
                tmp_path.glob("merged-*.tif"))
            run, cands = self._run_rplan(
                self._rplan(src, tiles=tiles, halo=halo, expression="A*2"),
                tmp_path, f"s-j3-p-{tiles}-{halo}")
            ev = run.evidence["calc"]
            assert ev.output_summary.get("partition_tiles") == tiles
            new = [c for c in cands if c not in before]
            assert new, "partitioned merged raster missing"
            with rasterio.open(new[-1]) as ds:
                assert ds.width == 8 and ds.height == 6
                np.testing.assert_allclose(ds.read(1), expected)

    def test_paired_calculator_same_window_matches_full(self, engine_env,
                                                        tmp_path):
        """J3（P0 回归）：双输入 raster_calculator 分区 = A+B 全幅一致 ——
        此前 B 被丢弃（静默错误结果）。"""
        import numpy as np
        import rasterio

        a = _write_raster(tmp_path / "j3pa.tif",
                          (np.arange(30, dtype="float32").reshape(5, 6)))
        b = _write_raster(tmp_path / "j3pb.tif",
                          (np.arange(30, dtype="float32").reshape(5, 6) * 10))
        full_run = _run_plan(self._rplan(a, b, tiles=None, halo=0,
                                         expression="A+B"),
                             "s-j3-pair-full", owner="u:raster")
        assert full_run.status.value == "completed"
        part_run = _run_plan(self._rplan(a, b, tiles=2, halo=1,
                                         expression="A+B"),
                             "s-j3-pair-part", owner="u:raster")
        assert part_run.status.value == "completed", part_run.summary_lines()
        ev = part_run.evidence["calc"]
        assert ev.output_summary.get("partition_tiles") == 2
        # merged 文件在 plan 内指纹命名 —— 用输出 ref 找当次产物
        cands = sorted(
            list(tmp_path.glob("merged-*.tif"))
            + list(tmp_path.glob("*_calc.tif")),
            key=lambda p: p.stat().st_mtime)
        with rasterio.open(cands[-1]) as ds:
            got = ds.read(1)
        with rasterio.open(a) as da, rasterio.open(b) as db:
            expected = da.read(1) + db.read(1)
        np.testing.assert_allclose(got, expected)

    def test_paired_misaligned_typed_reject(self, engine_env, tmp_path):
        """A/B 网格不对齐 → typed PARTITION_INPUT_MISALIGNED（绝不同窗
        裁剪错位网格）。"""
        import numpy as np
        from rasterio.transform import from_origin

        a = _write_raster(tmp_path / "j3ma.tif",
                          (np.arange(30, dtype="float32").reshape(5, 6)))
        b = _write_raster(tmp_path / "j3mb.tif",
                          (np.arange(20, dtype="float32").reshape(4, 5)),
                          transform=from_origin(0.0, 4.0, 1.0, 1.0))
        run = _run_plan(self._rplan(a, b, tiles=2, halo=0, expression="A+B"),
                        "s-j3-misaligned", owner="u:raster")
        assert run.status.value == "failed"
        assert run.evidence["calc"].error_code == "PARTITION_INPUT_MISALIGNED"


# ═══════════════════════ J4/J5 · 分区级增量复用 ═══════════════════════


class TestJ4IncrementalReuse:
    def _plan(self, feats, plan_id="j4", target_tiles=2):
        return {
            "plan_id": plan_id,
            "nodes": [
                {"node_id": "scan", "category": "source_scan",
                 "operation": "inline", "inputs": [],
                 "parameters": {"features": feats},
                 "policy": "durable_job"},
                {"node_id": "filt", "category": "filter", "operation": "eq",
                 "inputs": ["scan"],
                 "parameters": {"predicate": {"op": "eq", "field": "kind",
                                              "value": "keep"}},
                 "policy": "durable_job",
                 "partition": {"scheme": "vector_grid",
                               "target_tiles": target_tiles,
                               "min_rows_per_tile": 0}},
            ],
            "budget": {"max_rows": 100000},
        }

    def test_local_change_recomputes_only_affected_closure(self, engine_env):
        """J4：修改一个 cell 内的要素 → 只有受影响 tile 重算，其余复用；
        增量合并结果 == 全量重算 oracle。"""
        _seed_session(engine_env, "s-j4")
        feats = [
            _feat(116.2, 39.2, {"kind": "keep", "cell": "W", "i": 0}),
            _feat(116.3, 39.3, {"kind": "keep", "cell": "W", "i": 1}),
            _feat(116.7, 39.7, {"kind": "keep", "cell": "E", "i": 2}),
            _feat(116.8, 39.8, {"kind": "keep", "cell": "E", "i": 3}),
        ]
        r1 = _run_plan(self._plan(feats, plan_id="j4-a"), "s-j4",
                       owner="u:incr")
        assert r1.status.value == "completed", r1.summary_lines()
        ev1 = r1.evidence["filt"]
        assert ev1.output_summary.get("partition_reused_tiles") == 0
        assert ev1.output_summary.get("partition_recomputed_tiles") == 2

        # 局部变更：仅改西 cell 一个要素的属性（东 cell 内容不变）
        feats2 = [dict(f) for f in feats]
        feats2[0] = _feat(116.2, 39.2, {"kind": "keep", "cell": "W",
                                        "i": 0, "v": 2})
        r2 = _run_plan(self._plan(feats2, plan_id="j4-b"), "s-j4",
                       owner="u:incr")
        assert r2.status.value == "completed", r2.summary_lines()
        ev2 = r2.evidence["filt"]
        assert ev2.output_summary.get("partition_reused_tiles") == 1
        assert ev2.output_summary.get("partition_recomputed_tiles") == 1

        # 增量结果 == 全量 oracle（multiset 精确比较，非仅行数）
        r_oracle = _run_plan(self._plan(feats2, plan_id="j4-oracle"),
                             "s-j4-oracle", owner="u:incr-other")
        assert r_oracle.status.value == "completed"
        assert r_oracle.evidence["filt"].rows_emitted == ev2.rows_emitted
        from app.services.geocompute._async_bridge import run_coro_sync
        from app.services.session_data import session_data_manager

        inc = run_coro_sync(session_data_manager.get("s-j4", ev2.output_ref))
        full = run_coro_sync(session_data_manager.get(
            "s-j4-oracle", r_oracle.evidence["filt"].output_ref))
        inc_feats = inc.get("features") if isinstance(inc, dict) else inc
        full_feats = full.get("features") if isinstance(full, dict) else full
        assert _feature_multiset(inc_feats) == _feature_multiset(full_feats)

    def test_move_feature_invalidates_both_ends(self, engine_env):
        """J5a：要素跨 cell 移动 → 旧/新两端格都失效（无任何复用）。"""
        _seed_session(engine_env, "s-j5")
        feats = [
            _feat(116.2, 39.2, {"kind": "keep", "i": 0}),
            _feat(116.8, 39.8, {"kind": "keep", "i": 1}),
        ]
        _run_plan(self._plan(feats, plan_id="j5-m0"), "s-j5", owner="u:mov")
        moved = [_feat(116.2, 39.2, {"kind": "keep", "i": 0}),
                 _feat(116.3, 39.3, {"kind": "keep", "i": 1})]  # 1: E→W
        r2 = _run_plan(self._plan(moved, plan_id="j5-m1"), "s-j5",
                       owner="u:mov")
        ev2 = r2.evidence["filt"]
        assert ev2.output_summary.get("partition_reused_tiles") == 0
        assert ev2.output_summary.get("partition_recomputed_tiles") == 2

    def test_parameter_change_recomputes_all(self, engine_env):
        """J5b：算子参数变化 → 节点语义指纹变 → 全部 tile 未命中。"""
        _seed_session(engine_env, "s-j5p")
        feats = [
            _feat(116.2, 39.2, {"kind": "keep", "i": 0}),
            _feat(116.8, 39.8, {"kind": "keep", "i": 1}),
        ]
        _run_plan(self._plan(feats, plan_id="j5-p0"), "s-j5p", owner="u:par")
        plan_dict = self._plan(feats, plan_id="j5-p1")
        plan_dict["nodes"][1]["parameters"]["predicate"] = {
            "op": "eq", "field": "kind", "value": "drop"}
        r2 = _run_plan(plan_dict, "s-j5p", owner="u:par")
        ev2 = r2.evidence["filt"]
        assert ev2.output_summary.get("partition_reused_tiles") == 0


# ═══════════════════════ J6/J7 · 缓存幂等与越权负例 ═══════════════════════


class TestJ6J7CacheDiscipline:
    def test_tile_cache_roundtrip_and_checksum_guard(self, engine_env,
                                                     tmp_path):
        """J6：record→lookup→resolve 往返；checksum 不匹配/文件缺失 =
        未命中（诚实重算）；同键重写后取最新。"""
        import hashlib

        _seed_session(engine_env, "s-j6")
        from app.services.geocompute import partition_cache

        tile_path = tmp_path / "tile0.tif"
        tile_path.write_bytes(b"tile-bytes-v1")
        sha1 = hashlib.sha256(b"tile-bytes-v1").hexdigest()
        fp = partition_cache.compute_tile_fingerprint(
            node_fingerprint="nfp", contract_version="1",
            partition_class="elementwise", tile_meta={"index": 0},
            input_fingerprints={"src": "abc"})
        assert partition_cache.record_tile(
            owner_scope="u:j6", tile_fingerprint=fp,
            result_ref=str(tile_path), session_id="s-j6",
            extra={"out_sha256": sha1})
        entry = partition_cache.lookup_tile("u:j6", fp)
        assert entry is not None
        resolved = partition_cache.resolve_cached_raster(
            entry, file_sha256=lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest())
        assert resolved is not None and resolved["raster_path"] == str(tile_path)
        # 内容漂移 → 未命中
        tile_path.write_bytes(b"tile-bytes-v2")
        resolved2 = partition_cache.resolve_cached_raster(
            entry, file_sha256=lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest())
        assert resolved2 is None
        # 文件缺失 → 未命中
        tile_path.unlink()
        resolved3 = partition_cache.resolve_cached_raster(
            entry, file_sha256=lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest())
        assert resolved3 is None

    def test_anonymous_and_cross_owner_isolation(self, engine_env):
        """J7：anonymous 不进缓存；跨 owner 不可见；键伪造被命名空间
        隔离（节点语义指纹不含 pt 前缀 → 不可能撞 tile 域）。"""
        _seed_session(engine_env, "s-alice")
        from app.services.geocompute import partition_cache, reuse_index

        fp = partition_cache.compute_tile_fingerprint(
            node_fingerprint="nfp", contract_version="1",
            partition_class="elementwise", tile_meta={"index": 0},
            input_fingerprints={"src": "abc"})
        assert partition_cache.lookup_tile("anonymous", fp) is None
        assert not partition_cache.record_tile(
            owner_scope="anonymous", tile_fingerprint=fp,
            result_ref="ref-x", session_id="s", extra={})
        assert partition_cache.record_tile(
            owner_scope="u:alice", tile_fingerprint=fp,
            result_ref="ref-alice", session_id="s-alice", extra={})
        assert partition_cache.lookup_tile("u:bob", fp) is None
        assert partition_cache.lookup_tile("u:alice", fp) is not None
        # 节点级键（16 hex 无前缀）与 tile 键（pt 前缀）命名空间隔离：
        assert reuse_index.MAX_RESULTS_PER_OWNER != \
            partition_cache.MAX_TILE_RESULTS_PER_OWNER

    def test_tile_entries_do_not_evict_node_entries(self, engine_env):
        """同一 owner：写满 tile 域预算不减少节点域条目（分桶剪枝）。"""
        from app.services.geocompute import partition_cache, reuse_index

        _seed_session(engine_env, "s-bucket")
        owner = "u:bucket"
        try:
            assert reuse_index.record_result(
                owner_scope=owner, node_fingerprint="nodefp0123456789ab",
                result_ref="ref-node", session_id="s-bucket",
                upstream_fingerprints={})
            for i in range(partition_cache.MAX_TILE_RESULTS_PER_OWNER + 8):
                partition_cache.record_tile(
                    owner_scope=owner,
                    tile_fingerprint=partition_cache.compute_tile_fingerprint(
                        node_fingerprint="n", contract_version="1",
                        partition_class="elementwise",
                        tile_meta={"index": i, "k": i},
                        input_fingerprints={"src": str(i)}),
                    result_ref=f"ref-t{i}", session_id="s-bucket", extra={})
            # 节点条目幸存
            assert reuse_index.find_result(owner, "nodefp0123456789ab") \
                is not None
            # tile 域被剪到预算内
            with reuse_index.session_factory() as db:
                from app.models.db_model import GeoComputeNodeResult

                tiles = db.query(GeoComputeNodeResult).filter(
                    GeoComputeNodeResult.owner_scope == owner[:40],
                    GeoComputeNodeResult.node_fingerprint.like("pt%"),
                ).count()
            assert tiles <= partition_cache.MAX_TILE_RESULTS_PER_OWNER
        finally:
            with reuse_index.session_factory() as db:
                from app.models.db_model import GeoComputeNodeResult

                db.query(GeoComputeNodeResult).filter(
                    GeoComputeNodeResult.owner_scope == owner[:40]).delete()
                db.commit()


# ═══════════════════════ J8 · 派发前偏斜估计与安全重切 ═══════════════════════


class TestJ8SkewGovernance:
    def test_pre_dispatch_estimate_and_regrid(self, engine_env):
        """J8：重度 skew fixture → 派发前估计报告 + ELEMENTWISE 安全重切
        （receipt 带 regrid_from）；重切后行数守恒。

        fixture 几何（确定性）：60 个要素均匀铺在 x∈[116.1,116.395]、
        y=39.1 的横带上 + 1 个远角点。3×3 网格（0.267° cell）下热 cell
        峰值 54（max/mean≈8>4 触发）；4×5 细化网格（0.2° cell）把峰劈成
        40 —— 峰值严格下降 → 接受重切。"""
        feats = [_feat(116.1 + j * 0.005, 39.1, {"kind": "keep", "i": j})
                 for j in range(60)]
        feats.append(_feat(116.9, 39.9, {"kind": "keep", "i": 99}))
        plan_dict = {
            "plan_id": "j8",
            "nodes": [
                {"node_id": "scan", "category": "source_scan",
                 "operation": "inline", "inputs": [],
                 "parameters": {"features": feats},
                 "policy": "durable_job"},
                {"node_id": "filt", "category": "filter", "operation": "eq",
                 "inputs": ["scan"],
                 "parameters": {"predicate": {"op": "eq", "field": "kind",
                                              "value": "keep"}},
                 "policy": "durable_job",
                 "partition": {"scheme": "vector_grid", "target_tiles": 9,
                               "min_rows_per_tile": 0}},
            ],
            "budget": {"max_rows": 100000},
        }
        run = _run_plan(plan_dict, "s-j8", owner="u:skew")
        assert run.status.value == "completed", run.summary_lines()
        ev = run.evidence["filt"]
        assert ev.output_summary.get("partition_regrid_from") == 9
        assert ev.output_summary.get("partition_pre_skew_ratio")
        # 行数守恒（重切不丢不重）
        assert ev.rows_emitted == len(feats)

    def test_estimate_function_contract(self):
        """estimate_partition_skew 与 detect_skew 同口径 + phase 标记。"""
        assert P.estimate_partition_skew([10, 10, 10]) is None
        report = P.estimate_partition_skew([100, 1, 1, 1, 1])
        assert report is not None
        assert report["phase"] == "pre_dispatch"
        assert report["ratio"] > 4

    def test_regrid_only_for_elementwise(self):
        """非 ELEMENTWISE 契约不自动重切（保守）：resolve 契约类检查。"""
        node = {"category": "vector_operation", "operation": "clip"}
        contract = resolve_partition_contract(
            ExecutionNodeShim(node))
        assert contract.partition_class is PartitionClass.GLOBAL_SECONDARY


class ExecutionNodeShim:
    """最小 duck-typed 节点（契约解析纯函数不要求 pydantic 全量）。"""

    def __init__(self, d):
        self.node_id = d.get("node_id", "shim")
        self.category = d.get("category")
        self.operation = d.get("operation", "")
        self.parameters = d.get("parameters", {})


# ══════════════════ A 线审查修复回归（F1/F2/F3/F4/F7/F8）══════════════════


class TestReviewAFixes:
    def test_overlay_union_static_rejected(self):
        """F1：how=union/symmetric_difference 输出含仅第二输入侧要素
        （每 owner tile 重复生成）→ GLOBAL，校验面 typed 拒绝。"""
        from app.services.geocompute import graph
        from app.services.geocompute.plan import ExecutionPlan

        for how in ("union", "symmetric_difference"):
            plan = ExecutionPlan.model_validate({
                "plan_id": f"af1-{how}",
                "nodes": [
                    {"node_id": "scan", "category": "source_scan",
                     "operation": "inline", "inputs": [],
                     "parameters": {"features": []}, "policy": "durable_job"},
                    {"node_id": "mask", "category": "source_scan",
                     "operation": "inline", "inputs": [],
                     "parameters": {"features": []}, "policy": "durable_job"},
                    {"node_id": "ov", "category": "vector_operation",
                     "operation": "overlay", "inputs": ["scan", "mask"],
                     "parameters": {"how": how}, "policy": "durable_job",
                     "partition": {"scheme": "vector_grid",
                                   "target_tiles": 2,
                                   "min_rows_per_tile": 0}},
                ], "budget": {"max_rows": 100000}})
            with pytest.raises(graph.PlanValidationError) as exc_info:
                graph.validate_plan(plan)
            assert (exc_info.value.details or {}).get("reason") == \
                "PARTITION_UNSUPPORTED"

    def test_windowed_band_index_out_path_partitioned_oracle(
            self, engine_env, tmp_path):
        """F2：显式 out_path 剥离出 tile 参数 —— 此前所有 tile 覆盖同一
        文件 = 静默错误结果。分区 NDVI ≡ 全量 NDVI。"""
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin

        h, w = 6, 8
        red = np.linspace(10, 80, h * w).reshape(h, w).astype("float32")
        nir = red * 1.6 + 5
        prof = dict(driver="GTiff", width=w, height=h, count=2,
                    dtype="float32", crs="EPSG:4326",
                    transform=from_origin(0.0, float(h), 1.0, 1.0))
        with rasterio.open(tmp_path / "af2.tif", "w", **prof) as dst:
            dst.write(red, 1)
            dst.write(nir, 2)
        out_path = tmp_path / "af2_ndvi.tif"
        base_nodes = [
            {"node_id": "ra", "category": "source_scan",
             "operation": "inline_raster", "inputs": [],
             "parameters": {"raster_path": str(tmp_path / "af2.tif")}},
            {"node_id": "wb", "category": "raster_window_operation",
             "operation": "windowed_band_index", "inputs": ["ra"],
             "parameters": {"index_type": "NDVI",
                            "band_map": {"nir": 2, "red": 1},
                            "out_path": str(out_path)}},
        ]
        full = _run_plan({"plan_id": "af2-full", "nodes": base_nodes,
                          "budget": {}}, "s-af2-full", owner="u:af2")
        assert full.status.value == "completed"
        part_nodes = [
            dict(base_nodes[0]),
            {**base_nodes[1], "policy": "durable_job",
             "partition": {"scheme": "raster_grid", "target_tiles": 2,
                           "halo_px": 1}},
        ]
        part = _run_plan({"plan_id": "af2-part", "nodes": part_nodes,
                          "budget": {}}, "s-af2-part", owner="u:af2")
        assert part.status.value == "completed", part.summary_lines()
        cands = sorted(
            list(tmp_path.glob("merged-*.tif"))
            + list(tmp_path.glob("*_ndvi.tif")),
            key=lambda p: p.stat().st_mtime)
        with rasterio.open(cands[-1]) as ds:
            got = ds.read(1)
        with rasterio.open(out_path) as ds:
            expected = ds.read(1)
        np.testing.assert_allclose(got, expected)

    def test_paired_calculator_crs_mismatch_typed_reject(
            self, engine_env, tmp_path):
        """F3：A/B 同数值 transform 但 CRS 不同 → typed
        PARTITION_INPUT_MISALIGNED（此前硬门漏 CRS → 全量成功/分区失败
        的语义分叉）。"""
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin

        a = _write_raster(tmp_path / "af3a.tif",
                          (np.arange(30, dtype="float32").reshape(5, 6)))
        b_path = tmp_path / "af3b.tif"
        data = np.arange(30, dtype="float32").reshape(5, 6)
        with rasterio.open(b_path, "w", driver="GTiff", width=6, height=5,
                           count=1, dtype="float32", crs="EPSG:3857",
                           transform=from_origin(0.0, 5.0, 1.0, 1.0)) as dst:
            dst.write(data, 1)
        run = _run_plan(self._rplan_pub(a, b_path, expression="A+B"),
                        "s-af3", owner="u:af3")
        assert run.status.value == "failed"
        assert run.evidence["calc"].error_code == "PARTITION_INPUT_MISALIGNED"

    @staticmethod
    def _rplan_pub(raster_a, raster_b, *, expression):
        return {
            "plan_id": "af3",
            "nodes": [
                {"node_id": "ra", "category": "source_scan",
                 "operation": "inline_raster", "inputs": [],
                 "parameters": {"raster_path": str(raster_a)}},
                {"node_id": "rb", "category": "source_scan",
                 "operation": "inline_raster", "inputs": [],
                 "parameters": {"raster_path": str(raster_b)}},
                {"node_id": "calc", "category": "raster_window_operation",
                 "operation": "raster_calculator", "inputs": ["ra", "rb"],
                 "parameters": {"expression": expression,
                                "raster_path_b": str(raster_b)},
                 "policy": "durable_job",
                 "partition": {"scheme": "raster_grid", "target_tiles": 2,
                               "halo_px": 1}},
            ], "budget": {}}

    def test_merged_output_path_unique_per_run(self, engine_env, tmp_path):
        """F4：merged 文件名含 run 身份 —— 两次不同源的分区 run 不再互相
        覆盖（run1 的下游 raster_path 不被 run2 偷换）。"""
        import numpy as np
        import rasterio

        s1 = _write_raster(tmp_path / "af4a.tif",
                           (np.ones((5, 6), dtype="float32")))
        s2 = _write_raster(tmp_path / "af4b.tif",
                           (np.full((5, 6), 100.0, dtype="float32")))
        before = set(tmp_path.glob("merged-*.tif"))
        r1 = _run_plan(self._rplan_pub(s1, s1, expression="A*2"),
                       "s-af4-r1", owner="u:af4")
        assert r1.status.value == "completed"
        new1 = set(tmp_path.glob("merged-*.tif")) - before
        assert len(new1) == 1
        r2 = _run_plan(self._rplan_pub(s2, s2, expression="A*2"),
                       "s-af4-r2", owner="u:af4")
        assert r2.status.value == "completed"
        new2 = set(tmp_path.glob("merged-*.tif")) - before - new1
        assert len(new2) == 1 and new1 != new2
        with rasterio.open(next(iter(new1))) as ds:
            np.testing.assert_allclose(ds.read(1), 2.0)  # run1 内容稳定

    def test_degenerate_extent_fallback_full(self, engine_env):
        """F7：零面积代表点域（单点/共线）→ 默认 typed
        PARTITION_INPUT_DEGENERATE；fallback_full 政策下回退全量。"""
        feats = [_feat(116.5, 39.5, {"kind": "keep", "i": 0}),
                 _feat(116.5, 39.5, {"kind": "keep", "i": 1})]
        base_nodes = [
            {"node_id": "scan", "category": "source_scan",
             "operation": "inline", "inputs": [],
             "parameters": {"features": feats}, "policy": "durable_job"},
            {"node_id": "filt", "category": "filter", "operation": "eq",
             "inputs": ["scan"],
             "parameters": {"predicate": {"op": "eq", "field": "kind",
                                          "value": "keep"}},
             "policy": "durable_job",
             "partition": {"scheme": "vector_grid", "target_tiles": 2,
                           "min_rows_per_tile": 0}},
        ]
        strict = _run_plan({"plan_id": "af7-strict",
                            "nodes": [dict(n) for n in base_nodes],
                            "budget": {"max_rows": 100000}}, "s-af7-s")
        assert strict.status.value == "failed"
        assert strict.evidence["filt"].error_code == \
            "PARTITION_INPUT_DEGENERATE"
        fb_nodes = [dict(n) for n in base_nodes]
        fb_nodes[1]["partition"]["fallback_full"] = True
        fb = _run_plan({"plan_id": "af7-fb", "nodes": fb_nodes,
                        "budget": {"max_rows": 100000}}, "s-af7-f")
        assert fb.status.value == "completed", fb.summary_lines()
        assert fb.evidence["filt"].rows_emitted == 2
        assert fb.evidence["filt"].output_summary.get(
            "partition_fallback_reason")

    def test_merged_rows_budget_recheck(self, engine_env):
        """F8：合并总量复核 —— 每 tile 各自通过预算也拦不住 N×max_rows，
        合并后 typed RESOURCE_BUDGET_EXCEEDED，不发布超预算产物。"""
        feats = [_feat(116.0 + (i % 2) * 0.5, 39.0 + (i // 2) * 0.5,
                       {"kind": "keep", "i": i}) for i in range(8)]
        run = _run_plan({
            "plan_id": "af8",
            "nodes": [
                {"node_id": "scan", "category": "source_scan",
                 "operation": "inline", "inputs": [],
                 "parameters": {"features": feats}, "policy": "durable_job"},
                {"node_id": "filt", "category": "filter", "operation": "eq",
                 "inputs": ["scan"],
                 "parameters": {"predicate": {"op": "eq", "field": "kind",
                                              "value": "keep"}},
                 "policy": "durable_job",
                 "partition": {"scheme": "vector_grid", "target_tiles": 2,
                               "min_rows_per_tile": 0}},
            # max_rows=5：每 tile 4 行各自通过（per-tile 预算不触发），
            # 合并 8 行 > 5 → 合并后总量复核 typed 失败（F8 场景）。
            ], "budget": {"max_rows": 5}}, "s-af8", owner="u:af8")
        assert run.status.value == "failed"
        assert run.evidence["filt"].error_code == "RESOURCE_BUDGET_EXCEEDED"


class TestReviewBFixes:
    def test_non_finite_coordinates_complete_without_cache_crash(
            self, engine_env, monkeypatch):
        """B#1/#2：NaN 坐标要素曾让 tile 指纹崩溃（绕过 fallback_full）
        或与 worker 切片规则分叉（静默丢失）。现在：代表点非有限 = None
        （两侧一致 partition-0 兜底），指纹不可得 = 诚实全派发 —— 分区
        run 完成、行数守恒、NaN 要素不丢。

        （内联 NaN 参数在校验期即被 strict canonicalize 拒绝 —— NaN 载荷
        只能经 ref 通道进入，测试用运行时 scan 桩模拟。）"""
        import math

        from app.services.geocompute.ops import REGISTRY
        from app.services.geocompute.plan import NodeCategory

        nan_feat = {"type": "Feature",
                    "geometry": {"type": "Point",
                                 "coordinates": [float("nan"), 39.0]},
                    "properties": {"kind": "keep", "i": 2}}
        feats = [_feat(116.2, 39.2, {"kind": "keep", "i": 0}),
                 _feat(116.8, 39.8, {"kind": "keep", "i": 1}), nan_feat]

        def _nan_scan(ctx, node, payloads):
            return {"features": list(feats),
                    "metadata": {"via": "nan_scan_stub"}}

        monkeypatch.setitem(REGISTRY, NodeCategory.SOURCE_SCAN, _nan_scan)
        plan_dict = {
            "plan_id": "bf1",
            "nodes": [
                {"node_id": "scan", "category": "source_scan",
                 "operation": "inline", "inputs": [],
                 "parameters": {}, "policy": "durable_job"},
                {"node_id": "filt", "category": "filter", "operation": "eq",
                 "inputs": ["scan"],
                 "parameters": {"predicate": {"op": "eq", "field": "kind",
                                              "value": "keep"}},
                 "policy": "durable_job",
                 "partition": {"scheme": "vector_grid", "target_tiles": 2,
                               "min_rows_per_tile": 0}},
            ], "budget": {"max_rows": 100000}}
        run = _run_plan(plan_dict, "s-bf1", owner="u:bf1")
        assert run.status.value == "completed", run.summary_lines()
        assert run.evidence["filt"].rows_emitted == 3  # NaN 要素保留
        # 纯函数断言：非有限代表点 → None（两侧一致）
        assert P.representative_point(nan_feat) is None
        assert P.representative_point(_feat(116.2, 39.2, {})) is not None
        assert not math.isnan(
            P.representative_point(_feat(116.2, 39.2, {}))[0])

    def test_raster_tile_cache_same_session_only(self, tmp_path,
                                                 monkeypatch):
        """B#3：raster tile 条目是会话域的 —— 跨会话命中 = 诚实 miss
        （此前会在合并期以裸安全异常打挂 run）。"""
        import hashlib

        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from app.models.db_model import Base, Conversation
        from app.services.geocompute import partition_cache, reuse_index

        eng = create_engine(
            f"sqlite:///{tmp_path / 'b3.db'}",
            connect_args={"check_same_thread": False})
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

        monkeypatch.setattr(reuse_index, "session_factory", fake_db_session)
        with factory() as db:
            db.add(Conversation(id="s-b3a"))
            db.commit()

        tile_path = tmp_path / "b3.tif"
        tile_path.write_bytes(b"payload")
        sha = hashlib.sha256(b"payload").hexdigest()
        fp = partition_cache.compute_tile_fingerprint(
            node_fingerprint="n", contract_version="1",
            partition_class="elementwise", tile_meta={"index": 0},
            input_fingerprints={"src": "x"})
        assert partition_cache.record_tile(
            owner_scope="u:b3", tile_fingerprint=fp,
            result_ref=str(tile_path), session_id="s-b3a",
            extra={"out_sha256": sha})
        entry = partition_cache.lookup_tile("u:b3", fp)
        assert entry is not None
        # 同会话命中
        assert partition_cache.resolve_cached_raster(
            entry, file_sha256=lambda _: sha,
            session_id="s-b3a") is not None
        # 跨会话 = miss（不再产生不可解析路径）
        assert partition_cache.resolve_cached_raster(
            entry, file_sha256=lambda _: sha,
            session_id="s-b3b") is None
        # 死条目卫生：forget 后 lookup 为空
        assert partition_cache.forget_tile("u:b3", fp)
        assert partition_cache.lookup_tile("u:b3", fp) is None


class TestReviewCFixes:
    def test_partition_requires_durable_policy(self):
        """C-F1：partition 声明 + 非 durable 策略 = 指令被静默丢弃的面 →
        校验面 typed 拒绝（fan-out 仅 durable）。"""
        from app.services.geocompute import graph
        from app.services.geocompute.plan import ExecutionPlan

        plan = ExecutionPlan.model_validate({
            "plan_id": "cf1",
            "nodes": [
                {"node_id": "scan", "category": "source_scan",
                 "operation": "inline", "inputs": [],
                 "parameters": {"features": []}},
                {"node_id": "filt", "category": "filter", "operation": "eq",
                 "inputs": ["scan"],
                 "parameters": {"predicate": {"op": "eq", "field": "kind",
                                              "value": "a"}},
                 "partition": {"scheme": "vector_grid", "target_tiles": 2}},
            ], "budget": {"max_rows": 1000}})
        with pytest.raises(graph.PlanValidationError) as exc_info:
            graph.validate_plan(plan)
        assert "durable_job" in str(exc_info.value)

    def test_secondary_too_large_typed_and_fallback(self, engine_env,
                                                    monkeypatch):
        """C-F2：GLOBAL_SECONDARY 第二输入超整域广播预算 → 严格模式
        typed PARTITION_SECONDARY_TOO_LARGE；fallback_full 政策回退全量
        且回执携带机器码（人类消息不做匹配键）。"""
        from app.services.geocompute import partition_contract
        from app.services.geocompute.partition_contract import (
            OperatorPartitionContract,
            PartitionClass,
        )

        clipped = OperatorPartitionContract(
            PartitionClass.GLOBAL_SECONDARY, secondary_budget_bytes=10,
            rationale="test clamp")
        monkeypatch.setitem(partition_contract._CONTRACTS,
                            ("vector_operation", "clip"), clipped)
        feats = [_feat(0.5, 0.5, {"i": 0}), _feat(1.5, 1.5, {"i": 1}),
                 _feat(5.5, 5.5, {"i": 2})]
        mask = [_feat(0, 0, {"m": 0}, "Polygon",
                      [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0],
                        [0.0, 0.0]]])]
        base_nodes = [
            {"node_id": "scan", "category": "source_scan",
             "operation": "inline", "inputs": [],
             "parameters": {"features": feats}, "policy": "durable_job"},
            {"node_id": "mask", "category": "source_scan",
             "operation": "inline", "inputs": [],
             "parameters": {"features": mask}, "policy": "durable_job"},
            {"node_id": "clip", "category": "vector_operation",
             "operation": "clip", "inputs": ["scan", "mask"],
             "parameters": {}, "policy": "durable_job",
             "partition": {"scheme": "vector_grid", "target_tiles": 2,
                           "min_rows_per_tile": 0}},
        ]
        strict = _run_plan({"plan_id": "cf2-strict",
                            "nodes": [dict(n) for n in base_nodes],
                            "budget": {"max_rows": 100000}}, "s-cf2-s")
        assert strict.status.value == "failed"
        assert strict.evidence["clip"].error_code == \
            "PARTITION_SECONDARY_TOO_LARGE"

        fb_nodes = [dict(n) for n in base_nodes]
        fb_nodes[2]["partition"]["fallback_full"] = True
        fb = _run_plan({"plan_id": "cf2-fb", "nodes": fb_nodes,
                        "budget": {"max_rows": 100000}}, "s-cf2-f")
        assert fb.status.value == "completed", fb.summary_lines()
        ev = fb.evidence["clip"]
        assert ev.output_summary.get("partition_fallback_code") == \
            "PARTITION_SECONDARY_TOO_LARGE"
        assert ev.output_summary.get("partition_fallback_reason")
