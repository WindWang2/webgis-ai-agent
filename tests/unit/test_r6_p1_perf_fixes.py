"""R6 Wave 1B (F300–F306) regression tests (#2519–#2525).

每个用例钉住审查报告中的具体失效机制（分配顺序 / O(N²) 与事件循环 / 慢滴
总墙钟 / plan_tiles 先物化后限 / 宽表 commit 单元格放大 / 无分组聚合裸列
ORDER BY 42803），而非只测表面返回值。
"""
from __future__ import annotations

import asyncio
import http.server
import random
import threading
import time
from types import SimpleNamespace
from typing import Any, Dict

import pytest

from app.services.data_fabric.errors import SourceTimeoutError


# ── F300 (#2519) 热力图 OOM：先算后分配 + 有限坐标 + 未声明 CRS 范围校验 ─────


def _pt(lon: Any, lat: Any) -> Dict[str, Any]:
    return {
        "type": "Feature",
        "properties": {},
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
    }


def test_f300_extract_heatmap_points_rejects_inf_and_overflow():
    from app.lib.geo_analysis.heatmap_grid import _extract_heatmap_points

    feats = [
        _pt(float("inf"), 30.0),
        _pt(104.0, float("-inf")),
        _pt(10**10000, 30.0),
        _pt("not-a-number", 30.0),
        _pt(104.06, 30.67),
    ]
    xs, ys = _extract_heatmap_points(feats)
    assert xs == [104.06]
    assert ys == [30.67]


def test_f300_build_grid_checks_bin_count_before_arange(monkeypatch):
    import app.lib.geo_analysis.heatmap_grid as hg

    calls: list = []
    real_arange = hg.np.arange

    def spy_arange(*args, **kwargs):
        calls.append(args)
        raise AssertionError("np.arange must NOT be called before bin-count guard")

    monkeypatch.setattr(hg.np, "arange", spy_arange)
    # 800km 东西跨度 + 9000km 南北跨度（U​​TM 米制被误作度数时 cell 极小）
    with pytest.raises(ValueError, match="Resolution too high for the data extent"):
        hg._build_heatmap_grid([100_000.0, 900_000.0], [0.0, 9_000_000.0], 10)
    assert calls == [], f"np.arange was called before guard: {calls}"

    # 正常小网格不触发预检误杀（monkeypatch 恢复后也能真实算）
    monkeypatch.setattr(hg.np, "arange", real_arange)
    H, xedges, yedges, _ = hg._build_heatmap_grid([104.0, 104.02], [30.6, 30.62], 500)
    assert H.size > 0 and len(xedges) < 5000 and len(yedges) < 5000


def test_f300_utm_metres_without_declared_crs_rejected_cleanly(monkeypatch):
    from app.lib.geo_analysis.density import generate_heatmap_raster

    feats = [
        _pt(100_000.0, 3_000_000.0),
        _pt(100_500.0, 3_000_500.0),
    ]
    res = generate_heatmap_raster(feats, cell_size=10, render_type="grid")
    assert not res.get("success")
    assert "declared_crs" in res.get("error", "")


def test_f300_memory_error_caught_in_generate_heatmap(monkeypatch):
    from app.lib.geo_analysis import density as dens

    def boom(*args, **kwargs):
        raise MemoryError("synthetic allocation failure")

    monkeypatch.setattr("app.lib.geo_analysis.heatmap_grid._build_heatmap_grid", boom)
    res = dens.generate_heatmap_raster(
        [_pt(104.06, 30.67)], cell_size=500, render_type="grid"
    )
    assert res.get("success") is False
    assert res.get("error_type") == "MemoryError"


# ── F301 (#2520) category_compare O(1) 去重 + 基数硬上限 + to_thread ─────────


def test_f301_category_compare_linear_dedup_and_bound():
    from app.services.gis_harness.frame_products import service as fps

    # 40,000 行 / 9,999 个类别（低于硬上限，旧 O(N²) 实测需十几秒）
    n_distinct = 9999
    feats = [
        {
            "type": "Feature",
            "geometry": None,
            "properties": {"cat": f"c{(i * 37) % n_distinct:05d}", "v": i % 10},
        }
        for i in range(40_000)
    ]
    fc = {"type": "FeatureCollection", "features": feats}
    t0 = time.monotonic()
    out = fps.plan_from_data(
        fc, product_kind="category_compare", layer_id="l", ref_id="r",
        content_revision=1, split_field="cat", frames_limit=2,
    )
    elapsed = time.monotonic() - t0
    assert out.get("ok") is True, out
    assert elapsed < 2.0, f"category_compare too slow ({elapsed:.3f}s) — O(N²) regression?"
    assert len(out["frames"]) == 2
    assert any("category_values_truncated" in d for d in out["disclosures"])

    # 超类别基数硬上限：typed 拒绝（不抽样冒充全量），且在达上限处停止扫描
    over_fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": None, "properties": {"cat": f"u{i}"}}
            for i in range(fps.MAX_CATEGORY_CARDINALITY + 500)
        ],
    }
    refused = fps.plan_from_data(
        over_fc, product_kind="category_compare", layer_id="l", ref_id="r",
        content_revision=1, split_field="cat", frames_limit=2,
    )
    assert refused["status"] == "refused"
    assert refused["code"] == "category_cardinality_exceeded"
    assert refused["cardinality_limit"] == fps.MAX_CATEGORY_CARDINALITY


async def test_f301_frame_product_plan_offloads_to_thread(monkeypatch):
    from app.services.gis_harness.frame_products import service as fps
    from app.tools.frame_product_tools import register_frame_product_tools
    from app.tools.registry import ToolRegistry

    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": None, "properties": {"cat": c}}
            for c in ("a", "b", "c")
        ],
    }

    async def fake_resolve(session_id, ref_id):
        return ref_id, {"content_revision": 1}, fc

    monkeypatch.setattr(fps, "_resolve_ref_fc", fake_resolve)

    real_to_thread = asyncio.to_thread
    seen_funcs: list = []

    async def spy_to_thread(func, /, *args, **kwargs):
        seen_funcs.append(func)
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", spy_to_thread)

    registry = ToolRegistry()
    register_frame_product_tools(registry)
    out = await registry.dispatch(
        "frame_product_plan",
        session_id="s-f301",
        arguments={
            "ref_id": "ref:cats", "product_kind": "category_compare",
            "split_field": "cat", "frames_limit": 2,
        },
    )
    assert out.get("ok") is True, out
    assert fps.plan_from_data in seen_funcs, (
        "plan_from_data must run via asyncio.to_thread off the event loop thread"
    )


# ── F302 (#2521) 慢滴源总墙钟（read1 不被 chunk_size 攒块阻塞） ─────────────


def test_f302_iter_bounded_chunks_fallback_honors_wall_clock(monkeypatch):
    import app.services.data_fabric.security as sec

    class FakeResp:
        raw = None  # 触发 iter_content 回退路径

        def __init__(self):
            self.closed = False
            self.chunks_yielded = 0

        def iter_content(self, chunk_size=1024):
            for _ in range(10_000):
                self.chunks_yielded += 1
                yield b"x"

        def close(self):
            self.closed = True

    fake = FakeResp()
    clock = [1000.0]

    def fake_monotonic():
        # 每次读取推进 5 秒；deadline_s=12 → 第 3 次检查即超墙钟
        t = clock[0]
        clock[0] += 5.0
        return t

    monkeypatch.setattr(sec.time, "monotonic", fake_monotonic)
    with pytest.raises(SourceTimeoutError) as ei:
        list(sec.iter_bounded_response_chunks(fake, deadline_s=12.0))
    assert ei.value.code == "SOURCE_TIMEOUT"
    assert fake.chunks_yielded < 10, "must break promptly on wall-clock deadline"


def test_f302_read1_branch_used_when_available(monkeypatch):
    import app.services.data_fabric.security as sec

    class FakeRaw:
        def __init__(self):
            self.calls = 0

        def read1(self, amt=None, decode_content=True):
            self.calls += 1
            return b"ab" if self.calls <= 2 else b""

    class FakeResp:
        def __init__(self):
            self.raw = FakeRaw()

        def iter_content(self, chunk_size=1024):  # pragma: no cover
            raise AssertionError("read1 path must NOT fall back to iter_content")

    resp = FakeResp()
    got = list(sec.iter_bounded_response_chunks(resp, deadline_s=5.0))
    assert got == [b"ab", b"ab"]
    assert resp.raw.calls == 3


def test_f302_real_socket_slow_drip_aborts_before_socket_timeout():
    """真实 loopback TCP 慢滴（0.05s 滴 1 字节，read timeout=30s）：
    若仍走 iter_content(65536) 攒块，将阻塞数十秒以上才返回第一块。"""
    import requests

    from app.services.data_fabric.security import iter_bounded_response_chunks

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence
            pass

        def do_GET(self):
            try:
                self.send_response(200)
                self.send_header("Content-Length", "1000")
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                for _ in range(100):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.05)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    try:
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    except OSError as exc:
        pytest.skip(f"loopback bind unavailable in sandbox: {exc}")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/slow"
        resp = requests.get(url, stream=True, timeout=(2, 30))
        t0 = time.monotonic()
        try:
            with pytest.raises(SourceTimeoutError):
                for _ in iter_bounded_response_chunks(
                    resp, deadline_s=0.5, chunk_size=65536, sock_timeout_cap=30.0,
                ):
                    pass
        finally:
            resp.close()
        elapsed = time.monotonic() - t0
        assert elapsed < 3.0, f"slow-drip stream not interrupted promptly ({elapsed:.2f}s)"
    finally:
        server.shutdown()
        server.server_close()


# ── F303 (#2522) plan_tiles / estimate_resources 先算术预算后物化 ────────────


def test_f303_axis_count_matches_grid_axis_exhaustively():
    from app.lib.modelops.planning import _axis_count, _grid_axis

    rng = random.Random(20261227)
    cases = [(t, s, st) for t in (1, 2, 15, 16, 17, 31, 32, 33) for s in (1, 4, 16, 32, 64) for st in (1, 2, 3, 5, 16, 64) if st <= s]
    cases += [
        (rng.randint(1, 5000), (sz := rng.randint(1, 300)), rng.randint(1, sz))
        for _ in range(500)
    ]
    for total, size, stride in cases:
        assert _axis_count(total, size, stride) == len(_grid_axis(total, size, stride)), (
            (total, size, stride)
        )


def test_f303_plan_tiles_rejects_oversize_before_tile_materialization(monkeypatch):
    import app.lib.modelops.planning as pl
    from app.lib.modelops.descriptor import SpatialRequirements
    from app.lib.modelops.errors import PlanningError

    desc = SimpleNamespace(
        spatial=SpatialRequirements(chip_size=(16, 16), context_size=(16, 16))
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("TileSpec must NOT be materialized for over-cap plan")

    monkeypatch.setattr(pl, "TileSpec", forbidden)
    with pytest.raises(PlanningError, match="tile plan needs .* tiles > per-run cap"):
        pl.plan_tiles(desc, raster_height=100_000, raster_width=100_000)

    # estimated_tile_count 同样不再物化 axis 列表
    monkeypatch.setattr(pl, "_grid_axis", forbidden)
    assert pl.estimated_tile_count(desc, raster_height=10**9, raster_width=10**9) > 65_536

    # 自定义 max_tiles 与显式豁免语义
    monkeypatch.undo()
    with pytest.raises(PlanningError):
        pl.plan_tiles(desc, raster_height=1600, raster_width=1600, max_tiles=50)
    ok = pl.plan_tiles(desc, raster_height=32, raster_width=32)
    assert len(ok.tiles) == 4


def test_f303_estimate_resources_does_not_materialize_tile_plan(monkeypatch):
    import app.services.modelops.service as msvc

    desc = SimpleNamespace(
        model_id="m-big",
        provider_ref="prov",
        input_bands=3,
        class_schema=None,
        spatial=SimpleNamespace(chip_size=(16, 16), context_size=(16, 16), stride=None),
    )
    estimate = SimpleNamespace(
        recommended_batch=4, vram_bytes=1024, host_ram_bytes=2048, externally_enforced=False,
    )
    provider = SimpleNamespace(
        capabilities=lambda: SimpleNamespace(max_batch=8),
        estimate_resources=lambda d, batch, device: estimate,
    )
    caps = provider.capabilities()
    fake_self = SimpleNamespace(
        _gate_source_uri=lambda *a, **kw: None,
        _scope_roots=lambda *a, **kw: None,
        _registry=SimpleNamespace(resolve=lambda *a, **kw: SimpleNamespace(descriptor=desc)),
        _providers={desc.provider_ref: provider},
        _settings=SimpleNamespace(vram_budget_bytes=1 << 30),
    )
    monkeypatch.setattr(msvc, "resolve_device_plan", lambda *a, **kw: SimpleNamespace(device="cpu"))
    monkeypatch.setattr(msvc, "batch_for_budget", lambda **kw: 2)
    monkeypatch.setattr(msvc, "RasterReader", SimpleNamespace(
        open=lambda uri: _NullCtxReader(10**8, 10**8)
    ))

    with pytest.raises(ValueError, match="per-run cap"):
        msvc.ModelOpsService.estimate_resources(fake_self, "m-big", "/tmp/huge.tif")
    _ = caps

    # 小栅格正常返回算术 tile 数且不调用 plan_tiles
    monkeypatch.setattr(msvc, "RasterReader", SimpleNamespace(
        open=lambda uri: _NullCtxReader(32, 32)
    ))
    out = msvc.ModelOpsService.estimate_resources(fake_self, "m-big", "/tmp/small.tif")
    assert out["tiles"] == 4


class _NullCtxReader:
    def __init__(self, h: int, w: int):
        self._meta = SimpleNamespace(height=h, width=w)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return None

    def metadata(self):
        return self._meta


# ── F304 (#2523) CSV 单元格 / 驻留字符预算（含 commit 接线） ─────────────────


def _write_wide_csv(tmp_path, ncols: int = 64, nrows: int = 100):
    p = tmp_path / "wide.csv"
    header = ",".join(f"c{j}" for j in range(ncols))
    line = ",".join("1" for _ in range(ncols))
    p.write_text("\n".join([header] + [line] * nrows) + "\n", encoding="utf-8")
    return p


def test_f304_wide_csv_cell_and_char_budgets(tmp_path):
    from app.services.data_import.interpretation import (
        InterpretationError,
        interpret_table,
    )
    from app.services.data_import.models import TableInterpretation

    csv_path = _write_wide_csv(tmp_path, ncols=64, nrows=100)  # 6400 单元格
    interp = TableInterpretation(mode="table", delimiter=",")

    # 预览默认不带 max_cells：64 列也不因预算误伤
    preview = interpret_table(csv_path, interp, row_limit=2000, cap_columns=True)
    assert preview.columns

    # commit 口径（cap_columns=False）下超单元格预算在物化阶段拒绝
    with pytest.raises(InterpretationError) as ei:
        interpret_table(
            csv_path, interp, row_limit=500_000, cap_columns=False, max_cells=1000
        )
    assert ei.value.code == "CELL_BUDGET_EXCEEDED"

    # 即使开预览列帽（64 列截到 64），超字符驻留预算也在读取阶段拒绝
    with pytest.raises(InterpretationError) as ei2:
        interpret_table(
            csv_path, interp, row_limit=500_000, cap_columns=True,
            max_cells=10_000, max_cell_chars=50,
        )
    assert ei2.value.code == "CELL_BUDGET_EXCEEDED"


async def test_f304_commit_member_reports_cell_budget_exceeded(tmp_path, monkeypatch):
    from app.services.data_import import budgets, commit as commit_mod
    from app.services.data_import.models import MemberKind, TableInterpretation

    csv_path = _write_wide_csv(tmp_path, ncols=32, nrows=40)  # 1280 单元格
    monkeypatch.setattr(budgets, "COMMIT_MAX_CELLS", 200)
    monkeypatch.setattr(
        commit_mod.staging, "source_path", lambda state, source_id: csv_path
    )
    monkeypatch.setattr(
        commit_mod.staging, "batch_root", lambda batch_id: tmp_path
    )

    state = SimpleNamespace(
        batch_id="b-f304", session_id="s-f304", receipts={}, diagnostics={}
    )
    member = SimpleNamespace(
        member_key="m-wide",
        display_name="wide.csv",
        source_id="src1",
        kind=MemberKind.TABLE,
        container=SimpleNamespace(value="file"),
        container_ref=None,
        hints={},
    )
    receipt = await commit_mod.commit_member(
        state, member, None, TableInterpretation(mode="table", delimiter=","), "ph1"
    )
    assert receipt.status == "failed"
    assert receipt.error_code == "CELL_BUDGET_EXCEEDED"


# ── F305 (#2524) PostGIS 无分组聚合不附加裸列 ORDER BY（PG 42803） ────────────


def test_f305_postgis_ungrouped_aggregate_has_no_bare_order_by():
    from app.schemas.data_fabric_schema import QuerySpec

    # 直接复用项目自带的 _RoutingCursor / _adapter 桩（不触真实 DB）
    from tests.unit.test_data_fabric_postgis_v2 import _adapter

    executed: list = []
    adapter = _adapter(executed, agg_rows=[(5,)])

    adapter.query("public.schools", QuerySpec(aggregate=[{"func": "count"}], limit=1))
    adapter.query(
        "public.schools",
        QuerySpec(aggregate=[{"func": "avg", "field": "students"}], limit=5),
    )
    adapter.query(
        "public.schools",
        QuerySpec(limit=10, result_mode="statistics", aggregate=[{"func": "sum", "field": "students"}]),
    )
    # 带 order_by（未含聚合列）同样不得把 order_cols 拼到无分组聚合上
    adapter.query(
        "public.schools",
        QuerySpec(
            aggregate=[{"func": "count"}], limit=1,
            order_by=[{"field": "name", "direction": "asc"}],
        ),
    )

    agg_sqls = [
        sql for sql, _ in executed
        if "information_schema" not in sql
        and "pg_index" not in sql
        and ("COUNT(" in sql or "AVG(" in sql or "SUM(" in sql)
    ]
    assert len(agg_sqls) >= 4, f"expected >=4 aggregate SQL statements, got: {executed}"
    for sql in agg_sqls:
        assert "GROUP BY" not in sql
        assert "ORDER BY" not in sql.upper(), f"ungrouped aggregate has ORDER BY (PG 42803): {sql}"
        assert "LIMIT %s" in sql

    # 对照：有 group_by 的聚合仍保留合法的分组列排序
    executed.clear()
    adapter.query(
        "public.schools",
        QuerySpec(
            aggregate=[{"func": "count"}], group_by=["district"], limit=10,
            order_by=[{"field": "district", "direction": "asc"}],
        ),
    )
    grouped = [sql for sql, _ in executed if "GROUP BY" in sql]
    assert grouped and all("ORDER BY" in sql for sql in grouped)
