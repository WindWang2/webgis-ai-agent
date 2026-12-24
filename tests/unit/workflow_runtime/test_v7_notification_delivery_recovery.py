"""通知投递强化（ADR-0359）：WP1 在途租约清扫 + WP3 入队失败自愈。

内存 SQLite（users/projects + 真实表 + 服务层直调）；入队面全替换为
记录器——绝不连真 broker；出站 HTTP 全注入桩。竞态用例按条件更新的
rowcount 语义顺序交错模拟（生产中同一 WHERE 门即并发安全来源）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project
from app.models.workflow_notification_outbound import (
    DELIVERY_DELIVERING,
    DELIVERY_FAILED,
    DELIVERY_PENDING,
    DELIVERY_RETRYING,
    DELIVERY_SUCCESS,
    DELIVERY_SUPERSEDED,
    REASON_LEASE_EXPIRED,
    WorkflowNotificationDelivery,
    WorkflowNotificationSubscription,
)
from app.services.workflow_runtime import notification_delivery as ND

pytestmark = pytest.mark.unit

ORG_A = 2101
ORG_B = 2102
PROJ = "proj-harden"
PROJ2 = "proj-harden2"

_AGO = datetime(2026, 12, 20, 0, 0, 0, tzinfo=dt_timezone.utc).replace(tzinfo=None)
_NOW = datetime(2026, 12, 20, 0, 30, 0, tzinfo=dt_timezone.utc).replace(tzinfo=None)


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="owner", username="owner", email="n@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        User(id="outsider", username="outsider", email="xn@x.io", org_id=ORG_B,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="harden"),
        Project(id=PROJ2, org_id=ORG_B, owner_id="outsider", name="harden2"),
    ])
    s.commit()
    yield s
    s.close()
    engine.dispose()


ENQUEUE_LOG = []


@pytest.fixture(autouse=True)
def _capture_enqueue(monkeypatch):
    """celery 入队面替换为记录器（生产 _enqueue_celery 触 broker）。"""
    ENQUEUE_LOG.clear()
    monkeypatch.setattr(
        ND, "_enqueue_celery",
        lambda did, countdown: ENQUEUE_LOG.append((did, countdown)))
    yield ENQUEUE_LOG
    ENQUEUE_LOG.clear()


def _sub(db, project_id=PROJ):
    row = WorkflowNotificationSubscription(
        id=f"wfns_{project_id}", project_id=project_id, workflow_id=None,
        event_types=[], severities=[], channel="webhook",
        target_url="https://hooks.example.io/wh", secret_digest="ab" * 32,
        enabled=True, handshake_state="verified",
        created_at=_AGO, updated_at=_AGO)
    db.add(row)
    db.flush()
    return row


def _note(db, project_id=PROJ, payload=None):
    # 直构通知行（不经 record_notification——它会触发真实扇出，
    # 污染本文件的入队记录面）。
    from app.models.workflow_notifications import WorkflowNotification
    import uuid as _uuid

    row = WorkflowNotification(
        id=f"wfnt_{_uuid.uuid4().hex[:20]}", project_id=project_id,
        type="budget_threshold_exceeded",
        payload_json=payload or {"budget_id": "b1"},
        created_at=_AGO)
    db.add(row)
    db.commit()
    return row


_DELIVERY_SEQ = iter(range(1, 10_000))


def _delivery(db, sub, note, **over):
    seq = next(_DELIVERY_SEQ)
    params = dict(
        id=over.pop("id", f"wfnd_{seq:04d}"),
        subscription_id=sub.id, notification_id=note.id, project_id=PROJ,
        chain_seq=seq, attempt_count=0, self_heal_count=0,
        status=DELIVERY_PENDING, created_at=_AGO, updated_at=_AGO,
    )
    params.update(over)
    row = WorkflowNotificationDelivery(**params)
    db.add(row)
    db.flush()
    return row


def _stale(**over):
    over.setdefault("updated_at", _NOW - timedelta(seconds=ND.STUCK_DELIVERING_S * 2))
    over.setdefault("status", DELIVERY_DELIVERING)
    over.setdefault("attempt_count", 1)
    return over


def _post(status=200, text="ok"):
    return lambda *a, **k: (status, text)


# ── WP1：在途租约清扫（≥10）───────────────────────────────────────────

def test_sweep_takes_over_stale_delivering_and_requeues(db):
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, **_stale())
    taken = ND.sweep_stuck_deliveries(db, now=_NOW)
    assert taken == [row.id]
    db.refresh(row)
    assert row.status == DELIVERY_RETRYING
    assert row.last_reason_code == REASON_LEASE_EXPIRED
    assert row.next_attempt_at == _NOW
    assert ENQUEUE_LOG == [(row.id, 0)]  # 既有链立即再投


def test_sweep_skips_fresh_delivering(db):
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, status=DELIVERY_DELIVERING,
                    attempt_count=1, updated_at=_NOW - timedelta(seconds=5))
    taken = ND.sweep_stuck_deliveries(db, now=_NOW)
    assert taken == []
    db.refresh(row)
    assert row.status == DELIVERY_DELIVERING
    assert ENQUEUE_LOG == []


def test_sweep_zero_coverage_when_writeback_landed_first(db):
    """竞态 A：真实回写先落（success）→ 清扫 WHERE 不命中，零覆盖。"""
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, **_stale())
    assert ND._writeback(db, row.id, row.attempt_count, status=DELIVERY_SUCCESS,
                         last_reason_code="ok", next_attempt_at=None)
    taken = ND.sweep_stuck_deliveries(db, now=_NOW)
    assert taken == []
    db.refresh(row)
    assert row.status == DELIVERY_SUCCESS
    assert row.last_reason_code == "ok"


def test_sweep_transition_blocks_late_writeback(db):
    """竞态 B：清扫先转移 → 迟到回写不落（写手只在在途时落结果），
    行保留清扫转移态，由重投链给出真实结果。"""
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, **_stale())
    assert ND.sweep_stuck_deliveries(db, now=_NOW) == [row.id]
    landed = ND._writeback(db, row.id, row.attempt_count, status=DELIVERY_FAILED,
                           last_reason_code="http_error")
    assert landed is False
    db.refresh(row)
    assert row.status == DELIVERY_RETRYING
    assert row.last_reason_code == REASON_LEASE_EXPIRED


def test_swept_crashed_last_attempt_gets_exactly_one_more_send(db):
    """崩溃于末次尝试（attempt_count=5）→ 清扫接管 → 恰再投一次：
    失败即 failed 终态（既有 MAX_ATTEMPTS 封顶语义保持）。"""
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, **_stale(attempt_count=ND.MAX_ATTEMPTS))
    assert ND.sweep_stuck_deliveries(db, now=_NOW) == [row.id]
    outcome = ND.deliver_one(db, row.id, http_post=_post(500, "boom"))
    db.commit()
    db.refresh(row)
    assert row.status == DELIVERY_FAILED
    assert row.attempt_count == ND.MAX_ATTEMPTS + 1
    assert outcome["result"] == "failed"


def test_swept_row_success_on_recovery_send(db):
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, **_stale())
    ND.sweep_stuck_deliveries(db, now=_NOW)
    outcome = ND.deliver_one(db, row.id, http_post=_post(200))
    db.commit()
    db.refresh(row)
    assert outcome["result"] == "success"
    assert row.status == DELIVERY_SUCCESS
    assert row.attempt_count == 2  # 崩溃尝试 1 + 恢复尝试 1


def test_sweep_preserves_existing_result_fields(db):
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, **_stale(
        last_http_status=502, last_error="prior evidence"))
    ND.sweep_stuck_deliveries(db, now=_NOW)
    db.refresh(row)
    # 「结果未知」：清扫只转移状态，不改写既有结果字段。
    assert row.last_http_status == 502
    assert row.last_error == "prior evidence"


def test_sweep_is_idempotent(db):
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, **_stale())
    assert ND.sweep_stuck_deliveries(db, now=_NOW) == [row.id]
    assert ND.sweep_stuck_deliveries(db, now=_NOW + timedelta(seconds=600)) == []
    db.refresh(row)
    assert row.status == DELIVERY_RETRYING
    assert ENQUEUE_LOG == [(row.id, 0)]


def test_sweep_double_copy_single_takeover(db):
    """两清扫副本并发（同 WHERE 门）：仅先到副本接管，后到 0 行命中。"""
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, **_stale())
    first = ND.sweep_stuck_deliveries(db, now=_NOW)
    second = ND.sweep_stuck_deliveries(db, now=_NOW)
    assert first == [row.id] and second == []
    assert ENQUEUE_LOG == [(row.id, 0)]


def test_sweep_respects_limit_batch(db):
    sub = _sub(db)
    note = _note(db)
    _delivery(db, sub, note, id="wfnd_a", **_stale())
    _delivery(db, sub, note, id="wfnd_b", **_stale())
    r3 = _delivery(db, sub, note, id="wfnd_c", **_stale())
    taken = ND.sweep_stuck_deliveries(db, now=_NOW, limit=2)
    assert len(taken) == 2
    db.refresh(r3)
    assert r3.status == DELIVERY_DELIVERING


def test_sweep_ignores_non_delivering_rows(db):
    sub = _sub(db)
    note = _note(db)
    _delivery(db, sub, note, id="wfnd_p", status=DELIVERY_PENDING,
              updated_at=_AGO)
    _delivery(db, sub, note, id="wfnd_f", status=DELIVERY_FAILED,
              updated_at=_AGO)
    _delivery(db, sub, note, id="wfnd_s", status=DELIVERY_SUCCESS,
              updated_at=_AGO)
    _delivery(db, sub, note, id="wfnd_x", status=DELIVERY_SUPERSEDED,
              updated_at=_AGO)
    assert ND.sweep_stuck_deliveries(db, now=_NOW) == []
    assert ENQUEUE_LOG == []


def test_deliver_writeback_conditional_on_delivering_state(db):
    """回写不变量：发送途中行被外部取代（superseded）→ 结果不落，
    row 保持取代终态；outcome 如实披露 result_landed=False。"""
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note)
    from sqlalchemy import update as sql_update

    def _flip_and_post(*a, **k):
        db.execute(
            sql_update(WorkflowNotificationDelivery)
            .where(WorkflowNotificationDelivery.id == row.id)
            .values(status=DELIVERY_SUPERSEDED, last_reason_code="superseded",
                    updated_at=datetime.now(dt_timezone.utc)))
        return 200, "ok"

    outcome = ND.deliver_one(db, row.id, http_post=_flip_and_post)
    db.commit()
    db.refresh(row)
    assert outcome["result"] == "success"
    assert outcome["result_landed"] is False
    assert row.status == DELIVERY_SUPERSEDED


def test_deliver_success_writeback_lands_normally(db):
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note)
    outcome = ND.deliver_one(db, row.id, http_post=_post(200))
    db.commit()
    db.refresh(row)
    assert outcome["result_landed"] is True
    assert row.status == DELIVERY_SUCCESS


def test_claim_is_durably_visible_mid_send_to_second_connection():
    """P1 清偿钉扎（独立 review）：认领即提交——发送途中，另一独立
    连接必须能看到 delivering 租约（修复前认领随事务未提交，崩溃即
    回滚，租约是幻影）。同一文件库两引擎 = 真·两连接隔离（StaticPool
    的单连接内存库做不到跨连接可见性）。"""
    import os
    import tempfile

    from sqlalchemy import create_engine as ce
    from sqlalchemy.orm import sessionmaker as sm

    fd, dbpath = tempfile.mkstemp(suffix=".db", prefix="wf-lease-")
    os.close(fd)
    uri = f"sqlite:///{dbpath}"
    eng1 = ce(uri)
    eng2 = ce(uri)
    Base.metadata.create_all(eng1)
    S1 = sm(bind=eng1)
    S2 = sm(bind=eng2)
    s1 = S1()
    s2 = S2()
    try:
        s1.add_all([
            User(id="owner", username="owner", email="n@x.io", org_id=ORG_A,
                 role="admin", is_active=True),
            Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="lease"),
        ])
        s1.commit()
        sub = _sub(s1)
        note = _note(s1)
        row = _delivery(s1, sub, note)
        s1.commit()

        observed: list = []

        def _observe_then_post(*a, **k):
            other = s2.query(WorkflowNotificationDelivery).filter_by(
                id=row.id).one()
            observed.append((other.status, other.attempt_count))
            return 200, "ok"

        outcome = ND.deliver_one(s1, row.id, http_post=_observe_then_post)
        s1.commit()
        assert outcome["result"] == "success"
        # 发送途中（deliver_one 内部）另一连接已见持久租约：
        assert observed == [(DELIVERY_DELIVERING, 1)]
        other = s2.query(WorkflowNotificationDelivery).filter_by(
            id=row.id).one()
        assert other.status == DELIVERY_SUCCESS  # 回写提交后对第二连接可见
    finally:
        s1.close()
        s2.close()
        eng1.dispose()
        eng2.dispose()
        os.remove(dbpath)


# ── WP3：入队失败自愈（≥8）────────────────────────────────────────────

def _aged_pending(db, sub, note, **over):
    over.setdefault("status", DELIVERY_PENDING)
    over.setdefault("attempt_count", 0)
    over.setdefault("created_at", _NOW - timedelta(seconds=ND.SELF_HEAL_WAIT_S * 2))
    return _delivery(db, sub, note, **over)


def test_selfheal_requeues_unattempted_aged_pending(db):
    sub = _sub(db)
    note = _note(db)
    row = _aged_pending(db, sub, note)
    healed = ND.requeue_unattempted_deliveries(db, now=_NOW)
    assert healed == [row.id]
    db.refresh(row)
    assert row.self_heal_count == 1  # 预算先扣
    assert ENQUEUE_LOG == [(row.id, 0)]


def test_selfheal_skips_fresh_pending(db):
    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, status=DELIVERY_PENDING,
                    created_at=_NOW - timedelta(seconds=5))
    assert ND.requeue_unattempted_deliveries(db, now=_NOW) == []
    db.refresh(row)
    assert row.self_heal_count == 0


def test_selfheal_skips_attempted_and_retrying_rows(db):
    sub = _sub(db)
    note = _note(db)
    _aged_pending(db, sub, note, id="wfnd_att", attempt_count=1)
    _delivery(db, sub, note, id="wfnd_r", status=DELIVERY_RETRYING,
              attempt_count=2,
              created_at=_NOW - timedelta(seconds=ND.SELF_HEAL_WAIT_S * 2))
    assert ND.requeue_unattempted_deliveries(db, now=_NOW) == []


def test_selfheal_budget_cap_three_then_manual_only(db):
    sub = _sub(db)
    note = _note(db)
    row = _aged_pending(db, sub, note)
    for _ in range(ND.SELF_HEAL_MAX_PER_ROW):
        assert ND.requeue_unattempted_deliveries(db, now=_NOW) == [row.id]
    db.refresh(row)
    assert row.self_heal_count == ND.SELF_HEAL_MAX_PER_ROW
    # 预算耗尽：不再自愈（转手动重投——既有兜底不变）。
    assert ND.requeue_unattempted_deliveries(db, now=_NOW) == []
    assert len(ENQUEUE_LOG) == ND.SELF_HEAL_MAX_PER_ROW


def test_selfheal_budget_consumed_even_when_enqueue_raises(db):
    sub = _sub(db)
    note = _note(db)
    row = _aged_pending(db, sub, note)

    def _broken_enqueue(did, countdown):
        raise RuntimeError("broker down")

    h1 = ND.requeue_unattempted_deliveries(db, now=_NOW, enqueue=_broken_enqueue)
    assert h1 == [row.id]
    db.refresh(row)
    assert row.self_heal_count == 1  # 入队再失败也计入（诚实预算）
    h2 = ND.requeue_unattempted_deliveries(db, now=_NOW, enqueue=_broken_enqueue)
    assert h2 == [row.id]
    db.refresh(row)
    assert row.self_heal_count == 2


def test_selfheal_claimed_row_leaves_target_set(db):
    """并发门：自愈补队后任务体认领（attempt≥1）→ 后续扫描不再取。"""
    sub = _sub(db)
    note = _note(db)
    row = _aged_pending(db, sub, note)
    assert ND.requeue_unattempted_deliveries(db, now=_NOW) == [row.id]
    row.status = DELIVERY_DELIVERING
    row.attempt_count = 1
    db.commit()
    assert ND.requeue_unattempted_deliveries(db, now=_NOW) == []
    db.refresh(row)
    assert row.self_heal_count == 1


def test_selfheal_respects_limit_batch(db):
    sub = _sub(db)
    note = _note(db)
    _aged_pending(db, sub, note, id="wfnd_h1")
    _aged_pending(db, sub, note, id="wfnd_h2")
    _aged_pending(db, sub, note, id="wfnd_h3")
    healed = ND.requeue_unattempted_deliveries(db, now=_NOW, limit=2)
    assert len(healed) == 2


def test_selfheal_ignores_terminal_zero_attempt_rows(db):
    sub = _sub(db)
    note = _note(db)
    _delivery(db, sub, note, id="wfnd_f", status=DELIVERY_FAILED,
              created_at=_AGO)
    _delivery(db, sub, note, id="wfnd_s", status=DELIVERY_SUCCESS,
              created_at=_AGO)
    _delivery(db, sub, note, id="wfnd_x", status=DELIVERY_SUPERSEDED,
              created_at=_AGO)
    assert ND.requeue_unattempted_deliveries(db, now=_NOW) == []


def test_selfheal_end_to_end_delivery_without_human_action(db):
    """残余 3 端到端：fanout 入队失败（行在账无任务）→ 自愈扫描一次
    补队 → 投递成功。零人工介入，尝试次数 = 1。"""
    sub = _sub(db)
    note = _note(db)

    def _broken_enqueue(did, countdown):
        raise RuntimeError("broker down at fanout")

    row = WorkflowNotificationDelivery(
        id="wfnd_orphan", subscription_id=sub.id, notification_id=note.id,
        project_id=PROJ, chain_seq=0, attempt_count=0, self_heal_count=0,
        status=DELIVERY_PENDING, created_at=_NOW - timedelta(seconds=120),
        updated_at=_NOW - timedelta(seconds=120))
    db.add(row)
    db.commit()
    # 首发入队失败（fanout 旁路吞异常的真实形态）。
    with pytest.raises(RuntimeError):
        _broken_enqueue(row.id, ND.FIRST_ATTEMPT_COUNTDOWN_S)
    healed = ND.requeue_unattempted_deliveries(db, now=_NOW + timedelta(seconds=120))
    assert healed == [row.id]
    captured = list(ENQUEUE_LOG)
    assert captured == [(row.id, 0)]
    # 任务体执行（桩 2xx）→ 成功落账。
    outcome = ND.deliver_one(db, row.id, http_post=_post(200))
    db.commit()
    db.refresh(row)
    assert outcome["result"] == "success"
    assert row.status == DELIVERY_SUCCESS
    assert row.attempt_count == 1  # 尝试次数恰 1（自愈补的首发）


def test_sweep_task_body_commits_and_fails_open(db, monkeypatch):
    """任务体：清扫 + 自愈统一入口；子面失败 fail-open 不 raise。"""
    calls = {"commit": 0}

    class _FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def commit(self):
            calls["commit"] += 1

        def rollback(self):
            pass

    sub = _sub(db)
    note = _note(db)
    row = _delivery(db, sub, note, **_stale())
    monkeypatch.setattr(
        "app.core.database.SessionLocal", lambda: _FakeSession())
    monkeypatch.setattr(
        ND, "sweep_stuck_deliveries",
        lambda s, **k: [row.id])
    result = ND.workflow_notification_delivery_sweep.run()
    assert result == {"swept": [row.id], "healed": [], "healed_retry": []}
    assert calls["commit"] == 1

    def _boom(s, **k):
        raise RuntimeError("sweep broke")

    monkeypatch.setattr(ND, "sweep_stuck_deliveries", _boom)
    monkeypatch.setattr(
        ND, "requeue_unattempted_deliveries",
        lambda s, **k: ["wfnd_x"])
    result = ND.workflow_notification_delivery_sweep.run()
    assert result == {"swept": [], "healed": ["wfnd_x"], "healed_retry": []}  # fail-open
