"""年鉴 REST API 测试（ADR-0340 WP1/WP3/WP5/WP6 路由面）。

真实路由 + 真实 SQLite（analysis_tasks/yearbook 发布表）+ eager Celery
（share 模板全链真实渲染落盘）；年鉴库与行政区边界为合成打桩。

Oracle：全部 mutating 端点带 auth-enforcing Depends（无凭证 401）、
typed 400/404/409/422 语义、发布双门禁、回滚 revert 语义 + 审计时间线。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")

# 必须在「任何测试补丁 app.tools._utils.db_session」之前完成首次 import：
# submit.py 以「from … import db_session」在 import 期绑定会话工厂，若首次
# import 落在补丁窗口内，monkeypatch 会把当时的 fake 当作「原值」保存并在
# teardown「恢复」，导致 fake 永久泄漏进 submit.py、污染后续不补丁该绑定的
# 测试（顺序依赖 flake，根因与修复见
# planning/GOAL-20261212-P3-YEARBOOK-LOCAL-CARTOGRAPHY-WORKBENCH/DECISIONS.md D15）。
# collection 期 import 时无任何补丁活动，绑定的必然是真实工厂。
import app.services.jobs.submit  # noqa: F401

EXPECT_USER = "yb-api-user"

_IND = "地区生产总值(亿元)"


def _seed_yearbook_db(root) -> None:
    """合成年鉴库（county_panel 两县两年 × 1 指标）。"""
    from app.services.local_yearbook import _open_db, yearbook_db_path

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
    conn.execute(
        "INSERT OR REPLACE INTO meta VALUES ('panel_indicators', ?)",
        (json.dumps([_IND, "人均地区生产总值(元/人)"]),),
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def api_env(tmp_path, monkeypatch):
    """真实 app 切面：异步 DB + 同步 get_db + eager celery + 年鉴/边界打桩。"""
    from fastapi import FastAPI
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.orm import sessionmaker

    from app.api.routes import local_yearbook as yb_routes
    from app.core.auth import get_current_user, get_owner_token
    from app.core.database import get_async_db, get_db
    from app.core.database import Base
    from app.services import export_paths
    from app.services.task_queue import celery_app

    monkeypatch.setattr(export_paths, "exports_root", lambda: tmp_path)
    monkeypatch.setattr(export_paths, "ensure_exports_root", lambda: tmp_path)
    monkeypatch.setitem(celery_app.conf, "result_backend", None)
    monkeypatch.setitem(celery_app.conf, "broker_url", "memory://")
    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)

    # 年鉴库（settings 路径 → tmp_path）
    from app.core.config import settings

    monkeypatch.setattr(settings, "LOCAL_GEODATA_DIR", str(tmp_path), raising=False)
    _seed_yearbook_db(tmp_path)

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

    monkeypatch.setattr("app.tools.local_admin.query_child_districts", fake_boundaries)

    # 单一 SQLite 文件：异步路由与同步 get_db/db_session 看到同一份 job 行。
    db_file = tmp_path / "yb_api.db"
    aengine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async_factory = async_sessionmaker(bind=aengine, expire_on_commit=False)

    async def override_async_db():
        async with async_factory() as s:
            yield s

    sync_engine = create_engine(f"sqlite:///{db_file}",
                                connect_args={"check_same_thread": False})
    sync_sess = sessionmaker(bind=sync_engine)

    def override_sync_db():
        db = sync_sess()
        try:
            yield db
        finally:
            db.close()

    @contextlib.contextmanager
    def fake_db_session():
        db = sync_sess()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    monkeypatch.setattr("app.tools._utils.db_session", fake_db_session)
    monkeypatch.setattr("app.services.jobs.submit.db_session", fake_db_session)
    monkeypatch.setattr(
        "app.services.jobs.worker._default_session_factory", fake_db_session)

    async def _seed():
        async with aengine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_seed())

    app = FastAPI()
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from app.core.exception import (
        unified_http_exception_handler,
        unified_validation_exception_handler,
    )

    app.add_exception_handler(StarletteHTTPException, unified_http_exception_handler)
    app.add_exception_handler(RequestValidationError,
                              unified_validation_exception_handler)
    app.include_router(yb_routes.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: {"user_id": EXPECT_USER}
    app.dependency_overrides[get_owner_token] = lambda: None
    app.dependency_overrides[get_async_db] = override_async_db
    app.dependency_overrides[get_db] = override_sync_db

    yield {"client": fastapi_testclient.TestClient(app), "exports": tmp_path,
           "sync_sess": sync_sess, "app": app}
    asyncio.run(aengine.dispose())
    sync_engine.dispose()



def _typed_code(resp) -> str:
    """unified envelope（data.code）或 legacy detail.code 的 typed 码读取。"""
    body = resp.json()
    data = body.get("data") or body.get("detail") or {}
    return str(data.get("code") or "")

def _submit_batch(env, **overrides) -> dict:
    payload = {
        "regions": ["成都市"], "indicators": [_IND],
        "template": "share", "year": 2020, "region_level": "city",
    }
    payload.update(overrides)
    resp = env["client"].post("/api/v1/yearbook/batch", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _await_completed(env, job_id: str) -> dict:
    """eager 投递后轮询到终态（eager 内联执行，通常即时完成）。"""
    for _ in range(40):
        resp = env["client"].get(f"/api/v1/yearbook/batch/{job_id}")
        assert resp.status_code == 200, resp.text
        job = resp.json()["job"]
        if job["status"] in ("completed", "failed", "cancelled"):
            return resp.json()
        asyncio.run(_short_sleep())
    raise AssertionError("job 未在轮询窗口内到终态")


async def _short_sleep():
    await asyncio.sleep(0.05)


# ── WP1：目录 / 查询 / 地区 ──────────────────────────────────────────────


def test_indicators_catalog_lists_both_datasets(api_env):
    body = api_env["client"].get(
        "/api/v1/yearbook/indicators", params={"q": "人口"}).json()
    assert body["available"] is True
    names = {d["dataset"] for d in body["datasets"]}
    assert names == {"township", "county_panel"}
    total = sum(len(d["indicators"]) for d in body["datasets"])
    assert body["total"] == total and total > 0


def test_indicators_q_filter_narrows(api_env):
    all_body = api_env["client"].get("/api/v1/yearbook/indicators").json()
    narrow = api_env["client"].get(
        "/api/v1/yearbook/indicators", params={"q": "常住人口"}).json()
    assert all_body["total"] > narrow["total"] > 0


def test_query_county_panel_by_region(api_env):
    body = api_env["client"].get(
        "/api/v1/yearbook/query",
        params={"dataset": "county_panel", "region": "成都市", "year": 2020},
    ).json()
    assert body["count"] == 2 and body["dataset"] == "county_panel"
    rows = body["rows"]
    assert {r["county"] for r in rows} == {"区甲", "区乙"}


def test_query_empty_filter_typed_400(api_env):
    resp = api_env["client"].get(
        "/api/v1/yearbook/query", params={"dataset": "county_panel"})
    assert resp.status_code == 400
    assert _typed_code(resp) == "yearbook_query_filter_required"


def test_query_bad_dataset_typed_400(api_env):
    resp = api_env["client"].get(
        "/api/v1/yearbook/query", params={"dataset": "bogus", "region": "成都市"})
    assert resp.status_code == 400
    assert _typed_code(resp) == "yearbook_dataset_invalid"


def test_regions_search_by_prefix(api_env):
    body = api_env["client"].get(
        "/api/v1/yearbook/regions", params={"q": "区"}).json()
    assert body["available"] is True and body["count"] == 2
    assert {r["name"] for r in body["regions"]} == {"区甲", "区乙"}


def test_regions_township_dataset_unavailable_honest(api_env):
    body = api_env["client"].get(
        "/api/v1/yearbook/regions", params={"dataset": "township"}).json()
    # 乡镇卷表为空 → 空目录（诚实返回 0，不编造）
    assert body["available"] is True and body["count"] == 0


# ── WP3：批量出图 ────────────────────────────────────────────────────────


def test_batch_submit_and_status_full_chain(api_env):
    data = _submit_batch(api_env)
    assert data["plan"]["map_count"] == 1
    detail = _await_completed(api_env, data["job_id"])
    job = detail["job"]
    assert job["status"] == "completed"
    result = detail["result"]
    assert result["status"] == "completed"
    assert result["maps"][0]["artifact"]
    assert os.path.exists(api_env["exports"] / result["maps"][0]["artifact"])
    assert result["qa"]["passed"] is True
    assert detail["approval"] == {"approval_status": "draft", "events": []}
    assert detail["publications"] == []


def test_batch_submit_idempotent_reuse(api_env):
    first = _submit_batch(api_env)
    second = _submit_batch(api_env)
    assert second["job_id"] == first["job_id"]
    assert second["idempotent_reuse"] is True


def test_batch_submit_out_of_vocab_template_400(api_env):
    resp = api_env["client"].post("/api/v1/yearbook/batch", json={
        "regions": ["成都市"], "indicators": [_IND], "template": "treemap"})
    assert resp.status_code == 400
    assert _typed_code(resp) == "yearbook_template_invalid"


def test_batch_submit_oversized_items_400(api_env):
    """单项长度帽 HTTP 面（review P2-8）：超长 region/indicator → typed 400。"""
    resp = api_env["client"].post("/api/v1/yearbook/batch", json={
        "regions": ["成" * 65], "indicators": [_IND], "template": "share"})
    assert resp.status_code == 400
    assert _typed_code(resp) == "yearbook_region_too_long"
    resp = api_env["client"].post("/api/v1/yearbook/batch", json={
        "regions": ["成都市"], "indicators": ["指" * 121], "template": "share"})
    assert resp.status_code == 400
    assert _typed_code(resp) == "yearbook_indicator_too_long"


def test_batch_status_kind_mismatch_409(api_env):
    """GET/PUBLISH 只对 yearbook_batch kind 生效（review P2-5）：
    同属主但 task_type 非年鉴的 job → 409 typed，不投影错面。"""
    from app.models.db_model import AnalysisTask

    data = _submit_batch(api_env)
    with api_env["sync_sess"]() as db:
        row = db.get(AnalysisTask, int(data["job_id"]))
        row.task_type = "atlas_export"
        row.job_kind = "atlas_export"
        db.commit()
    resp = api_env["client"].get(f"/api/v1/yearbook/batch/{data['job_id']}")
    assert resp.status_code == 409
    assert _typed_code(resp) == "yearbook_job_kind_mismatch"
    resp = api_env["client"].post(
        f"/api/v1/yearbook/batch/{data['job_id']}/publish", json={})
    assert resp.status_code == 409
    assert _typed_code(resp) == "yearbook_job_kind_mismatch"


def test_batch_status_foreign_job_404(api_env):
    data = _submit_batch(api_env)
    # 换一个未认证/不同 user 上下文 → 404 不泄露存在性
    from app.core.auth import get_current_user

    client = api_env["client"]
    api_env["app"].dependency_overrides[get_current_user] = lambda: {
        "user_id": "someone-else"}
    try:
        resp = client.get(f"/api/v1/yearbook/batch/{data['job_id']}")
        assert resp.status_code == 404
    finally:
        api_env["app"].dependency_overrides[get_current_user] = lambda: {
            "user_id": EXPECT_USER}


def test_batch_submit_requires_auth(api_env):
    from app.core.auth import get_current_user

    api_env["app"].dependency_overrides[get_current_user] = lambda: {
        "user_id": None}
    try:
        resp = api_env["client"].post("/api/v1/yearbook/batch", json={
            "regions": ["成都市"], "indicators": [_IND], "template": "share"})
        assert resp.status_code == 401
        assert _typed_code(resp) == "yearbook_owner_required"
    finally:
        api_env["app"].dependency_overrides[get_current_user] = lambda: {
            "user_id": EXPECT_USER}


# ── WP5/WP6：发布双门禁 + 回滚 ────────────────────────────────────────────


def _drive_approval_to_published(env, job_id: str) -> None:
    """直接经 ADR-0338 服务函数推进审批流（draft→review→approved→published）。"""
    from app.services.atlas_batch.approvals import (
        approve as do_approve,
        publish as do_publish,
        submit_for_review,
    )
    from app.services.jobs.store import DurableJobStore

    with env["sync_sess"]() as db:
        record = DurableJobStore.get_sync(db, int(job_id))
        assert record is not None
        submit_for_review(db, job_id=int(record.id), actor="author")
        do_approve(db, job_id=int(record.id), actor="reviewer")
        do_publish(db, job_id=int(record.id), actor="publisher",
                   result_summary=record.result_summary)


def test_publish_requires_approval_first(api_env):
    data = _submit_batch(api_env)
    _await_completed(api_env, data["job_id"])
    resp = api_env["client"].post(
        f"/api/v1/yearbook/batch/{data['job_id']}/publish", json={})
    assert resp.status_code == 409
    assert _typed_code(resp) == "yearbook_publish_not_approved"


def test_publish_and_rollback_full_flow(api_env):
    data = _submit_batch(api_env)
    detail = _await_completed(api_env, data["job_id"])
    assert detail["job"]["status"] == "completed"
    job_id = data["job_id"]

    # 审批流（ADR-0338）→ 发布版本 v1
    _drive_approval_to_published(api_env, job_id)
    resp = api_env["client"].post(
        f"/api/v1/yearbook/batch/{job_id}/publish",
        json={"title": "成都占比图集"})
    assert resp.status_code == 201, resp.text
    v1 = resp.json()["publication"]
    assert v1["version"] == 1 and v1["is_current"] and not v1["rollback_of"]
    assert v1["snapshot"]["template"] == "share"
    assert [e["action"] for e in v1["events"]] == ["publish"]

    # 首版回滚 → 409（无上一发布版本）
    resp = api_env["client"].post(
        f"/api/v1/yearbook/publications/{v1['id']}/rollback", json={})
    assert resp.status_code == 409
    assert _typed_code(resp) == "yearbook_rollback_no_previous"

    # 再发布（新版本 v2）→ 回滚 → v3 = v1 内容（revert，血缘 rollback_of）
    resp = api_env["client"].post(
        f"/api/v1/yearbook/batch/{job_id}/publish", json={})
    assert resp.status_code == 201
    v2 = resp.json()["publication"]
    assert v2["version"] == 2
    resp = api_env["client"].post(
        f"/api/v1/yearbook/publications/{v2['id']}/rollback", json={})
    assert resp.status_code == 201, resp.text
    v3 = resp.json()["publication"]
    assert v3["version"] == 3 and v3["rollback_of"] == v1["id"]
    assert v3["snapshot"] == v1["snapshot"]
    actions = [e["action"] for e in v3["events"]]
    assert actions == ["publish", "publish", "rollback"]
    rollback_event = v3["events"][-1]
    assert rollback_event["from_version"] == 2 and rollback_event["to_version"] == 3

    # 版本详情端点：事件时间线可重放 + 非属主 404
    resp = api_env["client"].get(f"/api/v1/yearbook/publications/{v3['id']}")
    assert resp.status_code == 200
    assert resp.json()["publication"]["is_current"] is True
    from app.core.auth import get_current_user

    api_env["app"].dependency_overrides[get_current_user] = lambda: {
        "user_id": "someone-else"}
    try:
        resp = api_env["client"].get(f"/api/v1/yearbook/publications/{v3['id']}")
        assert resp.status_code == 404
    finally:
        api_env["app"].dependency_overrides[get_current_user] = lambda: {
            "user_id": EXPECT_USER}


def test_publish_gate_blocked_when_qa_failed(api_env):
    """年鉴 QA 失败（零方差数据）→ 审批已 published 但发布仍 422。"""
    # 覆盖年鉴库为零方差值集
    from app.services.local_yearbook import yearbook_db_path

    import sqlite3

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

    data = _submit_batch(api_env)
    detail = _await_completed(api_env, data["job_id"])
    assert detail["job"]["status"] == "completed"
    # share 模板零方差仍出图；直接把 yearbook_qa 置失败模拟门禁拒绝路径：
    # 经服务函数对 completed job 写入 passed=False 的 QA（诚实门禁复核路径）。
    from app.services.atlas_batch.approvals import (
        approve as do_approve,
        submit_for_review,
    )
    from app.services.jobs.store import DurableJobStore

    with api_env["sync_sess"]() as db:
        record = DurableJobStore.get_sync(db, int(data["job_id"]))
        summary = record.result_summary
        # JSON 列无原地变异追踪：以**新对象**整体重赋值才会落库。
        record.result_summary = {
            **summary,
            "yearbook_qa": {**summary["yearbook_qa"], "passed": False},
        }
        db.commit()
        submit_for_review(db, job_id=int(record.id), actor="author")
        do_approve(db, job_id=int(record.id), actor="reviewer")
        # 审批面 do_publish 只判 8 门（此时全 True）→ published；
        # 年鉴面 QA 失败由发布端点的双门禁第二段拦截。
        from app.services.atlas_batch.approvals import publish as do_publish

        do_publish(db, job_id=int(record.id), actor="publisher",
                   result_summary=record.result_summary)
    resp = api_env["client"].post(
        f"/api/v1/yearbook/batch/{data['job_id']}/publish", json={})
    assert resp.status_code == 422
    assert _typed_code(resp) == "yearbook_publish_qa_failed"


def test_rollback_of_non_current_version_409(api_env):
    data = _submit_batch(api_env)
    _await_completed(api_env, data["job_id"])
    _drive_approval_to_published(api_env, data["job_id"])
    v1 = api_env["client"].post(
        f"/api/v1/yearbook/batch/{data['job_id']}/publish", json={}).json()["publication"]
    # v2 发布（返回体不消费，只为造「非当前版本」前件）
    api_env["client"].post(
        f"/api/v1/yearbook/batch/{data['job_id']}/publish", json={}).json()["publication"]
    # 对已非当前的 v1 回滚 → 409
    resp = api_env["client"].post(
        f"/api/v1/yearbook/publications/{v1['id']}/rollback", json={})
    assert resp.status_code == 409
    assert _typed_code(resp) == "yearbook_rollback_not_current"
