"""Spatial Events API 集成测试（真实路由 + 注入 hermetic 持久层）。

覆盖：401 红线 / org 提取 / 404-not-403 租户语义 / envelope 契约错误 400 /
webhook HMAC / disabled 语义 503 / replay 边界 / SSE 有界流。
"""
from __future__ import annotations

import hashlib
import hmac as hmac_mod

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
import app.models.mission  # noqa: F401
import app.models.spatial_events  # noqa: F401
from app.main import app
from app.core.auth import get_current_user
from app.services.mission_runtime.service import (
    MissionRuntimeService,
    reset_mission_runtime_for_tests,
)
from app.services.mission_runtime.store import MissionStore
from app.services.spatial_events import service as svc_mod
from app.services.spatial_events.ledger import SpatialEventLedger
from app.services.spatial_events.service import SpatialEventService


@pytest.fixture()
def se_factory():
    """function 级隔离：sqlite 内存引擎每个测试独立（防跨测试事件残留）。"""
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture()
def api(se_factory, monkeypatch):
    monkeypatch.setenv("GIS_SPATIAL_EVENT_RUNTIME", "1")
    monkeypatch.setenv("GIS_SPATIAL_EVENT_MISSION_BRIDGE", "1")
    monkeypatch.setenv("GIS_SPATIAL_EVENT_INVALIDATION", "1")
    monkeypatch.delenv("GIS_SPATIAL_EVENT_WEBHOOK_SECRET", raising=False)
    ledger = SpatialEventLedger(factory=se_factory)
    runtime = MissionRuntimeService(store=MissionStore(factory=se_factory))
    service = SpatialEventService(
        ledger, mission_runtime=runtime,
    )
    monkeypatch.setattr(svc_mod, "get_spatial_event_service", lambda: service)
    # 路由模块在 import 时绑定了名字 —— 同步打补丁
    import app.api.routes.spatial_events as se_routes

    monkeypatch.setattr(se_routes, "get_spatial_event_service", lambda: service)
    # portfolio 读模型的工厂 seam
    import app.api.routes.portfolio as pf_routes

    monkeypatch.setattr(pf_routes, "_factory", lambda: se_factory)
    monkeypatch.setattr(
        "app.services.spatial_events.adapters._org_resolver", None,
        raising=False,
    )
    reset_mission_runtime_for_tests()

    def _fake_org(user):
        uid = user.get("user_id") or user.get("id") or user.get("sub")
        return {"alice": "org-a", "bob": "org-b"}.get(str(uid), "")

    from app.core import tenancy

    monkeypatch.setattr(tenancy, "effective_org_in_thread", _fake_org)
    # #2388 M6 起声明式写 scope 中间件在路由层兜底：/drain 按矩阵标
    # admin:write（仅 admin 默认持有）。中间件经 _resolve_request_user 读
    # 本 override（优先级在 with_version 之上）——默认用户须持 admin 角色，
    # 否则 drain 在到达路由体（503 语义/任务处理断言）前被 403
    # INSUFFICIENT_SCOPE 拦截。角色阶梯负例（viewer/editor）在各自用例内
    # 显式覆写，不受此默认影响。
    app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": "org-a", "role": "admin"}
    from app.core.auth import require_admin

    app.dependency_overrides[require_admin] = lambda: {"user_id": "alice", "org_id": "org-a", "role": "admin"}
    yield SimpleNamespace(client=TestClient(app), ledger=ledger, runtime=runtime,
                          service=service, factory=se_factory)
    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(require_admin, None)
    reset_mission_runtime_for_tests()


class SimpleNamespace:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _ingest_body(**over):
    kw = dict(
        kind="dataset.version_changed",
        subject_type="dataset",
        subject_key="dataset:ndvi",
        payload={"revision": "v7", "metric": {"ndvi": 0.1}},
    )
    kw.update(over)
    return kw


class TestAuthRedLine:
    def test_401_without_user(self):
        client = TestClient(app, raise_server_exceptions=False)
        app.dependency_overrides.pop(get_current_user, None)
        r = client.get("/api/v1/spatial-events/events")
        assert r.status_code == 401


class TestEventsAPI:
    def test_ingest_and_list_roundtrip(self, api):
        r = api.client.post("/api/v1/spatial-events/events",
                            json=_ingest_body())
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "appended"
        assert body["row_id"] >= 1
        # 同 event_id 重复投递（显式 id）
        r2 = api.client.post(
            "/api/v1/spatial-events/events",
            json=_ingest_body(event_id=None) | {},
        )
        _ = r2
        lst = api.client.get("/api/v1/spatial-events/events").json()
        assert lst["count"] >= 1
        assert lst["events"][0]["org_id"] == "org-a"
        detail = api.client.get(
            f"/api/v1/spatial-events/events/{body['event_id']}"
        )
        assert detail.status_code == 200

    def test_ingest_contract_error_400(self, api):
        r = api.client.post(
            "/api/v1/spatial-events/events",
            json=_ingest_body(kind="bogus.kind"),
        )
        assert r.status_code == 400
        big = {"blob": "x" * 3000}
        r2 = api.client.post(
            "/api/v1/spatial-events/events",
            json=_ingest_body(payload=big),
        )
        assert r2.status_code == 400

    def test_event_detail_cross_tenant_404(self, api):
        r = api.client.post("/api/v1/spatial-events/events",
                            json=_ingest_body())
        event_id = r.json()["event_id"]
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "bob", "org_id": "org-b", "role": "editor"}
        detail = api.client.get(
            f"/api/v1/spatial-events/events/{event_id}"
        )
        assert detail.status_code == 404  # 404-not-403：不泄露存在性
        lst = api.client.get("/api/v1/spatial-events/events").json()
        assert lst["count"] == 0
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": "org-a", "role": "editor"}

    def test_stats_and_health(self, api):
        api.client.post("/api/v1/spatial-events/events", json=_ingest_body())
        stats = api.client.get("/api/v1/spatial-events/stats").json()
        assert stats["org_id"] == "org-a"
        assert stats["events_by_status"].get("pending", 0) >= 1
        health = api.client.get("/api/v1/spatial-events/health").json()
        assert health["enabled"] is True

    def test_disabled_write_paths_503(self, api, monkeypatch):
        monkeypatch.setenv("GIS_SPATIAL_EVENT_RUNTIME", "0")
        r = api.client.post("/api/v1/spatial-events/events",
                            json=_ingest_body())
        assert r.status_code == 503
        r2 = api.client.post("/api/v1/spatial-events/drain")
        assert r2.status_code == 503
        r3 = api.client.post("/api/v1/spatial-events/replay",
                             json={"from_id": 0, "to_id": 10})
        assert r3.status_code == 503
        health = api.client.get("/api/v1/spatial-events/health").json()
        assert health["enabled"] is False
        # 读路径常开（诚实 diagnostics）
        assert api.client.get("/api/v1/spatial-events/events").status_code == 200


class TestWatchesAPI:
    def _watch_body(self, **over):
        kw = dict(
            watch_id="api-w1",
            name="ndvi-low",
            kinds=["dataset.version_changed"],
            actions=["mission_create"],
            condition={"metric_name": "metric.ndvi", "metric_op": "lt",
                       "metric_value": 0.2},
            mission_goal_template="审查 {subject_key}（{facts_digest}）",
            cooldown_s=0,
        )
        kw.update(over)
        return kw

    def test_viewer_cannot_create_watch_but_editor_can(self, api):
        """F-18 回归：viewer 无 mission:write，写 watch 在 scope 层 403；
        editor 持 mission:write，同一请求不被误伤。"""
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": "alice", "org_id": "org-a", "role": "viewer",
        }
        denied = api.client.post(
            "/api/v1/spatial-events/watches",
            json=self._watch_body(watch_id="viewer-denied"),
        )
        assert denied.status_code == 403
        assert "INSUFFICIENT_SCOPE" in str(denied.json())
        assert api.ledger.get_watch("viewer-denied", org_id="org-a") is None

        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": "alice", "org_id": "org-a", "role": "editor",
        }
        allowed = api.client.post(
            "/api/v1/spatial-events/watches",
            json=self._watch_body(watch_id="editor-allowed"),
        )
        assert allowed.status_code == 200, allowed.text
        assert api.ledger.get_watch("editor-allowed", org_id="org-a") is not None

    def test_watch_crud_and_trigger(self, api):
        r = api.client.post("/api/v1/spatial-events/watches",
                            json=self._watch_body())
        assert r.status_code == 200
        # watch 永远落在本 org（body 不可指定 org）
        assert api.ledger.get_watch("api-w1", org_id="org-a") is not None
        assert api.ledger.get_watch("api-w1", org_id="org-b") is None
        got = api.client.get("/api/v1/spatial-events/watches/api-w1").json()
        assert got["watch"]["watch_id"] == "api-w1"
        # 契约错误 → 400（mission 动作缺 goal 模板）
        bad = api.client.post(
            "/api/v1/spatial-events/watches",
            json=self._watch_body(watch_id="bad-w",
                                  mission_goal_template=None),
        )
        assert bad.status_code == 400
        # 触发：drain 后 mission 建立
        api.client.post("/api/v1/spatial-events/events", json=_ingest_body())
        d = api.client.post("/api/v1/spatial-events/drain").json()
        assert d["fires"] == 1
        missions = api.runtime.store.list_unfinished(org_id="org-a", limit=10)
        assert len(missions) == 1
        fires = api.client.get("/api/v1/spatial-events/fires").json()
        assert fires["count"] == 1
        assert fires["fires"][0]["outcome"] == "mission_created"
        # 跨租户触发负例：org-b watch 不吃 org-a 事件
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "bob", "org_id": "org-b", "role": "editor"}
        api.client.post("/api/v1/spatial-events/watches",
                        json=self._watch_body(watch_id="bob-w"))
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": "org-a", "role": "editor"}
        api.client.post("/api/v1/spatial-events/events",
                        json=_ingest_body(subject_key="dataset:other"))
        api.client.post("/api/v1/spatial-events/drain")
        assert api.runtime.store.list_unfinished(org_id="org-b", limit=10) == []
        # 删除
        assert api.client.delete(
            "/api/v1/spatial-events/watches/api-w1").json()["deleted"] is True
        assert api.client.delete(
            "/api/v1/spatial-events/watches/api-w1").status_code == 404

    def test_watch_cross_tenant_read_404(self, api):
        api.client.post("/api/v1/spatial-events/watches",
                        json=self._watch_body())
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "bob", "org_id": "org-b", "role": "editor"}
        assert api.client.get(
            "/api/v1/spatial-events/watches/api-w1").status_code == 404
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": "org-a", "role": "editor"}


class TestWebhook:
    def test_hmac_enforced(self, api, monkeypatch):
        # per-org 密钥（租户红线：部署级密钥不授权跨租户写入）
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_A", "sekrit-org-a"
        )
        body = _ingest_body(org_id="org-a", event_id="wh-1")
        import json as jsonlib

        raw = jsonlib.dumps(body).encode()
        sig = hmac_mod.new(b"sekrit-org-a", raw, hashlib.sha256).hexdigest()
        r = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw,
            headers={"X-WebGIS-Signature": f"sha256={sig}",
                     "Content-Type": "application/json"},
        )
        assert r.status_code == 200
        # 坏签名
        r2 = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw,
            headers={"X-WebGIS-Signature": "deadbeef",
                     "Content-Type": "application/json"},
        )
        assert r2.status_code == 401
        # 幂等：同 event_id 再投 → duplicate
        r3 = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw,
            headers={"X-WebGIS-Signature": f"sha256={sig}",
                     "Content-Type": "application/json"},
        )
        assert r3.json()["status"] == "duplicate"

    def test_oversize_invalid_body_is_413_before_json_or_signature(self, api, monkeypatch):
        """F-19：超限 body 必须先 413；不得先进入 JSON/Pydantic 或签名校验分支。"""
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_A", "sekrit-org-a"
        )
        raw = b"{" + b" " * 8200  # >8 KiB 且非法 JSON；无有效签名
        r = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw,
            headers={"Content-Type": "application/json"},
        )
        assert len(raw) > 8192
        assert r.status_code == 413

    def test_oversize_chunked_body_is_413_without_content_length(self, api, monkeypatch):
        """chunked/无 Content-Length 不绕过 8 KiB streaming 帽。"""
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_A", "sekrit-org-a"
        )

        def chunks():
            yield b"{" + b" " * 5000
            yield b" " * 4000

        r = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=chunks(),
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code == 413

    def test_bad_signature_is_401_before_model_validation(self, api, monkeypatch):
        """F-19：缺 required 字段的 body 在坏签名下必须 401，而非 FastAPI 先 422。"""
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_A", "sekrit-org-a"
        )
        raw = b'{"org_id":"org-a"}'  # 缺 kind/subject_*：若先 Pydantic 解析会 422
        r = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw,
            headers={"X-WebGIS-Signature": "deadbeef",
                     "Content-Type": "application/json"},
        )
        assert r.status_code == 401

    def test_exactly_8kib_signed_body_is_accepted(self, api, monkeypatch):
        """8 KiB 帽是 inclusive upper bound（JSON 尾部合法空白 padding，不改变模型）。"""
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_A", "sekrit-org-a"
        )
        import json as jsonlib

        body = _ingest_body(org_id="org-a", event_id="wh-8192")
        compact = jsonlib.dumps(body, separators=(",", ":")).encode()
        raw = compact + b" " * (8192 - len(compact))
        assert len(raw) == 8192
        sig = hmac_mod.new(b"sekrit-org-a", raw, hashlib.sha256).hexdigest()
        r = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw,
            headers={"X-WebGIS-Signature": f"sha256={sig}",
                     "Content-Type": "application/json"},
        )
        assert r.status_code == 200, r.text

    def test_valid_signature_model_error_keeps_fastapi_body_loc(self, api, monkeypatch):
        """手工 model 校验的 422 形状与 FastAPI 自动 body 校验一致（loc 以 body 为根）。"""
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_A", "sekrit-org-a"
        )
        from app.core.config import settings

        monkeypatch.setattr(settings, "DEBUG", True)
        raw = b'{"org_id":"org-a"}'  # 缺 kind/subject_*；签名合法才进入 model 层
        sig = hmac_mod.new(b"sekrit-org-a", raw, hashlib.sha256).hexdigest()
        r = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw,
            headers={"X-WebGIS-Signature": f"sha256={sig}",
                     "Content-Type": "application/json"},
        )
        assert r.status_code == 422
        assert r.json()["errors"][0]["loc"][0] == "body"

    def test_valid_signature_then_json_errors_are_bounded_4xx(self, api, monkeypatch):
        """验签通过后才解析：malformed JSON/非法 UTF-8 仍是有界 4xx（不得 500）。"""
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_A", "sekrit-org-a"
        )
        for raw, expected_status in ((b"{", 422), (b"\xff", 400)):
            sig = hmac_mod.new(b"sekrit-org-a", raw, hashlib.sha256).hexdigest()
            r = api.client.post(
                "/api/v1/spatial-events/webhook",
                content=raw,
                headers={"X-WebGIS-Signature": f"sha256={sig}",
                         "Content-Type": "application/json"},
            )
            assert r.status_code == expected_status, (raw, r.status_code, r.text)

    def test_per_org_secret_cannot_write_other_org(self, api, monkeypatch):
        """全集预验签只是第一闸；解析后必须按 body org 精确重绑密钥。"""
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_A", "sekrit-org-a"
        )
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_B", "sekrit-org-b"
        )
        import json as jsonlib

        body = _ingest_body(org_id="org-b", event_id="evil-cross-org")
        raw = jsonlib.dumps(body).encode()
        sig = hmac_mod.new(b"sekrit-org-a", raw, hashlib.sha256).hexdigest()
        r = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw,
            headers={"X-WebGIS-Signature": f"sha256={sig}",
                     "Content-Type": "application/json"},
        )
        assert r.status_code == 401
        assert api.ledger.get_event_by_event_id("evil-cross-org", org_id="org-b") is None

    def test_org_binds_tenant(self, api, monkeypatch):
        """部署级密钥持有人不能向其他租户注入（P1 修复红测）。"""
        monkeypatch.setenv("GIS_SPATIAL_EVENT_WEBHOOK_SECRET", "deploy-key")
        monkeypatch.setenv("GIS_SPATIAL_EVENT_WEBHOOK_DEFAULT_ORG", "org-a")
        import json as jsonlib

        # 伪造 org-b 事件 → org-b 无 per-org 密钥 → 拒绝
        body = _ingest_body(org_id="org-b", event_id="evil-1")
        raw = jsonlib.dumps(body).encode()
        sig = hmac_mod.new(b"deploy-key", raw, hashlib.sha256).hexdigest()
        r = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw,
            headers={"X-WebGIS-Signature": f"sha256={sig}",
                     "Content-Type": "application/json"},
        )
        assert r.status_code == 503
        # 部署密钥对 default org（org-a）有效
        body_a = _ingest_body(org_id="org-a", event_id="ok-1")
        raw_a = jsonlib.dumps(body_a).encode()
        sig_a = hmac_mod.new(b"deploy-key", raw_a, hashlib.sha256).hexdigest()
        r2 = api.client.post(
            "/api/v1/spatial-events/webhook",
            content=raw_a,
            headers={"X-WebGIS-Signature": f"sha256={sig_a}",
                     "Content-Type": "application/json"},
        )
        assert r2.status_code == 200

    def test_replay_without_event_id_is_deduped(self, api, monkeypatch):
        """security F-14：无 event_id / occurred_at 的已签名投递被截获重放
        时必须落到 duplicate（此前每次以 now() 派生新 id → 无限入账）。"""
        monkeypatch.setenv(
            "GIS_SPATIAL_EVENT_WEBHOOK_SECRET__ORG_ORG_A", "sekrit-org-a"
        )
        import json as jsonlib

        body = _ingest_body(org_id="org-a", subject_key="dataset:replay-me")
        raw = jsonlib.dumps(body).encode()
        sig = hmac_mod.new(b"sekrit-org-a", raw, hashlib.sha256).hexdigest()
        headers = {"X-WebGIS-Signature": f"sha256={sig}",
                   "Content-Type": "application/json"}
        r1 = api.client.post("/api/v1/spatial-events/webhook", content=raw, headers=headers)
        assert r1.status_code == 200, r1.text
        assert r1.json()["status"] != "duplicate"
        r2 = api.client.post("/api/v1/spatial-events/webhook", content=raw, headers=headers)
        assert r2.status_code == 200
        assert r2.json()["status"] == "duplicate"
        assert r2.json()["event_id"] == r1.json()["event_id"]

    def test_disabled_without_secret(self, api):
        r = api.client.post("/api/v1/spatial-events/webhook",
                            json=_ingest_body(org_id="org-a"))
        assert r.status_code == 503


class TestReplayAPI:
    def test_dry_run_resume_force(self, api, monkeypatch):
        r = api.client.post("/api/v1/spatial-events/events",
                            json=_ingest_body(event_id="rp-1"))
        row_id = r.json()["row_id"]
        # 未处理 → dry_run 报告 would_process
        dry = api.client.post(
            "/api/v1/spatial-events/replay",
            json={"from_id": 0, "to_id": row_id, "dry_run": True},
        ).json()
        assert dry["would_process"] == 1
        # 处理后非 force replay 跳过
        api.client.post("/api/v1/spatial-events/drain")
        rep = api.client.post(
            "/api/v1/spatial-events/replay",
            json={"from_id": 0, "to_id": row_id},
        ).json()
        assert rep["skipped_processed"] == 1
        # Force is an org-admin operation. Elevate only this explicit request,
        # not the shared actor fixture used by the ordinary-user auth tests.
        # 直接赋值（不用 monkeypatch.setitem）：setitem 的 undo 会在 api 夹具
        # 的 pop 之后执行，把键重新插回 dependency_overrides —— 跨测试泄漏
        # （曾使后续用例的 actor 变 alice/org-a，project 响应 org 校验炸红）。
        # 直接赋值无 undo，由根 conftest TC-09 快照恢复兜底（同 ：156 同款先例）。
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": "alice", "org_id": "org-a", "role": "admin",
        }
        # force 重放：幂等（fire/mission 不重复）
        force_response = api.client.post(
            "/api/v1/spatial-events/replay",
            json={"from_id": 0, "to_id": row_id, "force": True},
        )
        assert force_response.status_code == 200, force_response.text
        force = force_response.json()
        assert force["replayed"] == 1
        missions = api.runtime.store.list_unfinished(org_id="org-a", limit=10)
        assert len(missions) <= 1
        # 非法区间
        bad = api.client.post(
            "/api/v1/spatial-events/replay",
            json={"from_id": 10, "to_id": 5},
        )
        assert bad.status_code == 400


    @pytest.mark.parametrize("role", [None, "viewer", "editor"])
    @pytest.mark.parametrize("dry_run", [False, True])
    def test_force_replay_requires_admin_without_mutating_ledger(self, api, monkeypatch, role, dry_run):
        response = api.client.post(
            "/api/v1/spatial-events/events", json=_ingest_body(event_id="force-denied"),
        )
        assert response.status_code == 200, response.text
        row_id = response.json()["row_id"]
        actor = {"user_id": "alice", "org_id": "org-a"}
        if role is not None:
            actor["role"] = role
        # 同 ：509 注记：直接赋值 + TC-09 快照恢复，不用 monkeypatch.setitem
        # （undo 晚于夹具 pop，会跨测试回插键）。
        app.dependency_overrides[get_current_user] = lambda: actor
        before = api.client.get("/api/v1/spatial-events/events")
        assert before.status_code == 200
        rejected = api.client.post(
            "/api/v1/spatial-events/replay",
            json={"from_id": 0, "to_id": row_id, "force": True, "dry_run": dry_run},
        )
        assert rejected.status_code == 403
        error = rejected.json()
        assert error["code"] == "FORBIDDEN"
        if role == "editor":
            # editor 有 mission:write，穿过中央 scope 层后才由路由 admin 守卫拒绝。
            assert error["message"] == "admin_required"
        else:
            # viewer/无 role 在中央写 scope 层即拒绝；这是 F-18 期望的新边界。
            assert error["message"]["code"] == "INSUFFICIENT_SCOPE"
            assert error["message"]["scope"] == "mission:write"
        assert error["category"] == "permission"
        assert error["retryable"] is False
        assert error["data"] is None
        after = api.client.get("/api/v1/spatial-events/events")
        assert after.status_code == 200
        assert after.json() == before.json()


class TestPortfolioAPI:
    def test_summary_projects_detail(self, api, monkeypatch):
        from app.models.db_model import User, Organization
        from app.models.project import Project
        with api.factory() as db:
            db.add(Organization(id=1, name="API org", slug="api-org"))
            db.add(User(id="alice", username="alice-api", email="alice-api@example.test", role="editor", org_id=1, is_active=True))
            db.add(Organization(id=2, name="Other API org", slug="other-api-org"))
            db.add(User(id="bob", username="bob-api", email="bob-api@example.test", role="editor", org_id=2, is_active=True))
            db.add(Project(id="proj-1", org_id=1, owner_id="alice", name="Real project", status="active"))
            db.commit()
        monkeypatch.setattr("app.core.database.SessionLocal", api.factory)
        # Portfolio resolves live DB membership; align the event test seam with it.
        monkeypatch.setattr("app.core.tenancy.effective_org_in_thread", lambda user: "1")
        api.client.post("/api/v1/spatial-events/events",
                        json=_ingest_body(project_id="proj-1"))
        s = api.client.get("/api/v1/portfolio/summary").json()
        assert s["org_id"] == "1"
        pl = api.client.get("/api/v1/portfolio/projects").json()
        assert any(p["project_id"] == "proj-1" for p in pl["projects"])
        d = api.client.get("/api/v1/portfolio/projects/proj-1").json()
        assert d["counts"]["recent_events"] >= 1
        # 跨租户 404
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "bob", "org_id": "org-b", "role": "editor"}
        assert api.client.get(
            "/api/v1/portfolio/projects/proj-1").status_code == 404
        app.dependency_overrides[get_current_user] = lambda: {"user_id": "alice", "org_id": "org-a", "role": "editor"}


class TestSSEStream:
    async def test_bounded_backlog_generator(self, api):
        """直接驱动 tail 生成器（HTTP 流基础设施依赖真实服务器语义）。"""
        import app.api.routes.spatial_events as se_routes

        for i in range(3):
            api.client.post(
                "/api/v1/spatial-events/events",
                json=_ingest_body(event_id=f"sse-{i}"),
            )
        gen = se_routes._event_tail(api.ledger, "org-a", 0)
        chunks = [await gen.__anext__() for _ in range(3)]
        # 每次 yield = 一条完整 SSE 事件块（event:/data: 两行）
        assert all("event: spatial_event" in c and "\ndata:" in c for c in chunks)
        # #1543：帧必须由 app.utils.sse.sse_event 助手产出 —— 精确两行结构、
        # \n\n 终止、无手拼痕迹；scope 外（无 DUP-1 id scope）不带 id: 行
        for c in chunks:
            assert c.startswith("event: spatial_event\ndata: {")
            assert c.endswith("}\n\n")
            assert c.count("\n") == 3
            assert "id: " not in c
        # 断连语义由生成器终止表达；租户域由 ledger 过滤保证
        gen_hb = se_routes._event_tail(api.ledger, "org-b", 0)
        hb = await gen_hb.__anext__()
        assert hb == ":hb\n\n"  # org-b 无事件 → 心跳
