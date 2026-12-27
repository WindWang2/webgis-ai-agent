"""重导入幂等语义（ADR-0338 WP7）：overwrite 策略下调度/钩子按稳定身份
upsert——同一 bundle 连续两次导入结果一致（行集合与凭证逐字节稳定）。

v4 语义（无条件新建）在 ADR-0336 PR_BODY P2-1 披露为后续项，本波按
prompt 语义变更实装；skip/rename 语义不变（既有 test_p4_portable 钉扎）。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import (
    Project,
    Workflow,
    WorkflowSchedule,
    WorkflowWebhookHook,
)
from app.services.workflow_runtime import portable as PT
from app.services.workflow_runtime.webhooks import sha256_hex

pytestmark = pytest.mark.unit

_GRAPH = {
    "version": "1.0",
    "steps": [
        {
            "step_id": "n1", "tool_name": "buffer",
            "args_template": {"distance": 100}, "dependencies": [],
        },
    ],
}


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)
    s = sess()
    s.add_all([
        User(id="alice", username="alice", email="a@x.io", role="admin",
             is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Project(id="p2", owner_id="alice", name="P2"),
        Workflow(id="wf-a", project_id="p1", name="缓冲分析", version=1,
                 graph_spec=dict(_GRAPH),
                 inputs_schema={"type": "object", "properties": {}}),
    ])
    s.add(WorkflowSchedule(
        id="ws-src", project_id="p1", workflow_id="wf-a",
        kind="cron", expr="0 9 * * *", timezone="Asia/Shanghai",
        misfire="skip", inputs_json={"region": "sc"},
        next_run_at=None, created_by="alice"))
    s.add(WorkflowWebhookHook(
        id="wh-src", project_id="p1", workflow_id="wf-a",
        token_sha256=sha256_hex("tok-src"),
        secret_sha256=sha256_hex("sec-src"),
        algo="hmac-sha256", enabled=True, created_by="alice"))
    s.commit()
    yield s
    s.close()
    engine.dispose()


def _bundle(db):
    return PT.export_bundle(db, "p1", workflow_ids=["wf-a"], user_id="alice")


def _schedules(db):
    return list(db.execute(select(WorkflowSchedule).where(
        WorkflowSchedule.project_id == "p2")).scalars().all())


def _hooks(db):
    return list(db.execute(select(WorkflowWebhookHook).where(
        WorkflowWebhookHook.project_id == "p2")).scalars().all())


def test_first_overwrite_import_creates(db):
    result = PT.import_bundle(db, "p2", _bundle(db),
                              conflict_policy="overwrite", user_id="alice")
    assert len(result["schedules"]["created"]) == 1
    assert result["schedules"]["updated"] == []
    assert len(result["webhooks"]["created"]) == 1
    assert result["webhooks"]["updated"] == []
    assert len(result["webhooks"]["credentials"]) == 1  # 新凭证一次性返回


def test_second_overwrite_import_zero_new_rows(db):
    PT.import_bundle(db, "p2", _bundle(db),
                     conflict_policy="overwrite", user_id="alice")
    scheds_before = _schedules(db)
    hooks_before = _hooks(db)
    result = PT.import_bundle(db, "p2", _bundle(db),
                              conflict_policy="overwrite", user_id="alice")
    # 第二次：零新增；既有行原位更新（updated 披露）。
    assert result["schedules"]["created"] == []
    assert len(result["schedules"]["updated"]) == 1
    assert result["webhooks"]["created"] == []
    assert result["webhooks"]["credentials"] == []  # 凭证不重建
    assert len(result["webhooks"]["updated"]) == 1
    scheds_after = _schedules(db)
    hooks_after = _hooks(db)
    assert {s.id for s in scheds_after} == {s.id for s in scheds_before}
    assert {h.id for h in hooks_after} == {h.id for h in hooks_before}
    assert len(scheds_after) == 1 and len(hooks_after) == 1


def test_roundtrip_twice_definition_and_runtime_state_stable(db):
    """往返两次导入结果一致（Oracle）：行身份、定义内容、运行时状态。"""
    PT.import_bundle(db, "p2", _bundle(db),
                     conflict_policy="overwrite", user_id="alice")
    scheds_1 = _schedules(db)
    hooks_1 = _hooks(db)
    snap_1 = {
        "sched": [(s.id, s.kind, s.expr, s.timezone, s.misfire,
                   s.inputs_json, s.enabled, str(s.next_run_at),
                   str(s.last_run_at), s.last_run_id) for s in scheds_1],
        "hooks": [(h.id, h.algo, h.enabled, h.token_sha256,
                   h.secret_sha256) for h in hooks_1],
    }
    PT.import_bundle(db, "p2", _bundle(db),
                     conflict_policy="overwrite", user_id="alice")
    snap_2 = {
        "sched": [(s.id, s.kind, s.expr, s.timezone, s.misfire,
                   s.inputs_json, s.enabled, str(s.next_run_at),
                   str(s.last_run_at), s.last_run_id) for s in _schedules(db)],
        "hooks": [(h.id, h.algo, h.enabled, h.token_sha256,
                   h.secret_sha256) for h in _hooks(db)],
    }
    assert snap_1 == snap_2


def test_upsert_updates_inputs_keeps_runtime_state(db):
    PT.import_bundle(db, "p2", _bundle(db),
                     conflict_policy="overwrite", user_id="alice")
    sched = _schedules(db)[0]
    # 模拟运行态推进 + 定义变更（inputs 变化 → 身份不变 → 原位更新）。
    from datetime import datetime, timezone as dt_timezone

    sched.next_run_at = datetime(2026, 12, 13, tzinfo=dt_timezone.utc)
    sched.last_run_id = "run-x"
    db.commit()
    bundle = _bundle(db)
    bundle["schedules"][0]["inputs"] = {"region": "north"}
    result = PT.import_bundle(db, "p2", bundle,
                              conflict_policy="overwrite", user_id="alice")
    assert result["schedules"]["updated"] and result["schedules"]["created"] == []
    after = _schedules(db)[0]
    assert after.inputs_json == {"region": "north"}
    # SQLite DateTime 列返回 naive UTC——运行时状态不被导入改写。
    assert str(after.next_run_at) == "2026-12-13 00:00:00"
    assert after.last_run_id == "run-x"


def test_definition_change_creates_new_row_honest(db):
    # 身份定义变化（expr 改）→ 新行（旧行不动）；诚实语义：改表达式 =
    # 新调度定义。
    PT.import_bundle(db, "p2", _bundle(db),
                     conflict_policy="overwrite", user_id="alice")
    bundle = _bundle(db)
    bundle["schedules"][0]["expr"] = "0 10 * * *"
    result = PT.import_bundle(db, "p2", bundle,
                              conflict_policy="overwrite", user_id="alice")
    assert len(result["schedules"]["created"]) == 1
    assert len(_schedules(db)) == 2
    exprs = {s.expr for s in _schedules(db)}
    assert exprs == {"0 9 * * *", "0 10 * * *"}


def test_duplicate_bundle_entries_claim_distinct_rows(db):
    # bundle 内两条同身份调度：首次导入各建一行；再次导入认领式匹配——
    # 每条各认领一行（不重复认领同一行），行数稳定。
    bundle = _bundle(db)
    bundle["schedules"].append(dict(bundle["schedules"][0]))
    bundle["schedules"][0]["inputs"] = {"region": "sc"}
    bundle["schedules"][1]["inputs"] = {"region": "north"}
    PT.import_bundle(db, "p2", bundle,
                     conflict_policy="overwrite", user_id="alice")
    assert len(_schedules(db)) == 2
    result = PT.import_bundle(db, "p2", bundle,
                              conflict_policy="overwrite", user_id="alice")
    assert len(result["schedules"]["updated"]) == 2
    assert result["schedules"]["created"] == []
    assert len(_schedules(db)) == 2
    inputs = {s.inputs_json.get("region") for s in _schedules(db)}
    assert inputs == {"sc", "north"}


def test_hook_enabled_aligned_credentials_kept(db):
    r1 = PT.import_bundle(db, "p2", _bundle(db),
                          conflict_policy="overwrite", user_id="alice")
    original = r1["webhooks"]["credentials"][0]
    hook = _hooks(db)[0]
    assert hook.token_sha256 == sha256_hex(original["token"])
    # 改 enabled 再导 → 原位对齐，凭证不变。
    bundle = _bundle(db)
    bundle["webhooks"][0]["enabled"] = False
    result = PT.import_bundle(db, "p2", bundle,
                              conflict_policy="overwrite", user_id="alice")
    assert result["webhooks"]["updated"] and result["webhooks"]["created"] == []
    assert _hooks(db)[0].enabled is False
    assert _hooks(db)[0].token_sha256 == hook.token_sha256


def test_skip_policy_unchanged_no_schedule_attach(db):
    # skip 语义不变：既有同名行 → 调度/钩子段一并跳过。
    PT.import_bundle(db, "p2", _bundle(db),
                     conflict_policy="overwrite", user_id="alice")
    result = PT.import_bundle(db, "p2", _bundle(db),
                              conflict_policy="skip", user_id="alice")
    assert result["imported"][0]["action"] == "skipped"
    assert result["schedules"]["created"] == []
    assert result["schedules"]["updated"] == []
    assert len(_schedules(db)) == 1  # 不增加
