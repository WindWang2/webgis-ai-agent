"""GOAL-20261130-02 真实链路用户旅程（WP5 J1-J3 后端面）。

真实纪律：FastAPI 全路由栈 + 真实 SQLite（sync+async）+ 真实
data_delivery 进程内 runner（内存 broker）+ 真实 session_data 存储
（USE_REDIS=false 内存态）+ 真实 exports/owner sidecar。mock 仅限
HTTP 身份边界（X-Test-User / X-Session-Token 哨兵）—— 授权裁决本身
全部走真实守卫链。

J1/J2：真实交付作业 生成→目录可见（pending→ready）→成员证据→票据
       铸造→原生兑换→Range 续传→独立 sha256 对账；失败作业无假 ready。
J3：跨主体/篡改/过期/穿越/字节缺失 对抗矩阵（零越权、typed 404）。
"""
import asyncio
import contextlib
import hashlib
from collections import OrderedDict
from typing import Optional

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi import Request as FastapiRequest  # noqa: N811 — 测试身份注解用
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes import (
    chat_session_views,
    data_delivery,
    generated_files as generated_files_routes,
    report as report_routes,
)
from app.core import auth, database
from app.core.auth import (
    get_current_user,
    get_current_user_optional,
    get_owner_token,
)
from app.core.config import settings
from app.core.database import get_async_db

CATALOG_V2 = "/api/v1/files/sessions/{sid}"
MINT = "/api/v1/files/download-ticket"


@pytest.fixture()
async def journey_env(tmp_path, monkeypatch):
    db_file = tmp_path / "journey.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("USE_REDIS", "false")
    monkeypatch.setenv("CELERY_BROKER_URL", "memory://")
    monkeypatch.setenv("CELERY_RESULT_BACKEND", "cache+memory://")

    from sqlalchemy.ext.asyncio import AsyncEngine  # noqa: F401

    import app.core.database as db_mod
    from app.models.db_model import Base as FullBase

    sync_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    FullBase.metadata.create_all(sync_engine)
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    async_factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)
    sync_factory = sessionmaker(bind=sync_engine)
    monkeypatch.setattr(db_mod, "SessionLocal", sync_factory)
    monkeypatch.setattr(db_mod, "AsyncSessionLocal", async_factory)

    @contextlib.asynccontextmanager
    async def fake_async_db():
        async with async_factory() as s:
            try:
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    monkeypatch.setattr(db_mod, "async_db_session", fake_async_db)

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    receipts = OrderedDict()
    monkeypatch.setattr(database, "SessionLocal", sync_factory)
    from app.services import export_storage
    monkeypatch.setattr(export_storage, "EXPORT_OWNERS", receipts)

    from app.models.db_model import Conversation

    with sync_factory() as db:
        db.add(Conversation(id="sess-1", user_id="user-1", title="J"))
        db.add(Conversation(id="sess-anon", owner_token="anon-token-1", title="JA"))
        db.commit()

    from app.services.data_delivery import service as dd_service

    dd_service._ACTIVE_RUNNERS.clear()

    def identity(request: FastapiRequest):
        return {"user_id": request.headers.get("X-Test-User", "anonymous")}

    def required_identity(request: FastapiRequest):
        if not request.headers.get("X-Test-User"):
            raise HTTPException(401)
        return identity(request)

    app = FastAPI()
    app.include_router(chat_session_views.router, prefix="/api/v1/chat")
    app.include_router(generated_files_routes.router, prefix="/api/v1")
    app.include_router(data_delivery.router, prefix="/api/v1")
    app.include_router(report_routes.router, prefix="/api/v1")

    async def get_db():
        async with async_factory() as s:
            yield s

    async def fake_owner_token(
        x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
    ) -> Optional[str]:
        return x_session_token

    app.dependency_overrides.update({
        get_async_db: get_db,
        get_current_user_optional: identity,
        get_current_user: required_identity,
        get_owner_token: fake_owner_token,
        auth.get_current_user_with_version: required_identity,
    })

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield {"client": client, "sync_factory": sync_factory, "data_dir": data_dir}

    from app.services.data_delivery import service as dd_cleanup

    dd_cleanup._ACTIVE_RUNNERS.clear()
    try:
        await async_engine.dispose()
    except Exception:  # noqa: BLE001
        pass


async def _seed_fc(session_id: str) -> str:
    from app.services.session_data import session_data_manager

    fc = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": f"f{i}",
             "geometry": {"type": "Point", "coordinates": [116.0 + i, 39.9]},
             "properties": {"name": f"点位{i}", "pop": 100 * i}}
            for i in range(3)
        ],
        "properties": {"total_count": 3, "truncated": False},
    }
    return await session_data_manager.store(session_id, fc, prefix="data-fabric")


async def _wait_job(job_id: str) -> None:
    from app.services.data_delivery.service import _ACTIVE_RUNNERS

    runner = _ACTIVE_RUNNERS.get(job_id)
    if runner is not None:
        await runner


async def _until(predicate, what: str, timeout: float = 15.0) -> None:
    """让出事件循环轮询到条件成立（阻塞等待会把 runner 一起卡死）。"""
    import time

    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"timeout waiting for {what}")
        await asyncio.sleep(0.002)


async def test_j1_j2_delivery_generation_to_verified_download(journey_env):
    """真实交付：pending 可见 → ready 成员（大小/sha）→ 票据原生下载 →
    独立 sha256 对账 → Range 206。"""
    client = journey_env["client"]
    ref = await _seed_fc("sess-1")

    submit = await client.post(
        "/api/v1/data-delivery/jobs",
        json={"spec": {"source": {"kind": "session_ref", "session_id": "sess-1",
                                  "ref": ref},
                       "format": "csv", "filename": "小学点位",
                       "crs": {"allow_unknown_source_crs": True}},
              "acknowledged_losses": ["crs_label_unknown"]},
        headers={"X-Test-User": "user-1"},
    )
    assert submit.status_code in (200, 202), submit.text
    job_id = submit.json()["job_id"]

    # 目录即时可见（pending 或已完成，取决于 runner 调度；关键不变量 =
    # 该作业已在目录投影中，不隐身）。
    early = await client.get(CATALOG_V2.format(sid="sess-1"), headers={"X-Test-User": "user-1"})
    assert early.status_code == 200
    early_ids = [i["id"] for i in early.json()["items"]]
    assert any(item.startswith(f"delivery:{job_id}") for item in early_ids)

    await _wait_job(job_id)

    catalog = await client.get(CATALOG_V2.format(sid="sess-1"), headers={"X-Test-User": "user-1"})
    items = catalog.json()["items"]
    members = [i for i in items if i["id"].startswith(f"delivery:{job_id}:")]
    assert members, "交付成员必须进入会话目录"
    data_member = next(m for m in members if m["format"] == "csv")
    assert data_member["status"] == "ready"
    assert (data_member["size_bytes"] or 0) > 0
    assert data_member["media_type"] == "text/csv; charset=utf-8"

    # 独立对账：下载字节 → 独立 hashlib 比对 receipt 权威 sha。
    detail = await client.get(
        "/api/v1/files/detail",
        params={"file_id": data_member["id"]},
        headers={"X-Test-User": "user-1"})
    assert detail.status_code == 200
    sha_claim = detail.json()["evidence"]["sha256"]
    mint = await client.post(
        MINT, json={"file_id": data_member["id"]},
        headers={"X-Test-User": "user-1"})
    assert mint.status_code == 200, mint.text
    url = mint.json()["ticket_url"]
    redeem = await client.get(url)  # 原生导航：无任何身份 header
    assert redeem.status_code == 200
    local_sha = hashlib.sha256(redeem.content).hexdigest()
    assert local_sha == sha_claim, "下载字节必须与权威回执 sha256 对账一致"
    # 独立库反读：下载的字节可被标准 CSV 解析（真实可打开格式）。
    import csv as _csv
    import io as _io

    rows = list(_csv.reader(_io.StringIO(redeem.content.decode("utf-8"))))
    assert len(rows) >= 4, "3 要素 + 表头"

    # Range 206（断点续传语义）。
    ranged = await client.get(url, headers={"Range": "bytes=0-3"})
    assert ranged.status_code == 206
    assert ranged.content == redeem.content[:4]


async def test_catalog_visible_when_delivery_completes_between_its_two_reads(
        journey_env, monkeypatch):
    """目录读序回归：作业恰在「未完成行」读之后、「已完成交付」读之前完成
    —— 目录可见的是已完成成员，且不留过期的未完成行。

    两次读若恢复并发，「已完成」读会赶在状态提交之前、而「未完成」读在其后，
    作业两侧都不出现（上一条用例因此偶发红）；在本例的桩下，未修复的代码
    表现为只剩过期的未完成行。"""
    import threading

    from app.models.db_model import AnalysisTask
    from app.services.data_delivery import service as dl_service
    from app.services.generated_files import catalog

    entered, release = threading.Event(), threading.Event()
    real_exec = dl_service._execute_delivery_sync

    def gated_exec(*a, **k):
        entered.set()
        release.wait(15)
        return real_exec(*a, **k)

    monkeypatch.setattr(dl_service, "_execute_delivery_sync", gated_exec)

    def completed() -> bool:
        with journey_env["sync_factory"]() as db:
            statuses = [r.status for r in db.query(AnalysisTask).filter(
                AnalysisTask.session_id == "sess-1").all()]
        return statuses == ["completed"]

    real_pending = catalog._pending_delivery_rows

    async def pending_then_finish(session_id):
        rows = await real_pending(session_id)      # 此刻作业尚未 completed
        await _until(entered.is_set, "the writer")
        release.set()                              # 写盘 → 回执 → completed
        await _until(completed, "completion")
        return rows

    monkeypatch.setattr(catalog, "_pending_delivery_rows", pending_then_finish)

    try:
        job_id, catalog_ids = await _assert_job_completed_between_reads(journey_env)
        # 本用例自身的直接断言（读序修复后的不变量）：目录里可见的是
        # 已完成成员（带 :download 后缀），过期的未完成行绝不残留。
        assert any(i.startswith(f"delivery:{job_id}:") for i in catalog_ids), catalog_ids
        assert f"delivery:{job_id}" not in catalog_ids
    finally:
        # 断言提前失败时 runner 可能仍在飞：放行并等它收尾，不把对模块级
        # _WRITER_SEMAPHORE 的占用和在飞任务留给后面的用例。
        release.set()
        from app.services.data_delivery.service import _ACTIVE_RUNNERS

        in_flight = list(_ACTIVE_RUNNERS.values())
        if in_flight:
            await asyncio.wait(in_flight, timeout=15)


async def _assert_job_completed_between_reads(journey_env):
    client = journey_env["client"]
    ref = await _seed_fc("sess-1")
    submit = await client.post(
        "/api/v1/data-delivery/jobs",
        json={"spec": {"source": {"kind": "session_ref", "session_id": "sess-1",
                                  "ref": ref},
                       "format": "csv", "filename": "读序回归",
                       "crs": {"allow_unknown_source_crs": True}},
              "acknowledged_losses": ["crs_label_unknown"]},
        headers={"X-Test-User": "user-1"},
    )
    assert submit.status_code in (200, 202), submit.text
    job_id = submit.json()["job_id"]

    page = await client.get(CATALOG_V2.format(sid="sess-1"), headers={"X-Test-User": "user-1"})
    assert page.status_code == 200
    ids = [i["id"] for i in page.json()["items"]]
    assert any(i.startswith(f"delivery:{job_id}:") for i in ids), ids   # 已完成成员可见
    assert f"delivery:{job_id}" not in ids                               # 未完成行已过期
    await _wait_job(job_id)
    return job_id, ids


async def test_j2_cancelled_delivery_never_mints_url(journey_env, monkeypatch):
    """真实取消路径：提交合法作业 → 服务级 request_cancel → 目录
    cancelled 且无下载 URL（晚到 success 不复活，无假 ready）。

    2026-12-12 随动：小 fixture 的 worker 有时在取消落地前已完成（合法的
    completed 竞态会让断言二义）——按同库 slow_commit 先例把执行体阻塞到
    取消受理之后再放行，使「晚到 success 不复活」路径确定性被执行。
    """
    import threading

    from app.services.data_delivery import service as dl_service

    entered = threading.Event()
    release = threading.Event()
    real_exec = dl_service._execute_delivery_sync

    def slow_exec(*a, **k):
        entered.set()
        release.wait(15)
        return real_exec(*a, **k)

    monkeypatch.setattr(dl_service, "_execute_delivery_sync", slow_exec)
    client = journey_env["client"]
    ref = await _seed_fc("sess-1")
    submit = await client.post(
        "/api/v1/data-delivery/jobs",
        json={"spec": {"source": {"kind": "session_ref", "session_id": "sess-1",
                                  "ref": ref},
                       "format": "csv", "filename": "will-cancel",
                       "crs": {"allow_unknown_source_crs": True}},
              "acknowledged_losses": ["crs_label_unknown"]},
        headers={"X-Test-User": "user-1"},
    )
    assert submit.status_code in (200, 202), submit.text
    job_id = submit.json()["job_id"]
    assert await asyncio.to_thread(entered.wait, 5), "交付 worker 未进入执行体"

    from app.core.database import SessionLocal
    from app.services.jobs.store import DurableJobStore

    cancelled = False
    for _ in range(20):
        with SessionLocal() as db:
            _ok, status = DurableJobStore.request_cancel_sync(db, job_id)
            # request_cancel_sync 只在调用方事务内 UPDATE（不内部 commit）：
            # 缺 commit 则会话退出即回滚、取消从未落库 —— 作业合法跑完
            # completed 并铸币，被误读成「产品契约缺口」。与
            # test_georeferencing_jobs / test_execute_flow 的调用纪律一致。
            db.commit()
        if _ok:
            cancelled = True
            break
        await asyncio.sleep(0.05)
    assert cancelled, "运行中作业必须可取消"
    release.set()  # 取消已受理 → 放行 worker 走晚到 success 收敛路径

    # 等 worker 收敛到终态：lingering worker 会在本测试结束后继续跑，
    # 其 SessionLocal 已随 monkeypatch 还原指向下一用例的 DB —— 必须在此
    # 收口（同 slow_commit 先例的收尾纪律），否则污染后续 journey 用例。
    from app.services.jobs.store import DurableJobStore

    for _ in range(240):
        with SessionLocal() as db:
            converged = DurableJobStore._status_sync(db, job_id)
        if str(getattr(converged, "value", converged)) in (
                "cancelled", "completed", "failed"):
            break
        await asyncio.sleep(0.25)

    # 收敛后目录面还要等 discard_final 清掉已发布终态目录（DB 状态先落、
    # 目录清理随后，同一 worker 任务内）——有界轮询到「无可下载 URL」再断言。
    catalog = None
    for _ in range(120):
        catalog = await client.get(CATALOG_V2.format(sid="sess-1"),
                                   headers={"X-Test-User": "user-1"})
        items = catalog.json()["items"]
        group_or_members = [i for i in items if i["id"].startswith(f"delivery:{job_id}")]
        if not any(i.get("download_url") for i in group_or_members):
            break
        await asyncio.sleep(0.25)
    items = catalog.json()["items"]
    group_or_members = [i for i in items if i["id"].startswith(f"delivery:{job_id}")]
    assert group_or_members, "取消作业必须仍在目录（不是隐身）"
    for item in group_or_members:
        assert item["download_url"] is None, "取消/未完成绝不铸币"
        assert item["status"] in ("cancelled", "pending")

async def test_j2_ticket_expiry_reauth(journey_env):
    client = journey_env["client"]
    ref = await _seed_fc("sess-1")
    submit = await client.post(
        "/api/v1/data-delivery/jobs",
        json={"spec": {"source": {"kind": "session_ref", "session_id": "sess-1",
                                  "ref": ref}, "format": "csv", "filename": "t",
                       "crs": {"allow_unknown_source_crs": True}},
              "acknowledged_losses": ["crs_label_unknown"]},
        headers={"X-Test-User": "user-1"})
    assert submit.status_code in (200, 202), submit.text
    job_id = submit.json()["job_id"]
    await _wait_job(job_id)
    catalog = await client.get(CATALOG_V2.format(sid="sess-1"), headers={"X-Test-User": "user-1"})
    member = next(i for i in catalog.json()["items"]
                  if i["id"].startswith(f"delivery:{job_id}:") and i["format"] == "csv")
    from app.services.generated_files.tickets import (
        TicketClaims,
        _signature,
        user_binding,
    )
    import time as _time

    expired_exp = int(_time.time()) - 5
    sig = _signature(TicketClaims(file_id=member["id"], disposition="attachment",
                                  binding=user_binding("user-1"), exp=expired_exp))
    from urllib.parse import quote, urlencode

    query = urlencode({"file_id": member["id"], "disposition": "attachment",
                       "binding": user_binding("user-1"), "exp": expired_exp,
                       "sig": sig}, quote_via=quote)
    stale = await client.get(f"/api/v1/files/download?{query}")
    assert stale.status_code == 404, "过期票据必须拒绝"
    # 再授权：重新铸造 → 成功。
    remint = await client.post(MINT, json={"file_id": member["id"]},
                               headers={"X-Test-User": "user-1"})
    assert remint.status_code == 200


async def test_j3_adversarial_matrix(journey_env):
    """匿名/跨主体/篡改/穿越/字节缺失：零越权，typed 404。"""
    client = journey_env["client"]
    # 匿名会话的真实导出。
    export_name = "anon_map.png"
    from app.services import export_paths

    (export_paths.ensure_exports_root() / export_name).write_bytes(b"\x89PNG-anon")
    from app.services import export_storage

    export_storage.set_export_owner(export_name, "session:sess-anon")
    records = []

    async def fake_ledger(session_id):
        return records

    from app.services import artifact_registry

    records.append(artifact_registry.ArtifactRecord(
        artifact_id=f"ref:export/{export_name}", session_id="sess-anon",
        created_at=5, status="valid"))
    monkey_target = artifact_registry
    original = monkey_target.list_artifacts
    monkey_target.list_artifacts = fake_ledger  # type: ignore[assignment]
    try:
        anon_catalog = await client.get(
            CATALOG_V2.format(sid="sess-anon"), headers={"X-Session-Token": "anon-token-1"})
        assert anon_catalog.status_code == 200
        anon_item = next(i for i in anon_catalog.json()["items"] if i["source"] == "export")
        assert anon_item["status"] == "ready"

        # 匿名铸造 → 原生兑换 OK。
        mint = await client.post(MINT, json={"file_id": anon_item["id"]},
                                 headers={"X-Session-Token": "anon-token-1"})
        assert mint.status_code == 200, mint.text
        url = mint.json()["ticket_url"]
        assert (await client.get(url)).content == b"\x89PNG-anon"

        # 错误 owner token 铸造 → 404（会话守卫）。
        wrong = await client.post(MINT, json={"file_id": anon_item["id"]},
                                  headers={"X-Session-Token": "wrong-token"})
        assert wrong.status_code == 404

        # 穿越/畸形 file id 全量拒绝。
        for probe in [
            "ref:export/..%2F..%2Fsecret", "ref:export/../../../etc/passwd",
            "delivery:1:../../x", "georef:..", "ref:export/",
            "delivery:../../999", "report:../../x",
        ]:
            resp = await client.get(
                "/api/v1/files/detail", params={"file_id": probe},
                headers={"X-Test-User": "user-1"})
            assert resp.status_code == 404, probe

        # 跨用户：user-1 不能看/铸匿名会话文件。
        cross = await client.get(
            "/api/v1/files/detail", params={"file_id": anon_item["id"]},
            headers={"X-Test-User": "user-1"})
        assert cross.status_code == 404
        cross_mint = await client.post(MINT, json={"file_id": anon_item["id"]},
                                       headers={"X-Test-User": "user-1"})
        assert cross_mint.status_code == 404

        # 批量含越权文件 → typed 拒绝该成员，其余不放宽。
        batch = await client.post(
            "/api/v1/files/batch-collection",
            json={"file_ids": [anon_item["id"], "ref:export/none.csv"], "as_archive": False},
            headers={"X-Test-User": "user-1"})
        assert batch.status_code == 200
        assert batch.json()["accepted"] == []
        assert len(batch.json()["rejected"]) == 2

        # 字节缺失：铸票后删除文件 → 兑换 404（不泄漏原因细节）。
        mint2 = await client.post(MINT, json={"file_id": anon_item["id"]},
                                  headers={"X-Session-Token": "anon-token-1"})
        (export_paths.ensure_exports_root() / export_name).unlink()
        gone = await client.get(mint2.json()["ticket_url"])
        assert gone.status_code == 404
    finally:
        monkey_target.list_artifacts = original  # type: ignore[assignment]


async def test_j3_report_owner_chain(journey_env, tmp_path, monkeypatch):
    """report 会话归属链：user-1 可下，他人 404，票据同链。"""
    from app.models.report import Report
    from app.services import report_service

    report_dir = journey_env["data_dir"] / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_file = report_dir / "r.md"
    report_file.write_text("报告字节", encoding="utf-8")
    monkeypatch.setattr(report_service, "REPORT_DIR", str(report_dir))
    monkeypatch.setattr(report_routes, "REPORT_DIR", str(report_dir))
    client = journey_env["client"]
    sync_factory = journey_env["sync_factory"]
    with sync_factory() as db:
        db.add(Report(id="jr1", session_id="sess-1", title="结报告", format="markdown",
                      status="completed", file_path=str(report_file)))
        db.commit()

    ok = await client.get("/api/v1/reports/jr1/download", headers={"X-Test-User": "user-1"})
    assert ok.status_code == 200
    assert ok.content == "报告字节".encode()
    other = await client.get("/api/v1/reports/jr1/download", headers={"X-Test-User": "other"})
    assert other.status_code == 404

    mint = await client.post(MINT, json={"file_id": "report:jr1"},
                             headers={"X-Test-User": "user-1"})
    assert mint.status_code == 200
    redeem = await client.get(mint.json()["ticket_url"])
    assert redeem.status_code == 200
    assert hashlib.sha256(redeem.content).hexdigest() == hashlib.sha256("报告字节".encode()).hexdigest()


async def test_j3_project_scope_membership_gate(journey_env):
    """项目范围目录：owner 可见、他人 404、成员交付 receipt 投影。"""
    client = journey_env["client"]
    sync_factory = journey_env["sync_factory"]
    from app.models.db_model import User
    from app.models.project import Project

    with sync_factory() as db:
        db.add(User(id="user-1", username="u1", email="u1@test.local",
                    role="editor", org_id=None, is_active=True))
        db.add(Project(id="proj-1", owner_id="user-1", name="P1", status="active"))
        db.commit()

    ref = await _seed_fc("sess-1")
    submit = await client.post(
        "/api/v1/data-delivery/jobs",
        json={"spec": {"source": {"kind": "session_ref", "session_id": "sess-1",
                                  "ref": ref},
                       "format": "csv", "filename": "proj-csv",
                       "crs": {"allow_unknown_source_crs": True}},
              "acknowledged_losses": ["crs_label_unknown"], "project_id": "proj-1"},
        headers={"X-Test-User": "user-1"},
    )
    assert submit.status_code in (200, 202), submit.text
    job_id = submit.json()["job_id"]
    await _wait_job(job_id)

    ok = await client.get(
        "/api/v1/files/projects/proj-1", headers={"X-Test-User": "user-1"})
    assert ok.status_code == 200, ok.text
    items = ok.json()["items"]
    members = [i for i in items if i["id"].startswith(f"delivery:{job_id}:")]
    assert members and all(i["status"] == "ready" for i in members)

    other = await client.get(
        "/api/v1/files/projects/proj-1", headers={"X-Test-User": "intruder"})
    assert other.status_code == 404, "非成员统一 404（不泄漏存在性）"
    missing = await client.get(
        "/api/v1/files/projects/proj-absent", headers={"X-Test-User": "user-1"})
    assert missing.status_code == 404


async def test_j2_anonymous_delivery_ticket_end_to_end(journey_env):
    """R1-B F-1/F-3 回归：匿名 delivery 铸票 → 无 header 原生兑换 → sha 对账；
    无会话锚 delivery 铸票 → 409（不签发死票据）。"""
    client = journey_env["client"]
    # REST 提交面要求登录（get_current_user）——匿名会话的交付作业来自
    # 工具面/会话 runner。此处按权威事实构造：真实 receipt + 带 owner
    # digest 的真实 durable 行，铸票/兑换走真实解析器链。
    from app.models.db_model import AnalysisTask
    from app.services.data_delivery import store as delivery_store

    delivery_id = "a" * 32
    directory = delivery_store.final_dir(delivery_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "anon.csv").write_text("anon,x\n1,2\n", encoding="utf-8")
    delivery_store.write_receipt(directory, {
        "delivery_id": delivery_id, "job_id": "888", "status": "completed",
        "format": "csv", "filename": "匿名交付",
        "members": [{"path": "anon.csv", "role": "data",
                     "bytes": len(b"anon,x\n1,2\n"),
                     "sha256": __import__("hashlib").sha256(b"anon,x\n1,2\n").hexdigest()}],
        "content_sha256": __import__("hashlib").sha256(b"anon,x\n1,2\n").hexdigest(),
    })
    with journey_env["sync_factory"]() as db:
        db.add(AnalysisTask(
            id=888, task_type="data_delivery", status="completed",
            session_id="sess-anon", owner_token="anon-token-1",
            parameters={"delivery_id": delivery_id, "format": "csv",
                        "filename": "匿名交付"}))
        db.commit()
    job_id = 888

    catalog = await client.get(
        CATALOG_V2.format(sid="sess-anon"), headers={"X-Session-Token": "anon-token-1"})
    member = next(i for i in catalog.json()["items"]
                  if i["id"].startswith(f"delivery:{job_id}:") and i["format"] == "csv")
    assert member["status"] == "ready"

    mint = await client.post(MINT, json={"file_id": member["id"]},
                             headers={"X-Session-Token": "anon-token-1"})
    assert mint.status_code == 200, mint.text
    redeem = await client.get(mint.json()["ticket_url"])  # 原生导航：无 header
    assert redeem.status_code == 200, "匿名 delivery 票据必须可兑换（R1-B F-1）"
    detail = await client.get(
        "/api/v1/files/detail", params={"file_id": member["id"]},
        headers={"X-Session-Token": "anon-token-1"})
    assert hashlib.sha256(redeem.content).hexdigest() == detail.json()["evidence"]["sha256"]


async def test_georef_kind_full_chain(journey_env, tmp_path):
    """georef kind：目录 → detail（state sha 证据）→ 票据（带 session hint）
    → 原生兑换 → 404 兑换（字节缺失）。"""
    client = journey_env["client"]
    # 构造真实 georef state（store API 写入会话目录）。
    from app.schemas.georeferencing_schema import GeorefArtifactRecord, GeorefDraftPlan
    from app.services.georeferencing import store as georef_store

    tif = journey_env["data_dir"] / "georef_out.tif"
    tif.write_bytes(b"GEO-TIFF-BYTES")
    import hashlib as _hashlib

    sha = _hashlib.sha256(b"GEO-TIFF-BYTES").hexdigest()
    artifact = GeorefArtifactRecord(
        artifact_id="art-1", plan_id="plan-1", execution_id="exec-1",
        session_id="sess-1", target_crs="EPSG:4326", width=2, height=2,
        bands=1, dtype="uint8", has_alpha=False, nodata_mode="none",
        sha256=sha, byte_size=len(b"GEO-TIFF-BYTES"), blob_key="k",
        file_path=str(tif), raster_ref="ref:raster/x",
        bounds_target_crs=[0, 0, 1, 1], bounds_wgs84=[0, 0, 1, 1],
        footprint_wgs84={}, created_at="2026-12-01T00:00:00+00:00",
    )
    plan = GeorefDraftPlan(
        plan_id="plan-1", session_id="sess-1", source_id="src-1",
        created_at="2026-12-01T00:00:00+00:00",
        updated_at="2026-12-01T00:00:00+00:00", latest_artifact=artifact)
    georef_store.save_plan_new(plan)

    catalog = await client.get(CATALOG_V2.format(sid="sess-1"), headers={"X-Test-User": "user-1"})
    georef_items = [i for i in catalog.json()["items"] if i["source"] == "georef"]
    assert georef_items and georef_items[0]["status"] == "ready"
    assert georef_items[0]["media_type"] == "image/tiff"

    detail = await client.get(
        "/api/v1/files/detail",
        params={"file_id": "georef:art-1", "session_id": "sess-1"},
        headers={"X-Test-User": "user-1"})
    assert detail.status_code == 200
    assert detail.json()["evidence"]["attestation"] == "state_sha256"

    mint = await client.post(
        MINT, json={"file_id": "georef:art-1", "session_id": "sess-1"},
        headers={"X-Test-User": "user-1"})
    assert mint.status_code == 200, mint.text
    redeem = await client.get(mint.json()["ticket_url"])
    assert redeem.status_code == 200
    assert redeem.content == b"GEO-TIFF-BYTES"
    # 跨会话 hint 拒绝。
    wrong = await client.post(
        MINT, json={"file_id": "georef:art-1", "session_id": "sess-anon"},
        headers={"X-Session-Token": "anon-token-1"})
    assert wrong.status_code == 404
    # 字节缺失 → 兑换 404。
    tif.unlink()
    gone = await client.get(mint.json()["ticket_url"])
    assert gone.status_code == 404


async def test_batch_refuses_sessionless_anonymous_delivery(journey_env):
    """R1-B F-3：无会话锚 delivery 的匿名铸票 → 409（不签死票据）。"""
    client = journey_env["client"]
    # 构造无 session 的完成态交付行（receipt 齐备）。
    from app.services.data_delivery import store as delivery_store

    delivery_id = "f" * 32
    directory = delivery_store.final_dir(delivery_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "solo.csv").write_text("solo", encoding="utf-8")
    delivery_store.write_receipt(directory, {
        "delivery_id": delivery_id, "job_id": "777", "status": "completed",
        "format": "csv", "filename": "solo",
        "members": [{"path": "solo.csv", "role": "data"}],
    })
    from app.models.db_model import AnalysisTask

    with journey_env["sync_factory"]() as db:
        db.add(AnalysisTask(
            id=777, task_type="data_delivery", status="completed",
            owner_token="anon-token-1",
            parameters={"delivery_id": delivery_id, "format": "csv",
                        "filename": "solo"}))
        db.commit()

    mint = await client.post(
        MINT, json={"file_id": "delivery:777:solo.csv"},
        headers={"X-Session-Token": "anon-token-1"})
    assert mint.status_code == 409, "无会话锚 → 拒绝铸造（R1-B F-3）"
    # 登录用户仍可走 u: 链铸造（creator 四链）。
    # 登录用户与该作业无归属交集 → 统一 404（creator 链不成立）。
    mint_user = await client.post(
        MINT, json={"file_id": "delivery:777:solo.csv"},
        headers={"X-Test-User": "user-1"})
    assert mint_user.status_code == 404


async def test_evidence_cache_detects_same_stat_replacement():
    """R1-A P2：同 (path, mtime_ns, size) 缓存只存 digest —— outcome 按每次
    expected 现算，跨 expected 不复用结论；mtime 变化失效重算。"""
    import hashlib as _hashlib
    import time as _time

    from app.services.generated_files.evidence import deep_verify

    probe = journey_tmp_file()
    probe.write_bytes(b"alpha-content")
    sha_alpha = _hashlib.sha256(b"alpha-content").hexdigest()
    sha_beta = _hashlib.sha256(b"beta-content").hexdigest()

    outcome, digest = deep_verify(probe, sha_alpha)
    assert (outcome, digest) == ("match", sha_alpha)
    # 同文件不同 expected：digest 复用、结论现算（不污染）。
    outcome2, digest2 = deep_verify(probe, sha_beta)
    assert (outcome2, digest2) == ("mismatch", sha_alpha)
    # 替换内容 + mtime 前移 → 缓存失效、digest 重算。
    future = _time.time() + 10
    import os as _os

    probe.write_bytes(b"beta-content")
    _os.utime(probe, (future, future))
    outcome3, digest3 = deep_verify(probe, sha_beta)
    assert (outcome3, digest3) == ("match", sha_beta)
    probe.unlink()


def journey_tmp_file():
    import tempfile
    from pathlib import Path

    handle = tempfile.NamedTemporaryFile(suffix=".bin", delete=False)
    handle.close()
    return Path(handle.name)
