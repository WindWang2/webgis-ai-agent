"""InstanceStore 批次指针列单测（WP2a）。

batch_job_id/batch_child_key 是可空加性列：批次实例带指针，普通实例
不受影响；list_batch_instances 是只读派生视图（owner 过滤 + attempt 链）。
"""
from __future__ import annotations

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


def _specs():
    return [{"node_id": "a", "optional": False},
            {"node_id": "b", "optional": True}]


@pytest.fixture
def store():
    from app.services.workflow_runtime.store import InstanceStore

    return InstanceStore(factory=_factory())


def _mk(store, **over):
    base = dict(
        package_id="umodel_x", package_version="1.0.0",
        package_fingerprint="fp", owner_scope="u:abc",
        session_id="", project_id="p", node_specs=_specs())
    base.update(over)
    return store.create_instance(**base)


class TestBatchColumns:
    def test_batch_instance_roundtrip(self, store) -> None:
        inst = _mk(store, batch_job_id="123", batch_child_key="d_a")
        assert inst["batch_job_id"] == "123"
        assert inst["batch_child_key"] == "d_a"

    def test_plain_instance_unaffected(self, store) -> None:
        inst = _mk(store)
        assert inst["batch_job_id"] == ""
        assert inst["batch_child_key"] == ""

    def test_list_batch_instances_scoped(self, store) -> None:
        _mk(store, batch_job_id="123", batch_child_key="d_a")
        _mk(store, batch_job_id="123", batch_child_key="d_b")
        _mk(store, batch_job_id="124", batch_child_key="d_a")
        plain = _mk(store)
        mine = store.list_batch_instances("123", owner_scope="u:abc")
        assert [r["batch_child_key"] for r in mine] == ["d_a", "d_b"]
        # 他人批次不可见
        assert store.list_batch_instances("123", owner_scope="u:other") == []
        # 非 owner 过滤（内部信任域）可见
        assert len(store.list_batch_instances("123")) == 2
        # 普通实例不出现在任何批次视图
        all_124 = store.list_batch_instances("124")
        assert all(r["instance_id"] != plain["instance_id"] for r in all_124)

    def test_attempt_chain_ordered_by_child_key(self, store) -> None:
        first = _mk(store, batch_job_id="77", batch_child_key="d_a")
        second = _mk(store, batch_job_id="77", batch_child_key="d_a")
        chain = store.list_batch_instances(
            "77", owner_scope="u:abc", child_key="d_a")
        assert [r["instance_id"] for r in chain] == [
            first["instance_id"], second["instance_id"]]
