"""GOAL-20261128-05 · WP5 生产入口旅程。

- REST：/plans/validate 与 /plans/execute 的 partition 声明可达性（此前被
  _plan_from_request 静默丢弃）、receipt 证据投影、typed 422 静态门。
- J9：Pi 工具真实 dispatch（register_geocompute_tools → registry）——
  partition 节点经 build_plan_from_json 全链执行，返回有界证据。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.auth import create_access_token
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _eager_celery(monkeypatch):
    from app.services.task_queue import celery_app

    monkeypatch.setitem(celery_app.conf, "broker_url", "memory://")
    monkeypatch.setitem(celery_app.conf, "result_backend", "cache+memory://")
    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)


@pytest.fixture(autouse=True)
def _live_route_identities():
    from app.core.database import Base, Engine, SessionLocal
    from app.models.db_model import Conversation, User

    Base.metadata.create_all(bind=Engine)
    with SessionLocal() as db:
        db.merge(User(id="gc-part-user", username="gc-part-user",
                      email="gc-part-user@example.com", password_hash="unused",
                      role="editor", is_active=True, token_version=0))
        db.merge(Conversation(id="s-rest-part", user_id="gc-part-user"))
        db.commit()


@pytest.fixture(autouse=True)
def scan_stub(monkeypatch):
    """SOURCE_SCAN 内联桩（与 test_geocompute_v8_partition 同一仓库惯例）：
    生产 source_scan 走 dataset 目录；旅程 fixture 用内联 features。"""
    from app.services.geocompute.ops import REGISTRY
    from app.services.geocompute.plan import NodeCategory

    def _scan(ctx, node, payloads):
        params = node.parameters
        if params.get("raster_path"):
            return {"raster_path": params["raster_path"],
                    "metadata": {"via": "scan_stub"}}
        return {
            "features": params.get("features") or [],
            "metadata": {"via": "scan_stub"},
        }

    monkeypatch.setitem(REGISTRY, NodeCategory.SOURCE_SCAN, _scan)


def _auth(user_id: str = "gc-part-user") -> dict[str, str]:
    token = create_access_token({"sub": user_id, "role": "editor"})
    return {"Authorization": f"Bearer {token}"}


def _feats():
    return [
        {"type": "Feature",
         "geometry": {"type": "Point",
                      "coordinates": [116.1 + (i % 2) * 0.5,
                                      39.1 + (i // 2) * 0.5]},
         "properties": {"kind": "a", "i": i}}
        for i in range(8)
    ]


def _partition_plan(**partition_overrides):
    partition = {
        "scheme": "vector_grid", "target_tiles": 2,
        "min_rows_per_tile": 0,
        **partition_overrides,
    }
    return {
        "plan_id": "p-rest-part",
        "nodes": [
            {"node_id": "scan", "category": "source_scan",
             "operation": "inline", "inputs": [],
             "parameters": {"features": _feats()},
             "policy": "durable_job"},
            {"node_id": "filt", "category": "filter", "operation": "eq",
             "inputs": ["scan"],
             "parameters": {"predicate": {"op": "eq", "field": "kind",
                                          "value": "a"}},
             "policy": "durable_job",
             "partition": partition},
        ],
        "budget": {"max_rows": 100000},
    }


# ── REST：可达性（此前 partition 被静默丢弃）─────────────────────


def test_rest_validate_partition_plan_fingerprint_and_gate():
    """分区声明经 REST 校验可达：指纹随 partition 变化；不可证明算子在
    校验面 typed 422（PLAN_INVALID + PARTITION_UNSUPPORTED）。"""
    resp = client.post("/api/v1/geocompute/plans/validate",
                       json=_partition_plan())
    assert resp.status_code == 200, resp.text
    fp_part = resp.json()["node_fingerprints"]["filt"]

    plain = _partition_plan()
    plain["nodes"][1].pop("partition")
    resp2 = client.post("/api/v1/geocompute/plans/validate", json=plain)
    assert resp2.status_code == 200, resp2.text
    fp_plain = resp2.json()["node_fingerprints"]["filt"]
    assert fp_part != fp_plain  # 分区方案参与语义指纹

    # 静态契约门：dissolve 无证明 → 422（不再等到执行）
    bad = _partition_plan()
    bad["nodes"][1]["category"] = "vector_operation"
    bad["nodes"][1]["operation"] = "dissolve"
    resp3 = client.post("/api/v1/geocompute/plans/validate", json=bad)
    assert resp3.status_code == 422, resp3.text
    body = resp3.json()
    # 应用层错误信封：{code: VALIDATION_ERROR, data: {code, details}}
    assert body["data"]["code"] == "PLAN_INVALID"
    assert body["data"]["details"]["reason"] == "PARTITION_UNSUPPORTED"

    # fallback_full 显式政策 → 校验放行
    ok_fb = _partition_plan()
    ok_fb["nodes"][1]["category"] = "vector_operation"
    ok_fb["nodes"][1]["operation"] = "dissolve"
    ok_fb["nodes"][1]["partition"]["fallback_full"] = True
    resp4 = client.post("/api/v1/geocompute/plans/validate", json=ok_fb)
    assert resp4.status_code == 200, resp4.text


def test_rest_execute_partition_plan_receipt():
    """REST 执行分区节点：receipt（tiles/reused/recomputed）进 run 证据
    output_summary —— 真实入口可观察，计划复用 ≠ 真实命中的诚实投影。"""
    resp = client.post("/api/v1/geocompute/plans/execute",
                       json={"plan": _partition_plan(),
                             "session_id": "s-rest-part"},
                       headers=_auth())
    assert resp.status_code == 200, resp.text
    run = resp.json()
    assert run["status"] == "completed"
    ev = run["evidence"]["filt"]
    assert ev["status"] == "completed"
    summary = ev["output_summary"]
    assert summary["partition_tiles"] == 2
    assert summary["partition_reused_tiles"] == 0
    assert summary["partition_recomputed_tiles"] == 2
    assert ev["rows_emitted"] == 8  # owner 精确：行数守恒
    assert summary["partition_dedup_removed"] == 0


def test_rest_partition_unknown_field_typed_422():
    """PartitionSpec extra=forbid：未知词表字段 → typed 422（不静默忽略）。"""
    bad = _partition_plan(grid="magic")  # 非法字段
    resp = client.post("/api/v1/geocompute/plans/validate", json=bad)
    assert resp.status_code == 422, resp.text


# ── J9 · Pi 工具真实 dispatch 旅程 ──────────────────────────────


class TestJ9PiToolJourney:
    """Pi 消费有界结果：注册表 → dispatch → run 证据（无载荷内联）。"""

    @pytest.fixture()
    def registry(self):
        from app.tools.geocompute_tools import register_geocompute_tools
        from app.tools.registry import ToolRegistry

        reg = ToolRegistry()
        register_geocompute_tools(reg)
        return reg

    @pytest.mark.asyncio
    async def test_validate_tool_reports_partition_fingerprint(self, registry):
        nodes = _partition_plan()["nodes"]
        out = await registry.dispatch(
            "validate_execution_plan",
            {"plan_id": "j9", "nodes": nodes},
        )
        assert out["plan_id"] == "j9"
        plain = [dict(n) for n in nodes]
        plain[1] = {k: v for k, v in plain[1].items() if k != "partition"}
        out2 = await registry.dispatch(
            "validate_execution_plan", {"plan_id": "j9", "nodes": plain})
        assert out["node_fingerprints"]["filt"] != \
            out2["node_fingerprints"]["filt"]

    @pytest.mark.asyncio
    async def test_execute_tool_partition_journey(self, registry):
        """J9：Pi 请求空间分析 → dispatch → GeoCompute 分区执行 → 有界
        证据（receipt tiles/复用计数）→ 不见全量数据。"""
        nodes = _partition_plan()["nodes"]
        out = await registry.dispatch(
            "execute_execution_plan",
            {"plan_id": "j9-exec", "nodes": nodes},
            session_id="s-rest-part",
        )
        assert out["status"] == "completed", out.get("summary_lines")
        ev = out["evidence"]["filt"]
        assert ev["output_summary"]["partition_tiles"] == 2
        assert ev["output_summary"]["partition_recomputed_tiles"] == 2
        assert ev["rows_emitted"] == 8
        # 有界证据：无 features/geojson 载荷内联（session ref 交接）
        blob = repr(out)
        assert '"coordinates"' not in blob
        assert ev["output_ref"]

    @pytest.mark.asyncio
    async def test_execute_tool_unprovable_partition_typed_failure(
            self, registry):
        nodes = _partition_plan()["nodes"]
        nodes[1] = {**nodes[1], "category": "vector_operation",
                    "operation": "dissolve"}
        out = await registry.dispatch(
            "execute_execution_plan",
            {"plan_id": "j9-dissolve", "nodes": nodes},
            session_id="s-rest-part",
        )
        assert out["success"] is False or out.get("status") in {
            None, "failed"}
        blob = repr(out)
        assert "PARTITION_UNSUPPORTED" in blob
