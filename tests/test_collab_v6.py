"""Workbench V6 server-side collaboration —— 后端测试。

覆盖（§15 必测矩阵的后端部分）：
- delta 纯函数管线（validate/apply：部分字段、级联删除、引用检查、Set-wins）
- presence（cap 32、TTL 过期清扫、心跳合并、leave）
- lease（acquire/renew/release、TTL 过期、client 上限、非法 key、release_all）
- bus（信封/seq/预算闸/local 扇出/监听器生命周期）
- 引擎：patch_workbench_delta 端到端、base_workbench_revision CAS、
  agent locked-layer 守卫（单发 + batch 路径）、`_rev` 盖章
- 门面挂钩：成功 mutation → bus doc/delta/op 事件（seq = mutation_revision）
- ws_collab 认证矩阵（JWT owned / unowned / 匿名 token / 错 token /
  legacy NULL / 交叉使用拒绝）+ hello/sync/ping 环回
- 跨连接扇出（两连接同会话收到同一事件；单扇出无双计）

全部在 USE_REDIS=false（conftest 钉扎）的进程内降级模式下运行 —— 这同时
就是降级路径的 oracle；Redis 路径语义由同款 Lua/键布局保证（CI 外验证）。
"""
from __future__ import annotations

import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import uuid as _uuid

_RUN = _uuid.uuid4().hex[:8]


def _sid(name: str) -> str:
    """每次 pytest 进程唯一的会话 id（落盘型内存 store 的跨运行隔离）。"""
    return f"{name}_{_RUN}"

from app.services.collab.bus import CollabBus, bound_payload, build_envelope
from app.services.collab.leases import LeaseRegistry, normalize_lock_key
from app.services.collab.presence import PresenceRegistry
from app.services.collab.delta import DeltaError, apply_delta, validate_delta
from app.services.mapspec.lifecycle_engine import (
    MapSpecLifecycleEngine,
    PatchLayerPresentationIntent,
    PatchWorkbenchDeltaIntent,
    RemoveLayerIntent,
    SetViewIntent,
    SetWorkbenchStateIntent,
    UpsertLayerIntent,
)


@pytest.fixture(autouse=True)
def _live_ws_database(monkeypatch):
    # Authentication and ownership consult the same hermetic user/session store.
    from app.tools import _utils
    monkeypatch.setattr("app.core.database.async_db_session", lambda: _utils.async_db_session())


# ─── delta 纯函数 ────────────────────────────────────────────────────────────

def _doc():
    return {
        "version": 5,
        "groups": [
            {"id": "g1", "name": "A", "collapsed": False, "parentId": None},
            {"id": "g2", "name": "B", "collapsed": True, "parentId": "g1"},
        ],
        "membership": {"l1": "g2"},
        "lockedLayerIds": ["l1"],
        "mode": "compose",
    }


def test_delta_partial_field_patch_keeps_other_fields():
    out = apply_delta(_doc(), validate_delta({"setGroups": [{"id": "g2", "collapsed": False}]}))
    g2 = next(g for g in out["groups"] if g["id"] == "g2")
    assert g2["collapsed"] is False
    assert g2["name"] == "B"  # 未触碰字段不动
    assert g2["parentId"] == "g1"


def test_delta_create_requires_name_and_patches_partial():
    out = apply_delta(_doc(), validate_delta({"setGroups": [{"id": "g3", "name": "C", "parentId": "g2"}]}))
    assert [g["id"] for g in out["groups"]] == ["g1", "g2", "g3"]
    with pytest.raises(DeltaError):
        apply_delta(_doc(), validate_delta({"setGroups": [{"id": "g9"}]}))  # create 缺 name


def test_delta_remove_cascades_and_clears_membership():
    out = apply_delta(_doc(), validate_delta({"removeGroupIds": ["g1"]}))
    assert out["groups"] == []
    assert out["membership"] == {}  # 指向被移除组的成员清空


def test_delta_set_remove_conflict_rejected():
    with pytest.raises(DeltaError):
        apply_delta(_doc(), validate_delta({"setGroups": [{"id": "g1", "name": "X"}], "removeGroupIds": ["g1"]}))


def test_delta_membership_target_must_exist_and_set_wins_over_clear():
    with pytest.raises(DeltaError):
        apply_delta(_doc(), validate_delta({"membershipSet": [{"layerId": "l9", "groupId": "gX"}]}))
    out = apply_delta(_doc(), validate_delta({
        "membershipSet": [{"layerId": "l1", "groupId": "g1"}],
        "membershipClear": ["l1"],
    }))
    assert out["membership"] == {"l1": "g1"}  # Set 优先


def test_delta_locks_add_remove():
    out = apply_delta(_doc(), validate_delta({"locksAdd": ["l2"], "locksRemove": ["l1"]}))
    assert out["lockedLayerIds"] == ["l2"]


def test_delta_locks_order_preserved_and_deterministic():
    """#1751 回归：lockedLayerIds 保序重建（按原 list 次序 filter + 追加新增）。

    ``list(set(...))`` 的次序随进程字符串 hash 随机化而变 —— 同一逻辑 doc
    在不同 worker/pod 上落盘字节与指纹都会漂移；保序运算保证跨进程确定。
    """
    doc = {
        "version": 5, "groups": [], "membership": {},
        "lockedLayerIds": ["layer-b", "layer-a", "layer-c"], "mode": "explore",
    }
    out = apply_delta(doc, validate_delta({
        "locksRemove": ["layer-a"],
        # "layer-b" 已在锁集中 → 追加为幂等 no-op（不重复、不改原次序）。
        "locksAdd": ["layer-z", "layer-d", "layer-b"],
    }))
    assert out["lockedLayerIds"] == ["layer-b", "layer-c", "layer-z", "layer-d"]

    # locksAdd 与 locksRemove 同现 → remove 净效应优先（与原 set 语义一致）。
    out2 = apply_delta(doc, validate_delta({
        "locksAdd": ["layer-b", "layer-q"], "locksRemove": ["layer-q"],
    }))
    assert out2["lockedLayerIds"] == ["layer-b", "layer-a", "layer-c"]


def test_delta_locks_bytes_identical_across_hash_seeds():
    """#1751：同一 delta 在不同 PYTHONHASHSEED 子进程必须给出同一字节序列。"""
    import os
    import subprocess
    import sys

    code = (
        "import json;"
        "from app.services.collab.delta import apply_delta, validate_delta;"
        "doc={'lockedLayerIds':['b','a','c','d','e','f','g','h']};"
        "out=apply_delta(doc, validate_delta("
        "{'locksRemove':['c'],'locksAdd':['i','j','k']}));"
        "print(json.dumps(out['lockedLayerIds']))"
    )
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    outs = set()
    for seed in ("0", "1", "424242"):
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True, check=True,
            cwd=root, env={**os.environ, "PYTHONHASHSEED": seed},
        )
        outs.add(proc.stdout.strip())
    assert outs == {json.dumps(
        ["b", "a", "d", "e", "f", "g", "h", "i", "j", "k"])}


def test_delta_rejects_unknown_fields_and_empty():
    with pytest.raises(DeltaError):
        validate_delta({"mode": "explore"})  # mode 不在 delta 域
    with pytest.raises(DeltaError):
        validate_delta({})
    with pytest.raises(DeltaError):
        validate_delta([])


def test_delta_absolute_semantics_replay_idempotent():
    d = validate_delta({"setGroups": [{"id": "g2", "collapsed": False}], "membershipSet": [{"layerId": "l1", "groupId": "g1"}]})
    once = apply_delta(_doc(), d)
    twice = apply_delta(once, d)
    assert once == twice  # 重放幂等（revision 门控采纳的安全前提）


# ─── presence（进程内降级模式）───────────────────────────────────────────────

def test_presence_join_snapshot_cap_and_expiry():
    reg = PresenceRegistry(ttl_s=0)  # ttl=0 → 立即过期（确定性测试）
    assert reg._join_local("s1", "c1", {"label": "a"}, time.time()) is not None
    # 过期成员在快照中被惰性清扫
    assert reg.snapshot_local("s1") == []

    reg2 = PresenceRegistry()
    for i in range(32):
        assert reg2._join_local("s2", f"c{i}", {"label": f"u{i}"}, time.time()) is not None
    assert reg2._join_local("s2", "c32", {"label": "over"}, time.time()) is None  # cap 32
    snap = reg2.snapshot_local("s2")
    assert len(snap) == 32
    assert all("exp" not in p for p in snap)  # exp 不外泄


def test_presence_heartbeat_merges_sanitized_fields():
    reg = PresenceRegistry()
    reg._join_local("s1", "c1", {"label": "a"}, time.time())
    import asyncio

    async def _run():
        await reg.heartbeat("s1", "c1", {"editingLayerId": "l1", "evil": "x", "label": "b"})
    asyncio.run(_run())
    snap = reg.snapshot_local("s1")
    assert snap[0]["editingLayerId"] == "l1"
    assert "evil" not in snap[0]  # 白名单裁剪
    assert snap[0]["label"] == "b"


def test_presence_sanitize_rejects_non_finite_viewport():
    """#1733：viewport 白名单剔除 NaN/Infinity —— 非有限 float 不是合法 JSON。

    Python 的 json 会写出裸 ``NaN``/``Infinity`` 字面量（RFC 8259 之外），
    浏览器 JSON.parse 抛错 → 整帧静默丢弃。白名单 isinstance(float) 原样放行
    是漏洞入口：恶意/失控协作者推一个 NaN viewport 就能毒化全房间广播。
    """
    from app.services.collab.presence import _sanitize_patch

    out = _sanitize_patch({"viewport": {
        "lat": float("nan"), "lng": 104.0, "zoom": float("inf"),
        "neg": float("-inf"), "name": "x", "flag": True,
    }})
    # 非有限键整键剔除（bool/int/str 与有限 float 原样保留）
    assert out["viewport"] == {"lng": 104.0, "name": "x", "flag": True}
    # 其余字段不受影响
    out2 = _sanitize_patch({"label": "用户", "viewport": {"lat": 30.0}})
    assert out2 == {"label": "用户", "viewport": {"lat": 30.0}}


# ─── lease（进程内降级模式）──────────────────────────────────────────────────

def _run(coro):
    import asyncio
    return asyncio.run(coro)


def test_lease_acquire_renew_release_lifecycle():
    reg = LeaseRegistry()
    assert _run(reg.acquire("s1", "layer:l1", "c1"))["granted"] is True
    # 他人持有 → 拒绝并给 holder
    other = _run(reg.acquire("s1", "layer:l1", "c2"))
    assert other["granted"] is False and other["holder"]["client"] == "c1"
    # 自己重复 acquire = 幂等授予
    assert _run(reg.acquire("s1", "layer:l1", "c1"))["granted"] is True
    assert _run(reg.renew("s1", "layer:l1", "c1")) is True
    assert _run(reg.renew("s1", "layer:l1", "c2")) is False  # 仅持有人可续
    assert _run(reg.release("s1", "layer:l1", "c2")) is False  # 仅持有人可释
    assert _run(reg.release("s1", "layer:l1", "c1")) is True
    assert _run(reg.acquire("s1", "layer:l1", "c2"))["granted"] is True


def test_lease_ttl_expiry_frees_lock():
    reg = LeaseRegistry(ttl_s=0)
    assert _run(reg.acquire("s1", "group:g1", "c1"))["granted"] is True
    # ttl=0 → 立即过期：他人可获取（无永久孤儿锁）
    assert _run(reg.acquire("s1", "group:g1", "c2"))["granted"] is True


def test_lease_client_limit_and_invalid_key():
    reg = LeaseRegistry()
    for i in range(16):
        assert _run(reg.acquire("s1", f"layer:l{i}", "c1"))["granted"] is True
    assert _run(reg.acquire("s1", "layer:l99", "c1"))["reason"] == "client_limit"
    assert _run(reg.acquire("s1", "bogus", "c1"))["reason"] == "invalid_lock_key"
    assert normalize_lock_key("layer:x") == "layer:x"
    assert normalize_lock_key("group:y") == "group:y"
    assert normalize_lock_key("session:z") is None


def test_lease_release_all_for_client():
    reg = LeaseRegistry()
    _run(reg.acquire("s1", "layer:l1", "c1"))
    _run(reg.acquire("s1", "group:g1", "c1"))
    released = _run(reg.release_all("s1", "c1"))
    assert released == 2
    assert _run(reg.snapshot("s1")) == []


# ─── bus（进程内降级模式）────────────────────────────────────────────────────

def test_bus_envelope_seq_and_payload_bounds():
    env = build_envelope("doc", "s1", {"revision": 3}, seq=3)
    assert env["seq"] == 3 and env["kind"] == "doc" and env["v"] == 1
    transient = build_envelope("presence", "s1", {})
    assert isinstance(transient["seq"], int) and transient["seq"] > 10**15  # time_ns
    with pytest.raises(ValueError):
        build_envelope("bogus", "s1", {})
    huge = build_envelope("doc", "s1", {"revision": 1, "doc": {"blob": "x" * (200 * 1024)}}, seq=1)
    bounded = bound_payload(huge)
    assert bounded["data"]["truncated"] is True
    assert bounded["data"]["revision"] == 1
    assert len(json.dumps(bounded)) < 2048


def test_bus_local_fanout_and_unsubscribe():
    bus = CollabBus()
    got1, got2 = [], []

    async def _scenario():
        rm1 = await bus.add_local_listener("s1", got1.append)
        await bus.add_local_listener("s1", got2.append)
        await bus.publish("s1", "op", {"revision": 1}, seq=1)
        await bus.publish("s2", "op", {"revision": 2}, seq=2)  # 别的会话
        rm1()
        await bus.publish("s1", "op", {"revision": 3}, seq=3)

    import asyncio
    asyncio.run(_scenario())
    assert [e["data"]["revision"] for e in got1] == [1]  # 退订后不再收
    assert [e["data"]["revision"] for e in got2] == [1, 3]  # 仍订阅 s1：3 照收


def test_bus_publish_ambiguous_failure_does_not_double_send():
    """P3 回归：PUBLISH 已到服务端但读回执失败 → 同进程 listener 只收一份。

    模拟「服务端已 fan-out（psubscribe 回灌本进程），客户端随即连接重置」：
    修复前 publish 的异常分支再 _dispatch_local 一次 → 双发（op journal 双计）。
    """
    import asyncio

    bus = CollabBus()
    got: list = []

    class _AmbiguousClient:
        async def publish(self, channel, payload):
            bus._apply_raw(payload)  # 服务端 fan-out 已回灌本进程 listener
            raise ConnectionResetError("reset before reply")

    bus._redis_client = lambda: _AmbiguousClient()

    async def _scenario():
        await bus.add_local_listener("s-amb", got.append)
        return await bus.publish("s-amb", "op", {"revision": 9}, seq=9)

    published = asyncio.run(_scenario())
    assert [e["data"]["revision"] for e in got] == [9]  # 恰一份，无双计
    assert published is False  # 未确认送达任一路径


@pytest.mark.asyncio
async def test_bus_stop_cancels_pending_async_listener_tasks():
    """P3 回归：stop() 回收防御性兜底路径（listener 返回协程）留下的在飞 task。"""
    import asyncio

    bus = CollabBus()
    started = asyncio.Event()

    async def _slow(_envelope):
        started.set()
        await asyncio.sleep(3600)

    await bus.add_local_listener("s-stop", _slow)
    await bus.publish("s-stop", "op", {"revision": 1}, seq=1)
    await asyncio.wait_for(started.wait(), timeout=1)
    task = next(iter(bus._callback_tasks))
    await bus.stop()
    assert task.done() and task.cancelled()


# ─── 引擎：delta intent / base CAS / lock 守卫 / _rev 盖章 ──────────────────

def _valid_doc():
    return {
        "version": 5,
        "groups": [{"id": "wg-1", "name": "东部", "collapsed": False, "parentId": None}],
        "membership": {"layer-a": "wg-1"},
        "lockedLayerIds": ["layer-b"],
        "mode": "analyze",
    }


@pytest.mark.asyncio
async def test_engine_delta_applies_incrementally():
    engine = MapSpecLifecycleEngine()
    sid = _sid("v6_delta_1")
    await engine.apply_mutation(sid, SetWorkbenchStateIntent(doc=_valid_doc()), origin="user", expected_revision=0)
    res = await engine.apply_mutation(
        sid,
        PatchWorkbenchDeltaIntent(delta={"setGroups": [{"id": "wg-2", "name": "子组", "parentId": "wg-1"}]}),
        origin="user", expected_revision=1,
    )
    assert res.is_error is False
    doc = res.mapspec["workbench"]
    assert [g["id"] for g in doc["groups"]] == ["wg-1", "wg-2"]
    assert doc["membership"] == {"layer-a": "wg-1"}  # delta 未触碰
    assert doc["_rev"] == 2  # `_rev` 盖章 = 本次 mutation_revision
    # 全量校验在结果级复核：造环被拒（400 语义 = is_error）
    bad = await engine.apply_mutation(
        sid,
        PatchWorkbenchDeltaIntent(delta={"setGroups": [{"id": "wg-1", "parentId": "wg-2"}]}),
        origin="user", expected_revision=2,
    )
    assert bad.is_error is True and bad.error_code == "workbench_delta_invalid"


@pytest.mark.asyncio
async def test_engine_delta_rejects_dangling_membership_ref():
    engine = MapSpecLifecycleEngine()
    sid = _sid("v6_delta_2")
    await engine.apply_mutation(sid, SetWorkbenchStateIntent(doc=_valid_doc()), origin="user", expected_revision=0)
    res = await engine.apply_mutation(
        sid,
        PatchWorkbenchDeltaIntent(delta={"membershipSet": [{"layerId": "l9", "groupId": "wg-X"}]}),
        origin="user", expected_revision=1,
    )
    assert res.is_error is True and res.error_code == "workbench_delta_conflict"


@pytest.mark.asyncio
async def test_engine_base_workbench_revision_cas():
    engine = MapSpecLifecycleEngine()
    sid = _sid("v6_base_1")
    first = await engine.apply_mutation(
        sid, SetWorkbenchStateIntent(doc=_valid_doc(), base_workbench_revision=0),
        origin="user", expected_revision=0,
    )
    assert first.is_error is False
    assert first.mapspec["workbench"]["_rev"] == 1
    # 陈旧 base（仍 0）+ 新鲜 session revision → superseded（R1-C2 核心场景）
    other = await engine.apply_mutation(sid, SetViewIntent(center=[104, 30]), origin="user", expected_revision=1)
    assert other.is_error is False  # 无关 mutation 推进 revision 至 2
    stale = await engine.apply_mutation(
        sid, SetWorkbenchStateIntent(doc=_valid_doc(), base_workbench_revision=0),
        origin="user", expected_revision=2,
    )
    assert stale.superseded is True
    # 正确 base → 通过
    good = await engine.apply_mutation(
        sid,
        SetWorkbenchStateIntent(doc={**_valid_doc(), "mode": "explore"}, base_workbench_revision=1),
        origin="user", expected_revision=2,
    )
    assert good.is_error is False


@pytest.mark.asyncio
async def test_engine_agent_lock_guard_single_and_family():
    engine = MapSpecLifecycleEngine()
    sid = _sid("v6_lock_1")
    await engine.apply_mutation(sid, SetWorkbenchStateIntent(doc=_valid_doc()), origin="user", expected_revision=0)
    # agent 删除锁定层 → 拒绝（error_code=layer_locked）
    res = await engine.apply_mutation(sid, RemoveLayerIntent(layer_id="layer-b"), origin="agent")
    assert res.is_error is True and res.error_code == "layer_locked"
    # 显式 __ 物理层族同样拒绝；普通连字符不是族分隔符。
    res2 = await engine.apply_mutation(sid, RemoveLayerIntent(layer_id="layer-b__child"), origin="agent")
    assert res2.is_error is True and res2.error_code == "layer_locked"
    # agent upsert 锁定层（重建）→ 拒绝
    res3 = await engine.apply_mutation(
        sid, UpsertLayerIntent(layer={"id": "layer-b", "type": "circle", "source": "src-a", "paint": {"circle-color": "#fff"}}, source_data={"type": "FeatureCollection", "features": []}), origin="agent",
    )
    assert res3.is_error is True and res3.error_code == "layer_locked"
    # agent 操作未锁定层 → 放行（锁定集只拦目标层）。先建 layer-a（此时
    # 仅存在于 workbench.membership，spec.layers 无此层）。
    upsert_a = await engine.apply_mutation(
        sid, UpsertLayerIntent(layer={"id": "layer-a", "type": "circle", "source": "src-a", "paint": {"circle-color": "#fff"}}, source_data={"type": "FeatureCollection", "features": []}), origin="agent",
    )
    assert upsert_a.is_error is False
    res4 = await engine.apply_mutation(
        sid, PatchLayerPresentationIntent(layer_id="layer-a", visible=False), origin="agent",
    )
    assert res4.is_error is False
    # 用户路径不受限
    res5 = await engine.apply_mutation(
        sid, RemoveLayerIntent(layer_id="layer-b"), origin="user", expected_revision=res4.mutation_revision,
    )
    assert res5.is_error is False


@pytest.mark.asyncio
async def test_engine_agent_lock_guard_batch_path():
    engine = MapSpecLifecycleEngine()
    sid = _sid("v6_lock_2")
    # 建两层
    await engine.apply_mutation(
        sid, UpsertLayerIntent(layer={"id": "la", "type": "circle", "source": "src-a", "paint": {"circle-color": "#fff"}}, source_data={"type": "FeatureCollection", "features": []}), origin="agent",
    )
    await engine.apply_mutation(
        sid, UpsertLayerIntent(layer={"id": "lb", "type": "circle", "source": "src-a", "paint": {"circle-color": "#fff"}}, source_data={"type": "FeatureCollection", "features": []}), origin="agent",
    )
    await engine.apply_mutation(
        sid,
        SetWorkbenchStateIntent(
            doc={"version": 5, "groups": [], "membership": {}, "lockedLayerIds": ["lb"], "mode": "explore"},
        ),
        origin="user", expected_revision=2,
    )
    batch = await engine.apply_presentation_batch(
        sid,
        [PatchLayerPresentationIntent(layer_id="la", visible=False),
         PatchLayerPresentationIntent(layer_id="lb", visible=False)],
        origin="agent",
    )
    assert batch.committed is True
    statuses = {o.layer_id: o.status for o in batch.outcomes}
    assert statuses["la"] == "applied"
    assert statuses["lb"] == "refused"  # 锁定层在 batch 中被拒（不静默）
    assert "locked" in (next(o for o in batch.outcomes if o.layer_id == "lb").error_msg or "")


# ─── 门面挂钩：mutation → bus 事件 ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_facade_publishes_doc_and_op_events():
    from app.services.gis_world_state import apply_gis_mutation
    from app.services.collab.bus import bus

    engine = MapSpecLifecycleEngine()
    sid = _sid("v6_hook_1")
    received = []
    rm = await bus.add_local_listener(sid, received.append)
    try:
        res = await apply_gis_mutation(
            sid, SetWorkbenchStateIntent(doc=_valid_doc()),
            origin="user", actor="test", expected_revision=0, engine=engine,
        )
        assert res.is_error is False
    finally:
        rm()
    kinds = [(e["kind"], e["seq"]) for e in received]
    assert ("doc", 1) in kinds
    assert ("op", 1) in kinds  # seq = mutation_revision
    doc_event = next(e for e in received if e["kind"] == "doc")
    assert doc_event["data"]["doc"]["version"] == 5
    assert doc_event["data"]["actor"] == "test"


@pytest.mark.asyncio
async def test_facade_publishes_delta_and_presentation_events():
    from app.services.gis_world_state import apply_gis_mutation
    from app.services.collab.bus import bus

    engine = MapSpecLifecycleEngine()
    sid = _sid("v6_hook_2")
    await apply_gis_mutation(
        sid, UpsertLayerIntent(layer={"id": "la", "type": "circle", "source": "src-a", "paint": {"circle-color": "#fff"}}, source_data={"type": "FeatureCollection", "features": []}),
        origin="agent", actor="t", engine=engine,
    )
    await apply_gis_mutation(
        sid, SetWorkbenchStateIntent(doc=_valid_doc()),
        origin="user", actor="t", expected_revision=1, engine=engine,
    )
    received = []
    rm = await bus.add_local_listener(sid, received.append)
    try:
        res = await apply_gis_mutation(
            sid,
            PatchWorkbenchDeltaIntent(delta={"setGroups": [{"id": "wg-1", "collapsed": True}]}),
            origin="user", actor="t", expected_revision=2, engine=engine,
        )
        assert res.is_error is False
        pres = await apply_gis_mutation(
            sid, PatchLayerPresentationIntent(layer_id="la", visible=False),
            origin="user", actor="t", expected_revision=3, engine=engine,
        )
        assert pres.is_error is False
    finally:
        rm()
    kinds = [e["kind"] for e in received]
    assert "delta" in kinds and "presentation" in kinds
    delta_event = next(e for e in received if e["kind"] == "delta")
    assert delta_event["data"]["delta"]["setGroups"] == [{"id": "wg-1", "collapsed": True}]


@pytest.mark.asyncio
async def test_facade_superseded_publishes_nothing():
    from app.services.gis_world_state import apply_gis_mutation
    from app.services.collab.bus import bus

    engine = MapSpecLifecycleEngine()
    sid = _sid("v6_hook_3")
    received = []
    rm = await bus.add_local_listener(sid, received.append)
    try:
        res = await apply_gis_mutation(
            sid, SetWorkbenchStateIntent(doc=_valid_doc()),
            origin="user", actor="t", expected_revision=5, engine=engine,  # 错误 CAS
        )
        assert res.superseded is True
    finally:
        rm()
    assert received == []  # superseded ≠ 提交，零事件


# ─── ws_collab：认证矩阵 + hello/sync/ping + 扇出 ────────────────────────────

_TMPDIRS = []


@pytest.fixture(autouse=True)
def _restore_ws_state():
    import app.tools._utils as _utils
    import app.core.rate_limiter as rl_module

    snapshots = [
        (_utils, "async_db_session", getattr(_utils, "async_db_session", None)),
        (rl_module, "get_rate_limiter", getattr(rl_module, "get_rate_limiter", None)),
    ]
    yield
    for mod, attr, original in snapshots:
        setattr(mod, attr, original)
    import shutil
    for d in list(_TMPDIRS):
        shutil.rmtree(d, ignore_errors=True)
        _TMPDIRS.remove(d)


def _make_collab_app(sessions: list[tuple[str, str | None, str | None]]):
    """sessions: [(session_id, user_id, owner_token)]。"""
    import os
    import sqlite3
    import tempfile
    from contextlib import asynccontextmanager
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    import app.tools._utils as _utils
    import app.core.rate_limiter as rl_module
    from app.api.routes.ws_collab import router as collab_router
    from app.core.owner_tokens import owner_token_digest

    tmpdir = tempfile.mkdtemp()
    _TMPDIRS.append(tmpdir)
    db_path = os.path.join(tmpdir, "collab_ws_test.db")
    conn = sqlite3.connect(db_path)
    conn.execute("""CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, org_id INTEGER, username TEXT, email TEXT,
        password_hash TEXT, full_name TEXT, avatar_url TEXT, role TEXT,
        is_active INTEGER, email_verified INTEGER, last_login TEXT,
        login_count INTEGER, token_version INTEGER DEFAULT 0,
        created_at TEXT, updated_at TEXT
    )""")
    # F368：WS 认证与 HTTP 共用带组织状态的实时身份查询（LEFT JOIN organizations）。
    conn.execute("""CREATE TABLE IF NOT EXISTS organizations (
        id INTEGER PRIMARY KEY, is_active INTEGER
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
        id TEXT PRIMARY KEY, user_id TEXT, title TEXT, owner_token TEXT,
        created_at TEXT, updated_at TEXT
    )""")
    for sid, uid, otk in sessions:
        if uid is not None:
            conn.execute(
                "INSERT OR IGNORE INTO users (id, username, email, role, is_active, token_version) VALUES (?, 'u', 'e@x', 'viewer', 1, 0)",
                (uid,),
            )
        conn.execute(
            "INSERT INTO conversations (id, user_id, owner_token, title) VALUES (?, ?, ?, 't')",
            # Raw SQL bypasses OwnerTokenColumn's bind processor. Seed the
            # same one-way verifier a real ORM insert/migration persists.
            (sid, uid, owner_token_digest(otk) if otk is not None else None),
        )
    conn.commit()
    conn.close()

    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    @asynccontextmanager
    async def _session():
        async with factory() as s:
            yield s

    _utils.async_db_session = _session

    class _NoOpLimiter:
        async def is_allowed(self, *a, **kw):
            return True

    async def _stub():
        return _NoOpLimiter()

    rl_module.get_rate_limiter = _stub

    app = FastAPI()
    app.include_router(collab_router, prefix="/api/v1")
    return app


def _receive_hello(ws) -> dict:
    import json as _json

    while True:
        msg = _json.loads(ws.receive_text())
        if msg.get("event") == "hello":
            return msg
        if msg.get("event") == "presence_full":
            continue
        return msg


def test_collab_ws_auth_matrix():
    from app.core.auth import create_access_token

    app = _make_collab_app([
        ("sess-owned", "user-123", None),
        ("sess-anon", None, "tok-correct"),
        ("sess-legacy", None, None),
    ])
    client = TestClient(app)
    good = create_access_token({"sub": "user-123"})

    # 1) 无 token → 4001
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/ws/collab/sess-owned"):
            pass
    # 2) 认证用户连自己会话 → hello（带 clientId/revision）
    with client.websocket_connect(
        "/api/v1/ws/collab/sess-owned", subprotocols=["bearer", good]
    ) as ws:
        hello = _receive_hello(ws)
        assert hello["data"]["clientId"]
        assert hello["data"]["doc"] is None or isinstance(hello["data"]["doc"], dict)
    # 3) 认证用户连他人/不存在会话 → 4003
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/v1/ws/collab/sess-anon", subprotocols=["bearer", good]
        ):
            pass
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/v1/ws/collab/sess-missing", subprotocols=["bearer", good]
        ):
            pass
    # 4) 匿名正确 owner_token → 接受
    with client.websocket_connect(
        "/api/v1/ws/collab/sess-anon", subprotocols=["session", "tok-correct"]
    ) as ws:
        hello = _receive_hello(ws)
        assert hello["data"]["clientId"]
    # Reading the persisted database verifier must not grant transport access.
    from app.core.owner_tokens import owner_token_digest
    with pytest.raises(WebSocketDisconnect) as replay:
        with client.websocket_connect(
            "/api/v1/ws/collab/sess-anon",
            subprotocols=["session", owner_token_digest("tok-correct")],
        ):
            pass
    assert replay.value.code == 4003
    # 5) 匿名错误 token → 4003
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/v1/ws/collab/sess-anon", subprotocols=["session", "tok-wrong"]
        ):
            pass
    # 6) legacy NULL/NULL → 4003（#1109 fail-closed；任意 token 均拒）
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/v1/ws/collab/sess-legacy", subprotocols=["session", "any-token"]
        ):
            pass
    # 7) 未知 subprotocol → 4001
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/v1/ws/collab/sess-owned", subprotocols=["other", "x"]
        ):
            pass


def test_collab_ws_non_ascii_owner_token_closes_4003():
    """#1711: 非 ASCII owner_token → 干净 4003，而不是 TypeError 把 WS 打挂。

    hmac.compare_digest 对含非 ASCII 的 str 直接抛 TypeError —— 匿名协作者
    送一个非 ASCII token 就能让所有权守卫从 fail-closed（4003）变成未处理
    异常（服务端 500/1011 语义）。
    """
    app = _make_collab_app([("sess-anon-na", None, "tok-correct")])
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(
            "/api/v1/ws/collab/sess-anon-na",
            # httpx 只放行 ASCII str 头值；以 latin-1 字节送 subprotocol 头
            # （真实传输形态），服务端侧解回非 ASCII token。
            headers={"sec-websocket-protocol": b"session, t\xf6k-\xe9-wr\xf6ng"},
        ):
            pass
    assert exc_info.value.code == 4003


def test_collab_ws_ping_sync_roundtrip():
    from app.core.auth import create_access_token

    app = _make_collab_app([("sess-p", "user-123", None)])
    client = TestClient(app)
    good = create_access_token({"sub": "user-123"})
    with client.websocket_connect(
        "/api/v1/ws/collab/sess-p", subprotocols=["bearer", good]
    ) as ws:
        _receive_hello(ws)
        import json as _json

        ws.send_text(_json.dumps({"event": "ping"}))
        got = _json.loads(ws.receive_text())
        while got.get("event") != "pong":
            got = _json.loads(ws.receive_text())
        assert "revision" in got["data"]
        # sync：knownRevision 缺失 → 权威 doc 回放（replay 标记）
        ws.send_text(_json.dumps({"event": "sync", "data": {"knownRevision": 999}}))
        got = _json.loads(ws.receive_text())
        while got.get("event") != "doc":
            got = _json.loads(ws.receive_text())
        assert got["data"]["replay"] is True
        assert "revision" in got["data"]


def test_collab_ws_send_loop_drains_queue_to_socket():
    """扇出末段（_CollabConnection.send_loop）：bus listener 入队 → WS 帧落盘。

    与 test_bus_local_fanout_and_unsubscribe（总线→listener）拼接后即覆盖
    「发布 → 两连接各自收到」的完整扇出链，无需跨线程操纵真实 WS。
    """
    import asyncio
    import json as _json

    from app.api.routes.ws_collab import _CollabConnection, _make_listener

    class _FakeWS:
        def __init__(self):
            self.sent = []

        async def send_text(self, text):
            self.sent.append(text)

    async def _scenario():
        bus = CollabBus()
        fake1, fake2 = _FakeWS(), _FakeWS()
        conn1 = _CollabConnection(fake1, "sess-x", "c1", "u")
        conn2 = _CollabConnection(fake2, "sess-x", "c2", "u")
        conn1.send_task = asyncio.get_running_loop().create_task(conn1.send_loop())
        conn2.send_task = asyncio.get_running_loop().create_task(conn2.send_loop())
        rm1 = await bus.add_local_listener("sess-x", _make_listener(conn1))
        await bus.add_local_listener("sess-x", _make_listener(conn2))
        await bus.publish("sess-x", "op", {"revision": 7}, seq=7)
        await asyncio.sleep(0.05)
        rm1()
        await bus.publish("sess-x", "op", {"revision": 8}, seq=8)
        await asyncio.sleep(0.05)
        for conn in (conn1, conn2):
            conn.enqueue(None)  # 哨兵（enqueue 对 None 放行 closed 门）
            conn.closed = True
            await conn.send_task
        return fake1.sent, fake2.sent

    frames1_raw, frames2_raw = asyncio.run(_scenario())
    frames1 = [_json.loads(t) for t in frames1_raw]
    frames2 = [_json.loads(t) for t in frames2_raw]
    assert [f["data"]["revision"] for f in frames1] == [7]  # 退订后不再收
    assert [f["data"]["revision"] for f in frames2] == [7, 8]
    # 单扇出无双计：每连接各恰一份
    assert len(frames1) == 1 and len(frames2) == 2


def _strict_loads(text: str):
    """严格 JSON 解析：NaN/Infinity 字面量一律视为非法（浏览器同口径）。"""
    return json.loads(
        text, parse_constant=lambda name: (_ for _ in ()).throw(ValueError(name))
    )


def test_collab_ws_send_loop_drops_non_finite_frame():
    """#1733：扇出末段 allow_nan=False —— 非有限信封丢帧 + 日志，连接存活。

    入站 parse_constant + presence 白名单已挡两层，这里是对外最后一闸：
    万一穿透（如 ws_service 遗留直写通道写入的 doc），丢该帧而不是把非法
    JSON 发给浏览器（JSON.parse 抛错 = 静默丢帧）或把健康连接关掉。
    """
    import asyncio

    from app.api.routes.ws_collab import _CollabConnection

    class _FakeWS:
        def __init__(self):
            self.sent = []

        async def send_text(self, text):
            self.sent.append(text)

    async def _scenario():
        fake = _FakeWS()
        conn = _CollabConnection(fake, "sess-nan", "c1", "u")
        conn.send_task = asyncio.get_running_loop().create_task(conn.send_loop())
        conn.enqueue({"event": "op", "data": {"revision": 1}})
        conn.enqueue({"event": "presence", "data": {"viewport": {"lat": float("nan")}}})
        conn.enqueue({"event": "op", "data": {"revision": 2}})
        await asyncio.sleep(0.05)
        conn.enqueue(None)  # 哨兵
        conn.closed = True
        await conn.send_task
        return fake.sent

    sent = asyncio.run(_scenario())
    # NaN 帧被丢，前后正常帧照发（连接未被关闭）
    assert [_strict_loads(t)["data"]["revision"] for t in sent] == [1, 2]
    assert all("NaN" not in t for t in sent)


def test_collab_ws_inbound_non_finite_rejected():
    """#1733：入站 NaN/Infinity 字面量被拒（parse_constant）——不进 presence
    存储、不广播，连接照常存活（ping→pong）。

    没有 parse_constant 时 Python 的宽松 json.loads 会放行裸常量，presence
    viewport 白名单（isinstance float）再原样放行 → 全房间收到非法 JSON。
    """
    from app.core.auth import create_access_token
    from app.services.collab.presence import presence_registry

    sid = _sid("v6_nan_in")
    app = _make_collab_app([(sid, "user-123", None)])
    client = TestClient(app)
    good = create_access_token({"sub": "user-123"})
    with client.websocket_connect(
        f"/api/v1/ws/collab/{sid}", subprotocols=["bearer", good]
    ) as ws:
        _receive_hello(ws)
        # 合法 presence 先落库（flush 窗口后成为已知基线）
        ws.send_text(json.dumps({
            "event": "presence", "data": {"viewport": {"lat": 30.0, "lng": 104.0}},
        }))
        time.sleep(0.35)  # 越过 200ms 合并节流窗口
        # 连接建立时自身 join 也会回显一条 presence —— 找到 update 那条
        echo = _strict_loads(ws.receive_text())
        while echo.get("data", {}).get("action") != "update":
            assert echo.get("event") != "pong", "presence update 先于 pong 到达"
            echo = _strict_loads(ws.receive_text())
        assert echo["data"]["client"]["viewport"] == {"lat": 30.0, "lng": 104.0}

        # 恶意帧：裸 NaN / Infinity 字面量（严格 JSON 非法）
        ws.send_text('{"event":"presence","data":{"viewport":{"lat":NaN}}}')
        ws.send_text('{"event":"presence","data":{"viewport":{"lat":Infinity}}}')
        time.sleep(0.35)  # 若有毒帧被放行，flush 会在此窗口内广播
        ws.send_text(json.dumps({"event": "ping"}))
        got = _strict_loads(ws.receive_text())
        while got.get("event") != "pong":
            # 任何到达帧都必须是严格合法 JSON 且不得是非有限 presence 广播
            assert got.get("event") != "presence"
            got = _strict_loads(ws.receive_text())

        # presence 存储未被毒帧污染（仍为合法基线）
        records = presence_registry.snapshot_local(sid)
        viewports = [r["viewport"] for r in records if "viewport" in r]
        assert viewports == [{"lat": 30.0, "lng": 104.0}]


def test_presence_flush_task_cancelled_before_leave_heartbeat(monkeypatch):
    """P2 concurrency：_flush_presence 自行把 presence_flush_task 置 None 会让
    finally 丢失在飞任务的引用 —— 已取走 pending 的 flush 在 leave 之后仍会完成
    heartbeat + 广播 presence update（幽灵参与者）。槽位必须只由主循环写
    （done() 即空位），finally 取消的才是真正在飞的那个 task。
    """
    import asyncio
    import threading

    from starlette.websockets import WebSocketDisconnect

    from app.api.routes import ws_collab
    from app.core.auth import create_access_token
    from app.services.collab.presence import PresenceRegistry

    sid = _sid("v6_flush_cancel")
    # 复用 harness 的库/限流布置；本测试直驱 handler（不经 TestClient），
    # 以便在「flush 已取走 pending 且未完成」的精确时刻断开连接。
    _make_collab_app([(sid, "user-123", None)])
    token = create_access_token({"sub": "user-123"})

    entered = threading.Event()
    release = threading.Event()
    entered_calls = 0
    completed: list[str] = []
    orig_heartbeat = PresenceRegistry.heartbeat

    async def _gated_heartbeat(self, session_id, client_id, patch):
        nonlocal entered_calls
        entered_calls += 1
        if entered_calls == 2:
            # 第二个心跳 = 200ms 节流窗口的 flush task；卡住它，模拟其
            # await 期间主循环继续跑、连接随时可能断开。
            entered.set()
            await asyncio.get_running_loop().run_in_executor(None, release.wait)
        result = await orig_heartbeat(self, session_id, client_id, patch)
        completed.append(client_id)
        return result

    monkeypatch.setattr(PresenceRegistry, "heartbeat", _gated_heartbeat)

    class _FakeWS:
        def __init__(self):
            self.inbound: asyncio.Queue = asyncio.Queue()
            self.sent: list[str] = []
            self.headers = {"sec-websocket-protocol": f"bearer, {token}"}
            self.scope = {
                "subprotocols": ["bearer", token],
                "headers": [],
                "client": ("127.0.0.1", 1),
            }
            self.client = type("_Peer", (), {"host": "127.0.0.1"})()

        async def accept(self, subprotocol=None):
            pass

        async def receive_text(self):
            item = await self.inbound.get()
            if isinstance(item, BaseException):
                raise item
            return item

        async def send_text(self, text):
            self.sent.append(text)

        async def close(self, code=1000, reason=None):
            pass

    async def _scenario():
        ws = _FakeWS()
        handler = asyncio.create_task(ws_collab.collab_websocket(ws, sid))
        for _ in range(200):
            await asyncio.sleep(0.01)
            if any('"hello"' in frame for frame in ws.sent):
                break
        hello = json.loads(next(f for f in ws.sent if '"hello"' in f))
        client_id = hello["data"]["clientId"]

        # 首帧：窗口外 → 直接中继（心跳 #1，放行）
        ws.inbound.put_nowait(json.dumps(
            {"event": "presence", "data": {"viewport": {"lat": 30.0, "lng": 104.0}}}))
        # 次帧：落在 200ms 节流窗口内 → 建 flush task（心跳 #2 被卡）
        ws.inbound.put_nowait(json.dumps(
            {"event": "presence", "data": {"viewport": {"lat": 31.0, "lng": 105.0}}}))
        for _ in range(300):
            await asyncio.sleep(0.01)
            if entered.is_set():
                break
        assert entered.is_set(), "节流 flush task 未进入 heartbeat（测试布置失效）"
        assert len(completed) == 1, "首帧 presence 应已直接中继完成"

        # 断开：receive_text 抛 WebSocketDisconnect → finally 取消槽位 task
        ws.inbound.put_nowait(WebSocketDisconnect(1000))
        await asyncio.wait_for(handler, timeout=10.0)
        count_after_leave = len(completed)
        # 放行被卡的心跳：修复后任务已取消，这一次心跳绝不会完成
        release.set()
        await asyncio.sleep(0.3)
        assert len(completed) == count_after_leave, (
            "leave 之后仍有 presence flush 心跳完成 → 幽灵参与者"
            "（finally 漏取消在飞的 flush task）"
        )
        return client_id

    _sid_client = asyncio.run(_scenario())
    assert _sid_client


def test_hello_document_drops_non_finite_doc():
    """hello 内联 doc 的 allow_nan=False 必须有 try：非有限 doc → 丢内联。

    _hello_document 在 handler 的 try 之前求值（订阅总线 / send_task /
    presence join 之后）—— 无 try 时 ValueError 直接炸出 handler，
    listener/send_task/presence 全泄漏且该会话永远连不上。丢内联 doc
    后客户端经 sync 重取（sync 路径的 dumps 由 send_loop 兜底）。
    """
    from app.api.routes.ws_collab import _hello_document

    # 未修复代码在此抛 ValueError（不是返回 None）
    assert _hello_document(None) is None
    small = {"workbench": {"version": 1, "layers": ["l1"]}}
    assert _hello_document(small) is small
    for bad in (float("nan"), float("inf"), float("-inf")):
        assert _hello_document({"workbench": {"opacity": bad}}) is None
    # 深层嵌套的非有限值同样被丢（dumps 遍历全树）
    assert _hello_document(
        {"workbench": {"groups": [{"a": {"b": [1.0, float("nan")]}}]}}) is None


# ─── artifact 感知（W8）：投影端点 + 失效事件 ────────────────────────────────

@pytest.mark.asyncio
async def test_artifact_status_endpoint_projects_registry():
    """投影端点：登记 stale+valid 产物 → stale 优先、有界、零新真相。"""
    from fastapi import FastAPI as _FA
    from fastapi.testclient import TestClient as _TC
    from app.api.routes import mapspec_mutations as mm

    from app.services.artifact_registry import (
        mark_status,
        register_artifact,
    )

    sid = _sid("v6_art_1")

    await register_artifact(
        sid, artifact_id="ref:stale-1",
        producer_capability="buffer_analyst", producer_node="buffer_1",
        inputs=["ref:up-1"],
    )
    await mark_status(sid, "ref:stale-1", "stale")
    await register_artifact(sid, artifact_id="ref:valid-1")

    # ownership 依赖打桩（端点薄投影，所有权语义由既有依赖测试覆盖）
    class _Conv:
        id = sid
    app = _FA()
    app.include_router(mm.router, prefix="/api/v1")
    app.dependency_overrides[mm.require_owned_session] = lambda: _Conv()
    client = _TC(app)
    try:
        resp = client.get(f"/api/v1/chat/sessions/{sid}/workbench/artifact-status")
        assert resp.status_code == 200
        body = resp.json()
        assert body["staleCount"] == 1
        assert body["artifacts"][0]["artifactId"] == "ref:stale-1"  # stale 优先
        a = body["artifacts"][0]
        assert a["producerCapability"] == "buffer_analyst"
        assert a["inputs"] == ["ref:up-1"]
        assert "metadata" not in a  # 载荷有界
    finally:
        from app.services.session_data import session_data_manager as _sdm

        await _sdm.clear_session(sid)
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_ref_invalidation_publishes_artifact_event():
    """ref_lifecycle 失效 → bus artifact 事件（跨浏览器 stale 徽标）。"""
    from app.services.collab.bus import bus
    from app.services.ref_lifecycle import RefInvalidationReason, invalidate_ref_caches

    sid = _sid("v6_art_2")
    received = []
    rm = await bus.add_local_listener(sid, received.append)
    try:
        invalidate_ref_caches(sid, ["ref:zz-1"], RefInvalidationReason.OVERWRITE)
        # fire-and-forget task：让出事件循环一次
        import asyncio as _asyncio
        await _asyncio.sleep(0.05)
    finally:
        rm()
    artifact_events = [e for e in received if e["kind"] == "artifact"]
    assert len(artifact_events) == 1
    assert artifact_events[0]["data"]["refId"] == "ref:zz-1"
    assert artifact_events[0]["data"]["reason"] == "OVERWRITE"


def test_collab_auth_frame_credentials_never_enter_handshake():
    from app.core.auth import create_access_token

    application = _make_collab_app([("frame-session", "user-123", None)])
    with TestClient(application).websocket_connect(
        "/api/v1/ws/collab/frame-session", subprotocols=["auth-frame-v1"]
    ) as ws:
        ws.send_json({"type": "auth", "mode": "bearer", "token": create_access_token({"sub": "user-123"})})
        assert _receive_hello(ws)["event"] == "hello"


def test_collab_rejects_non_auth_first_frame():
    application = _make_collab_app([("frame-session-deny", "user-123", None)])
    with TestClient(application).websocket_connect(
        "/api/v1/ws/collab/frame-session-deny", subprotocols=["auth-frame-v1"]
    ) as ws:
        ws.send_json({"event": "ping"})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()


def test_full_collaboration_room_spectator_cannot_write_presence_or_leases(monkeypatch):
    from unittest.mock import AsyncMock
    from app.core.auth import create_access_token
    import app.api.routes.ws_collab as route
    app = _make_collab_app([("sess-full-readonly", "user-123", None)])
    join = AsyncMock(return_value=None)
    heartbeat = AsyncMock()
    acquire = AsyncMock(return_value={"granted": False})
    monkeypatch.setattr(route.presence_registry, "join", join)
    monkeypatch.setattr(route.presence_registry, "heartbeat", heartbeat)
    monkeypatch.setattr(route.lease_registry, "acquire", acquire)
    token = create_access_token({"sub": "user-123", "role": "viewer"})
    with TestClient(app).websocket_connect("/api/v1/ws/collab/sess-full-readonly", subprotocols=["bearer", token]) as websocket:
        assert _receive_hello(websocket)["event"] == "hello"
        websocket.send_json({"event": "presence", "data": {"label": "extra participant"}})
        websocket.send_json({"event": "lease_acquire", "data": {"lockKey": "layer:roads"}})
        websocket.send_json({"event": "ping"})
        while websocket.receive_json().get("event") != "pong":
            pass
    heartbeat.assert_not_awaited()
    acquire.assert_not_awaited()
