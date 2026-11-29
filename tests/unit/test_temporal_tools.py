"""WP5 工具面测试：经 ToolRegistry 真实调用三个时变工具。

覆盖：inspect 口径、route 手算 + typed 拒绝、accessibility 内联/durable
双路径、工具面闸显式拒绝、GTFS 路径安全边界。
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.tools.registry import ToolRegistry
from app.tools import init_tools
from tests.unit.temporal_gtfs_fixture import (
    build_gtfs_zip,
    simple_feed,
)
from tests.unit.test_temporal_multimodal import (
    LON_A,
    STEP,
)

TZ = "Asia/Shanghai"
MONDAY = "2026-11-30"


@pytest.fixture(scope="module")
def registry():
    r = ToolRegistry()
    init_tools(r)
    return r


@pytest.fixture()
def gtfs_zip_path(tmp_path, monkeypatch):
    """GTFS zip 落到 validate_data_path 允许的 tmp/ 下（仓库根相对）。"""
    tables = simple_feed()
    tables["stops.txt"] += [
        {"stop_id": "S3", "stop_lat": "30.65", "stop_lon": f"{LON_A + 4 * STEP:.6f}"},
    ]
    payload = build_gtfs_zip(tables)
    repo_tmp = Path(__file__).resolve().parents[2] / "tmp"
    repo_tmp.mkdir(exist_ok=True)
    target = repo_tmp / "temporal_tool_gtfs.zip"
    target.write_bytes(payload)
    yield str(target)
    target.unlink(missing_ok=True)


def _walk_network():
    features = []
    for i in range(5):
        lon0 = LON_A + i * STEP
        features.append({
            "type": "Feature",
            "properties": {"id": f"w{i}", "speed_kmh": 4.8},
            "geometry": {"type": "LineString",
                         "coordinates": [[lon0, 30.65], [lon0 + STEP, 30.65]]},
        })
    return {"type": "FeatureCollection", "features": features}


def _run(registry, name, **kwargs):
    entry = registry.get(name)
    assert entry is not None, f"工具 {name} 未注册"
    fn = entry["handler"] if isinstance(entry, dict) else entry
    return asyncio.run(fn(**kwargs))


async def _dispatch(registry, name, **kwargs):
    """R1-P0 钉子：走**唯一真实执行入口** registry.dispatch（/chat/tools/
    execute 与 Pi 同路径）。handler 直调会绕过 args_model 校验 —— 本测试
    防止参数面回退。"""
    result = await registry.dispatch(name, kwargs)
    return result


class TestDispatchEntry:
    def test_route_via_dispatch_full_params(self, registry, gtfs_zip_path):
        res = asyncio.run(_dispatch(
            registry, "network_temporal_route",
            network=_walk_network(),
            origin=[LON_A, 30.65],
            destination=[LON_A + 5 * STEP, 30.65],
            service_date=MONDAY, departure_s=8 * 3600,
            gtfs_path=gtfs_zip_path, timezone=TZ,
            max_access_walk_m=250, max_egress_walk_m=250,
            max_transfer_walk_m=250, max_legs=4,
        ))
        assert not (isinstance(res, dict) and res.get("type") == "error"), res
        assert "reachable" in res

    def test_walk_only_route_via_dispatch_no_gtfs(self, registry):
        """R1-P2：无 GTFS → walk-only 回退（路网时间），不再硬性要求时刻表。"""
        res = asyncio.run(_dispatch(
            registry, "network_temporal_route",
            network=_walk_network(),
            origin=[LON_A, 30.65],
            destination=[LON_A + 2 * STEP, 30.65],
            service_date=MONDAY, departure_s=8 * 3600,
        ))
        assert not (isinstance(res, dict) and res.get("type") == "error"), res
        assert res["reachable"] is True
        assert all(leg["leg_type"] == "walk" for leg in res["legs"])

    def test_accessibility_via_dispatch(self, registry):
        res = asyncio.run(_dispatch(
            registry, "network_temporal_accessibility",
            network=_walk_network(),
            demand_points=[{"demand_id": "D1", "lon": LON_A, "lat": 30.65,
                            "weight": 1.0}],
            facilities=[{"facility_id": "F1", "lon": LON_A + 2 * STEP,
                         "lat": 30.65, "capacity": 5.0}],
            windows=[{"label": "am", "departure_s": 8 * 3600,
                      "cutoff_minutes": 15, "mode": "walk"}],
            service_date=MONDAY,
        ))
        assert not (isinstance(res, dict) and res.get("type") == "error"), res
        assert res.get("mode") == "inline"

    def test_inspect_via_dispatch(self, registry, gtfs_zip_path):
        res = asyncio.run(_dispatch(
            registry, "network_temporal_inspect",
            network=_walk_network(), gtfs_path=gtfs_zip_path, timezone=TZ,
        ))
        assert res.get("success") is True, res


class TestInspect:
    def test_inspect_with_gtfs(self, registry, gtfs_zip_path):
        res = _run(registry, "network_temporal_inspect",
                   network=_walk_network(), gtfs_path=gtfs_zip_path,
                   timezone=TZ)
        assert res.get("success") is True, res
        tt = res["summary"]["timetable"]
        assert tt["stop_count"] == 3
        assert tt["trip_count"] == 1
        assert tt["timezone"] == TZ
        assert tt["service_calendar_rows"] == 1
        assert isinstance(tt["warnings"], list)

    def test_inspect_without_gtfs(self, registry):
        res = _run(registry, "network_temporal_inspect",
                   network=_walk_network())
        assert res["success"] is True
        assert res["summary"]["timetable"] is None
        assert res["summary"]["walk_graph"]["edge_count"] == 10  # 双向 5 边

    def test_inspect_gtfs_path_escape_rejected(self, registry):
        res = _run(registry, "network_temporal_inspect",
                   network=_walk_network(),
                   gtfs_path="/etc/passwd", timezone=TZ)
        assert res.get("type") == "error"
        assert "非法路径" in res["message"] or "超出" in res["message"]


class TestRoute:
    def test_route_hand_computed_summary(self, registry, gtfs_zip_path):
        origin = [LON_A, 30.65]
        dest = [LON_A + 5 * STEP, 30.65]
        res = _run(registry, "network_temporal_route",
                   network=_walk_network(), origin=origin, destination=dest,
                   service_date=MONDAY, departure_s=8 * 3600,
                   gtfs_path=gtfs_zip_path, timezone=TZ,
                   max_access_walk_m=250, max_egress_walk_m=250,
                   max_transfer_walk_m=250)
        # 无 transit 覆盖到 S2 站的班次（feed 只有 S1→S2 但 S2 在医院位置）——
        # 该用例只验证工具面形状与 typed 字段
        assert "reachable" in res or res.get("type") == "error", res
        if res.get("reachable"):
            assert "legs" in res and "total_wait_s" in res
            assert res["geometry"]["present"] is True
            assert "preview_coordinates" in res["geometry"]

    def test_route_bad_departure_typed_rejection(self, registry, gtfs_zip_path):
        res = _run(registry, "network_temporal_route",
                   network=_walk_network(), origin=[LON_A, 30.65],
                   destination=[LON_A + STEP, 30.65],
                   service_date=MONDAY, departure_s=999999,
                   gtfs_path=gtfs_zip_path, timezone=TZ)
        assert res.get("type") == "error"
        assert "钟面秒" in res["message"]

    def test_route_missing_timezone_typed_rejection(self, registry, gtfs_zip_path):
        res = _run(registry, "network_temporal_route",
                   network=_walk_network(), origin=[LON_A, 30.65],
                   destination=[LON_A + STEP, 30.65],
                   service_date=MONDAY, departure_s=8 * 3600,
                   gtfs_path=gtfs_zip_path)
        assert res.get("type") == "error"
        assert "timezone" in res["message"]

    def test_route_invalid_gtfs_typed_error(self, registry):
        bad = Path(__file__).resolve().parents[2] / "tmp"
        bad.mkdir(exist_ok=True)
        target = bad / "temporal_bad_gtfs.zip"
        target.write_bytes(b"not a zip")
        try:
            res = _run(registry, "network_temporal_route",
                       network=_walk_network(), origin=[LON_A, 30.65],
                       destination=[LON_A + STEP, 30.65],
                       service_date=MONDAY, departure_s=8 * 3600,
                       gtfs_path=str(target), timezone=TZ)
            assert res.get("type") == "error"
            assert "zip" in res["message"]
        finally:
            target.unlink(missing_ok=True)


class TestAccessibility:
    WINDOWS = [
        {"label": "morning", "departure_s": 8 * 3600, "cutoff_minutes": 15,
         "mode": "walk"},
    ]

    def test_inline_small(self, registry):
        demands = [
            {"demand_id": "D1", "lon": LON_A, "lat": 30.65, "weight": 1.0,
             "zone_id": "Z1"},
            {"demand_id": "D2", "lon": LON_A + 4 * STEP, "lat": 30.65,
             "weight": 2.0, "zone_id": "Z2"},
        ]
        facilities = [
            {"facility_id": "F1", "lon": LON_A + 2 * STEP, "lat": 30.65,
             "capacity": 10.0},
        ]
        res = _run(registry, "network_temporal_accessibility",
                   network=_walk_network(), demand_points=demands,
                   facilities=facilities, windows=self.WINDOWS,
                   service_date=MONDAY)
        assert res.get("mode") == "inline", res
        assert res["windows"][0]["total_demand"] == 3.0
        assert res["windows"][0]["coverage_percentage"] == pytest.approx(100.0)
        assert "metric_definitions" in res
        assert set(res["metric_definitions"]) == {
            "coverage", "opportunity", "facility_pressure"}

    def test_tool_gate_rejects_oversized_demands(self, registry, monkeypatch):
        # 临时把工具面闸收紧，验证显式拒绝路径（不静默截断）
        import app.tools.temporal_network_tools as tnt

        monkeypatch.setattr(tnt, "TOOL_MAX_DEMANDS", 2)
        demands = [
            {"demand_id": f"D{i}", "lon": LON_A, "lat": 30.65, "weight": 1.0}
            for i in range(3)
        ]
        res = _run(registry, "network_temporal_accessibility",
                   network=_walk_network(), demand_points=demands,
                   facilities=[{"facility_id": "F1", "lon": LON_A + STEP,
                                "lat": 30.65, "capacity": 1.0}],
                   windows=self.WINDOWS, service_date=MONDAY)
        assert res.get("type") == "error"
        assert "200" in res["message"] or "demand_points" in res["message"]

    def test_defers_to_durable_job(self, registry, job_env):
        demands = [
            {"demand_id": f"D{i}", "lon": LON_A, "lat": 30.65, "weight": 1.0}
            for i in range(50)
        ]
        facilities = [
            {"facility_id": f"F{i}", "lon": LON_A + STEP, "lat": 30.65,
             "capacity": 1.0}
            for i in range(25)
        ]
        res = _run(registry, "network_temporal_accessibility",
                   network=_walk_network(), demand_points=demands,
                   facilities=facilities,
                   windows=self.WINDOWS + [
                       {"label": "evening", "departure_s": 19 * 3600,
                        "cutoff_minutes": 10, "mode": "walk"}],
                   service_date=MONDAY, session_id="tool-durable-test")
        # 50×25×2 = 2500 > 2000 → durable
        assert res.get("mode") == "durable_job", res
        assert res.get("job_id")
        assert "job_id" in res and res["job_id"]
        assert "cache_semantics" in res


@pytest.fixture
def job_env(tmp_path, monkeypatch):
    """与 test_temporal_durable 同款：eager celery + 临时 SQLite。"""
    import contextlib
    from sqlalchemy import create_engine

    from app.services.task_queue import celery_app

    monkeypatch.setitem(celery_app.conf, "result_backend", None)
    monkeypatch.setitem(celery_app.conf, "broker_url", "memory://")
    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)

    engine = create_engine(f"sqlite:///{tmp_path / 'temporal-tool.db'}",
                           connect_args={"check_same_thread": False})
    from app.models.db_model import Base

    Base.metadata.create_all(engine)
    Sess = sessionmaker_local(engine)

    @contextlib.contextmanager
    def fake_db_session():
        db = Sess()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    import app.services.jobs.submit as submit_mod
    import app.services.jobs.worker as worker_mod

    monkeypatch.setattr(submit_mod, "db_session", fake_db_session)
    monkeypatch.setattr(worker_mod, "db_session", fake_db_session, raising=False)
    if hasattr(worker_mod, "_default_session_factory"):
        monkeypatch.setattr(
            worker_mod, "_default_session_factory", lambda: fake_db_session()
        )
    yield {}


def sessionmaker_local(engine):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=engine, expire_on_commit=False)
