"""批次生产端到端旅程（GOAL-20261130-05 WP3b/WP5）：J1/J2/J3。

全真实链（无 fake engine / 无 plan_executor stub）：
- 真实模板模型（facility_admin_count / buffer_stats）→ compile → 发布包；
- 真实 session FeatureCollection（成都三区合成学校点，手算 oracle）；
- REST /batch-runs/plan（零写）→ /submit → **eager Celery 全链真实执行**
  （durable job → executor 扇出 → 每_child 独立 session → driver 波次 →
  admin_aggregation/buffer 真实 GIS）→ receipts/汇总投影；
- oracle：各_child 计数由构造数据手算核对；汇总求和 = 手算总和；
- J2 参数 sweep：三阈值轴展开 + 重复组合的合法复用（ReuseIndex）；
- J3 部分成功：缺失 ref typed 失败 → 补数 → 选择性 child 重试（新
  attempt）→ 计数按最新 attempt（历史行保留审计）。

诚实边界（§47）：worker simulation（eager in-process；无独立 worker
进程/broker 重投）；GIS 数值 oracle 为手算构造，非第三方库 ——
marked heavy（geopandas/matplotlib）。
"""
from __future__ import annotations

import asyncio
import os
import tempfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base

pytestmark = pytest.mark.heavy


def _factory():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


# ── 合成数据（手算 oracle 的唯一事实源）────────────────────────────


def _schools_fc(district: str, count: int) -> dict:
    """成都某区合成学校点（category 字段供 cartography 着色）。"""
    feats = []
    for i in range(count):
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point",
                         "coordinates": [104.06 + i * 0.001,
                                         30.65 + (i % 3) * 0.001]},
            "properties": {"district": district,
                           "category": "primary" if i % 2 == 0 else "middle",
                           "id": i},
        })
    return {"type": "FeatureCollection", "features": feats}


@pytest.fixture
def journey(monkeypatch, tmp_path):
    # 单库纪律：sync（db_session/runtime stores）与 async（详情路由）同一文件
    db_path = str(tmp_path / "journey.db")
    engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    fac = sessionmaker(bind=engine)
    from app.services.workflow_runtime import service as SV
    from app.services.workflow_runtime.registry import PackageRegistry
    from app.services.workflow_runtime.reuse import ReuseIndex
    from app.services.workflow_runtime.store import InstanceStore
    from app.services.model_authoring.service import ModelAuthoringService
    from app.services.model_authoring.store import ModelDraftStore

    runtime = SV.WorkflowRuntimeService(
        store=InstanceStore(factory=fac),
        registry=PackageRegistry(factory=fac),
        reuse_index=ReuseIndex(factory=fac))
    authoring = ModelAuthoringService(
        store=ModelDraftStore(session_factory=fac), runtime=runtime)
    import app.services.model_authoring.service as MAS
    import app.services.workflow_runtime.service as WRS

    monkeypatch.setattr(MAS, "_service", authoring, raising=False)
    monkeypatch.setattr(WRS, "_service", runtime, raising=False)

    # db_session 三处绑定 → 同一测试工厂（jobs e2e 同法）
    import contextlib

    @contextlib.contextmanager
    def fake_db_session():
        db = fac()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    monkeypatch.setattr("app.tools._utils.db_session", fake_db_session)
    monkeypatch.setattr("app.services.jobs.submit.db_session",
                        fake_db_session)
    monkeypatch.setattr(
        "app.services.jobs.worker._default_session_factory", fake_db_session)

    from app.services.workflow_runtime.store import InstanceStore as _IS
    from app.api.routes import batch_runs as batch_runs_routes
    from app.tools import batch_production_tools as _BPT

    monkeypatch.setattr(batch_runs_routes, "_children_store",
                        lambda: _IS(factory=fac), raising=False)
    monkeypatch.setattr(_BPT, "_results_store",
                        lambda: _IS(factory=fac), raising=False)

    # 发布两个真实模板模型（owner 域与路由计算一致）
    from app.services.geocompute.executor import owner_scope_for

    scope = owner_scope_for({"user_id": "tester"}, "")
    from app.services.model_authoring.templates import (
        TEMPLATE_FACILITY_ADMIN_COUNT,
        from_template,
    )

    doc = from_template(TEMPLATE_FACILITY_ADMIN_COUNT)
    asyncio.run(authoring.create_draft(
        project_id="proj-1", model_slug="facility_admin_count",
        document=doc, created_by="t"))
    asyncio.run(authoring.publish_model(
        project_id="proj-1", model_slug="facility_admin_count",
        owner_scope=scope, change="major"))

    # buffer sweep 模型（J2；$param:buf_m）
    doc2 = _buffer_model_doc()
    asyncio.run(authoring.create_draft(
        project_id="proj-1", model_slug="buffer_stats",
        document=doc2, created_by="t"))
    asyncio.run(authoring.publish_model(
        project_id="proj-1", model_slug="buffer_stats",
        owner_scope=scope, change="major"))

    # 会话归属保真 fake（tester 拥有 src-sess）
    from fastapi import HTTPException

    async def _fake_verify(db, session_id, *, user_id, owner_token, **kw):
        if user_id != "tester":
            raise HTTPException(status_code=404, detail="Session not found")
        return {"session_id": session_id}

    monkeypatch.setattr(batch_runs_routes, "verify_session_owner",
                        _fake_verify)

    # 最小 app + 依赖覆盖（同 unit/routes 范式）
    from app.core.auth import get_current_user_optional, get_owner_token
    from app.core.database import get_async_db
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from sqlalchemy.ext.asyncio import create_async_engine

    aengine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    amaker = async_sessionmaker(aengine, expire_on_commit=False)

    async def _fake_async_db():
        async with amaker() as session:
            yield session

    async def _fake_user():
        return {"user_id": "tester", "org_id": None}

    async def _fake_token() -> str:
        return "tok"

    test_app = FastAPI()
    test_app.include_router(batch_runs_routes.router, prefix="/api/v1")
    test_app.dependency_overrides[get_current_user_optional] = _fake_user
    test_app.dependency_overrides[get_owner_token] = _fake_token
    test_app.dependency_overrides[get_async_db] = _fake_async_db

    from app.services.session_data import session_data_manager

    return {
        "client": TestClient(test_app),
        "authoring": authoring,
        "runtime": runtime,
        "fac": fac,
        "store": runtime.store,
        "session": session_data_manager,
        "source_session": "src-sess",
    }


def _buffer_model_doc():
    from app.schemas.model_authoring_schema import (
        BoundedValue,
        ModelDocument,
        ModelEdge,
        ModelLayoutPos,
        ModelNode,
        ModelNodeParams,
        ModelParamSpec,
    )

    return ModelDocument(
        name="设施缓冲分类统计",
        description="J2 sweep 模型：$param:buf_m 缓冲 + category_breakdown",
        source={"kind": "manual", "ref": ""},
        params=[
            ModelParamSpec(
                name="buf_m", kind="number", label="缓冲距离(米)",
                required=False, default=BoundedValue(value=500),
                minimum=1, maximum=10000, unit="m"),
        ],
        nodes=[
            ModelNode(node_id="facilities", kind="data_input",
                      role="subject", title="设施点"),
            ModelNode(node_id="buffered", kind="transform",
                      transform_op="buffer",
                      params=ModelNodeParams(values={
                          "distance": BoundedValue(value="$param:buf_m"),
                          "unit": BoundedValue(value="m")})),
            ModelNode(node_id="by_category", kind="analysis",
                      capability="category_breakdown",
                      params=ModelNodeParams(values={
                          "field": BoundedValue(value="category")})),
            ModelNode(node_id="stats_out", kind="output"),
        ],
        edges=[
            ModelEdge(from_node="facilities", from_port="subject",
                      to_node="buffered", to_port="in"),
            ModelEdge(from_node="buffered", from_port="out",
                      to_node="by_category", to_port="in"),
            ModelEdge(from_node="by_category", from_port="out",
                      to_node="stats_out", to_port="in"),
        ],
        output_node_ids=["stats_out"],
    )


# ── J1：多区域真实生产（计数 oracle + 汇总 + 幂等）──────────────────


class TestJ1MultiDistrictProduction:
    def test_three_districts_counts_and_summary(self, journey) -> None:
        client = journey["client"]
        sm = journey["session"]
        src = journey["source_session"]

        # 成都三区合成学校点：手算 oracle = 4 / 7 / 9
        oracle = {"jinjiang": 4, "qingyang": 7, "wuhou": 9}
        refs = {}
        for i, (dist, n) in enumerate(oracle.items()):
            refs[dist] = asyncio.run(sm.store(
                src, _schools_fc(dist, n), prefix="modeldata"))

        body = {
            "model_slug": "facility_admin_count",
            "project_id": "proj-1",
            "source_session_id": src,
            "children": [
                {"key": f"d_{dist}",
                 "param_values": {"admin_field": "district"},
                 "input_bindings": {"facilities": refs[dist]},
                 "labels": {"region": dist}}
                for dist in oracle
            ],
            "summary_fields": [{"node_id": "admin_stats", "field": "count",
                                "unit": "facilities"}],
            "region_disjoint": True,
            "max_concurrency": 3,
        }
        # 预览零写
        plan = client.post("/api/v1/batch-runs/plan", json=body)
        assert plan.status_code == 200, plan.text
        pdata = plan.json()
        assert pdata["counts"]["children"] == 3
        assert pdata["zero_write"] is True
        demand = {d["node_id"]: d for d in pdata["data_demand"]}
        assert demand["facilities"]["state"] == "satisfied"

        # 提交（eager 同步执行全真实链）
        sub = client.post("/api/v1/batch-runs/submit", json=body)
        assert sub.status_code == 200, sub.text
        sdata = sub.json()
        job_id = sdata["job_id"]
        assert sdata["idempotent_reuse"] is False

        # 重复提交同计划 → 幂等复用同一 job
        sub2 = client.post("/api/v1/batch-runs/submit", json=body)
        assert sub2.status_code == 200
        assert sub2.json()["idempotent_reuse"] is True
        assert sub2.json()["job_id"] == job_id

        # 详情：计数与手算 oracle 一致（成功分母=3）
        detail = client.get(f"/api/v1/batch-runs/{job_id}").json()
        assert detail["counts"].get("succeeded") == 3, detail["counts"]
        rows = (detail.get("summary") or {}).get("rows") or []
        assert len(rows) == 3
        by_region = {r["labels"]["region"]: r for r in rows}
        for dist, n in oracle.items():
            got = by_region[dist]["metrics"]["count"]
            assert got == float(n), f"{dist}: {got} != {n}"

        # 汇总求和 = 20（region_disjoint 且全部成功）
        totals = (detail.get("summary") or {}).get("totals") or {}
        assert totals.get("count", {}).get("sum") == float(sum(
            oracle.values()))
        assert totals["count"]["children_counted"] == 3
        # 真实产物 ref 可追溯（admin_stats 表 ref 在场）
        for r in rows:
            assert r["output_refs"], "child 产物 ref 必须在场"
        # summary ref 已登记（source session 可读）
        summary_ref = detail.get("summary_ref")
        assert summary_ref
        payload = asyncio.run(sm.get(src, summary_ref))
        assert payload["kind"] == "batch_production_summary_v1"
        assert payload["totals"]["count"]["sum"] == 20.0

    def test_child_instances_carry_batch_pointers(self, journey) -> None:
        client = journey["client"]
        sm = journey["session"]
        src = journey["source_session"]
        ref = asyncio.run(sm.store(src, _schools_fc("jinjiang", 4),
                                   prefix="modeldata"))
        body = {
            "model_slug": "facility_admin_count", "project_id": "proj-1",
            "source_session_id": src,
            "children": [{"key": "only", "param_values": {},
                          "input_bindings": {"facilities": ref}}],
        }
        sub = client.post("/api/v1/batch-runs/submit", json=body)
        job_id = sub.json()["job_id"]
        kids = client.get(
            f"/api/v1/batch-runs/{job_id}/children").json()
        assert kids["total_returned"] == 1
        row = kids["children"][0]
        assert row["batch_child_key"] == "only"
        assert row["status"] == "succeeded"
        # child session 隔离命名
        assert row["session_id"].startswith("bpx-")


# ── J2：参数 sweep（三阈值 + 重复组合合法复用）──────────────────────


class TestJ2BufferSweep:
    def test_axes_sweep_and_duplicate_reuse(self, journey) -> None:
        client = journey["client"]
        sm = journey["session"]
        src = journey["source_session"]
        ref = asyncio.run(sm.store(src, _schools_fc("jinjiang", 9),
                                   prefix="modeldata"))
        body = {
            "model_slug": "buffer_stats", "project_id": "proj-1",
            "source_session_id": src,
            "max_concurrency": 1,  # 诊断：先证串行全绿
            "children": [
                {"key": "b500", "param_values": {"buf_m": 500},
                 "input_bindings": {"facilities": ref}},
                {"key": "b1000", "param_values": {"buf_m": 1000},
                 "input_bindings": {"facilities": ref}},
                {"key": "b1500", "param_values": {"buf_m": 1500},
                 "input_bindings": {"facilities": ref}},
            ],
        }
        sub = client.post("/api/v1/batch-runs/submit", json=body)
        assert sub.status_code == 200, sub.text
        job_id = sub.json()["job_id"]
        detail = client.get(f"/api/v1/batch-runs/{job_id}").json()
        failed = [r for r in detail["child_status"]
                  if r["status"] != "succeeded"]
        assert detail["counts"]["succeeded"] == 3, [
            (r["child_key"], r["status"], r["error_code"], r["error_code"])
            for r in failed]

        # 真实 GIS oracle：每 child 缓冲后 9 个 Polygon
        store = journey["store"]
        sm2 = journey["session"]
        kids = client.get(f"/api/v1/batch-runs/{job_id}/children").json()
        buffer_refs = {}
        for row in kids["children"]:
            nodes = store.get_nodes(row["instance_id"])
            buf = next(n for n in nodes
                       if n["node_id"] == "transform:buffer:buffered")
            assert buf["state"].upper() == "SUCCEEDED"
            payload = asyncio.run(sm2.get(row["session_id"],
                                          buf["output_ref"]))
            feats = payload.get("features") if isinstance(payload, dict) \
                else payload
            assert len(feats) == 9
            assert all(f["geometry"]["type"] == "Polygon" for f in feats)
            buffer_refs[row["batch_child_key"]] = buf["output_fingerprint"]

        # 三阈值缓冲指纹互异（不同参数 = 不同计算，无错误共享）
        assert len(set(buffer_refs.values())) == 3

    def test_identical_combo_reuses_nodes(self, journey) -> None:
        """同参数重复 child：plan 给 warning，实际执行经 ReuseIndex 命中。"""
        client = journey["client"]
        sm = journey["session"]
        src = journey["source_session"]
        ref = asyncio.run(sm.store(src, _schools_fc("qingyang", 5),
                                   prefix="modeldata"))
        combo = {"key": "x1", "param_values": {"buf_m": 800},
                 "input_bindings": {"facilities": ref}}
        body = {
            "model_slug": "buffer_stats", "project_id": "proj-1",
            "source_session_id": src,
            "max_concurrency": 1,  # 串行：x2 启动时 x1 节点已可复用
            "children": [combo, {**combo, "key": "x2"}],
        }
        plan = client.post("/api/v1/batch-runs/plan", json=body)
        assert any("identical" in w for w in plan.json()["warnings"])
        sub = client.post("/api/v1/batch-runs/submit", json=body)
        job_id = sub.json()["job_id"]
        detail = client.get(f"/api/v1/batch-runs/{job_id}").json()
        assert detail["counts"]["succeeded"] == 2
        rows = detail["child_status"]
        reuse_flags = [r.get("reuse_nodes") for r in rows
                       if r["child_key"] == "x2"]
        assert reuse_flags and reuse_flags[0] >= 1, rows


# ── J3：部分成功 → 补数 → 选择性重试 → 最新 attempt 计数 ───────────


class TestJ3PartialAndRecovery:
    def test_missing_ref_then_retry_child(self, journey) -> None:
        """运行期数据缺口 → 部分成功 → 同 ref 补数 → 选择性重试。

        计划期 ref 存在（可读），但 payload 缺聚合字段（行政区字段）——
        这是生产真实形态：数据缺口在 **child 运行时**暴露，计划门无法
        预证字段存在（validate.py:228 的诚实边界）。补数 = 同 ref 原子
        overwrite（数据供给到位），child 开新 attempt 成功。
        """
        client = journey["client"]
        sm = journey["session"]
        src = journey["source_session"]
        ok_ref = asyncio.run(sm.store(src, _schools_fc("jinjiang", 4),
                                      prefix="modeldata"))
        # 缺口数据：非 FeatureCollection 载荷（栅格源未授权占位 —— 真实
        # 生产形态：计划期 ref 可读，运行期发现数据形态不满足前置门）
        gap_fc = {"type": "data_unavailable",
                  "reason": "source_not_licensed", "requested": "schools"}
        gap_ref = asyncio.run(sm.store(src, gap_fc, prefix="modeldata"))
        body = {
            "model_slug": "facility_admin_count", "project_id": "proj-1",
            "source_session_id": src,
            "children": [
                {"key": "ok1", "param_values": {},
                 "input_bindings": {"facilities": ok_ref}},
                {"key": "gap", "param_values": {},
                 "input_bindings": {"facilities": gap_ref}},
            ],
            "failure_policy": "continue_independent",
        }
        sub = client.post("/api/v1/batch-runs/submit", json=body)
        assert sub.status_code == 200, sub.text
        job_id = sub.json()["job_id"]
        detail = client.get(f"/api/v1/batch-runs/{job_id}").json()
        # 部分成功如实（失败不填 0、不计入成功分母）；若聚合对缺字段
        # 容错（空表成功），该场景如实降级为成功 — 断言二选一由实证定
        counts = detail["counts"]
        assert counts["succeeded"] + counts["failed"] == 2
        failed_row = next(r for r in detail["child_status"]
                          if r["child_key"] == "gap")
        assert failed_row["status"] == "failed", failed_row
        assert counts["failed"] == 1
        # 失败不折算成功分母（成功=1，分母如实）

        # 补数（数据供给到位）：同 ref 原子 overwrite 为含 district 的 FC
        from app.services.session_data import session_data_manager

        fixed = asyncio.run(session_data_manager.overwrite(
            src, gap_ref, _schools_fc("wuhou", 9)))
        assert fixed is True
        # 选择性重试（父批次终态）：走 child_retry（eager 新 durable job）
        from app.services.batch_production.child_retry import (
            retry_single_child,
        )

        result = retry_single_child(int(job_id), "gap")
        assert result["ok"] is True, result
        assert result.get("attempt") == 2, result

        detail2 = client.get(f"/api/v1/batch-runs/{job_id}").json()
        # 最新 attempt 计数：2/2 成功；历史 attempt 行保留（审计链）
        assert detail2["counts"]["succeeded"] == 2
        assert detail2["counts"]["failed"] == 0
        gap_rows = [r for r in detail2["child_status"]
                    if r["child_key"] == "gap"]
        attempts = sorted(r["attempt"] for r in gap_rows)
        assert attempts == [1, 2], gap_rows
        statuses = {r["attempt"]: r["status"] for r in gap_rows}
        assert statuses[1] == "failed"
        assert statuses[2] == "succeeded"
