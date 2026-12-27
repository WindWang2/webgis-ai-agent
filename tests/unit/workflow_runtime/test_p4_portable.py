"""工作流包导入/导出（ADR-0336 WP8）：portable 服务面 + REST 路由面。

覆盖：**往返指纹一致**（导出 → 导入 → canonical 指纹逐字节相等）/
三冲突策略（skip / rename / overwrite）/ webhook 红线（摘要不出包、
导入重建一次性凭证）/ 调度段（合法导入 + 表达式非法披露）/ bundle
形状与版本校验 / 项目读写守卫 / REST 导出-导入端点。

服务面 fixture 与 schedules/templates 测试同款（内存 SQLite + seed
User/Project/Workflow）；REST 面走真实路由 + get_db 覆盖。
"""
from __future__ import annotations

from datetime import datetime, timezone as dt_timezone

_DT_UTC = dt_timezone.utc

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
from app.services.provenance.fingerprint import compute_graph_fingerprint
from app.services.workflow_runtime import portable as PT
from app.services.workflow_runtime.templates import WORKFLOW_TEMPLATE_SENTINEL, is_template

fastapi_testclient = pytest.importorskip("fastapi.testclient")

_GRAPH = {
    "version": "1.0",
    "steps": [
        {
            "step_id": "n1", "tool_name": "buffer",
            "args_template": {"distance": 100}, "dependencies": [],
        },
        {
            "step_id": "n2", "tool_name": "intersect",
            "args_template": {}, "dependencies": ["n1"],
        },
    ],
}
_GRAPH_B = {
    "version": "1.0",
    "steps": [
        {"step_id": "n1", "tool_name": "clip", "args_template": {}, "dependencies": []},
    ],
}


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
        User(id="alice", username="alice", email="a@x.io",
             role="admin", is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Project(id="p2", owner_id="alice", name="P2"),
        Workflow(id="wf-a", project_id="p1", name="缓冲分析",
                 version=1, graph_spec=dict(_GRAPH),
                 inputs_schema={"type": "object", "properties": {}}),
        Workflow(id="wf-b", project_id="p1", name="裁剪分析",
                 version=3, graph_spec=dict(_GRAPH_B)),
        Workflow(id="tpl-a", project_id="p1", name="模板·缓冲",
                 version=1, graph_spec=dict(_GRAPH),
                 created_from_session=WORKFLOW_TEMPLATE_SENTINEL),
        Workflow(id="wf-other", project_id="p2", name="别的项目的工作流"),
    ])
    session.add(WorkflowSchedule(
        id="ws-a", project_id="p1", workflow_id="wf-a",
        kind="cron", expr="0 9 * * *", timezone="Asia/Shanghai",
        misfire="skip", inputs_json={"k": "v"}, enabled=True,
        next_run_at=datetime(2026, 12, 11, 1, 0),  # noqa: DTZ001 — naive UTC 测试时刻
        created_by="alice",
        created_at=datetime(2026, 12, 10, tzinfo=dt_timezone.utc).replace(tzinfo=None)))
    session.add(WorkflowWebhookHook(
        id="h-a", project_id="p1", workflow_id="wf-a",
        token_sha256="a" * 64, secret_sha256="b" * 64,
        algo="hmac-sha256", enabled=True, created_by="alice"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


# ── 导出形状 ───────────────────────────────────────────────────────────


def test_export_bundle_shape_and_red_lines(db):
    bundle = PT.export_bundle(db, "p1", user_id="alice")
    assert bundle["spec_version"] == PT.BUNDLE_SPEC_VERSION
    names = [(w["key"], w["name"], w["is_template"]) for w in bundle["workflows"]]
    # 非模板 wf-a/wf-b + 模板 tpl-a；p2 的行不入包
    assert ("wf-1", "缓冲分析", False) in names
    assert ("wf-2", "裁剪分析", False) in names
    assert ("tpl-1", "模板·缓冲", True) in names
    assert all(w["name"] != "别的项目的工作流" for w in bundle["workflows"])
    # 指纹 = canonical graph_spec
    entry_a = [w for w in bundle["workflows"] if w["name"] == "缓冲分析"][0]
    assert entry_a["graph_fingerprint"] == compute_graph_fingerprint(_GRAPH)
    # 调度段：运行时状态不导出
    assert bundle["schedules"] == [{
        "workflow_key": "wf-1", "kind": "cron", "expr": "0 9 * * *",
        "timezone": "Asia/Shanghai", "misfire": "skip",
        "inputs": {"k": "v"}, "enabled": True}]
    # webhook 红线：摘要（即凭证）不出包
    assert bundle["webhooks"] == [{
        "workflow_key": "wf-1", "algo": "hmac-sha256", "enabled": True}]
    blob = str(bundle)
    assert "a" * 64 not in blob and "b" * 64 not in blob


def test_export_bundle_requires_read_guard(db):
    with pytest.raises(PT.PortableError) as ei:
        PT.export_bundle(db, "p1", user_id="mallory")
    assert ei.value.code == "PROJECT_NOT_WRITABLE"


def test_export_bundle_missing_workflow_ids(db):
    with pytest.raises(PT.PortableError) as ei:
        PT.export_bundle(db, "p1", workflow_ids=["wf-a", "wf-nope"], user_id="alice")
    assert ei.value.code == "WORKFLOW_NOT_FOUND"


# ── 往返与冲突策略 ─────────────────────────────────────────────────────


def test_roundtrip_fingerprint_identical(db):
    """导出 → 导入新项目 → canonical 指纹逐一相等（验收钉扎面）。"""
    bundle = PT.export_bundle(db, "p1", user_id="alice")
    result = PT.import_bundle(db, "p2", bundle, user_id="alice")
    assert [f["match"] for f in result["fingerprints"]] == [True, True, True]
    imported_rows = list(db.execute(
        select(Workflow).where(Workflow.project_id == "p2")
    ).scalars().all())
    by_name = {r.name: r for r in imported_rows}
    assert by_name["缓冲分析"].graph_spec == _GRAPH
    assert compute_graph_fingerprint(by_name["缓冲分析"].graph_spec) \
        == compute_graph_fingerprint(_GRAPH)
    # 模板行：哨兵随包迁移
    assert is_template(by_name["模板·缓冲"])
    # 调度段随迁（重算 next_run_at，enabled 保持）
    scheds = list(db.execute(
        select(WorkflowSchedule).where(WorkflowSchedule.project_id == "p2")
    ).scalars().all())
    assert len(scheds) == 1
    assert scheds[0].expr == "0 9 * * *" and scheds[0].timezone == "Asia/Shanghai"
    assert scheds[0].next_run_at is not None
    assert scheds[0].inputs_json == {"k": "v"}


def test_roundtrip_webhook_credentials_reissued(db):
    bundle = PT.export_bundle(db, "p1", user_id="alice")
    result = PT.import_bundle(db, "p2", bundle, user_id="alice")
    creds = result["webhooks"]["credentials"]
    assert len(creds) == 1
    assert creds[0]["key"] == "wf-1"
    assert creds[0]["token"] and creds[0]["secret"]
    # 新钩子行落库：摘要与原行不同（凭证重建而非迁移）
    hooks = list(db.execute(
        select(WorkflowWebhookHook).where(WorkflowWebhookHook.project_id == "p2")
    ).scalars().all())
    assert len(hooks) == 1
    assert hooks[0].token_sha256 != "a" * 64


def test_conflict_policy_skip(db):
    db.add(Workflow(id="wf-dup", project_id="p2", name="缓冲分析",
                    version=1, graph_spec={"version": "9.9", "nodes": []}))
    db.commit()
    bundle = PT.export_bundle(db, "p1", user_id="alice")
    result = PT.import_bundle(db, "p2", bundle, conflict_policy="skip", user_id="alice")
    entry = [e for e in result["imported"] if e["key"] == "wf-1"][0]
    assert entry["action"] == "skipped"
    assert entry["existing_id"] == "wf-dup"
    # skip 的定义其调度/钩子段一并跳过
    assert result["schedules"]["created"] == []
    assert result["webhooks"]["credentials"] == []
    kept = db.get(Workflow, "wf-dup")
    assert kept.graph_spec == {"version": "9.9", "nodes": []}  # 原行未动


def test_conflict_policy_rename(db):
    db.add(Workflow(id="wf-dup", project_id="p2", name="缓冲分析",
                    version=1, graph_spec={"nodes": []}))
    db.commit()
    bundle = PT.export_bundle(db, "p1", workflow_ids=["wf-a"], user_id="alice")
    result = PT.import_bundle(db, "p2", bundle, conflict_policy="rename", user_id="alice")
    entry = result["imported"][0]
    assert entry["action"] == "renamed"
    assert entry["name"] == "缓冲分析 (imported)"
    rows = list(db.execute(
        select(Workflow).where(Workflow.project_id == "p2", Workflow.name == "缓冲分析")
    ).scalars().all())
    assert len(rows) == 1 and rows[0].id == "wf-dup"


def test_conflict_policy_overwrite(db):
    db.add(Workflow(id="wf-dup", project_id="p2", name="缓冲分析",
                    version=7, graph_spec={"nodes": []}))
    db.add(WorkflowSchedule(
        id="ws-keep", project_id="p2", workflow_id="wf-dup",
        kind="interval", expr="300", timezone="UTC", misfire="skip",
        next_run_at=datetime(2026, 12, 11), created_by="alice"))  # noqa: DTZ001 — naive UTC 测试时刻
    db.commit()
    bundle = PT.export_bundle(db, "p1", workflow_ids=["wf-a"],
                              include_schedules=True, user_id="alice")
    result = PT.import_bundle(db, "p2", bundle, conflict_policy="overwrite", user_id="alice")
    entry = result["imported"][0]
    assert entry["action"] == "overwritten"
    kept = db.get(Workflow, "wf-dup")
    assert kept.graph_spec == _GRAPH  # 定义被改写
    assert kept.version == 7  # 版本号不被包覆盖
    # overwrite 保留既有行 id → 既有调度仍在；包内调度以新行落库
    assert len(result["schedules"]["created"]) == 1
    scheds = list(db.execute(
        select(WorkflowSchedule).where(
            WorkflowSchedule.project_id == "p2", WorkflowSchedule.workflow_id == "wf-dup")
    ).scalars().all())
    assert len(scheds) == 2
    assert "ws-keep" in {s.id for s in scheds}  # 既有调度不被覆盖


def test_import_schedule_to_template_row_disclosed(db):
    """review P1-1：包内调度指向模板哨兵行 → 披露跳过（与直连
    create_schedule 的 template_requires_instantiation 守卫同口径）——
    schedule fire 通路不得绕过 POST run 的模板门。"""
    bundle = PT.export_bundle(db, "p1", user_id="alice")
    # 把一条调度的 workflow_key 改指模板行（tpl-1）
    tpl_key = [w["key"] for w in bundle["workflows"] if w["is_template"]][0]
    bundle["schedules"] = [{
        "workflow_key": tpl_key, "kind": "cron", "expr": "0 9 * * *",
        "timezone": "UTC", "misfire": "skip", "inputs": {}, "enabled": True,
    }]
    result = PT.import_bundle(db, "p2", bundle, user_id="alice")
    assert result["schedules"]["created"] == []
    assert "template_requires_instantiation" in result["schedules"]["skipped"][0]["reason"]


def test_import_hook_on_template_row_disclosed(db):
    """review P1-1 同口径（钩子段）：模板行不重建钩子（披露跳过）。"""
    bundle = PT.export_bundle(db, "p1", user_id="alice")
    bundle["webhooks"] = [{
        "workflow_key": "tpl-1", "algo": "hmac-sha256", "enabled": True,
    }]
    result = PT.import_bundle(db, "p2", bundle, user_id="alice")
    assert result["webhooks"]["created"] == []
    assert result["webhooks"]["credentials"] == []
    assert any("template_requires_instantiation" in s["reason"]
               for s in result["schedules"]["skipped"])


def test_import_never_matching_cron_disclosed_not_500(db):
    """review P2-2：永不匹配表达式（`0 9 31 2 *`）通过 parse 但首算
    ValueError → 披露跳过（不 500、不半提交）。"""
    bundle = PT.export_bundle(db, "p1", workflow_ids=["wf-a"],
                              include_schedules=False, include_webhooks=False,
                              user_id="alice")
    bundle["schedules"] = [{
        "workflow_key": "wf-1", "kind": "cron", "expr": "0 9 31 2 *",
        "timezone": "UTC", "misfire": "skip", "inputs": {}, "enabled": True,
    }]
    result = PT.import_bundle(db, "p2", bundle, user_id="alice")
    assert result["schedules"]["created"] == []
    assert result["schedules"]["skipped"][0]["reason"]


def test_import_is_template_must_be_bool(db):
    """review P2-5：is_template 非 bool（truthy 字符串）→ BUNDLE_INVALID
    （不得把普通工作流升级成模板哨兵行）。"""
    bundle = PT.export_bundle(db, "p1", workflow_ids=["wf-a"], user_id="alice")
    bundle["workflows"][0]["is_template"] = "yes"
    with pytest.raises(PT.PortableError) as ei:
        PT.import_bundle(db, "p2", bundle, user_id="alice")
    assert ei.value.code == "BUNDLE_INVALID"


def test_schedule_invalid_expression_disclosed(db):
    bundle = PT.export_bundle(db, "p1", workflow_ids=["wf-a"], user_id="alice")
    bundle["schedules"][0]["expr"] = "not a cron"
    result = PT.import_bundle(db, "p2", bundle, user_id="alice")
    assert result["schedules"]["created"] == []
    assert result["schedules"]["skipped"][0]["reason"]  # 披露不静默


def test_bundle_validation_errors(db):
    with pytest.raises(PT.PortableError) as ev:
        PT.import_bundle(db, "p2", {"spec_version": "workflow_bundle.v0",
                                    "workflows": []}, user_id="alice")
    assert ev.value.code == "BUNDLE_VERSION"
    with pytest.raises(PT.PortableError) as es:
        PT.import_bundle(db, "p2", {"spec_version": PT.BUNDLE_SPEC_VERSION,
                                    "workflows": []}, user_id="alice")
    assert es.value.code == "BUNDLE_INVALID"
    bad = {"spec_version": PT.BUNDLE_SPEC_VERSION,
           "workflows": [{"key": "wf-1", "name": "x", "graph_spec": None}],
           "schedules": [{"workflow_key": "wf-other", "kind": "cron",
                          "expr": "0 9 * * *", "timezone": "UTC"}]}
    with pytest.raises(PT.PortableError) as er:
        PT.import_bundle(db, "p2", bad, user_id="alice")
    assert er.value.code == "BUNDLE_INVALID"
    with pytest.raises(PT.PortableError) as ep:
        PT.import_bundle(db, "p2", {"spec_version": PT.BUNDLE_SPEC_VERSION,
                                    "workflows": [{"key": "k", "name": "n"}]},
                         conflict_policy="merge", user_id="alice")
    assert ep.value.code == "CONFLICT_POLICY_INVALID"


# ── REST 面 ────────────────────────────────────────────────────────────


def test_portable_routes_export_import(db):
    from fastapi import FastAPI

    from app.api.routes import workflow_portable as routes
    from app.core.auth import get_current_user
    from app.core.database import get_db

    app = FastAPI()
    app.include_router(routes.router, prefix="/api/v1")
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "alice", "org_id": None}
    app.dependency_overrides[get_db] = lambda: db
    client = fastapi_testclient.TestClient(app)

    r = client.get("/api/v1/projects/p1/workflows/export")
    assert r.status_code == 200, r.text
    bundle = r.json()["bundle"]
    assert bundle["spec_version"] == PT.BUNDLE_SPEC_VERSION
    blob = r.text
    assert "a" * 64 not in blob and "b" * 64 not in blob  # 摘要不出响应

    r2 = client.post(
        "/api/v1/projects/p2/workflows/import",
        json={"bundle": bundle, "conflict_policy": "rename"})
    assert r2.status_code == 201, r2.text
    data = r2.json()
    assert all(f["match"] is True for f in data["fingerprints"])
    actions = {e["key"]: e["action"] for e in data["imported"]}
    assert set(actions.values()) <= {"created", "renamed"}
    # 404 守卫（读/写均不泄漏）
    r3 = client.get("/api/v1/projects/pz/workflows/export")
    assert r3.status_code == 404
    # review P2-7：显式 ids 解析后为空 → 422（不静默变全量）。
    r4 = client.get("/api/v1/projects/p1/workflows/export?ids=,,")
    assert r4.status_code == 422
    # 本测试的 app 未挂统一信封 handler → 裸 detail 形态（信封形态由
    # 真实 app 的 ADR-0138 handler 负责，atlas 模板路由测试已覆盖）。
    body4 = r4.json()
    code4 = ((body4.get("data") or {}) or (body4.get("detail") or {})).get("code")
    assert code4 == "BUNDLE_INVALID"
