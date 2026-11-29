"""WP4 cache key 语义 + durable 批量入口测试。

durable 路径 = worker simulation（同 test_geocompute_durable 纪律）：
Celery eager + memory broker + 临时 SQLite；真实覆盖任务体、状态机、
提交桥与幂等；不覆盖跨进程投递/broker 重投（诚实声明）。
"""
from __future__ import annotations

import contextlib
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.services.network.temporal.cache_keys import (
    build_temporal_cache_fingerprint,
    fingerprint_demand_facility,
    temporal_execution_key,
)
from app.services.network.temporal.batch import (
    should_defer_to_job,
    submit_temporal_accessibility,
)
from tests.unit.test_temporal_multimodal import (
    LON_A,
    STEP,
)

TZ = "Asia/Shanghai"
MONDAY = date(2026, 11, 30)

WINDOWS = [
    {"label": "morning", "departure_s": 8 * 3600, "cutoff_minutes": 15,
     "mode": "walk"},
    {"label": "evening", "departure_s": 19 * 3600 + 1800, "cutoff_minutes": 8,
     "mode": "walk"},
]


class TestCacheKeySemantics:
    """时间敏感结果不可复用静态 cache：departure/时区/版本/约束全入键。"""

    def _fp(self, **overrides):
        base = dict(
            network_fingerprint="netfp-1",
            timetable_version="tt-1",
            service_date="2026-11-30",
            timezone=TZ,
            windows=WINDOWS,
            demand_facility_fingerprint="dfp-1",
            constraints={"max_legs": 4},
        )
        base.update(overrides)
        return build_temporal_cache_fingerprint(**base)

    def test_deterministic(self):
        assert self._fp() == self._fp()

    def test_departure_change_changes_key(self):
        assert self._fp() != self._fp(windows=[dict(WINDOWS[0], departure_s=9 * 3600)])

    def test_timezone_change_changes_key(self):
        assert self._fp() != self._fp(timezone="Asia/Tokyo")

    def test_timetable_version_change_changes_key(self):
        assert self._fp() != self._fp(timetable_version="tt-2")

    def test_network_version_change_changes_key(self):
        assert self._fp() != self._fp(network_fingerprint="netfp-2")

    def test_constraints_change_changes_key(self):
        assert self._fp() != self._fp(constraints={"max_legs": 2})

    def test_service_date_change_changes_key(self):
        assert self._fp() != self._fp(service_date="2026-12-01")

    def test_execution_key_namespaced(self):
        key = temporal_execution_key("sess-1", self._fp())
        assert key.startswith("temporal_accessibility:sess-1:")
        assert key != f"other_task:sess-1:{self._fp()}"
        assert temporal_execution_key(None, "x").startswith("temporal_accessibility:-:")

    def test_demand_facility_fingerprint_numeric_sensitive(self):
        d = [{"demand_id": "D1", "lon": 104.0, "lat": 30.0}]
        f = [{"facility_id": "F1", "lon": 104.01, "lat": 30.0, "capacity": 2.0}]
        fp1 = fingerprint_demand_facility(d, f)
        assert fp1 == fingerprint_demand_facility(list(d), list(f))
        moved = [dict(f[0], lon=104.02)]
        assert fp1 != fingerprint_demand_facility(d, moved)


class TestDeferDecision:
    def test_small_inline(self):
        assert should_defer_to_job(50, 20, 2) is False  # 2000 边界内

    def test_large_defers(self):
        assert should_defer_to_job(51, 20, 2) is True


# ── durable 路径（worker simulation）────────────────────────────────

@pytest.fixture(autouse=True)
def _celery_offline(monkeypatch):
    from app.services.task_queue import celery_app

    monkeypatch.setitem(celery_app.conf, "result_backend", None)
    monkeypatch.setitem(celery_app.conf, "broker_url", "memory://")
    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)


@pytest.fixture
def job_env(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'temporal-durable.db'}",
                           connect_args={"check_same_thread": False})
    from app.models.db_model import Base

    Base.metadata.create_all(engine)
    Sess = sessionmaker(bind=engine, expire_on_commit=False)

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
    from app.services.jobs.store import DurableJobStore

    monkeypatch.setattr(submit_mod, "db_session", fake_db_session)
    monkeypatch.setattr(worker_mod, "db_session", fake_db_session, raising=False)
    if hasattr(worker_mod, "_default_session_factory"):
        monkeypatch.setattr(
            worker_mod, "_default_session_factory", lambda: fake_db_session()
        )
    yield {"store": DurableJobStore, "db": fake_db_session}


def _walk_graph_input():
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


DEMANDS = [{"demand_id": "D1", "lon": LON_A, "lat": 30.65, "weight": 1.0,
            "zone_id": "Z1"}]
FACILITIES = [{"facility_id": "F1", "lon": LON_A + 4 * STEP, "lat": 30.65,
               "capacity": 5.0}]


class TestDurableSubmit:
    def test_submit_completes_with_windows(self, job_env):
        resp = submit_temporal_accessibility(
            network_input=_walk_graph_input(),
            schedule_input=None,
            timezone=TZ,
            service_date_iso="2026-11-30",
            demands=DEMANDS,
            facilities=FACILITIES,
            windows=WINDOWS,
            session_id="temporal-durable-test",
        )
        assert resp.get("success") is not False, resp
        job_id = resp.get("job_id") or resp.get("id")
        assert job_id
        from app.models.db_model import AnalysisTask

        with job_env["db"]() as db:
            row = db.query(AnalysisTask).filter(
                AnalysisTask.id == int(job_id)).one()
            assert row.status == "completed", row.status
            assert row.task_type == "temporal_accessibility"
            params = row.parameters or {}
            # cache 语义字段全部落库（可审计）
            assert params.get("cache_fingerprint")
            assert params.get("windows") == WINDOWS
            assert params.get("service_date") == "2026-11-30"
            assert params.get("algorithm_version") == "temporal-net-v1"
        # 结果经 finish_job 落库（result_summary）
        with job_env["db"]() as db:
            row = db.query(AnalysisTask).filter(
                AnalysisTask.id == int(job_id)).one()
            windows_data = (row.result_summary or {}).get("windows") or []
        assert windows_data, "结果必须包含窗口聚合"
        assert windows_data[0]["total_demand"] == 1.0

    def test_different_network_different_cache_fingerprint(self, job_env):
        """R1-P1 钉子：同一 session、不同路网 → 不同执行键（不跨路网复用）。"""
        net_a = _walk_graph_input()
        net_b = {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature",
                 "properties": {"id": "x0", "speed_kmh": 4.8},
                 "geometry": {"type": "LineString",
                              "coordinates": [[104.05, 30.65], [104.06, 30.65]]}},
            ],
        }
        submit_temporal_accessibility(
            network_input=net_a, schedule_input=None,
            timezone=TZ, service_date_iso="2026-11-30",
            demands=DEMANDS, facilities=FACILITIES, windows=WINDOWS,
            session_id="net-iso",
        )
        submit_temporal_accessibility(
            network_input=net_b, schedule_input=None,
            timezone=TZ, service_date_iso="2026-11-30",
            demands=DEMANDS, facilities=FACILITIES, windows=WINDOWS,
            session_id="net-iso",
        )
        from app.models.db_model import AnalysisTask

        with job_env["db"]() as db:
            rows = db.query(AnalysisTask).order_by(AnalysisTask.id).all()
            assert len(rows) >= 2
            fps = [r.parameters.get("cache_fingerprint") for r in rows[-2:]]
            assert fps[0] != fps[1], "不同路网不得共享执行键"

    def test_different_departure_different_cache_fingerprint(self, job_env):
        submit_temporal_accessibility(
            network_input=_walk_graph_input(), schedule_input=None,
            timezone=TZ, service_date_iso="2026-11-30",
            demands=DEMANDS, facilities=FACILITIES, windows=WINDOWS,
            session_id="fp-test",
        )
        submit_temporal_accessibility(
            network_input=_walk_graph_input(), schedule_input=None,
            timezone=TZ, service_date_iso="2026-11-30",
            demands=DEMANDS, facilities=FACILITIES,
            windows=[dict(WINDOWS[0], departure_s=10 * 3600), WINDOWS[1]],
            session_id="fp-test",
        )
        from app.models.db_model import AnalysisTask

        with job_env["db"]() as db:
            rows = db.query(AnalysisTask).order_by(AnalysisTask.id).all()
            assert len(rows) == 2
            p1 = rows[0].parameters or {}
            p2 = rows[1].parameters or {}
        assert p1["cache_fingerprint"] != p2["cache_fingerprint"]
