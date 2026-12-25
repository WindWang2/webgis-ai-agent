"""R4 全仓审查修复回归（package D：workflow runtime / schedules）。

覆盖 ``docs/reviews/FULL_PROJECT_REVIEW_2026-12-22.md``：
- F171（P2）项目聊天成本双计：``project_chat_cost_totals`` 单一事实源；
- F41（P3→P2）模板订阅升级不复核上游当前可见域（workflow / atlas 两域
  + ``fire_version_available`` 自动升级通路）；
- F184（P3）调度崩溃恢复重试在 durable 认领前 ``finish_job``（任务被 ack
  却永久 queued）；
- F185（P3）run-now 同秒并发：同 slot 台账唯一键冲突是 typed
  ``already_triggered`` 结果，且绝不二次触发。

内存 SQLite（真实表 + 服务层直调）；durable 重试用例走文件库（sync +
aiosqlite 双引擎共享—— ``start_retry`` 是 AsyncSession 接口）。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import AnalysisTask, ChatTurnRuntime, User
from app.models.project import (
    Project,
    Workflow,
    WorkflowSchedule,
    WorkflowScheduleRun,
)
from app.services.jobs.lifecycle import JobStatus
from app.services.workflow_runtime import budgets as B
from app.services.workflow_runtime import schedules as SCHED
from app.services.workflow_runtime import schedule_jobs as SJ

pytestmark = pytest.mark.unit

ORG_A = 880
PROJ = "proj-r4d"
SESSION = "sess-r4d-1"


def _dt(*args: int) -> datetime:
    """naive UTC 测试时刻（显式 UTC 构造后剥 tz）。"""
    return datetime(*args, tzinfo=dt_timezone.utc).replace(tzinfo=None)


@pytest.fixture
def factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.fixture
def db(factory):
    session = factory()
    session.add_all([
        User(id="owner", username="owner", email="o-r4@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        Project(id=PROJ, org_id=ORG_A, owner_id="owner", name="r4d"),
    ])
    session.commit()
    try:
        yield session
    finally:
        session.close()


# ── F171：项目聊天成本单一事实源 ────────────────────────────────────────


def _turn(db, turn_id: str, cost: int, *, source: str = "provider") -> None:
    db.add(ChatTurnRuntime(
        session_id=SESSION, turn_id=turn_id, cost_total=cost,
        cost_source=source, status="applied"))
    db.commit()


def _record(db, turn_id: str, call_seq: int, cost: int, **kw) -> None:
    from app.models.db_model import ChatUsageRecord

    db.add(ChatUsageRecord(session_id=SESSION, turn_id=turn_id, call_seq=call_seq,
                           kind="assistant", cost_total=cost, **kw))
    db.commit()


def _bridge(db) -> None:
    from app.models.db_model import SessionSourcePolicyRow

    db.add(SessionSourcePolicyRow(session_id=SESSION, project_id=PROJ))
    db.commit()


def test_f171_chat_cost_single_source_of_truth(db):
    """实测口径：真实 110（有明细的 turn 100 + 无明细存量 turn 10）此前被
    报成 210（usage_rows=4）—— turn 汇总与其逐笔明细相加即双计。"""
    _bridge(db)
    _turn(db, "turn-a", 100)
    _record(db, "turn-a", 0, 60)
    _record(db, "turn-a", 1, 40)
    _turn(db, "turn-legacy", 10)  # 逐笔明细上线前的存量行：无 usage record

    totals = B.project_chat_cost_totals(db, PROJ)

    assert totals["cost_total_micro_usd"] == 110
    # 计入成本的台账行：turn-a 的 2 条明细 + turn-legacy 的 1 行汇总 = 3
    #（不再是 turn 行与明细行一起数出的 4）。
    assert totals["usage_rows"] == 3
    assert totals["cost_source"] == "provider"
    assert totals["sessions_counted"] == 1


def test_f171_detail_sum_equals_turn_aggregate_not_doubled(db):
    """一致写入的 turn（汇总 = Σ明细）此前恒被报成 2 倍。"""
    _bridge(db)
    _turn(db, "turn-a", 110)
    for seq, cost in enumerate((50, 30, 30)):
        _record(db, "turn-a", seq, cost)

    totals = B.project_chat_cost_totals(db, PROJ)

    assert totals["cost_total_micro_usd"] == 110
    assert totals["usage_rows"] == 3


def test_f171_legacy_turn_without_usage_records_still_counted(db):
    _bridge(db)
    _turn(db, "turn-legacy", 15_000_000)

    totals = B.project_chat_cost_totals(db, PROJ)

    assert totals["cost_total_micro_usd"] == 15_000_000
    assert totals["usage_rows"] == 1


def test_f171_out_of_band_rows_counted_once(db):
    """带外 ``oob:`` 行无 turn 面 —— 照常计入，且只计一次。"""
    from app.services.chat.model_runtime.usage_ledger import out_of_band_turn_id

    _bridge(db)
    _turn(db, "turn-a", 70)
    _record(db, "turn-a", 0, 70)
    _record(db, out_of_band_turn_id("title_gen", "evt-1", SESSION), 0, 5,
            cost_from_provider=False)

    totals = B.project_chat_cost_totals(db, PROJ)

    assert totals["cost_total_micro_usd"] == 75
    assert totals["usage_rows"] == 2


def test_f171_orphan_detail_rows_without_turn_row_counted(db):
    """有逐笔明细但 turn 汇总行缺席（孤儿行）：明细是唯一事实源，计入。"""
    _bridge(db)
    _record(db, "turn-orphan", 0, 33)

    totals = B.project_chat_cost_totals(db, PROJ)

    assert totals["cost_total_micro_usd"] == 33
    assert totals["usage_rows"] == 1
    assert totals["sessions_counted"] == 0  # 无 turn 面——会话计数诚实为 0


def test_f171_response_shape_unchanged(db):
    """响应键面向后兼容：四个键恒在，类型不变。"""
    _bridge(db)
    _turn(db, "turn-a", 1)
    totals = B.project_chat_cost_totals(db, PROJ)
    empty = B.project_chat_cost_totals(db, "proj-none")
    assert set(totals) == {"cost_total_micro_usd", "cost_source",
                           "sessions_counted", "usage_rows"}
    assert set(empty) == set(totals)
    assert empty == {"cost_total_micro_usd": 0, "cost_source": "unknown",
                     "sessions_counted": 0, "usage_rows": 0}


def test_f171_mixed_cost_source_closure_preserved(db):
    _bridge(db)
    _turn(db, "turn-a", 60, source="provider")
    _record(db, "turn-a", 0, 60)
    _turn(db, "turn-b", 40, source="estimated")
    _record(db, "turn-b", 0, 40)

    totals = B.project_chat_cost_totals(db, PROJ)

    assert totals["cost_total_micro_usd"] == 100
    assert totals["cost_source"] == "mixed"


def test_f171_budget_evaluation_uses_single_sourced_chat_cost(db):
    """chat_sessions / all 口径预算评估消费同一事实源（事件金额不再翻倍）。"""
    from app.models.workflow_budget import WorkflowBudgetEvent

    _bridge(db)
    _turn(db, "turn-a", 6_000_000)
    _record(db, "turn-a", 0, 6_000_000)
    db.add(Workflow(id="wf-1", project_id=PROJ, name="流", version=1,
                    graph_spec={"steps": []}))
    db.commit()
    B.create_budget(db, project_id=PROJ, scope="project",
                    threshold_micro_usd=10_000_000,
                    usage_scope="chat_sessions",
                    user_id="owner", org_id=ORG_A)
    # 真实 6M < 10M 阈值：双计口径（12M）会误触发事件。
    events = B.evaluate_usage_budgets(db, project_id=PROJ, user_id="owner", org_id=ORG_A)
    assert events == []
    assert db.query(WorkflowBudgetEvent).count() == 0


async def test_f171_token_totals_not_summed_from_both_tables(tmp_path):
    """token 合计的同一纪律核查：``project_usage_summary`` 只取 turn 汇总 +
    带外 ``oob:`` 行；挂在 turn 上的逐笔明细不重复计入（成本同理）。"""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.models.db_model import ChatUsageRecord, SessionSourcePolicyRow
    from app.services.chat.model_runtime.usage_ledger import project_usage_summary

    db_path = tmp_path / "r4d-tokens.db"
    sync_engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(sync_engine)
    created = _dt(2026, 12, 22, 12, 0)
    parts = ("input", "output", "cacheRead", "cacheWrite")
    with sessionmaker(bind=sync_engine)() as s:
        s.add(SessionSourcePolicyRow(session_id=SESSION, project_id=PROJ))
        s.add(ChatTurnRuntime(
            session_id=SESSION, turn_id="turn-a", status="applied",
            tokens_input=60, tokens_output=50, tokens_total=110,
            cost_total=110, cost_source="provider", created_at=created))
        for seq, (cost, tokens) in enumerate(((50, 60), (30, 30), (30, 20))):
            s.add(ChatUsageRecord(
                session_id=SESSION, turn_id="turn-a", call_seq=seq, kind="assistant",
                usage_json={**dict.fromkeys(parts, 0), "input": tokens},
                cost_total=cost, cost_from_provider=True, created_at=created))
        s.add(ChatUsageRecord(
            session_id=SESSION, turn_id="oob:title_gen:abc", call_seq=0, kind="assistant",
            usage_json={**dict.fromkeys(parts, 0), "input": 7, "output": 3},
            cost_total=5, cost_from_provider=True, created_at=created))
        s.commit()

    aengine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}", connect_args={"check_same_thread": False})
    try:
        async with async_sessionmaker(bind=aengine)() as adb:
            summary = await project_usage_summary(adb, PROJ, window_days=3650)
    finally:
        await aengine.dispose()

    assert summary["totals"]["total"] == 120       # turn 110 + 带外 10
    assert summary["cost_total_micro_usd"] == 115  # turn 110 + 带外 5


# ── F41：模板订阅升级复核上游当前可见域 ─────────────────────────────────

ORG_B = 881
SRC = "proj-r4d-src"
DST = "proj-r4d-dst"

_GRAPH_V1 = {"steps": [{"step_id": "s1", "tool_name": "t", "args_template": {"path": "a"},
                        "input_bindings": {}, "dependencies": [], "output_names": ["o"],
                        "capability": None, "description": ""}], "metadata": {}}
_SCHEMA_V1 = {"type": "object", "properties": {"d": {"type": "integer"}},
              "required": []}
_SCHEMA_V2 = {"type": "object",
              "properties": {"d": {"type": "integer"}, "e": {"type": "string"}},
              "required": []}

_NOT_VISIBLE = "TEMPLATE_UPSTREAM_NOT_VISIBLE"


@pytest.fixture
def sub_db(factory):
    """两项目分属 ORG_A / ORG_B；DST 在 ORG_A（与 SRC 同 org → org 域可见）。"""
    session = factory()
    session.add_all([
        User(id="owner", username="owner", email="o-r4@x.io", org_id=ORG_A,
             role="admin", is_active=True),
        User(id="other", username="other", email="x-r4@x.io", org_id=ORG_B,
             role="admin", is_active=True),
        Project(id=SRC, org_id=ORG_A, owner_id="owner", name="src"),
        Project(id=DST, org_id=ORG_A, owner_id="owner", name="dst"),
    ])
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _notifications(db, project_id=DST) -> list:
    from app.models.workflow_notifications import WorkflowNotification

    db.expire_all()
    return list(db.query(WorkflowNotification).filter_by(project_id=project_id))


def _wf_subscribe(db, *, auto_upgrade: bool) -> tuple:
    """SRC 的 org 域模板 → DST 订阅（订阅时刻可见性判定通过的合法订阅）。"""
    from app.models.workflow_governance import TemplateSubscription
    from app.services.workflow_runtime import template_sharing as TS
    from app.services.workflow_runtime import template_subscriptions as SUB
    from app.services.workflow_runtime.templates import WORKFLOW_TEMPLATE_SENTINEL

    db.add(Workflow(id="tpl-src", project_id=SRC, name="模板·r4", version=1,
                    graph_spec=dict(_GRAPH_V1), inputs_schema=dict(_SCHEMA_V1),
                    created_from_session=WORKFLOW_TEMPLATE_SENTINEL))
    db.commit()
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility="org", user_id="owner")
    copy = TS.subscribe_workflow_template(
        db, template_id="tpl-src", target_project_id=DST, user_id="owner", org_id=ORG_A)
    sub = db.query(TemplateSubscription).filter_by(subscriber_template_id=copy.id).one()
    if auto_upgrade:
        sub = SUB.update_subscription(
            db, sub.id, tracking="latest", auto_upgrade=True,
            user_id="owner", org_id=ORG_A)
    return copy, sub


def _wf_upstream_v2(db, visibility: str) -> None:
    """上游出新版 v2 并以给定可见域（重新）发布。"""
    from app.services.workflow_runtime import template_sharing as TS

    src = db.get(Workflow, "tpl-src")
    src.version = 2
    src.inputs_schema = dict(_SCHEMA_V2)
    db.commit()
    TS.publish_workflow_template(db, SRC, "tpl-src", visibility=visibility, user_id="owner")


def _wf_copy_state(db, copy_id: str) -> dict:
    import copy as _copy

    db.expire_all()
    row = db.get(Workflow, copy_id)
    return {"graph_spec": _copy.deepcopy(row.graph_spec),
            "inputs_schema": _copy.deepcopy(row.inputs_schema), "version": row.version}


def test_f41_workflow_visible_upstream_manual_upgrade_as_before(sub_db):
    """对照：上游仍对订阅方可见（同 org）→ 手动升级照旧。"""
    from app.services.workflow_runtime import template_subscriptions as SUB

    copy, sub = _wf_subscribe(sub_db, auto_upgrade=False)
    _wf_upstream_v2(sub_db, visibility="org")

    result = SUB.upgrade_subscription(sub_db, sub.id, user_id="owner", org_id=ORG_A)

    assert result["status"] == "upgraded"
    assert result["version"] == 2
    assert "e" in sub_db.get(Workflow, copy.id).inputs_schema["properties"]


def test_f41_workflow_narrowed_upstream_manual_upgrade_rejected(sub_db):
    """订阅建立后上游把可见域从 org 收窄到 project → 订阅方不再可见：
    手动升级 typed 拒绝（不复制内容），副本与 last_seen_version 原样。"""
    from app.services.workflow_runtime import template_subscriptions as SUB
    from app.services.workflow_runtime.templates import TemplateError

    copy, sub = _wf_subscribe(sub_db, auto_upgrade=False)
    before = _wf_copy_state(sub_db, copy.id)
    _wf_upstream_v2(sub_db, visibility="project")
    seen_before = sub.last_seen_version

    with pytest.raises(TemplateError) as ei:
        SUB.upgrade_subscription(sub_db, sub.id, user_id="owner", org_id=ORG_A)

    assert ei.value.code == _NOT_VISIBLE
    assert _wf_copy_state(sub_db, copy.id) == before
    assert sub.last_seen_version == seen_before


def test_f41_workflow_subscriber_moved_org_manual_upgrade_rejected(sub_db):
    """上游可见域不变，订阅方项目换到别的 org → 同样不再可见。"""
    from app.services.workflow_runtime import template_subscriptions as SUB
    from app.services.workflow_runtime.templates import TemplateError

    copy, sub = _wf_subscribe(sub_db, auto_upgrade=False)
    before = _wf_copy_state(sub_db, copy.id)
    src = sub_db.get(Workflow, "tpl-src")
    src.version = 2
    src.inputs_schema = dict(_SCHEMA_V2)
    sub_db.get(Project, DST).org_id = ORG_B
    sub_db.commit()

    with pytest.raises(TemplateError) as ei:
        SUB.upgrade_subscription(sub_db, sub.id, user_id="owner", org_id=ORG_B)

    assert ei.value.code == _NOT_VISIBLE
    assert _wf_copy_state(sub_db, copy.id) == before


def test_f41_workflow_narrowed_upstream_auto_upgrade_and_event_suppressed(sub_db):
    """自动升级通路（fire_version_available）：上游不可见 → 不复制内容，
    也不推送新版元数据；last_seen_version 不推进，可见性恢复后可补收。"""
    copy, sub = _wf_subscribe(sub_db, auto_upgrade=True)
    before = _wf_copy_state(sub_db, copy.id)
    seen_before = sub.last_seen_version

    _wf_upstream_v2(sub_db, visibility="project")

    assert _notifications(sub_db) == []
    assert _wf_copy_state(sub_db, copy.id) == before
    assert sub.last_seen_version == seen_before


def test_f41_workflow_visible_upstream_auto_upgrade_as_before(sub_db):
    """对照：可见上游的自动升级照旧生成升级草稿。"""
    copy, _sub = _wf_subscribe(sub_db, auto_upgrade=True)

    _wf_upstream_v2(sub_db, visibility="org")

    note = dict(_notifications(sub_db)[0].payload_json or {})["auto_upgrade"]
    assert note == {"status": "created", "version": 2}
    assert "e" in sub_db.get(Workflow, copy.id).inputs_schema["properties"]


# ── F41：atlas 域 ──────────────────────────────────────────────────────

_PARAM_SCHEMA = {"type": "object", "properties": {"d": {"type": "integer"}},
                 "required": []}


def _atlas_row(**kw):
    from app.models.atlas_template import AtlasTemplate

    base = dict(name="图集·r4", policy={"driver": "category"},
                param_schema=dict(_PARAM_SCHEMA), status="published",
                project_id=SRC, org_id=ORG_A, created_by="owner")
    base.update(kw)
    return AtlasTemplate(**base)


def _atlas_subscribe(db, *, auto_upgrade: bool) -> tuple:
    """上游族 at-up（v2 最新已发布、org 域）+ DST 内私有副本族 + 订阅行。"""
    from app.models.atlas_template import AtlasTemplate
    from app.models.workflow_governance import TemplateSubscription

    db.add_all([
        _atlas_row(id="at-up-v1", lineage_id="at-up", version=1, is_latest=False),
        _atlas_row(id="at-up-v2", lineage_id="at-up", version=2, is_latest=True,
                   visibility="org"),
        AtlasTemplate(id="at-copy-v1", name="图集·r4", policy={"driver": "category"},
                      param_schema=dict(_PARAM_SCHEMA), created_by="owner",
                      lineage_id="at-copy-v1", version=1, is_latest=True,
                      visibility="private", status="draft", project_id=DST,
                      change_note="subscribed:at-up-v1:v1"),
        TemplateSubscription(
            id="wfsub_r4d_atlas", domain="atlas", source_template_id="at-up-v1",
            source_lineage_id="at-up", subscriber_project_id=DST,
            subscriber_template_id="at-copy-v1", tracking="latest",
            auto_upgrade=auto_upgrade, last_seen_version=1, created_by="owner"),
    ])
    db.commit()
    return (db.get(AtlasTemplate, "at-copy-v1"),
            db.get(TemplateSubscription, "wfsub_r4d_atlas"))


def _atlas_upstream_v3(db, visibility: str) -> None:
    """上游族追加最新已发布版本 v3（继承给定可见域）。"""
    from app.models.atlas_template import AtlasTemplate

    db.get(AtlasTemplate, "at-up-v2").is_latest = False
    db.add(_atlas_row(id="at-up-v3", lineage_id="at-up", version=3, is_latest=True,
                      visibility=visibility))
    db.commit()


def _atlas_copy_versions(db, lineage_id="at-copy-v1") -> list:
    from app.models.atlas_template import AtlasTemplate

    db.expire_all()
    rows = db.execute(
        select(AtlasTemplate).where(AtlasTemplate.lineage_id == lineage_id)
        .order_by(AtlasTemplate.version.asc())).scalars().all()
    return [int(r.version or 0) for r in rows]


def test_f41_atlas_visible_upstream_manual_upgrade_as_before(sub_db):
    from app.services.workflow_runtime import template_subscriptions as SUB

    _copy, sub = _atlas_subscribe(sub_db, auto_upgrade=False)

    result = SUB.upgrade_subscription(sub_db, sub.id, user_id="owner", org_id=ORG_A)

    assert result["status"] == "upgraded"
    assert result["version"] == 2
    assert _atlas_copy_versions(sub_db) == [1, 2]
    assert result["copy_id"] != "at-copy-v1"


def test_f41_atlas_narrowed_upstream_manual_upgrade_rejected(sub_db):
    """族内最新已发布版本的可见域被收窄到 project → 订阅方不再可见。"""
    from app.models.atlas_template import AtlasTemplate
    from app.services.workflow_runtime import template_subscriptions as SUB
    from app.services.workflow_runtime.templates import TemplateError

    _copy, sub = _atlas_subscribe(sub_db, auto_upgrade=False)
    sub_db.get(AtlasTemplate, "at-up-v2").visibility = "project"
    sub_db.commit()

    with pytest.raises(TemplateError) as ei:
        SUB.upgrade_subscription(sub_db, sub.id, user_id="owner", org_id=ORG_A)

    assert ei.value.code == _NOT_VISIBLE
    assert _atlas_copy_versions(sub_db) == [1]  # 副本族未追加版本行


def test_f41_atlas_narrowed_upstream_auto_upgrade_and_event_suppressed(sub_db):
    from app.services.workflow_runtime import template_subscriptions as SUB

    _copy, sub = _atlas_subscribe(sub_db, auto_upgrade=True)
    _atlas_upstream_v3(sub_db, visibility="project")
    seen_before = sub.last_seen_version

    notified = SUB.fire_version_available(
        sub_db, domain="atlas", source_template_id="at-up-v3",
        source_lineage_id="at-up", new_version=3)

    assert notified == 0
    assert _notifications(sub_db) == []
    assert sub.last_seen_version == seen_before
    assert _atlas_copy_versions(sub_db) == [1]


def test_f41_atlas_visible_upstream_auto_upgrade_as_before(sub_db):
    from app.services.workflow_runtime import template_subscriptions as SUB

    _copy, _sub = _atlas_subscribe(sub_db, auto_upgrade=True)
    _atlas_upstream_v3(sub_db, visibility="org")

    SUB.fire_version_available(
        sub_db, domain="atlas", source_template_id="at-up-v3",
        source_lineage_id="at-up", new_version=3)

    note = dict(_notifications(sub_db)[0].payload_json or {})["auto_upgrade"]
    assert note == {"status": "created", "version": 3}
    assert _atlas_copy_versions(sub_db) == [1, 2]


def test_f279_subscription_view_hides_upstream_version_when_not_visible(sub_db):
    """R5 F279：订阅建立后上游可见域收窄 → 视图不再泄露上游版本元数据。"""
    from app.services.workflow_runtime import template_subscriptions as SUB

    _copy, sub = _wf_subscribe(sub_db, auto_upgrade=False)
    # 可见时照常给出上游版本
    view = SUB.subscription_view(sub_db, sub)
    assert view["upstream_version"] == 1
    # 上游出新版并把可见域收窄到 project（订阅方不再可见）
    _wf_upstream_v2(sub_db, visibility="project")
    view = SUB.subscription_view(sub_db, sub)
    assert view["upstream_version"] is None
    assert view["version_available"] is False


# ── F184：调度崩溃恢复重试必须先经 durable 认领 ────────────────────────

SLOT = "2026-12-07T12:00:00"
SCHEDULE_ID = "ws-r4d"


def _stub_send(calls: list):
    def send(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(id=f"celery-{len(calls)}")
    return send


def _ledger_rows(session, schedule_id=SCHEDULE_ID) -> list:
    session.expire_all()
    return list(session.execute(
        select(WorkflowScheduleRun)
        .where(WorkflowScheduleRun.schedule_id == schedule_id)
        .order_by(WorkflowScheduleRun.id.asc())).scalars().all())


def _claim() -> dict:
    return {"schedule_id": SCHEDULE_ID, "slot": SLOT, "workflow_id": "wf-1",
            "project_id": PROJ, "inputs_json": {}}


def _fire(monkeypatch, factory, calls: list, job_id: int) -> str:
    """直接执行 fire 任务（SessionLocal → 测试工厂；run 创建打桩）。"""
    from app.services.workflow_runtime.schedule_tasks import workflow_schedule_fire

    monkeypatch.setattr(
        SCHED, "_default_trigger", lambda c: calls.append(c["slot"]) or "run-dup")
    monkeypatch.setattr("app.core.database.SessionLocal", factory)
    return workflow_schedule_fire(
        job_id=job_id, schedule_id=SCHEDULE_ID, slot=SLOT,
        workflow_id="wf-1", project_id=PROJ, inputs_json={})


def _schedule_row(**kw) -> WorkflowSchedule:
    base = dict(id=SCHEDULE_ID, project_id=PROJ, workflow_id="wf-1", kind="cron",
                expr="0 12 * * *", timezone="UTC", misfire="skip",
                next_run_at=_dt(2026, 12, 7, 11, 0), created_by="owner",
                created_at=_dt(2026, 12, 7, 12, 0))
    base.update(kw)
    return WorkflowSchedule(**base)


def test_f184_retry_after_crash_claims_then_completes_the_job(tmp_path, monkeypatch):
    """review F184：前次执行建了 run、台账已 triggered，worker 在 finish_job
    前死亡 → 行被清扫 stale → start_retry（worker_id=NULL, attempt+1）→
    重投。此前不认领直接 finish：缺省围栏与 NULL worker_id 不匹配，任务被
    ack 却永久停在 queued。"""
    db_path = tmp_path / "r4d-durable.db"
    engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as s:
        s.add_all([
            User(id="owner", username="owner", email="o-r4@x.io", role="admin",
                 is_active=True),
            Project(id=PROJ, owner_id="owner", name="r4d"),
            Workflow(id="wf-1", project_id=PROJ, name="WF", version=1),
        ])
        s.add(_schedule_row())
        SCHED._ledger_insert(s, SCHEDULE_ID, SLOT, _dt(2026, 12, 7, 12, 0))
        s.commit()
    outcome = SJ.dispatch_schedule_fire(
        _claim(), factory=factory, celery_send=_stub_send([]))
    job_id = int(outcome.job_id)
    with factory() as s:
        assert SJ.DurableJobStore.mark_running_sync(
            s, job_id, worker_id="dead-worker")
        s.commit()
    # 前次执行已建 run 并收尾台账（进程在此之后、finish_job 之前死亡）。
    SCHED._ledger_finish(factory, SCHEDULE_ID, SLOT,
                         run_id="run-crashed", status="triggered")

    async def _sweep_and_retry() -> tuple:
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from app.services.jobs.store import DurableJobStore

        aengine = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}", connect_args={"check_same_thread": False})
        try:
            async with async_sessionmaker(bind=aengine)() as s:
                swept = await DurableJobStore.transition(
                    s, job_id, JobStatus.stale, require_worker_id="dead-worker")
                await s.commit()
                assert swept
                retried = await DurableJobStore.start_retry(s, job_id)
                await s.commit()
                return retried
        finally:
            await aengine.dispose()

    assert asyncio.run(_sweep_and_retry()) == (True, "requeued")
    with factory() as s:
        job = s.get(AnalysisTask, job_id)
        assert job.status == JobStatus.queued.value
        assert job.worker_id is None  # start_retry 丢弃旧认领人（#1398 围栏）

    calls: list = []
    result = _fire(monkeypatch, factory, calls, job_id)

    assert result == "run-crashed"   # 复用既有 run
    assert calls == []               # workflow 未重复执行
    with factory() as s:
        job = s.get(AnalysisTask, job_id)
        assert job.status == JobStatus.completed.value  # 不再永久 queued
        assert job.attempt == 2
        assert job.result_summary["skipped_execution"] is True
        assert job.result_summary["run_id"] == "run-crashed"
    with factory() as s:
        assert [r.status for r in _ledger_rows(s)] == ["triggered"]


def test_f184_first_delivery_after_restart_claims_then_completes(db, factory, monkeypatch):
    """投递后消息丢失、「重启后的 worker」执行同一 job：台账已 triggered
    的收尾分支同样把 job 认领并落 completed。"""
    db.add(Workflow(id="wf-1", project_id=PROJ, name="WF", version=1))
    db.add(_schedule_row())
    db.commit()
    SCHED._ledger_insert(db, SCHEDULE_ID, SLOT, _dt(2026, 12, 7, 12, 0))
    db.commit()
    outcome = SJ.dispatch_schedule_fire(
        _claim(), factory=factory, celery_send=_stub_send([]))
    SCHED._ledger_finish(factory, SCHEDULE_ID, SLOT,
                         run_id="run-first", status="triggered")

    result = _fire(monkeypatch, factory, [], int(outcome.job_id))

    assert result == "run-first"
    assert db.get(AnalysisTask, int(outcome.job_id)).status == JobStatus.completed.value


def test_f184_claim_fails_leaves_job_untouched(db, factory, monkeypatch):
    """job 正被另一 worker 持有（running）：认领失败 → 行保持原状（不改写
    状态/认领人），幂等返回台账 run。"""
    db.add(Workflow(id="wf-1", project_id=PROJ, name="WF", version=1))
    db.add(_schedule_row())
    db.commit()
    SCHED._ledger_insert(db, SCHEDULE_ID, SLOT, _dt(2026, 12, 7, 12, 0))
    db.commit()
    outcome = SJ.dispatch_schedule_fire(
        _claim(), factory=factory, celery_send=_stub_send([]))
    job_id = int(outcome.job_id)
    with factory() as s:
        assert SJ.DurableJobStore.mark_running_sync(s, job_id, worker_id="live-worker")
        s.commit()
    SCHED._ledger_finish(factory, SCHEDULE_ID, SLOT,
                         run_id="run-live", status="triggered")
    calls: list = []

    result = _fire(monkeypatch, factory, calls, job_id)

    assert result == "run-live"
    assert calls == []
    with factory() as s:
        job = s.get(AnalysisTask, job_id)
        assert job.status == JobStatus.running.value
        assert job.worker_id == "live-worker"


# ── F185：run-now 同 slot 冲突 → typed already_triggered ─────────────────


def test_f185_run_now_same_slot_conflict_is_typed_and_never_retriggers(
        db, factory, monkeypatch):
    """同秒并发 run_now：竞争事务在本调用的存在性检查之后、INSERT 刷写之前
    落了同 slot 台账行（唯一约束兜底）。此前是未处理的 IntegrityError；
    提交期冲突分支则会照跑 trigger。现在：typed ``already_triggered``，
    trigger 不再执行，台账仍是单行（竞争者那一行）。"""
    fixed_slot = "2026-12-07T12:00:30"
    monkeypatch.setattr(SCHED, "slot_of", lambda now: fixed_slot)
    db.add(_schedule_row())
    db.commit()
    row = db.get(WorkflowSchedule, SCHEDULE_ID)
    triggers: list = []
    injected = {"done": False}

    def compete(session, flush_context, instances) -> None:
        # StaticPool：同一连接上的另一会话 —— 竞争者的行先于本次 INSERT 落定。
        if injected["done"] or not any(
                isinstance(o, WorkflowScheduleRun) for o in session.new):
            return
        injected["done"] = True
        with factory() as winner:
            winner.add(WorkflowScheduleRun(
                schedule_id=SCHEDULE_ID, slot=fixed_slot, status="pending",
                triggered_at=_dt(2026, 12, 7, 12, 0)))
            winner.commit()

    event.listen(db, "before_flush", compete)
    try:
        result = SCHED.run_now(
            db, row, trigger=lambda c: triggers.append(c["slot"]) or "r-loser")
    finally:
        event.remove(db, "before_flush", compete)

    assert triggers == []
    assert result.triggered is False
    assert result.misfire_applied == "already_triggered"
    assert result.run_id is None
    assert result.slot == fixed_slot
    rows = _ledger_rows(db)
    assert len(rows) == 1 and rows[0].status == "pending"  # 竞争者的行，未被改写
    db.expire_all()
    fresh = db.get(WorkflowSchedule, SCHEDULE_ID)
    assert fresh.last_run_id is None  # 落败方不推进 last_run_*


def test_f185_run_now_existing_slot_never_retriggers(db, monkeypatch):
    """竞争者已提交后再调用：存在性检查必须直接阻止第二次触发（唯一约束兜不住）。"""
    fixed_slot = "2026-12-07T12:00:30"
    monkeypatch.setattr(SCHED, "slot_of", lambda now: fixed_slot)
    db.add(_schedule_row())
    db.commit()
    row = db.get(WorkflowSchedule, SCHEDULE_ID)
    triggers: list = []

    first = SCHED.run_now(db, row, trigger=lambda c: triggers.append(c["slot"]) or "r-first")
    second = SCHED.run_now(db, row, trigger=lambda c: triggers.append(c["slot"]) or "r-second")

    assert first.triggered is True and first.run_id == "r-first"
    assert second.triggered is False
    assert second.misfire_applied == "already_triggered"
    assert triggers == [fixed_slot]
    assert len(_ledger_rows(db)) == 1


def test_f185_run_now_non_conflict_ledger_error_is_not_swallowed(db, monkeypatch):
    """只有「同 slot 行已在账」才折成 already_triggered；其它台账写失败
    原样抛出（不触发、不谎报已触发）。"""
    from sqlalchemy.exc import IntegrityError

    db.add(_schedule_row())
    db.commit()
    row = db.get(WorkflowSchedule, SCHEDULE_ID)
    triggers: list = []

    def boom(*_args, **_kw) -> None:
        raise IntegrityError(
            "INSERT workflow_schedule_runs", {}, Exception("NOT NULL constraint failed"))

    monkeypatch.setattr(SCHED, "_ledger_insert", boom)
    with pytest.raises(IntegrityError):
        SCHED.run_now(db, row, trigger=lambda c: triggers.append(c["slot"]) or "r")
    assert triggers == []
