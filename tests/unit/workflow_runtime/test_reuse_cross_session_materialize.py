"""跨会话复用命中的产物物化回归（GOAL-20261130-05 发现的共享基建缺陷）。

缺陷：REUSE_HIT 把产物 ref（属**产生会话**）写进当前实例节点 —— 下游
绑定/透传按当前实例会话读取，跨会话命中必 BINDING_BLOCKED（批次子
实例/克隆到新会话等一切多会话消费者均触发）。

修复：命中时把产物**物化到当前实例会话**（payload 复制，内容不变 →
指纹不变），下游可解析；blob 等非 session 载荷 fail-open 退回原 ref。
"""
from __future__ import annotations

import asyncio
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base


def _factory():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.mark.asyncio
async def test_cross_session_reuse_materializes_artifact(monkeypatch) -> None:
    fac = _factory()
    from app.services.workflow_runtime import service as SV
    from app.services.workflow_runtime.registry import PackageRegistry
    from app.services.workflow_runtime.reuse import ReuseIndex
    from app.services.workflow_runtime.store import InstanceStore

    runtime = SV.WorkflowRuntimeService(
        store=InstanceStore(factory=fac),
        registry=PackageRegistry(factory=fac),
        reuse_index=ReuseIndex(factory=fac))
    monkeypatch.setattr(SV, "_service", runtime, raising=False)

    # 真实模型链（与缺陷触发路径一致：authoring instantiate/run）
    from app.schemas.model_authoring_schema import (
        BoundedValue,
        ModelDocument,
        ModelEdge,
        ModelNode,
        ModelNodeParams,
        ModelParamSpec,
    )
    from app.services.model_authoring.service import ModelAuthoringService
    from app.services.model_authoring.store import ModelDraftStore

    authoring = ModelAuthoringService(
        store=ModelDraftStore(session_factory=fac), runtime=runtime)
    doc = ModelDocument(
        name="buf", description="d", source={"kind": "manual", "ref": ""},
        params=[ModelParamSpec(
            name="buf_m", kind="number", label="b", required=False,
            default=BoundedValue(value=500), minimum=1, maximum=10000,
            unit="m")],
        nodes=[
            ModelNode(node_id="facilities", kind="data_input",
                      role="subject", title="f"),
            ModelNode(node_id="buffered", kind="transform",
                      transform_op="buffer",
                      params=ModelNodeParams(values={
                          "distance": BoundedValue(value="$param:buf_m"),
                          "unit": BoundedValue(value="m")})),
            ModelNode(node_id="stats_out", kind="output"),
        ],
        edges=[
            ModelEdge(from_node="facilities", from_port="subject",
                      to_node="buffered", to_port="in"),
            ModelEdge(from_node="buffered", from_port="out",
                      to_node="stats_out", to_port="in"),
        ],
        output_node_ids=["stats_out"])
    await authoring.create_draft(
        project_id="p1", model_slug="reuse_xsess", document=doc,
        created_by="t")
    await authoring.publish_model(
        project_id="p1", model_slug="reuse_xsess", owner_scope="u:t",
        change="major")

    from app.services.session_data import session_data_manager

    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature",
         "geometry": {"type": "Point", "coordinates": [104.0, 30.6]},
         "properties": {"category": "a", "id": 1}}]}
    ref_s1 = await session_data_manager.store("s1", fc)

    # 实例 A：session s1，真实执行（写复用缓存）
    inst_a = await authoring.instantiate_model(
        project_id="p1", model_slug="reuse_xsess", owner_scope="u:t",
        session_id="s1", input_bindings={"facilities": ref_s1})
    run_a = await authoring.run_model_instance(
        instance_id=inst_a["instance"]["instance_id"], owner_scope="u:t",
        deadline_s=120)
    assert run_a["run"]["status"] == "succeeded", run_a["run"]

    # 实例 B：**不同 session**（s2），同 owner 同参数同输入 → 合法复用
    ref_s2 = await session_data_manager.store("s2", fc)
    inst_b = await authoring.instantiate_model(
        project_id="p1", model_slug="reuse_xsess", owner_scope="u:t",
        session_id="s2", input_bindings={"facilities": ref_s2})
    run_b = await authoring.run_model_instance(
        instance_id=inst_b["instance"]["instance_id"], owner_scope="u:t",
        deadline_s=120)
    assert run_b["run"]["status"] == "succeeded", run_b["run"]

    # B 的 buffer 节点命中复用（证据在场）
    nodes_b = runtime.store.get_nodes(
        inst_b["instance"]["instance_id"])
    buf_b = next(n for n in nodes_b if "buffer" in n["node_id"])
    assert buf_b["reuse"], "预期复用证据在场"
    # 修复断言：B 的产物 ref 已物化到 s2（当前实例会话可解析）
    out_ref = buf_b["output_ref"]
    payload_b = await session_data_manager.get("s2", out_ref)
    assert payload_b is not None, (
        "跨会话命中产物必须物化到当前会话（下游可解析）；"
        f"output_ref={out_ref[:64]}")
    # 下游节点全部终态（无 BINDING_BLOCKED 假失败）
    assert all(n["state"] in ("SUCCEEDED", "succeeded")
               for n in nodes_b), [n["state"] for n in nodes_b]
    # 内容一致（物化是复制，不是替换）
    feats_b = payload_b.get("features") if isinstance(payload_b, dict) \
        else payload_b
    assert feats_b, "物化载荷非空"
