"""fork/tree 恢复产品入口单测（GOAL-20261209-P5 WP3，ADR-0337）。

三入口的接线语义（服务层 ``restore_continuation`` 本体的 8 用例在
``test_pi_continuation_restore.py``——本文件只钉**入口行为**）：

1. 工具动作 ``action="restore"``：source 缺席 typed blocked / 跨 owner
   typed refused（不区分存在性）/ 同 owner 经服务层 typed 四态透传 +
   wired 披露 + ``alias_inherited=false``；缺省 action 保持既有 inspect。
2. runtime ``?restore=1&source=``：source 缺席 typed blocked；越权/缺席
   统一 404（生产授权谓词）；同 owner absent 透传（continuation 加性键）。
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

SID = "sess-p5-restore-target"
SRC = "sess-p5-restore-source"

_RESTORE_VOCAB = ["resumed", "requires_replan", "absent", "blocked"]


def _service_result(outcome: str, **extra) -> dict:
    base = {
        "target_session_id": SID,
        "source_session_id": SRC,
        "restore": outcome,
        "restore_vocabulary": list(_RESTORE_VOCAB),
        "vendor_tree": {"supported": False, "reason_code": "tree_restore_unsupported"},
        "host_fork_entry": {
            "wired": True,
            "entries": [
                "tool_action:webgis_continuation_inspect:action=restore",
                "runtime:GET /chat/sessions/{id}/runtime?restore=1&source=",
                "panel:ContinuationPanel restore action",
            ],
            "note": "wired",
        },
        "alias_inherited": False,
    }
    base.update(extra)
    return base


# ── 工具动作（≥4） ──────────────────────────────────────────────────────────


def _registry():
    from app.tools.continuation_tools import register_continuation_tools
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    register_continuation_tools(reg)
    return reg


async def test_tool_restore_missing_source_typed_blocked(monkeypatch):
    """action=restore 且 source 缺席 → typed blocked（不伪造恢复）。"""
    async def _deny(*_a, **_k):
        raise AssertionError("ownership probe must not run without source")

    monkeypatch.setattr(
        "app.tools.continuation_tools._same_owner_source", _deny)
    payload = await _registry().dispatch(
        "webgis_continuation_inspect", {"action": "restore"}, session_id=SID)
    assert payload["restore"] == "blocked"
    assert payload["reason_code"] == "source_context_missing"
    assert payload["restore_vocabulary"] == _RESTORE_VOCAB


async def test_tool_restore_cross_owner_refused(monkeypatch):
    """跨 owner source → typed ``cross_owner_restore_refused``（与 404 同方向
    —— 不区分「不存在」与「他人会话」，杜绝存在性泄露）。"""
    async def _deny(_t, _s):
        return False

    monkeypatch.setattr(
        "app.tools.continuation_tools._same_owner_source", _deny)
    payload = await _registry().dispatch(
        "webgis_continuation_inspect",
        {"action": "restore", "source_session_id": SRC}, session_id=SID)
    assert payload["restore"] == "blocked"
    assert payload["reason_code"] == "cross_owner_restore_refused"


async def test_tool_restore_same_owner_passthrough_resumed(monkeypatch):
    """同 owner + 服务层 resumed → typed 透传 + wired 三入口披露 +
    ``alias_inherited=false``（所有权纪律）。"""
    async def _allow(_t, _s):
        return True

    async def _restore(target, source):
        assert target == SID and source == SRC
        return _service_result("resumed", checkpoint_id="cc-x-c1-r1",
                               verdict="unchanged")

    monkeypatch.setattr(
        "app.tools.continuation_tools._same_owner_source", _allow)
    monkeypatch.setattr(
        "app.services.chat.continuation_checkpoint.restore_continuation",
        _restore)
    payload = await _registry().dispatch(
        "webgis_continuation_inspect",
        {"action": "restore", "source_session_id": SRC}, session_id=SID)
    assert payload["restore"] == "resumed"
    assert payload["status"] == "resumed"
    assert payload["alias_inherited"] is False
    assert payload["host_fork_entry"]["wired"] is True
    assert len(payload["host_fork_entry"]["entries"]) == 3


async def test_tool_restore_same_owner_absent(monkeypatch):
    """同 owner 但 source 检查点缺席 → ``absent``（恢复照走、如实空位）。"""
    async def _allow(_t, _s):
        return True

    async def _restore(target, source):
        return _service_result("absent", checkpoint_found=False, verdict="absent")

    monkeypatch.setattr(
        "app.tools.continuation_tools._same_owner_source", _allow)
    monkeypatch.setattr(
        "app.services.chat.continuation_checkpoint.restore_continuation",
        _restore)
    payload = await _registry().dispatch(
        "webgis_continuation_inspect",
        {"action": "restore", "source_session_id": SRC}, session_id=SID)
    assert payload["restore"] == "absent"
    assert payload["checkpoint_found"] is False


async def test_tool_default_action_stays_inspect(monkeypatch):
    """缺省 action（未传）保持既有检视语义——恢复动作绝不静默接管。"""
    called = {"restore": 0}

    async def _restore(target, source):
        called["restore"] += 1
        return _service_result("resumed")

    monkeypatch.setattr(
        "app.services.chat.continuation_checkpoint.restore_continuation",
        _restore)
    payload = await _registry().dispatch(
        "webgis_continuation_inspect", {}, session_id="sess-none")
    assert "restore" not in payload or payload.get("status") != "resumed"
    assert called["restore"] == 0


# ── runtime 入口（≥3） ──────────────────────────────────────────────────────


def _client(monkeypatch, *, owned_source: bool):
    from app.api.routes import session_model_views as smv

    async def _verify(db, session_id, user_id=None, owner_token=None):
        # P3 清偿：stub 断言身份实参真实传入（route 若传错身份参数此处即红
        # ——不再是「忽略实参」的无效 stub）。
        assert user_id == "u1", f"route must forward caller identity, got {user_id!r}"
        assert owner_token is None
        if session_id == SRC and not owned_source:
            from fastapi import HTTPException, status

            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Session not found")
        return object()

    async def _usage(db, session_id, limit_turns=20):
        return {}

    monkeypatch.setattr(smv, "verify_session_owner", _verify)
    monkeypatch.setattr(smv, "session_usage_summary", _usage)

    from app.core.database import get_async_db
    from app.models.db_model import Conversation
    from app.services.auth_history_bridge import (
        get_current_user_optional,
        get_owner_token,
        require_owned_session,
    )

    async def _db():
        yield object()

    app = FastAPI()
    app.include_router(smv.router)
    app.dependency_overrides[require_owned_session] = (
        lambda: Conversation(id=SID))
    app.dependency_overrides[get_async_db] = _db
    app.dependency_overrides[get_current_user_optional] = lambda: {
        "user_id": "u1"}
    app.dependency_overrides[get_owner_token] = lambda: None
    return TestClient(app)


def _patch_restore(monkeypatch, outcome):
    async def _restore(target, source):
        return _service_result(outcome)

    monkeypatch.setattr(
        "app.services.chat.continuation_checkpoint.restore_continuation",
        _restore)


def test_runtime_restore_without_source_typed_blocked(monkeypatch):
    """``?restore=1`` 无 source → continuation.restore typed blocked。"""
    client = _client(monkeypatch, owned_source=False)
    resp = client.get(
        f"/sessions/{SID}/runtime", params={"restore": "1"})
    assert resp.status_code == 200
    restore = resp.json()["continuation"]["restore"]
    assert restore["restore"] == "blocked"
    assert restore["reason_code"] == "source_context_missing"


def test_runtime_restore_cross_owner_source_404(monkeypatch):
    """越权/缺席 source → 统一 404（存在性不泄露）。"""
    client = _client(monkeypatch, owned_source=False)
    resp = client.get(
        f"/sessions/{SID}/runtime", params={"restore": "1", "source": SRC})
    assert resp.status_code == 404


def test_runtime_restore_owned_source_absent_passthrough(monkeypatch):
    """同 owner + 检查点缺席 → continuation.restore=absent（加性键）。"""
    _patch_restore(monkeypatch, "absent")
    client = _client(monkeypatch, owned_source=True)
    resp = client.get(
        f"/sessions/{SID}/runtime",
        params={"restore": "1", "source": SRC})
    assert resp.status_code == 200
    body = resp.json()
    restore = body["continuation"]["restore"]
    assert restore["restore"] == "absent"
    assert restore["restore_vocabulary"] == _RESTORE_VOCAB
    # runtime 投影的既有面保持（usage_summary 加性键仍在）。
    assert "usage_summary" in body["continuation"]


# ── P3 清偿：_same_owner_source 直测（sqlite 假库驱动生产函数本体） ──────────


@pytest_asyncio.fixture
async def owner_db_env(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'owner.db'}",
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fac = async_sessionmaker(bind=eng, expire_on_commit=False)

    # 与真实 get_async_db 同签名（裸异步生成器——生产消费方用 gen.__anext__()
    # 驱动；不可用 @asynccontextmanager 包装，否则 __anext__ 不存在）。
    async def _patched():
        async with fac() as db:
            yield db

    monkeypatch.setattr(db_mod, "get_async_db", _patched)
    yield fac
    await eng.dispose()


@pytest.mark.asyncio
async def test_same_owner_source_production_predicate(owner_db_env):
    """工具层归属探针 = 生产授权谓词（``_authorize``）复用：同 user 放行 /
    他人与缺席拒绝 / 自恢复短路 / 匿名 token 匹配 / legacy NULL-NULL 拒绝。
    直接驱动 ``_same_owner_source`` 本体（含 get_async_db 生成器清理纪律）。"""
    from app.models.db_model import Conversation
    from app.tools.continuation_tools import _same_owner_source

    fac = owner_db_env
    rows = [
        Conversation(id="t-user", user_id="u1", owner_token=None),
        Conversation(id="s-user", user_id="u1", owner_token=None),
        Conversation(id="s-other", user_id="u2", owner_token=None),
        Conversation(id="t-anon", user_id=None, owner_token="tok-A"),
        Conversation(id="s-anon", user_id=None, owner_token="tok-A"),
        Conversation(id="s-anon-bad", user_id=None, owner_token="tok-B"),
        # legacy NULL/NULL（#1109）：生产谓词 fail-closed，探针必须拒绝。
        Conversation(id="s-legacy", user_id=None, owner_token=None),
    ]
    async with fac() as w:
        w.add_all(rows)
        await w.commit()

    assert await _same_owner_source("t-user", "s-user") is True       # 同 user
    assert await _same_owner_source("t-user", "s-other") is False     # 他人
    assert await _same_owner_source("t-user", "missing") is False     # 缺席
    assert await _same_owner_source("t-anon", "s-anon") is True       # 匿名 token 匹配
    assert await _same_owner_source("t-anon", "s-anon-bad") is False  # 匿名 token 不匹配
    assert await _same_owner_source("t-anon", "s-user") is False      # 匿名不可读 user 会话
    assert await _same_owner_source("t-user", "s-legacy") is False    # legacy NULL-NULL
    assert await _same_owner_source("missing-t", "s-user") is False   # target 缺席 fail closed
    assert await _same_owner_source("t-user", "t-user") is True       # 自恢复短路（零 DB）
