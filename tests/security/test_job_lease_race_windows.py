"""作业与租约边界的竞态用例（WP6 · 信任边界收口 2026-12-19）。

在 #2469 围栏（SQL 谓词级：test_job_stale_heartbeat_fence、
test_v6_durable_journal_recovery）之上，补三条**时序竞态**用例——多实例
部署下两个执行体在窗口内的交错，落库语义必须正确：

1. 过期清扫 vs 心跳：SELECT（find_stale）之后、UPDATE（transition）之前
   插入一次 heartbeat_sync——围栏要求条件更新匹配 0 行，活 job 不被标 stale；
2. 节点租约丢失 vs 在飞节点任务：续约心跳失败时必须取消本节点任务
   （执行体不得继续跑并写成 SUCCEEDED，与接管方双重执行）；
3. 孤儿复位 vs 活租约：节点租约未过期 = 活 worker 持有，孤儿清单绝不
   收录（复位不移动仍被持有的节点）；run 租约被他人活持时整实例跳过。
"""
from __future__ import annotations

import asyncio
import datetime as _dt

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.services.jobs import ACTIVE_STATUSES, DurableJobStore, JobStatus, coerce_status
from app.services.workflow_runtime import contracts as C
from app.services.workflow_runtime import driver as DRV
from app.services.workflow_runtime import store as ST


def _sync_sqlite():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


# ── 竞态 1：过期清扫 vs 心跳 ────────────────────────────────────────────────


def _utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)


@pytest.mark.asyncio
async def test_sweep_stale_loses_to_interleaved_heartbeat():
    """SELECT 后心跳、UPDATE 前判定的交错：围栏使 UPDATE 匹配 0 行。"""
    from app.models.db_model import AnalysisTask

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(AnalysisTask.__table__.create)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async with maker() as session:
        session.add_all([
            AnalysisTask(id=201, creator_id="user-a", status="running",
                         task_type="series_production", parameters={},
                         started_at=_utcnow() - _dt.timedelta(seconds=600),
                         heartbeat_at=_utcnow() - _dt.timedelta(seconds=400)),
            AnalysisTask(id=202, creator_id="user-a", status="running",
                         task_type="series_production", parameters={},
                         started_at=_utcnow() - _dt.timedelta(seconds=600),
                         heartbeat_at=_utcnow() - _dt.timedelta(seconds=400)),
        ])
        await session.commit()

    async with maker() as session:
        # SELECT 阶段：两行都在心跳超时清单里（同一 cutoff）
        stale = await DurableJobStore.find_stale(session, stale_after_s=120)
        assert {j.id for j in stale} == {201, 202}
    # 窗口内：202 号 worker 活了——与 heartbeat_sync 相同语义的条件 UPDATE
    # （ACTIVE 状态谓词 + heartbeat_at=now）在 async 会话上执行
    from sqlalchemy import update as _update

    async with maker() as hb:
        result = await hb.execute(
            _update(AnalysisTask)
            .where(AnalysisTask.id == 202,
                   AnalysisTask.status.in_(
                       [s.value for s in ACTIVE_STATUSES]))
            .values(heartbeat_at=_utcnow()))
        await hb.commit()
        assert result.rowcount == 1

    async with maker() as session:
        # UPDATE 阶段（同一 cutoff 的围栏）：201 被收 stale；202 活着 → 拒绝
        cutoff = _utcnow() - _dt.timedelta(seconds=120)  # 与 find_stale 同口径
        ok_201 = await DurableJobStore.transition(
            session, 201, JobStatus.stale,
            require_heartbeat_before=cutoff,
            progress_message="worker heartbeat lost",
            **DurableJobStore._terminal_fields(_utcnow()),
        )
        ok_202 = await DurableJobStore.transition(
            session, 202, JobStatus.stale,
            require_heartbeat_before=_utcnow() - _dt.timedelta(seconds=120),
            progress_message="worker heartbeat lost",
            **DurableJobStore._terminal_fields(_utcnow()),
        )
        assert ok_201 is True
        assert ok_202 is False, "窗口内心跳复活的 job 绝不能被标 stale"
        rows = {r.id: r for r in (
            await session.execute(select(AnalysisTask))).scalars().all()}
        assert coerce_status(rows[201].status) is JobStatus.stale
        assert coerce_status(rows[202].status) is JobStatus.running
    await engine.dispose()


# ── 竞态 2：节点租约丢失 vs 在飞节点任务 ─────────────────────────────────────


@pytest.mark.asyncio
async def test_node_lease_loss_cancels_inflight_node_task(monkeypatch):
    """续约失败（失权）→ 节点任务必须被取消；不得写成 SUCCEEDED。"""
    factory = _sync_sqlite()
    store = ST.InstanceStore(factory=factory)
    inst = store.create_instance(
        package_id="recipe-x", package_version="1.0.0",
        package_fingerprint="fp" * 16, owner_scope="u:race",
        session_id="s1", node_specs=[
            {"node_id": "data:subject", "optional": False},
        ])
    iid = inst["instance_id"]

    # 节点留在 PENDING：由被测 driver 自己完成 READY→claim（写节点租约）。
    driver = DRV.Driver(store, node_lease_ttl_s=0.3, owner_scope="u:race")

    async def fake_gather_inputs(*args, **kwargs):
        return [], [], {}

    monkeypatch.setattr(driver, "_gather_inputs", fake_gather_inputs)
    monkeypatch.setattr(DRV, "_verify_node", lambda node, ports: {"ok": True})
    monkeypatch.setattr(store, "acquire_run_lease", lambda *a, **k: True)

    cancelled = asyncio.Event()

    async def fake_run_node_claimed(*args, **kwargs):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return None

    async def fake_renew(*args, **kwargs):
        # 续约即失权（heartbeat_node → False 的真实返回路径）
        await asyncio.sleep(0.05)
        return None

    monkeypatch.setattr(driver, "_run_node_claimed", fake_run_node_claimed)
    monkeypatch.setattr(driver, "_renew_node_lease", fake_renew)

    dag = {"nodes": [{"node_id": "data:subject", "kind": "tool", "tool": "noop"}]}
    states: dict[str, str] = {}
    await asyncio.wait_for(
        driver._run_node(iid, dag, "data:subject", states, {}, "s1", "tok-a", None),
        timeout=5.0)

    assert cancelled.is_set(), "租约丢失必须取消在飞节点任务"
    node = store.get_node(iid, "data:subject")
    assert node["state"] == C.NodeState.RUNNING  # 未被本执行体写成功态
    assert node["claimed_by"] == "tok-a"  # 认领保持原样（接管方按到期接管）
    await asyncio.sleep(0)


# ── 竞态 3：孤儿复位 vs 活租约 ───────────────────────────────────────────────


def _backdate(store, iid: str, node_id: str, seconds: float,
              field: str = "lease_expires_at") -> None:
    import sqlalchemy as sa

    from app.models.db_model import WorkflowInstanceNodeRow

    with store._factory() as db:
        db.execute(
            sa.update(WorkflowInstanceNodeRow)
            .where(WorkflowInstanceNodeRow.instance_id == iid,
                   WorkflowInstanceNodeRow.node_id == node_id)
            .values(**{field: _dt.datetime.now(_dt.timezone.utc)
                       .replace(tzinfo=None)
                       - _dt.timedelta(seconds=seconds)})
        )
        db.commit()


def test_orphan_reset_skips_live_lease_nodes():
    """活租约节点绝不进孤儿清单；run 租约被他人活持 → 整实例跳过。"""
    store = ST.InstanceStore(factory=_sync_sqlite())
    inst = store.create_instance(
        package_id="recipe-x", package_version="1.0.0",
        package_fingerprint="fp" * 16, owner_scope="u:race",
        session_id="s1", node_specs=[
            {"node_id": "data:subject", "optional": False},
            {"node_id": "cap:buffer", "optional": False},
        ])
    iid = inst["instance_id"]

    for node_id, token in (("data:subject", "tok-dead"), ("cap:buffer", "tok-live")):
        ready = store.transition_node(
            iid, node_id, C.NodeState.READY,
            expected_from=C.NodeState.PENDING, reason="DEPS_OK", event="driver")
        assert ready.ok
        r = store.transition_node(
            iid, node_id, C.NodeState.RUNNING,
            expected_from=C.NodeState.READY, claim=True, claimed_by=token,
            reason="DISPATCH", event="driver", lease_ttl_s=300.0)
        assert r.ok

    # 两个节点的租约都活着（300s TTL）：接管方（current_token=tok-me）看到的
    # 孤儿清单为空——活 worker 的节点绝不被复位。
    assert store.find_orphan_running_nodes(iid, current_token="tok-me") == []

    # tok-dead 的租约过期 → 只有它进清单；tok-live 的活租约不动。
    _backdate(store, iid, "data:subject", seconds=10.0)
    orphans = store.find_orphan_running_nodes(iid, current_token="tok-me")
    assert orphans == ["data:subject"]

    # run 租约被他人活持 → 整实例跳过（不能跨 driver 抢正在驱动的实例）。
    store.acquire_run_lease(iid, owner_scope="u:race", token="tok-other", ttl_s=300.0)
    assert store.find_orphan_running_nodes(iid, current_token="tok-me") == []
