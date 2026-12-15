"""ADR-0342 WP3/WP4 — 会话分叉产品化 + 分叉对比端点与服务单测。

覆盖（任务书 Oracle：分叉 ≥8 + 对比 ≥4）：

分叉：创建（归属调用者）/ 检查点继承 unchanged（resumed）/
rebind_required（requires_replan）/ 检查点缺席（absent 如实）/
用量起点清零（成本不继承）/ 决策日志分叉点 / 幂等 / turn 不存在 typed
404 / 非本人 404。

对比：同族放行 / 决策日志「分叉后新增」口径 / 用量成本 delta /
跨族 typed 422 / other 越权 404。
"""
from __future__ import annotations

import contextlib
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import ChatTurnRuntime, Conversation

SRC = "sess-fork-src"
TURN = "turn-fork-0001"
USER = "u-fork-1"

_NOW = datetime(2026, 12, 13, 8, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _decision_log_redirect(monkeypatch, tmp_path):
    """决策日志全文件级重定向：分叉披露绝不落真实 logs/tool_decisions.jsonl。"""
    import app.services.chat.decision_log as dl

    monkeypatch.setattr(dl, "_LOG_PATH", tmp_path / "fork-decisions.jsonl")
    yield


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'session_fork.db'}",
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fac = async_sessionmaker(bind=eng, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _patched():
        async with fac() as db:
            yield db

    monkeypatch.setattr(db_mod, "async_db_session", _patched)
    yield fac
    await eng.dispose()


class _FakeSessionStore:
    """session_data_manager 的内存替身（fork meta / 检查点 alias 面）。"""

    def __init__(self) -> None:
        self._store: dict[str, dict[str, object]] = {}
        self._aliases: dict[str, dict[str, str]] = {}

    async def resolve_alias(self, session_id: str, ref_or_alias: str) -> str:
        return self._aliases.get(session_id, {}).get(ref_or_alias, ref_or_alias)

    async def store(self, session_id: str, data: object, prefix: str = "data") -> str:
        ref = f"ref:{prefix}-{uuid.uuid4().hex[:16]}"
        self._store.setdefault(session_id, {})[ref] = data
        return ref

    async def overwrite(self, session_id: str, ref_id: str, data: object,
                        *, expected_revision=None) -> bool:
        if ref_id in self._store.get(session_id, {}):
            self._store[session_id][ref_id] = data
            return True
        return False

    async def set_alias(self, session_id: str, ref_id: str, alias: str) -> None:
        self._aliases.setdefault(session_id, {})[alias] = ref_id

    async def delete_ref(self, session_id: str, ref_id: str) -> bool:
        """生产 delete_ref 同款语义（protocol 声明面）：删载荷 + 指向它的全部别名。"""
        existed = ref_id in self._store.get(session_id, {})
        self._store.get(session_id, {}).pop(ref_id, None)
        aliases = self._aliases.get(session_id, {})
        for alias in [a for a, r in aliases.items() if r == ref_id]:
            aliases.pop(alias)
        return existed

    async def get(self, session_id: str, ref_id_or_alias: str) -> object:
        ref = await self.resolve_alias(session_id, ref_id_or_alias)
        return self._store.get(session_id, {}).get(ref)


@pytest.fixture
def fake_store(monkeypatch):
    store = _FakeSessionStore()
    import app.services.chat.continuation_checkpoint as cc
    import app.services.session_data as sd

    monkeypatch.setattr(sd, "session_data_manager", store)
    monkeypatch.setattr(cc, "_default_store", lambda: store)
    return store


async def _seed_source(db_factory, *, with_turn: bool = True) -> None:
    async with db_factory() as db:
        db.add(Conversation(id=SRC, user_id=USER, title="source"))
        if with_turn:
            db.add(ChatTurnRuntime(
                session_id=SRC, turn_id=TURN,
                requested_model="glm-5.3", effective_model="glm-5.3",
                tokens_input=100, tokens_output=50, tokens_cache_read=0,
                tokens_cache_write=0, tokens_total=150, cost_total=None,
                cost_source="unknown", status="applied", created_at=_NOW,
            ))
        await db.commit()


def _checkpoint_payload(turn_id: str, *, revision: int = 4) -> dict:
    from app.services.chat.continuation_checkpoint import (
        CHECKPOINT_SCHEMA,
        CHECKPOINT_VERSION,
        content_fingerprint,
    )

    payload: dict = {
        "v": CHECKPOINT_VERSION,
        "schema": CHECKPOINT_SCHEMA,
        "session_id": SRC,
        "sequence": 3,
        "checkpoint_id": f"cc-{SRC[:12]}-c3-r{revision}",
        "task": {"goal_text": "goal", "goal_source": "plan",
                 "turn_id": turn_id},
        "completed": [{"step_id": "s1", "goal": "done", "evidence_ref": ""}],
        "pending": [{"step_id": "s2", "goal": "todo", "status": "pending",
                     "reason": "awaiting execution"}],
        "mapspec": {"revision": revision},
        "refs": [],
        "receipts": [],
        "unsettled": [],
        "user_locks": {"locked_layers": []},
        "jobs": [],
        "invalid_source_refs": [],
        "budget": {},
        "compaction": {},
        "source": "settle",
        "created_at": 1000.0,
        "fingerprint": "",
    }
    payload["fingerprint"] = content_fingerprint(payload)
    return payload


# ── WP3：分叉（服务层） ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fork_creates_session_owned_by_caller(db_factory, fake_store):
    """分叉创建新会话：fork- 前缀 id + 归属调用者 + 独立演进（零行起点）。"""
    await _seed_source(db_factory)
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        result = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
        assert result["forked"] is True
        assert result["idempotent"] is False
        fork_sid = result["session_id"]
        assert fork_sid.startswith("fork-")
        # 新会话行归属调用者
        conv = (await db.execute(
            __import__("sqlalchemy").select(Conversation).where(
                Conversation.id == fork_sid)
        )).scalar_one()
        assert conv.user_id == USER
        # 用量起点清零：新会话在三本账无行（sum=0，成本不继承）
        from app.services.chat.model_runtime.usage_ledger import (
            session_usage_summary,
        )

        summary = await session_usage_summary(db, fork_sid)
        assert int(summary["totals"]["total"]) == 0
        assert int(summary["cost_total_micro_usd"] or 0) == 0
        baseline = result["usage_baseline"]
        assert baseline["inherited"] is False
        assert baseline["cost_not_inherited"] is True
        assert baseline["source_at_fork"]["available"] is True


@pytest.mark.asyncio
async def test_fork_inherits_checkpoint_unchanged_resumed(db_factory, fake_store,
                                                          monkeypatch):
    """该 turn 的检查点在场且 map 证据在场相等 → restore=resumed（unchanged）。

    review P1-1：核验跑在 source 世界状态上（fork target 恒空态）——
    ``_mapspec_facts(source)=revision 4`` 与检查点 revision 4 相等才是
    证据在场的 unchanged。
    """
    await _seed_source(db_factory)
    from app.services.chat import continuation_checkpoint as cc

    await cc.save_continuation_checkpoint(SRC, _checkpoint_payload(TURN))

    async def _same_revision(session_id: str) -> dict:
        return {"revision": 4, "user_locks": {"locked_layers": []}}

    monkeypatch.setattr(cc, "_mapspec_facts", _same_revision)
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        result = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
    cont = result["continuation"]
    assert cont["restore"] == "resumed"
    assert cont["verdict"] == "unchanged"
    assert cont["map_verdict"] == "unchanged"
    assert cont["checkpoint_found"] is True
    fork_sid = result["session_id"]
    # 目标检查点按新身份重算（sequence=1、fork 事实键在场）
    saved = await cc.load_continuation_checkpoint(fork_sid)
    assert saved is not None and saved.get("sequence") == 1
    assert saved.get("checkpoint_id", "").startswith(f"cc-{fork_sid[:12]}")
    assert saved.get("fork", {}).get("source_session_id") == SRC
    assert saved.get("fork", {}).get("forked_from_turn") == TURN


async def _seed_extra_turns(db_factory, turn_ids) -> None:
    """为历史 turn 分叉用例补 ChatTurnRuntime 行（fork 的 turn 存在性前置）。"""
    async with db_factory() as db:
        for tid in turn_ids:
            db.add(ChatTurnRuntime(
                session_id=SRC, turn_id=tid,
                requested_model="glm-5.3", effective_model="glm-5.3",
                tokens_input=1, tokens_output=1, tokens_cache_read=0,
                tokens_cache_write=0, tokens_total=2, cost_total=None,
                cost_source="unknown", status="applied", created_at=_NOW,
            ))
        await db.commit()


@pytest.mark.asyncio
async def test_fork_from_retained_history_turn_resumed(db_factory, fake_store,
                                                       monkeypatch):
    """ADR-0344 WP2：保留期内的**历史** turn 分叉拿到真实恢复点。

    turn-hist 结算后又结算 turn-latest —— 历史 turn 的检查点不再被
    latest 覆写抹掉（ADR-0344 WP1 逐 turn 别名），分叉按恢复口径返回
    ``resumed``（latest fallback 无法解释该结果：latest 属于 turn-latest，
    只有逐 turn 别名能命中 turn-hist）。"""
    hist_turn = "turn-fork-hist"
    latest_turn = "turn-fork-latest"
    await _seed_source(db_factory)
    await _seed_extra_turns(db_factory, [hist_turn])
    from app.services.chat import continuation_checkpoint as cc

    await cc.save_continuation_checkpoint(SRC, _checkpoint_payload(hist_turn))
    await cc.save_continuation_checkpoint(SRC, _checkpoint_payload(latest_turn))

    async def _same_revision(session_id: str) -> dict:
        return {"revision": 4, "user_locks": {"locked_layers": []}}

    monkeypatch.setattr(cc, "_mapspec_facts", _same_revision)
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        result = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=hist_turn,
            user_id=USER, owner_token=None,
        )
    cont = result["continuation"]
    assert result["turn_id"] == hist_turn
    assert cont["restore"] == "resumed"
    assert cont["checkpoint_found"] is True
    assert cont["map_verdict"] == "unchanged"
    fork_sid = result["session_id"]
    saved = await cc.load_continuation_checkpoint(fork_sid)
    assert saved is not None and saved.get("sequence") == 1
    assert saved.get("fork", {}).get("forked_from_turn") == hist_turn
    assert saved.get("fork", {}).get("source_session_id") == SRC
    # 继承自历史 turn 的恢复点（非 latest 覆写面）
    assert cont["checkpoint_id"].startswith(f"cc-{fork_sid[:12]}")


@pytest.mark.asyncio
async def test_fork_beyond_retention_turn_absent(db_factory, fake_store):
    """ADR-0344 WP1/WP2：第 9 个逐 turn 检查点写入后最早的 turn 被清理
    —— 分叉该 turn 如实 ``absent``（checkpoint_absent_for_turn），分叉
    照常成立，不伪造恢复点；保留索引收敛到上限且 latest 不受影响。"""
    await _seed_source(db_factory)
    await _seed_extra_turns(db_factory, ["turn-ret-01"])
    from app.services.chat import continuation_checkpoint as cc
    from app.services.chat.continuation_checkpoint import (
        MAX_RETAINED_TURN_CHECKPOINTS,
        _load_turn_checkpoint_index,
        turn_checkpoint_alias,
    )

    for i in range(1, 10):
        await cc.save_continuation_checkpoint(
            SRC, _checkpoint_payload(f"turn-ret-{i:02d}"))
    # 保留上限收敛：索引只剩最近 8 个，最早的别名与 ref 已清理
    index = await _load_turn_checkpoint_index(SRC)
    assert len(index) == MAX_RETAINED_TURN_CHECKPOINTS
    assert "turn-ret-01" not in index
    assert await fake_store.resolve_alias(
        SRC, turn_checkpoint_alias("turn-ret-01")) \
        == turn_checkpoint_alias("turn-ret-01")
    latest = await cc.load_continuation_checkpoint(SRC)
    assert (latest.get("task") or {}).get("turn_id") == "turn-ret-09"

    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        result = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id="turn-ret-01",
            user_id=USER, owner_token=None,
        )
    cont = result["continuation"]
    assert cont["restore"] == "absent"
    assert cont["checkpoint_found"] is False
    assert cont["reason_code"] == "checkpoint_absent_for_turn"
    assert result["forked"] is True


@pytest.mark.asyncio
async def test_fork_verdict_unknown_disclosed_honestly(db_factory, fake_store):
    """map 证据缺席（两侧均无 revision）→ verdict=unknown 如实披露；
    计划可续作 → restore 仍为 resumed，但不冒充 unchanged（review P1-1）。"""
    await _seed_source(db_factory)
    from app.services.chat import continuation_checkpoint as cc

    await cc.save_continuation_checkpoint(SRC, _checkpoint_payload(TURN))
    # 不打 monkeypatch：source 无 mapspec → revision 证据缺席 → unknown
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        result = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
    cont = result["continuation"]
    assert cont["restore"] == "resumed"  # 计划 resumable（无漂移证据）
    assert cont["verdict"] == "unknown"  # 无证据不冒充 unchanged
    assert cont["map_verdict"] == "unknown"


@pytest.mark.asyncio
async def test_fork_checkpoint_rebind_required_disclosed(db_factory, fake_store,
                                                         monkeypatch):
    """mapspec 漂移 → restore=requires_replan（verdict=rebind_required 披露）。"""
    await _seed_source(db_factory)
    from app.services.chat import continuation_checkpoint as cc

    await cc.save_continuation_checkpoint(SRC, _checkpoint_payload(TURN))

    async def _drifted(session_id: str) -> dict:
        return {"revision": 9, "user_locks": {"locked_layers": []}}

    monkeypatch.setattr(cc, "_mapspec_facts", _drifted)
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        result = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
    cont = result["continuation"]
    assert cont["restore"] == "requires_replan"
    assert cont["verdict"] == "rebind_required"
    assert cont["map_verdict"] == "rebind_required"


@pytest.mark.asyncio
async def test_fork_absent_checkpoint_disclosed_honestly(db_factory, fake_store):
    """该 turn 无检查点（latest 属于其他 turn）→ restore=absent，分叉照常。"""
    await _seed_source(db_factory)
    from app.services.chat import continuation_checkpoint as cc

    # latest 检查点属于**另一个** turn —— 目标 turn 无检查点（历史不保留）
    await cc.save_continuation_checkpoint(SRC, _checkpoint_payload("turn-other"))
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        result = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
    cont = result["continuation"]
    assert cont["restore"] == "absent"
    assert cont["checkpoint_found"] is False
    assert cont["reason_code"] == "checkpoint_absent_for_turn"
    # 分叉会话仍然成立且无检查点写入（alias 纪律：不伪造恢复点）
    from app.services.chat import continuation_checkpoint as cc2

    assert await cc2.load_continuation_checkpoint(result["session_id"]) is None


@pytest.mark.asyncio
async def test_fork_records_decision_log_fork_point(db_factory, fake_store):
    """决策日志记录分叉点与来源会话（recovery_action=session_forked）。"""
    await _seed_source(db_factory)
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        result = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
    import app.services.chat.decision_log as dl

    records = [json.loads(line) for line in
               dl._LOG_PATH.read_text(encoding="utf-8").splitlines()
               if line.strip()]
    fork_records = [r for r in records
                    if r.get("recovery_action") == "session_forked"]
    assert len(fork_records) == 1
    rec = fork_records[0]
    assert rec["session_id"] == result["session_id"]
    args = rec["tool_args"]["fork"]
    assert args["source_session_id"] == SRC
    assert args["forked_from_turn"] == TURN
    assert args["fork_session_id"] == result["session_id"]


@pytest.mark.asyncio
async def test_fork_turn_not_found_typed_refused(db_factory, fake_store):
    """turn 不存在 → typed turn_not_found（不建会话行）。"""
    await _seed_source(db_factory)
    from app.services.chat.session_fork import (
        FORK_REFUSAL_TURN_NOT_FOUND,
        SessionForkRefused,
        fork_session_from_turn,
    )

    async with db_factory() as db:
        with pytest.raises(SessionForkRefused) as exc_info:
            await fork_session_from_turn(
                db, source_session_id=SRC, turn_id="turn-missing",
                user_id=USER, owner_token=None,
            )
    assert exc_info.value.code == FORK_REFUSAL_TURN_NOT_FOUND
    async with db_factory() as db:
        rows = (await db.execute(
            __import__("sqlalchemy").select(Conversation).where(
                Conversation.id.like("fork-%")
            )
        )).scalars().all()
        assert rows == [], "typed 拒绝不得留下会话行"


@pytest.mark.asyncio
async def test_fork_idempotent_same_turn_returns_existing(db_factory, fake_store):
    """同 (source, turn) 重复分叉 → 返回既有分叉（idempotent=true，零重复行）。"""
    await _seed_source(db_factory)
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        first = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
    async with db_factory() as db:
        second = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
    assert second["idempotent"] is True
    assert second["session_id"] == first["session_id"]
    async with db_factory() as db:
        rows = (await db.execute(
            __import__("sqlalchemy").select(Conversation).where(
                Conversation.id.like("fork-%")
            )
        )).scalars().all()
        assert len(rows) == 1


# ── WP3：分叉（端点层：auth / 404 语义） ──────────────────────────────────


def _fork_client(monkeypatch, db_factory, *, owned: bool):
    from app.api.routes import session_model_views as smv
    from app.core.auth import get_current_user, get_owner_token
    from app.core.database import get_async_db
    from app.services.auth_history_bridge import require_owned_session

    async def _owned():
        return object()

    async def _refused():
        raise HTTPException(status_code=404, detail="Session not found")

    async def _db():
        async with db_factory() as db:
            yield db

    app = FastAPI()
    app.include_router(smv.router)
    app.dependency_overrides[require_owned_session] = (
        _owned if owned else _refused)
    app.dependency_overrides[get_async_db] = _db
    app.dependency_overrides[get_current_user] = lambda: {"user_id": USER}
    app.dependency_overrides[get_owner_token] = lambda: None
    return TestClient(app)


@pytest.mark.asyncio
async def test_fork_endpoint_non_owner_rejected_404(monkeypatch, db_factory):
    """非本人（require_owned_session 同源守卫）→ 404 不泄漏存在性。"""
    await _seed_source(db_factory)
    client = _fork_client(monkeypatch, db_factory, owned=False)
    resp = client.post(f"/sessions/{SRC}/fork", json={"turn_id": TURN})
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Session not found"


@pytest.mark.asyncio
async def test_fork_endpoint_turn_not_found_maps_404(monkeypatch, db_factory,
                                                     fake_store):
    """端点层 typed 映射：turn_not_found → 404 + 结构化 detail。"""
    await _seed_source(db_factory)
    client = _fork_client(monkeypatch, db_factory, owned=True)
    resp = client.post(f"/sessions/{SRC}/fork", json={"turn_id": "turn-none"})
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "turn_not_found"


# ── WP4：分叉对比 ──────────────────────────────────────────────────────────


def _write_source_entries(entries: list[dict]) -> None:
    """向决策日志**追加** source 会话条目（不覆盖 fork 披露条目）。"""
    import app.services.chat.decision_log as dl

    dl._LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with dl._LOG_PATH.open("a", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


@pytest.mark.asyncio
async def test_compare_same_family_allowed_and_counts(db_factory, fake_store):
    """同族（source ↔ fork）对比放行：决策日志「分叉后新增」口径正确。"""
    await _seed_source(db_factory)
    real_now = datetime.now(timezone.utc)
    before_ts = (real_now - timedelta(hours=2)).isoformat(timespec="seconds")
    _write_source_entries([  # 分叉前：source 侧 2 条
        {"ts": before_ts, "session_id": SRC, "round": i,
         "tool_chosen": f"pre_tool_{i}", "result_quality": "ok",
         "recovery_action": None}
        for i in range(2)
    ])
    from app.services.chat.session_fork import (
        compare_fork_sessions,
        fork_session_from_turn,
    )

    async with db_factory() as db:
        forked = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
    # 分叉后 source 侧新增 3 条（ts 晚于分叉时刻；追加，保留 fork 披露条目）
    after_ts = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(
        timespec="seconds")
    _write_source_entries([
        {"ts": after_ts, "session_id": SRC, "round": 10 + i,
         "tool_chosen": f"post_tool_{i}", "result_quality": "ok",
         "recovery_action": None}
        for i in range(3)
    ])

    async with db_factory() as db:
        out = await compare_fork_sessions(
            db, session_id=SRC, other_session_id=forked["session_id"])
    assert out["family_root"] == SRC
    self_side = out["sessions"]["self"]
    other_side = out["sessions"]["other"]
    # 族根侧：分叉后新增 = ts ≥ 分叉时刻的条目（3 条；分叉前 2 条不计）
    assert self_side["decisions_after_fork"] == 3
    assert self_side["fork_meta"]["role"] == "family_root"
    # fork 侧：会话诞生即分叉点 → 自身全部条目（分叉披露 1 条 session_forked）
    assert other_side["decisions_after_fork"] == 1
    assert other_side["recent_after_fork"][0]["recovery_action"] == "session_forked"
    assert other_side["fork_meta"]["role"] == "fork"
    assert other_side["fork_meta"]["source_session_id"] == SRC
    assert other_side["fork_meta"]["forked_from_turn"] == TURN


@pytest.mark.asyncio
async def test_compare_usage_and_cost_delta(db_factory, fake_store):
    """用量与成本对比：两侧 totals 可见 + cost delta = other − self。"""
    await _seed_source(db_factory)
    from app.services.chat.session_fork import (
        compare_fork_sessions,
        fork_session_from_turn,
    )

    async with db_factory() as db:
        forked = await fork_session_from_turn(
            db, source_session_id=SRC, turn_id=TURN,
            user_id=USER, owner_token=None,
        )
        # 两侧各 seed 一条带成本的 turn 行
        db.add(ChatTurnRuntime(
            session_id=SRC, turn_id="turn-src-cost",
            requested_model="m", effective_model="m",
            tokens_input=1000, tokens_output=500, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=1500,
            cost_total=2000, cost_source="estimated", status="applied",
            created_at=_NOW,
        ))
        db.add(ChatTurnRuntime(
            session_id=forked["session_id"], turn_id="turn-fork-cost",
            requested_model="m", effective_model="m",
            tokens_input=100, tokens_output=50, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=150,
            cost_total=300, cost_source="estimated", status="applied",
            created_at=_NOW,
        ))
        await db.commit()

    async with db_factory() as db:
        out = await compare_fork_sessions(
            db, session_id=SRC, other_session_id=forked["session_id"])
    assert out["sessions"]["self"]["usage"]["available"] is True
    assert out["sessions"]["other"]["usage"]["available"] is True
    assert out["sessions"]["self"]["usage"]["cost_total_micro_usd"] == 2000
    assert out["sessions"]["other"]["usage"]["cost_total_micro_usd"] == 300
    assert out["cost_delta_micro_usd"] == 300 - 2000


@pytest.mark.asyncio
async def test_compare_family_mismatch_typed_422(db_factory, fake_store):
    """跨族对比 → typed fork_family_mismatch（端点层 422）。"""
    await _seed_source(db_factory)
    from app.services.chat.session_fork import (
        FORK_REFUSAL_FAMILY_MISMATCH,
        SessionForkRefused,
        compare_fork_sessions,
    )

    async with db_factory() as db:
        db.add(Conversation(id="sess-unrelated", user_id=USER))
        await db.commit()
    async with db_factory() as db:
        with pytest.raises(SessionForkRefused) as exc_info:
            await compare_fork_sessions(
                db, session_id=SRC, other_session_id="sess-unrelated")
    assert exc_info.value.code == FORK_REFUSAL_FAMILY_MISMATCH


@pytest.mark.asyncio
async def test_compare_other_not_owned_404(monkeypatch, db_factory, fake_store):
    """``other`` 存在但属他人 → 404（review P1-2：真实数据 + 真实生产谓词）。

    路径会话归 caller（require_owned_session override 提供归属事实），
    ``other`` 是他人会话 —— 端点函数体内直接调用的
    ``verify_session_owner`` 用真实实现打真实 DB，越权统一 404。
    """

    from app.api.routes import session_model_views as smv
    from app.core.auth import get_current_user_optional, get_owner_token
    from app.core.database import get_async_db
    from app.models.db_model import Conversation

    async with db_factory() as db:
        db.add(Conversation(id=SRC, user_id=USER))
        db.add(Conversation(id="sess-of-other", user_id="u-someone-else"))
        await db.commit()

    async def _owned():
        return object()  # 路径会话归属事实（端点不消费行内容）

    async def _db():
        async with db_factory() as db:
            yield db

    app = FastAPI()
    app.include_router(smv.router)
    app.dependency_overrides[smv.require_owned_session] = _owned
    app.dependency_overrides[get_async_db] = _db
    app.dependency_overrides[get_current_user_optional] = lambda: {
        "user_id": USER}
    app.dependency_overrides[get_owner_token] = lambda: None
    client = TestClient(app)
    resp = client.get(
        f"/sessions/{SRC}/fork-compare",
        params={"other": "sess-of-other"},
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Session not found"
