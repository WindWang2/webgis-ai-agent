"""ADR-0347 WP5 — 分叉族合并（fork-merge）端点与服务单测。

覆盖（任务书 Oracle ≥10：同族合并、决策追加与来源标注、产物血缘重建、
检查点不合并并披露、非同族拒绝、来源不存在、非本人拒绝、幂等、多来源、
空来源）：

- 决策日志按 ts 升序跨来源归并追加，``tool_args.fork_merge`` 标注来源
  会话与原始 ts；幂等 = per-source「内容+位置」指纹（重复合并不重复
  计入，同秒同工具真实重复不被误吞）；
- 用量与成本行复制（``ChatTurnRuntime.turn_id`` 唯一键幂等）；来源行
  只读不删；合并成本合计披露；
- 产物以来源登记为准（status / replaces / created_at / inputs 保留），
  血缘边随落地在 target 图中重建；同 id 幂等跳过；
- 续作检查点不合并：target 保持自己的检查点；对来源检查点给只读
  revalidate 披露（``checkpoint_merged=false`` 显式在场）；
- typed 拒绝：来源不存在 / 非本人 → 404；非分叉来源 / 跨族 / 自身 →
  422 ``fork_family_mismatch``；空来源列表 → 422（schema 拒绝）。
"""
from __future__ import annotations

import contextlib
import json
import uuid
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import ChatTurnRuntime, Conversation

ROOT = "sess-merge-root"
USER = "u-merge-1"
OTHER_USER = "u-merge-other"

_NOW = datetime(2026, 12, 16, 8, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _decision_log_redirect(monkeypatch, tmp_path):
    """决策日志全文件级重定向：合并披露绝不落真实 logs/tool_decisions.jsonl。"""
    import app.services.chat.decision_log as dl

    monkeypatch.setattr(dl, "_LOG_PATH", tmp_path / "merge-decisions.jsonl")
    yield


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'session_fork_merge.db'}",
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
    """session_data_manager 的内存替身（fork meta / 检查点 / 产物账本面）。"""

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


async def _seed_root(db_factory, *, session_id: str = ROOT,
                     user_id: str = USER) -> None:
    async with db_factory() as db:
        db.add(Conversation(id=session_id, user_id=user_id, title="root"))
        db.add(ChatTurnRuntime(
            session_id=session_id, turn_id=f"turn-{session_id[:12]}-t0",
            requested_model="glm-5.3", effective_model="glm-5.3",
            tokens_input=10, tokens_output=5, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=15, cost_total=None,
            cost_source="unknown", status="applied", created_at=_NOW,
        ))
        await db.commit()


async def _make_fork(db_factory, fake_store, *, turn_id: str) -> str:
    """先落 turn 行再从 ROOT 分叉（fork 的 turn 存在性前置走生产路径）。"""
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        db.add(ChatTurnRuntime(
            session_id=ROOT, turn_id=turn_id,
            requested_model="glm-5.3", effective_model="glm-5.3",
            tokens_input=1, tokens_output=1, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=2, cost_total=None,
            cost_source="unknown", status="applied", created_at=_NOW,
        ))
        await db.commit()
        result = await fork_session_from_turn(
            db, source_session_id=ROOT, turn_id=turn_id,
            user_id=USER, owner_token=None,
        )
    return str(result["session_id"])


async def _add_fork_turn(db_factory, fork_sid: str, turn_id: str,
                         *, cost: int | None = 700) -> None:
    async with db_factory() as db:
        db.add(ChatTurnRuntime(
            session_id=fork_sid, turn_id=turn_id,
            requested_model="glm-5.3", effective_model="glm-5.3",
            tokens_input=100, tokens_output=50, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=150, cost_total=cost,
            cost_source="provider" if cost else "unknown",
            status="applied", created_at=_NOW,
        ))
        await db.commit()


def _write_entries(session_id: str, entries: list[dict]) -> None:
    """向决策日志追加条目（不覆盖既有披露行）。"""
    import app.services.chat.decision_log as dl

    dl._LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with dl._LOG_PATH.open("a", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(json.dumps(
                {"session_id": session_id, **entry},
                ensure_ascii=False) + "\n")


def _read_entries(session_id: str) -> list[dict]:
    import app.services.chat.decision_log as dl

    if not dl._LOG_PATH.exists():
        return []
    out = []
    with dl._LOG_PATH.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("session_id") == session_id:
                out.append(rec)
    return out


async def _register_artifact(session_id: str, ref: str, **kw) -> None:
    from app.services.artifact_registry import register_artifact

    await register_artifact(session_id, artifact_id=ref, **kw)


# ── 服务层：同族合并 / 决策标注 / 血缘重建 / 检查点披露 ──────────────────


@pytest.mark.asyncio
async def test_merge_same_family_merges_three_faces(db_factory, fake_store):
    """同族合并：决策 + 用量 + 产物三面落地 target；totals 与报告一致。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-t1")
    await _add_fork_turn(db_factory, fork_sid, "turn-merge-t1a", cost=700)
    _write_entries(fork_sid, [{
        "ts": "2026-12-16T08:00:05+00:00", "round": 1, "user_message": "q",
        "active_domains": [], "from_plan": False, "subset_size": 3,
        "total_tools": 675, "tool_chosen": "query_local_poi",
        "tool_args": {}, "result_quality": "ok", "plan_step_matched": None,
    }])
    await _register_artifact(
        fork_sid, "ref:geojson-merge-1", producer_capability="poi_query",
        producer_tool="query_local_poi")

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        result = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    assert result["merged"] is True
    assert result["family_root"] == ROOT
    report = result["sources"][0]
    assert report["source_session_id"] == fork_sid
    assert report["idempotent"] is False
    # 决策：fork 诞生披露（session_forked）+ 测试写入 1 条 = 2
    assert report["decisions_merged"] == 2
    assert report["usage_turns_merged"] == 1
    assert report["usage_cost_micro_usd_merged"] == 700
    assert report["artifacts_merged"] == 1
    assert result["totals"] == {
        "decisions": 2, "usage_turns": 1, "usage_records": 0,
        "artifacts": 1,
    }
    # target 用量合计包含合并行（root 自有 15+2 + 合并行 150；服务层
    # commit 后跨会话可见）
    from app.services.chat.model_runtime.usage_ledger import (
        session_usage_summary,
    )

    summary = await session_usage_summary(db, ROOT)
    assert int(summary["totals"]["total"]) == 167


@pytest.mark.asyncio
async def test_merge_decisions_appended_by_ts_with_source_annotation(
        db_factory, fake_store):
    """决策日志按 ts 升序追加且逐条标注来源会话与原始 ts。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-t2")
    _write_entries(fork_sid, [
        {"ts": "2026-12-16T08:00:09+00:00", "round": 2, "user_message": "",
         "active_domains": [], "from_plan": False, "subset_size": 1,
         "total_tools": 675, "tool_chosen": "second_tool",
         "tool_args": {}, "result_quality": "empty",
         "plan_step_matched": None},
        {"ts": "2026-12-16T08:00:07+00:00", "round": 1, "user_message": "",
         "active_domains": [], "from_plan": False, "subset_size": 1,
         "total_tools": 675, "tool_chosen": "first_tool",
         "tool_args": {}, "result_quality": "ok",
         "plan_step_matched": None},
    ])
    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    merged = [e for e in _read_entries(ROOT)
              if e.get("recovery_action") != "session_merged"]
    # 3 条合并条目按原始 ts 升序。fork 诞生披露用真实时钟，硬编码条目
    # 是固定历史日期 —— 跨天后二者先后会变化，因此断言「按 original_ts
    # 排序」这一不变式，而非把 fork 披露钉死在首部（原测试的日期炸弹）。
    annotated = [e for e in merged
                 if isinstance(e.get("tool_args"), dict)
                 and "fork_merge" in (e.get("tool_args") or {})]
    pairs = [
        (str((e.get("tool_args") or {}).get("fork_merge", {}).get("original_ts") or ""),
         str(e["tool_chosen"]))
        for e in annotated
    ]
    tools = [tool for _ts, tool in pairs]
    assert sorted(tools) == ["first_tool", "second_tool", "session:sess-merge-root"]
    assert tools == [tool for _ts, tool in sorted(pairs)]
    for e in merged:
        fm = (e.get("tool_args") or {}).get("fork_merge") or {}
        if e["tool_chosen"] != "fork-merge":
            assert fm.get("source_session_id") == fork_sid
            # fork 诞生条目使用真实时钟：只要求 original_ts 是带时区的
            # ISO-8601 时间，不把测试钉死在某个具体日期。
            original_ts = datetime.fromisoformat(
                str(fm.get("original_ts") or "").replace("Z", "+00:00")
            )
            assert original_ts.tzinfo is not None


@pytest.mark.asyncio
async def test_merge_artifacts_rebuild_lineage_in_target(
        db_factory, fake_store):
    """产物血缘重建：pre-fork 产物已在 target，fork 产物（inputs 指向
    pre-fork ref）合并后 target 图中 lineage 闭包可达。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-t3")
    await _register_artifact(
        ROOT, "ref:geojson-root-base", producer_capability="poi_query",
        producer_tool="query_local_poi")
    await _register_artifact(
        fork_sid, "ref:heatmap-derived", artifact_type="density_surface",
        producer_capability="heatmap_render", producer_tool="heatmap_render",
        inputs=["ref:geojson-root-base"])

    from app.services.artifact_registry import ArtifactGraph, _load_records
    from app.services.session_data import session_data_manager

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        result = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    assert result["sources"][0]["artifacts_merged"] == 1
    records = await _load_records(ROOT, session_data_manager)
    assert "ref:heatmap-derived" in records
    graph = ArtifactGraph(records)
    lineage = graph.lineage("ref:heatmap-derived")
    assert lineage == ["ref:geojson-root-base"]
    # 合并条目归属 target（来源账本只读不删）
    assert records["ref:heatmap-derived"].session_id == ROOT


@pytest.mark.asyncio
async def test_merge_artifacts_preserve_source_registration(
        db_factory, fake_store):
    """「以来源登记为准」：终态 status 与 replaces 链原样保留，不被
    复活/改写。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-t4")
    await _register_artifact(
        fork_sid, "ref:geojson-old", producer_capability="poi_query")
    await _register_artifact(
        fork_sid, "ref:geojson-new", producer_capability="poi_query",
        inputs=["ref:geojson-old"])  # 同 capability 重注册 → old 自动 superseded
    from app.services.artifact_registry import _load_records
    from app.services.session_data import session_data_manager

    src_records = await _load_records(fork_sid, session_data_manager)
    assert src_records["ref:geojson-old"].status == "superseded"

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    tgt_records = await _load_records(ROOT, session_data_manager)
    assert tgt_records["ref:geojson-old"].status == "superseded"
    assert tgt_records["ref:geojson-old"].session_id == ROOT
    assert tgt_records["ref:geojson-new"].status == "valid"


@pytest.mark.asyncio
async def test_merge_checkpoint_not_merged_and_disclosed(
        db_factory, fake_store):
    """检查点不合并：target 保持自己的检查点；来源检查点只给只读
    revalidate 披露（checkpoint_merged=false 显式在场）。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-t5")
    from app.services.chat import continuation_checkpoint as cc

    await cc.save_continuation_checkpoint(
        ROOT, {"v": cc.CHECKPOINT_VERSION, "schema": cc.CHECKPOINT_SCHEMA,
               "session_id": ROOT, "sequence": 7,
               "checkpoint_id": "cc-root-keep-me", "task": {},
               "completed": [], "pending": [], "mapspec": {},
               "refs": [], "receipts": [], "unsettled": [],
               "user_locks": {"locked_layers": []}, "jobs": [],
               "invalid_source_refs": [], "budget": {}, "compaction": {},
               "source": "settle", "created_at": 1000.0, "fingerprint": ""})
    await cc.save_continuation_checkpoint(
        fork_sid, {"v": cc.CHECKPOINT_VERSION, "schema": cc.CHECKPOINT_SCHEMA,
                   "session_id": fork_sid, "sequence": 1,
                   "checkpoint_id": "cc-fork-should-not-migrate",
                   "task": {}, "completed": [], "pending": [],
                   "mapspec": {}, "refs": [], "receipts": [],
                   "unsettled": [], "user_locks": {"locked_layers": []},
                   "jobs": [], "invalid_source_refs": [], "budget": {},
                   "compaction": {}, "source": "settle",
                   "created_at": 1001.0, "fingerprint": ""})

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        result = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    disclosure = result["sources"][0]["checkpoint_revalidate"]
    assert disclosure["checkpoint_merged"] is False
    assert disclosure["status"] in {"ok", "blocked"}
    # target 检查点原封不动
    kept = await cc.load_continuation_checkpoint(ROOT)
    assert kept is not None
    assert kept.get("checkpoint_id") == "cc-root-keep-me"
    assert kept.get("sequence") == 7


# ── 幂等 ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_merge_idempotent_second_call_no_duplicates(
        db_factory, fake_store):
    """同一来源重复合并不重复计入：三面零增量 + 决策日志不加行。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-t6")
    await _add_fork_turn(db_factory, fork_sid, "turn-merge-t6a", cost=500)
    _write_entries(fork_sid, [{
        "ts": "2026-12-16T08:00:11+00:00", "round": 1, "user_message": "",
        "active_domains": [], "from_plan": False, "subset_size": 1,
        "total_tools": 675, "tool_chosen": "some_tool", "tool_args": {},
        "result_quality": "ok", "plan_step_matched": None,
    }])
    await _register_artifact(fork_sid, "ref:geojson-idem")

    from sqlalchemy import select

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        first = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
        assert first["sources"][0]["idempotent"] is False
        rows_after_first = (await db.execute(
            select(ChatTurnRuntime)
            .where(ChatTurnRuntime.session_id == ROOT)
        )).scalars().all()

        second = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
        rows_after_second = (await db.execute(
            select(ChatTurnRuntime)
            .where(ChatTurnRuntime.session_id == ROOT)
        )).scalars().all()

    report = second["sources"][0]
    assert report["idempotent"] is True
    assert report["decisions_merged"] == 0
    assert report["usage_turns_merged"] == 0
    assert report["artifacts_merged"] == 0
    assert len(rows_after_second) == len(rows_after_first)
    # 决策日志：合并条目（2）+ 合并事件（1）= 3，第二遍后仍 3
    assert len(_read_entries(ROOT)) == 3


@pytest.mark.asyncio
async def test_merge_idempotent_digest_distinguishes_real_duplicates(
        db_factory, fake_store):
    """同秒同工具同结果的真实重复条目不被幂等误吞（位置入指纹）。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-t7")
    dup = {"ts": "2026-12-16T08:00:13+00:00", "round": 1,
           "user_message": "", "active_domains": [], "from_plan": False,
           "subset_size": 1, "total_tools": 675,
           "tool_chosen": "same_tool_same_second", "tool_args": {},
           "result_quality": "ok", "plan_step_matched": None}
    _write_entries(fork_sid, [dict(dup), dict(dup)])
    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        result = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    # fork 诞生披露 1 + 两条真实重复 = 3 全部落账
    assert result["sources"][0]["decisions_merged"] == 3


# ── typed 拒绝 ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_merge_refuses_non_fork_source(db_factory, fake_store):
    """来源不是分叉会话（无 fork meta 的族根）→ 422 fork_family_mismatch。"""
    await _seed_root(db_factory)
    other_root = "sess-merge-other-root"
    await _seed_root(db_factory, session_id=other_root)
    from app.services.chat.session_fork import SessionForkRefused, \
        merge_fork_sessions

    async with db_factory() as db:
        with pytest.raises(SessionForkRefused) as exc:
            await merge_fork_sessions(
                db, session_id=ROOT, source_session_ids=[other_root],
                user_id=USER, owner_token=None,
            )
    assert exc.value.code == "fork_family_mismatch"


@pytest.mark.asyncio
async def test_merge_refuses_cross_family_source(db_factory, fake_store):
    """来源属于另一族（族根不等）→ 422 fork_family_mismatch。"""
    await _seed_root(db_factory)
    foreign_root = "sess-merge-foreign"
    await _seed_root(db_factory, session_id=foreign_root)
    foreign_fork = await _make_fork(
        db_factory, fake_store, turn_id="turn-foreign-t1")  # 假分叉自 ROOT
    # 上面 fork 的族根是 ROOT —— 真正跨族：把 foreign_fork 的 meta 改链到
    # foreign_root（直接落账另一族 meta，模拟他族分叉）。
    from app.services.chat.session_fork import (
        FORK_META_ALIAS,
        SessionForkRefused,
        _alias_set,
        _store_put,
        fork_family_root,
        merge_fork_sessions,
    )

    assert await fork_family_root(foreign_fork) == ROOT
    ref = await _store_put(foreign_fork, {
        "source_session_id": foreign_root, "forked_from_turn": "turn-x",
        "created_at": 1.0, "family_root": foreign_root,
    }, prefix="fork")
    assert ref
    await _alias_set(foreign_fork, ref, FORK_META_ALIAS)
    assert await fork_family_root(foreign_fork) == foreign_root

    async with db_factory() as db:
        with pytest.raises(SessionForkRefused) as exc:
            await merge_fork_sessions(
                db, session_id=ROOT, source_session_ids=[foreign_fork],
                user_id=USER, owner_token=None,
            )
    assert exc.value.code == "fork_family_mismatch"


@pytest.mark.asyncio
async def test_merge_refuses_missing_source_404(db_factory, fake_store):
    """来源不存在 → 404（存在性不泄漏）。"""
    await _seed_root(db_factory)
    from fastapi import HTTPException

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        with pytest.raises(HTTPException) as exc:
            await merge_fork_sessions(
                db, session_id=ROOT,
                source_session_ids=["sess-merge-ghost"],
                user_id=USER, owner_token=None,
            )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_merge_refuses_foreign_source_404(db_factory, fake_store):
    """来源属于他人（非本人）→ 404（存在性不泄漏）。"""
    await _seed_root(db_factory)
    foreign = "sess-merge-foreign-owner"
    await _seed_root(db_factory, session_id=foreign, user_id=OTHER_USER)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-t8")
    # 把 fork 的归属改成他人（模拟他人持有的同族分叉）
    async with db_factory() as db:
        row = (await db.execute(
            __import__("sqlalchemy").select(Conversation)
            .where(Conversation.id == fork_sid)
        )).scalar_one()
        row.user_id = OTHER_USER
        await db.commit()

    from fastapi import HTTPException

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        with pytest.raises(HTTPException) as exc:
            await merge_fork_sessions(
                db, session_id=ROOT, source_session_ids=[fork_sid],
                user_id=USER, owner_token=None,
            )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_merge_refuses_self_source(db_factory, fake_store):
    """来源 = 自身 → 422 fork_family_mismatch（不自我合并）。"""
    await _seed_root(db_factory)
    from app.services.chat.session_fork import SessionForkRefused, \
        merge_fork_sessions

    async with db_factory() as db:
        with pytest.raises(SessionForkRefused) as exc:
            await merge_fork_sessions(
                db, session_id=ROOT, source_session_ids=[ROOT],
                user_id=USER, owner_token=None,
            )
    assert exc.value.code == "fork_family_mismatch"


# ── 多来源 ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_merge_multiple_sources_interleaved_by_ts(
        db_factory, fake_store):
    """多来源单次合并：ts 升序跨来源归并；totals 求和。"""
    await _seed_root(db_factory)
    fork_a = await _make_fork(db_factory, fake_store,
                              turn_id="turn-multi-a")
    fork_b = await _make_fork(db_factory, fake_store,
                              turn_id="turn-multi-b")
    await _add_fork_turn(db_factory, fork_a, "turn-multi-a1", cost=100)
    await _add_fork_turn(db_factory, fork_b, "turn-multi-b1", cost=200)
    _write_entries(fork_a, [{
        "ts": "2026-12-16T08:01:00+00:00", "round": 1, "user_message": "",
        "active_domains": [], "from_plan": False, "subset_size": 1,
        "total_tools": 675, "tool_chosen": "a_tool", "tool_args": {},
        "result_quality": "ok", "plan_step_matched": None,
    }])
    _write_entries(fork_b, [{
        "ts": "2026-12-16T08:00:30+00:00", "round": 1, "user_message": "",
        "active_domains": [], "from_plan": False, "subset_size": 1,
        "total_tools": 675, "tool_chosen": "b_tool", "tool_args": {},
        "result_quality": "ok", "plan_step_matched": None,
    }])
    await _register_artifact(fork_a, "ref:geojson-multi-a")
    await _register_artifact(fork_b, "ref:geojson-multi-b")

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        result = await merge_fork_sessions(
            db, session_id=ROOT,
            source_session_ids=[fork_a, fork_b],
            user_id=USER, owner_token=None,
        )
    assert len(result["sources"]) == 2
    assert result["totals"]["decisions"] == 4  # 每来源：诞生披露 + 1 条
    assert result["totals"]["usage_turns"] == 2
    assert result["totals"]["artifacts"] == 2
    merged = [e for e in _read_entries(ROOT)
              if isinstance(e.get("tool_args"), dict)
              and "fork_merge" in (e.get("tool_args") or {})
              and e["tool_chosen"] not in ("fork-merge",)
              and not str(e["tool_chosen"]).startswith("session:")]
    order = [e["tool_chosen"] for e in merged]
    # b 来源 ts 更早 → b_tool 先落（跨来源按 ts 归并，非按输入顺序）；
    # fork 诞生披露条目（真实时钟 ts）不参与该断言。
    assert order == ["b_tool", "a_tool"]


# ── review 回归（独立 review P1-2 / P1-3 / P2-6 / P2-7 / P3-19） ──────────


@pytest.mark.asyncio
async def test_merge_validation_failure_does_not_lose_decisions(
        db_factory, fake_store):
    """P1-2：多来源调用在中途 404 时不得留下「已记账未落账」的指纹 ——
    校验全部前置，重试时先前来源的决策照常合并。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-review-t1")
    _write_entries(fork_sid, [{
        "ts": "2026-12-16T09:00:01+00:00", "round": 1, "user_message": "",
        "active_domains": [], "from_plan": False, "subset_size": 1,
        "total_tools": 675, "tool_chosen": "must_survive", "tool_args": {},
        "result_quality": "ok", "plan_step_matched": None,
    }])
    from fastapi import HTTPException

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        # [fork, ghost]：ghost 校验失败必须发生在任何 mutation 之前
        with pytest.raises(HTTPException) as exc:
            await merge_fork_sessions(
                db, session_id=ROOT,
                source_session_ids=[fork_sid, "sess-merge-ghost"],
                user_id=USER, owner_token=None,
            )
        assert exc.value.status_code == 404
    async with db_factory() as db:
        result = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    # 指纹未丢失 → 决策条目照常合并（fork 诞生披露 + must_survive = 2）
    assert result["sources"][0]["decisions_merged"] == 2


@pytest.mark.asyncio
async def test_merge_same_source_into_second_family_session(
        db_factory, fake_store):
    """P1-3：同一来源先后合并进同族的两个会话 —— 派生 id 掺 target，
    全局唯一约束不再 IntegrityError。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-review-t2")
    await _add_fork_turn(db_factory, fork_sid, "turn-review-t2a", cost=100)
    # 同族第二目标：ROOT 的另一个分叉（合并目标不必是族根 —— 真族根相等即可）
    fork_target = await _make_fork(db_factory, fake_store,
                                   turn_id="turn-review-t2b")
    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        first = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
        second = await merge_fork_sessions(
            db, session_id=fork_target, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    assert first["sources"][0]["usage_turns_merged"] == 1
    assert second["sources"][0]["usage_turns_merged"] == 1  # 不撞唯一键


@pytest.mark.asyncio
async def test_merge_depth2_fork_into_root_ok(db_factory, fake_store):
    """P2-6：depth ≥2 的分叉（真族根 = 链上行）可合并回族根，不再恒 422。"""
    await _seed_root(db_factory)
    fork_l1 = await _make_fork(db_factory, fake_store,
                               turn_id="turn-review-t3")
    # 再从 fork_l1 分叉出孙子（真实服务路径 → meta 链 L1→root）
    from app.services.chat.session_fork import fork_session_from_turn

    async with db_factory() as db:
        db.add(ChatTurnRuntime(
            session_id=fork_l1, turn_id="turn-review-t3b",
            requested_model="glm-5.3", effective_model="glm-5.3",
            tokens_input=1, tokens_output=1, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=2, cost_total=None,
            cost_source="unknown", status="applied", created_at=_NOW,
        ))
        await db.commit()
        result = await fork_session_from_turn(
            db, source_session_id=fork_l1, turn_id="turn-review-t3b",
            user_id=USER, owner_token=None,
        )
    fork_l2 = str(result["session_id"])
    _write_entries(fork_l2, [{
        "ts": "2026-12-16T09:10:00+00:00", "round": 1, "user_message": "",
        "active_domains": [], "from_plan": False, "subset_size": 1,
        "total_tools": 675, "tool_chosen": "grandchild_tool",
        "tool_args": {}, "result_quality": "ok",
        "plan_step_matched": None,
    }])
    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        merged = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_l2],
            user_id=USER, owner_token=None,
        )
    assert merged["sources"][0]["decisions_merged"] >= 2  # 诞生披露 + 写入


@pytest.mark.asyncio
async def test_merge_chain_does_not_repropagate_merged_rows(
        db_factory, fake_store):
    """P2-7：链式合并（S→F1，F2←S 同源）—— mg- 副本行不作为「来源
    事实」再传播，同一用量事实不逐级翻倍。"""
    await _seed_root(db_factory)
    fork_a = await _make_fork(db_factory, fake_store,
                              turn_id="turn-review-t4")
    fork_b = await _make_fork(db_factory, fake_store,
                              turn_id="turn-review-t5")
    await _add_fork_turn(db_factory, fork_a, "turn-review-t4a", cost=500)
    # fork_b 需有自己的原生行（mg- 副本不算来源事实）
    await _add_fork_turn(db_factory, fork_b, "turn-review-t5a", cost=300)
    from sqlalchemy import select

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        # S(fork_a) → fork_b：fork_b 得到一份 mg- 副本
        await merge_fork_sessions(
            db, session_id=fork_b, source_session_ids=[fork_a],
            user_id=USER, owner_token=None,
        )
        # fork_b → ROOT：fork_b 的账里有自己的 turn + mg- 副本
        result = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_b],
            user_id=USER, owner_token=None,
        )
        rows = (await db.execute(
            select(ChatTurnRuntime)
            .where(ChatTurnRuntime.session_id == ROOT)
        )).scalars().all()
    # 只有 fork_b 自己的 turn 被复制；fork_a 的事实不随链翻倍
    assert result["sources"][0]["usage_turns_merged"] == 1
    mg_rows = [r for r in rows if str(r.turn_id).startswith("mg-")]
    assert len(mg_rows) == 1


@pytest.mark.asyncio
async def test_merge_blank_source_ids_typed_422(db_factory, fake_store):
    """P3-19：全空白/纯空白列表 → typed 422，不伪装成空合并 200。"""
    await _seed_root(db_factory)
    from app.services.chat.session_fork import SessionForkRefused,         merge_fork_sessions

    async with db_factory() as db:
        with pytest.raises(SessionForkRefused) as exc:
            await merge_fork_sessions(
                db, session_id=ROOT,
                source_session_ids=["  ", ""],
                user_id=USER, owner_token=None,
            )
    assert exc.value.code == "fork_family_mismatch"


# ── 端点层 ────────────────────────────────────────────────────────────────


def _merge_client(monkeypatch, db_factory):
    from app.api.routes import session_model_views as smv
    from app.core.auth import get_current_user, get_owner_token
    from app.core.database import get_async_db
    from app.services.auth_history_bridge import require_owned_session

    async def _owned():
        return object()

    async def _db():
        async with db_factory() as db:
            yield db

    app = FastAPI()
    app.include_router(smv.router)
    app.dependency_overrides[require_owned_session] = _owned
    app.dependency_overrides[get_async_db] = _db
    app.dependency_overrides[get_current_user] = lambda: {"user_id": USER}
    app.dependency_overrides[get_owner_token] = lambda: None
    return TestClient(app)


@pytest.mark.asyncio
async def test_merge_endpoint_empty_source_list_rejected_422(
        monkeypatch, db_factory):
    """空来源列表 → 422（schema min_length=1）。"""
    await _seed_root(db_factory)
    client = _merge_client(monkeypatch, db_factory)
    resp = client.post(f"/sessions/{ROOT}/fork-merge",
                       json={"source_session_ids": []})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_merge_endpoint_success_and_report(monkeypatch, db_factory,
                                                 fake_store):
    """端点 happy path：200 + per-source 报告 + 合并事件落 target 决策日志。"""
    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-ep1")
    await _add_fork_turn(db_factory, fork_sid, "turn-merge-ep1a", cost=300)
    client = _merge_client(monkeypatch, db_factory)
    resp = client.post(
        f"/sessions/{ROOT}/fork-merge",
        json={"source_session_ids": [fork_sid]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["merged"] is True
    assert body["session_id"] == ROOT
    assert body["sources"][0]["source_session_id"] == fork_sid
    assert body["sources"][0]["checkpoint_revalidate"][
        "checkpoint_merged"] is False
    assert body["totals"]["usage_turns"] == 1
    # 合并事件（recovery_action=session_merged）落 target 决策日志
    assert any(e.get("recovery_action") == "session_merged"
               for e in _read_entries(ROOT))


@pytest.mark.asyncio
async def test_merge_endpoint_typed_refusal_maps_422(monkeypatch, db_factory,
                                                     fake_store):
    """端点 typed 映射：非同族来源 → 422 + 结构化 detail。"""
    await _seed_root(db_factory)
    other_root = "sess-merge-other-root-2"
    await _seed_root(db_factory, session_id=other_root)
    client = _merge_client(monkeypatch, db_factory)
    resp = client.post(
        f"/sessions/{ROOT}/fork-merge",
        json={"source_session_ids": [other_root]},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "fork_family_mismatch"


# ── ADR-0351 WP4：产物失败分型进入合并报告（不混入决策面） ─────────────────


@pytest.mark.asyncio
async def test_merge_report_itemizes_artifact_failures_separately(
        db_factory, fake_store):
    """冲突与缺失血缘输入逐件披露在 artifacts_failed；决策扫描面不携带
    产物失败（两类失败不混型）。"""
    from app.services.artifact_registry import (
        ARTIFACT_MERGE_SOURCE_ARTIFACT_MISSING,
        ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT,
    )

    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-artifact-fail-1")
    await _register_artifact(
        ROOT, "ref:geojson-conflict", producer_tool="target_tool")
    await _register_artifact(
        fork_sid, "ref:geojson-conflict", producer_tool="source_tool")
    await _register_artifact(
        fork_sid, "ref:heatmap-orphan", inputs=["ref:geojson-not-anywhere"])

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        result = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    report = result["sources"][0]
    codes = sorted(item["reason_code"] for item in report["artifacts_failed"])
    assert codes == sorted([
        ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT,
        ARTIFACT_MERGE_SOURCE_ARTIFACT_MISSING,
    ])
    assert report["artifacts_failure_counts"] == {
        ARTIFACT_MERGE_TARGET_REGISTRATION_CONFLICT: 1,
        ARTIFACT_MERGE_SOURCE_ARTIFACT_MISSING: 1,
    }
    assert report["artifacts_skipped_conflicts"] == 1
    assert report["artifacts_merged"] == 1  # orphan 登记仍复制，血缘失败单列
    assert "artifacts_failed" not in report["decision_log_scan"]
    assert "reason_code" not in report["decision_log_scan"]


@pytest.mark.asyncio
async def test_merge_report_itemizes_duplicate_lineage_edge(
        db_factory, fake_store):
    """血缘边重复在合并服务报告逐项可见，且目标账本保留来源登记事实。"""
    from app.services.artifact_registry import (
        ARTIFACT_MERGE_LINEAGE_EDGE_DUPLICATE,
        _load_records,
    )
    from app.services.session_data import session_data_manager

    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-artifact-fail-2")
    await _register_artifact(fork_sid, "ref:geojson-dup-base")
    await _register_artifact(
        fork_sid, "ref:heatmap-dup-child",
        inputs=["ref:geojson-dup-base", "ref:geojson-dup-base"])

    from app.services.chat.session_fork import merge_fork_sessions

    async with db_factory() as db:
        result = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    report = result["sources"][0]
    assert [item["reason_code"] for item in report["artifacts_failed"]] == [
        ARTIFACT_MERGE_LINEAGE_EDGE_DUPLICATE]
    item = report["artifacts_failed"][0]
    assert item["artifact_id"] == "ref:heatmap-dup-child"
    assert item["input"] == "ref:geojson-dup-base"
    records = await _load_records(ROOT, session_data_manager)
    assert records["ref:heatmap-dup-child"].inputs == [
        "ref:geojson-dup-base", "ref:geojson-dup-base"]


@pytest.mark.asyncio
async def test_merge_count_and_bookkeeping_survive_lineage_diagnostic_failure(
        db_factory, fake_store, monkeypatch):
    """ADR-0355 WP4：产物登记保存成功后诊断抛错，服务报告、totals 与
    merge-index 的计数都保持真实；诊断失败只以原因码披露。"""
    import app.services.artifact_registry as ar

    await _seed_root(db_factory)
    fork_sid = await _make_fork(db_factory, fake_store,
                                turn_id="turn-merge-artifact-diag-1")
    await _register_artifact(
        fork_sid, "ref:geojson-diagnostic-count", producer_tool="tool_a")

    def _boom(*args, **kwargs):
        raise RuntimeError("diagnostic projection corrupted")

    monkeypatch.setattr(ar, "_diagnose_lineage_failures", _boom)

    from app.services.chat.session_fork import (
        _load_merge_index,
        merge_fork_sessions,
    )

    async with db_factory() as db:
        result = await merge_fork_sessions(
            db, session_id=ROOT, source_session_ids=[fork_sid],
            user_id=USER, owner_token=None,
        )
    report = result["sources"][0]
    assert report["artifacts_merged"] == 1
    assert result["totals"]["artifacts"] == 1
    assert report["artifacts_lineage_diagnostics"] == {
        "available": False,
        "reason_code": "artifact_merge_diagnostic_failed",
    }
    assert report["artifacts_failure_counts"][
        "artifact_merge_diagnostic_failed"] == 1
    merge_state = await _load_merge_index(ROOT)
    assert merge_state[0]["last_artifacts_merged"] == 1
