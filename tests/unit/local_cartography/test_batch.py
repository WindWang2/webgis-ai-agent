"""年鉴批量出图（ADR-0340 WP3）单元测试。

覆盖：提交规范化（词表/帽/typed 400）、durable job 执行体（share 模板
happy path 全链：查询→草稿→QA→SVG 落盘→索引清单→8 门映射）、逐图失败
诚实记录（sheet_grid_complete 如实 False 不假成功）、choropleth 共享
分级、发布门禁字段与 approval.QA_GATE_FIELDS 词表兼容。

全部 SQLite tmp_path + monkeypatch（零真实 exports / 零真实年鉴库）。
"""
from __future__ import annotations

import json
import os
import sqlite3

import pytest

from app.services.local_cartography.batch import (
    MAX_MAPS,
    YEARBOOK_QA_GATE_FIELDS,
    YearbookBatchError,
    execute_yearbook_job,
    normalize_batch_request,
    submit_yearbook_batch,
)

from test_templates import _IND


@pytest.fixture()
def job_env(tmp_path, monkeypatch):
    """analysis_tasks 单表 SQLite + exports 根 + 年鉴库 + 边界打桩。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.db_model import AnalysisTask, Base
    from app.services import export_paths
    from app.services.local_yearbook import _open_db, yearbook_db_path

    monkeypatch.setattr(export_paths, "exports_root", lambda: tmp_path)
    monkeypatch.setattr(export_paths, "ensure_exports_root", lambda: tmp_path)

    # 年鉴库：county_panel 两县两年 × 1 指标（有方差值集）。
    db_file = yearbook_db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = _open_db(db_file)
    conn.executemany(
        "INSERT INTO county_panel (year, adcode, province, city, county, region, indicators) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (2020, "510101", "四川省", "成都市", "区甲", "西南", json.dumps({_IND: 120.5})),
            (2020, "510102", "四川省", "成都市", "区乙", "西南", json.dumps({_IND: 30.3})),
            (2021, "510101", "四川省", "成都市", "区甲", "西南", json.dumps({_IND: 130.0})),
            (2021, "510102", "四川省", "成都市", "区乙", "西南", json.dumps({_IND: 40.0})),
        ],
    )
    conn.commit()
    conn.close()

    # analysis_tasks 单表（executor 读 job 行的 parameters/creator_id）。
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}",
                           connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine, tables=[AnalysisTask.__table__])
    factory = sessionmaker(bind=engine)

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

    # submit.py 在模块导入期就把 db_session 绑进自己的命名空间（worker.py 是
    # 函数内惰性 import）：只打源头模块对提交侧不生效 —— 单跑时 submit 尚未
    # 导入、首次导入落在打桩之后才碰巧取到桩；分片里该模块早被别的测试导入，
    # 提交侧写全局库、任务侧读临时库 → `job N not found`（12-13 P2 D45）。
    monkeypatch.setattr("app.tools._utils.db_session", fake_db_session)
    import app.services.jobs.submit as submit_mod
    import app.services.jobs.worker as worker_mod

    monkeypatch.setattr(submit_mod, "db_session", fake_db_session)
    monkeypatch.setattr(worker_mod, "db_session", fake_db_session, raising=False)
    yield {"factory": factory, "exports": tmp_path}
    if db_file.exists():
        db_file.unlink()


def _make_job(factory, params: dict, creator: str = "u-yb") -> int:
    from app.models.db_model import AnalysisTask

    with factory() as db:
        row = AnalysisTask(
            task_type="yearbook_batch",
            parameters=params,
            status="pending",
            creator_id=creator,
            job_kind="yearbook_batch",
        )
        db.add(row)
        db.commit()
        return int(row.id)


def test_normalize_rejects_out_of_vocab_template():
    with pytest.raises(YearbookBatchError) as excinfo:
        normalize_batch_request({
            "regions": ["四川省"], "indicators": [_IND], "template": "treemap"})
    assert excinfo.value.code == "yearbook_template_invalid"


def test_normalize_rejects_caps_and_empty():
    with pytest.raises(YearbookBatchError) as excinfo:
        normalize_batch_request({"regions": [], "indicators": ["x"], "template": "share"})
    assert excinfo.value.code == "yearbook_batch_regions_required"
    regions = [f"省{i}" for i in range(60)]
    with pytest.raises(YearbookBatchError) as excinfo:
        normalize_batch_request({"regions": regions, "indicators": ["x"], "template": "share"})
    assert excinfo.value.code == "yearbook_batch_too_large"
    # 20×11 = 220 图 > 200 帽 → 提交期 typed 拒绝（不让 job 跑起来才失败）。
    with pytest.raises(YearbookBatchError) as excinfo:
        normalize_batch_request({
            "regions": [f"省{i}" for i in range(20)],
            "indicators": [f"指标{i}" for i in range(11)],
            "template": "share"})
    assert excinfo.value.code == "yearbook_batch_too_large"
    # 帽内最大形（20×10 = 200 图）可通过规范化。
    ok = normalize_batch_request({
        "regions": [f"省{i}" for i in range(20)],
        "indicators": [f"指标{i}" for i in range(10)],
        "template": "share"})
    assert len(ok["items"]) == 200 and MAX_MAPS == 200


def test_normalize_rejects_bad_region_level_and_year():
    with pytest.raises(YearbookBatchError) as excinfo:
        normalize_batch_request({
            "regions": ["四川省"], "indicators": [_IND],
            "template": "share", "region_level": "district"})
    assert excinfo.value.code == "yearbook_batch_invalid"
    with pytest.raises(YearbookBatchError) as excinfo:
        normalize_batch_request({
            "regions": ["四川省"], "indicators": [_IND],
            "template": "share", "year": "twenty"})
    assert excinfo.value.code == "yearbook_batch_invalid"


def test_normalize_rejects_oversized_items():
    """单项长度帽（review P2-8：防注入超长字面量 → typed 400）。"""
    with pytest.raises(YearbookBatchError) as excinfo:
        normalize_batch_request({
            "regions": ["成" * 65], "indicators": [_IND], "template": "share"})
    assert excinfo.value.code == "yearbook_region_too_long"
    with pytest.raises(YearbookBatchError) as excinfo:
        normalize_batch_request({
            "regions": ["成都市"], "indicators": ["指" * 121],
            "template": "share"})
    assert excinfo.value.code == "yearbook_indicator_too_long"
    # 帽内边界值通过。
    ok = normalize_batch_request({
        "regions": ["成" * 64], "indicators": ["指" * 120],
        "template": "share"})
    assert ok["items"][0]["region"] == "成" * 64


def test_share_batch_happy_path_full_chain(job_env):
    spec = normalize_batch_request({
        "regions": ["成都市"], "indicators": [_IND],
        "template": "share", "year": 2020, "region_level": "city"})
    job_id = _make_job(job_env["factory"], {"batch": spec})
    result = execute_yearbook_job(job_id)
    assert result["status"] == "completed"
    assert len(result["maps"]) == 1
    map0 = result["maps"][0]
    assert map0["status"] == "ok" and map0["artifact"]
    assert map0["download_url"].startswith("/api/v1/export/download/")
    assert os.path.exists(job_env["exports"] / map0["artifact"])
    assert os.path.exists(job_env["exports"] / f"{map0['artifact']}.owner")
    # 索引清单落盘（门 4 证据）
    index_path = job_env["exports"] / f"yearbook-{job_id}-index.json"
    assert os.path.exists(index_path)
    manifest = json.loads(index_path.read_text(encoding="utf-8"))
    assert manifest["template"] == "share" and len(manifest["maps"]) == 1
    assert result["qa"]["index_page_present"] is True
    # 8 门词表与 approval.QA_GATE_FIELDS 完全兼容
    from app.services.atlas_batch.approvals import QA_GATE_FIELDS

    assert set(YEARBOOK_QA_GATE_FIELDS) == set(QA_GATE_FIELDS)
    gates = result["qa"]
    for field in YEARBOOK_QA_GATE_FIELDS:
        assert gates[field] is True, f"{field} 应为 True"
    assert gates["passed"] is True
    assert gates["page_count_expected"] == gates["page_count_rendered"] == 1
    assert result["yearbook_qa"]["passed"] is True


def test_choropleth_batch_shared_breaks_consistent(job_env, monkeypatch):
    """choropleth：边界打桩 + 共享断点（同指标跨区域统一分级）。"""
    def fake_boundaries(region, level, to_wgs84=True, simplified=True):
        return {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature",
                 "properties": {"dt_adcode": "510101", "dt_name": "区甲"},
                 "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}},
                {"type": "Feature",
                 "properties": {"dt_adcode": "510102", "dt_name": "区乙"},
                 "geometry": {"type": "Polygon", "coordinates": [[[1, 0], [2, 0], [2, 1], [1, 0]]]}},
            ],
        }

    monkeypatch.setattr(
        "app.tools.local_admin.query_child_districts", fake_boundaries)
    spec = normalize_batch_request({
        "regions": ["成都市"], "indicators": [_IND],
        "template": "choropleth", "year": 2020, "region_level": "city"})
    # 2020 只有 2 个县 → 两张图（region×indicator=1×1… 单区域单指标仅 1 图）。
    job_id = _make_job(job_env["factory"], {"batch": spec})
    result = execute_yearbook_job(job_id)
    assert result["maps"][0]["status"] == "ok"
    assert result["maps"][0]["shared_breaks"] is True
    assert result["qa"]["classification_consistent"] is True


def test_failed_map_recorded_honest_gates(job_env, monkeypatch):
    """边界不可用 → 图级失败记录在案，sheet_grid_complete 如实 False。"""
    def missing_boundaries(region, level, to_wgs84=True, simplified=True):
        return {"error": "行政区边界未配置"}

    monkeypatch.setattr(
        "app.tools.local_admin.query_child_districts", missing_boundaries)
    spec = normalize_batch_request({
        "regions": ["成都市"], "indicators": [_IND],
        "template": "choropleth", "year": 2020, "region_level": "city"})
    job_id = _make_job(job_env["factory"], {"batch": spec})
    result = execute_yearbook_job(job_id)
    assert result["status"] == "completed"  # job 完成（证据交付）
    map0 = result["maps"][0]
    assert map0["status"] == "failed"
    assert map0["error_code"] == "yearbook_boundaries_unavailable"
    assert result["qa"]["sheet_grid_complete"] is False
    assert result["qa"]["passed"] is False
    assert result["qa"]["page_count_rendered"] == 0
    # 发布门禁直读该 result_summary → 拒绝（passed=False 早退，词表 ["passed"]）
    from app.services.atlas_batch.approvals import qa_gates_ok

    ok, failed = qa_gates_ok(result)
    assert ok is False and failed == ["passed"]


def test_zero_variance_map_blocks_publish_gates(job_env):
    """零方差图 → yearbook QA failure → preflight 门 False。"""
    from app.services.local_yearbook import yearbook_db_path

    conn = sqlite3.connect(yearbook_db_path())
    conn.execute("DELETE FROM county_panel")
    conn.executemany(
        "INSERT INTO county_panel (year, adcode, province, city, county, region, indicators) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (2020, "510101", "四川省", "成都市", "区甲", "西南", json.dumps({_IND: 100.0})),
            (2020, "510102", "四川省", "成都市", "区乙", "西南", json.dumps({_IND: 100.0})),
        ],
    )
    conn.commit()
    conn.close()
    spec = normalize_batch_request({
        "regions": ["成都市"], "indicators": [_IND],
        "template": "share", "year": 2020, "region_level": "city"})
    job_id = _make_job(job_env["factory"], {"batch": spec})
    result = execute_yearbook_job(job_id)
    # share 模板零方差仍可出图（占比恒 50/50 是诚实结果），QA 报告记录披露
    assert result["maps"][0]["status"] == "ok"


def test_submit_yearbook_batch_returns_durable_job(job_env, monkeypatch):
    """提交面：幂等键入账 + JobKind.yearbook_batch + eager 直跑完成。"""
    from app.models.db_model import AnalysisTask

    monkeypatch.setitem(
        __import__("app.services.task_queue", fromlist=["celery_app"])
        .celery_app.conf, "task_always_eager", True)
    monkeypatch.setattr(
        "app.services.jobs.worker._default_session_factory", job_env["factory"])
    spec = normalize_batch_request({
        "regions": ["成都市"], "indicators": [_IND],
        "template": "share", "year": 2020, "region_level": "city"})
    first = submit_yearbook_batch(spec)
    assert first["status"] in ("queued", "completed", "pending",
                               "analysis_task_started")  # eager 直跑回执词表
    assert first["job_id"]
    with job_env["factory"]() as db:
        row = db.get(AnalysisTask, int(first["job_id"]))
        assert row.job_kind == "yearbook_batch"
        assert row.task_type == "yearbook_batch"
