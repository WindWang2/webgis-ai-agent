"""会话运行时只读工具的行为化 dispatch 测试（Quality V2 TOOL_UNTESTED 清账）。

四个工具此前只有服务层测试、工具名零测试引用：registry.dispatch 这一层
（参数模型 → 服务接缝 → 回执投影 → typed 拒绝）没有任何证据。这里经
真实 ``ToolRegistry.dispatch`` 验证：

- ``webgis_model_catalog``：真实目录构建（纯读，无 DB）；
- ``webgis_session_model_status`` / ``webgis_session_budget_status``：
  缺会话的诚实拒绝 + DB 接缝打桩后的回执投影；
- ``webgis_turn_context_receipt``：缺会话 / 无回执 / 历史 turn 缺失 /
  明细截断 / legacy 覆盖范围五态。

只读红线（M34）：四个工具都不接受任何写参数 —— 参数模型层面钉住。
"""

import contextlib
from types import SimpleNamespace

import pytest

from app.tools.registry import ToolRegistry
from app.tools.session_model_tools import register_session_model_tools
from app.tools.turn_context_tools import register_turn_context_tools

ITEM_PUBLIC_KEYS = {"id", "provider", "is_default", "available",
                    "unavailable_reason", "capabilities"}


@pytest.fixture
def registry():
    r = ToolRegistry()
    register_session_model_tools(r)
    register_turn_context_tools(r)
    return r


@contextlib.asynccontextmanager
async def _fake_db_session(receipt=None):
    """DB 接缝：只回一个 ``scalar_one_or_none`` 结果（最近 turn 回执）。"""

    class _Exec:
        # SQLAlchemy Result 语义：execute 可 await，scalar_* 是同步方法。
        def scalar_one_or_none(self):
            return receipt

    class _DB:
        async def execute(self, *_args, **_kwargs):
            return _Exec()

    yield _DB()


def _receipt(turn_id="t-9", assembly_mode="pi_turn", n_sources=60):
    return {
        "turn_id": turn_id,
        "receipt_id": f"rc-{turn_id}",
        "assembly_mode": assembly_mode,
        "policy_version": "tcp-v3",
        "digest": "sha256:abc",
        "status": "submitted",
        "disposition": "queued",
        "turn_outcome": "handled",
        "payload": {
            "sources": [{"source_id": f"s{i:03d}"} for i in range(n_sources)],
            "included": n_sources,
            "omitted": 1,
            "truncated": 0,
            "sources_total": n_sources + 1,
            "planned_tokens": 1200,
            "actual_tokens": 1100,
        },
    }


# ── webgis_model_catalog ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_model_catalog_dispatch_builds_real_catalog(registry):
    out = await registry.dispatch("webgis_model_catalog", {})
    assert isinstance(out["catalog_generation"], str) and out["catalog_generation"]
    assert out["thinking_controllable"] is False
    assert isinstance(out["items"], list)
    for item in out["items"]:
        # 公开投影：无凭证字段，能力来源显式。
        assert ITEM_PUBLIC_KEYS <= set(item)
        assert set(item["capabilities"]) >= {
            "context_window", "tool_calling", "reasoning", "cost_class", "source"}
    # 同一进程两次 dispatch 代际一致（确定性只读）。
    again = await registry.dispatch("webgis_model_catalog", {})
    assert again["catalog_generation"] == out["catalog_generation"]


@pytest.mark.asyncio
async def test_model_catalog_rejects_write_shaped_arguments(registry):
    out = await registry.dispatch(
        "webgis_model_catalog", {"allowlist": ["x"], "api_key": "k"})
    assert out["code"] == "VALIDATION_ERROR"


# ── webgis_session_model_status ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_session_model_status_without_session_is_honest(registry):
    out = await registry.dispatch("webgis_session_model_status", {})
    assert out == {"error": "session context unavailable"}


@pytest.mark.asyncio
async def test_session_model_status_projects_target_and_last_turn(registry, monkeypatch):
    import app.core.database as db_mod
    from app.services.chat.model_runtime import session_model_service

    pref = SimpleNamespace(mode="catalog", catalog_item_id="m-1",
                           thinking_level="low", revision=3)
    seen = {}

    async def fake_resolve(db, session_id):
        seen["session_id"] = session_id
        return {"pref": pref, "ok": True, "reason_code": "", "reason_detail": ""}

    monkeypatch.setattr(session_model_service, "resolve_session_target", fake_resolve)
    receipt = SimpleNamespace(
        turn_id="turn-7", status="completed", requested_model="m-1",
        effective_model="m-1", response_model="m-1-2026",
        thinking_requested="low", thinking_effective="low", complete=True)

    @contextlib.asynccontextmanager
    async def fake_session():
        async with _fake_db_session(receipt) as db:
            yield db

    monkeypatch.setattr(db_mod, "async_db_session", fake_session)

    out = await registry.dispatch("webgis_session_model_status", {}, session_id="sess-sm")
    assert seen["session_id"] == "sess-sm"
    assert out["preference"] == {
        "mode": "catalog", "model_id": "m-1",
        "thinking_level": "low", "revision": 3}
    assert out["target_ok"] is True
    # 服务器所有：调用方传入的 session_id 不得覆盖 dispatch 注入值。
    assert out["last_turn"] == {
        "turn_id": "turn-7", "status": "completed",
        "requested_model": "m-1", "effective_model": "m-1",
        "response_model": "m-1-2026", "thinking_requested": "low",
        "thinking_effective": "low", "complete": True}


@pytest.mark.asyncio
async def test_session_model_status_without_history_reports_null(registry, monkeypatch):
    import app.core.database as db_mod
    from app.services.chat.model_runtime import session_model_service

    pref = SimpleNamespace(mode="inherit", catalog_item_id=None,
                           thinking_level=None, revision=0)

    async def fake_resolve(db, session_id):
        return {"pref": pref, "ok": False, "reason_code": "catalog_changed",
                "reason_detail": "item missing"}

    monkeypatch.setattr(session_model_service, "resolve_session_target", fake_resolve)

    @contextlib.asynccontextmanager
    async def fake_session():
        async with _fake_db_session(None) as db:
            yield db

    monkeypatch.setattr(db_mod, "async_db_session", fake_session)

    out = await registry.dispatch("webgis_session_model_status", {}, session_id="sess-new")
    assert out["last_turn"] is None
    assert out["target_ok"] is False
    assert out["target_reason"] == "catalog_changed"
    assert out["target_detail"] == "item missing"


# ── webgis_session_budget_status ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_session_budget_status_without_session_is_honest(registry):
    out = await registry.dispatch("webgis_session_budget_status", {})
    assert out == {"error": "session context unavailable"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cap,expected_remaining",
    [(5000, 3500), (1000, 0), (None, None)],
)
async def test_session_budget_status_projects_cap_and_remaining(
    registry, monkeypatch, cap, expected_remaining,
):
    import app.core.database as db_mod
    from app.services.chat.model_runtime import session_model_prefs, usage_ledger

    calls = {}

    async def fake_summary(db, session_id, limit_turns=20):
        calls["summary"] = (session_id, limit_turns)
        return {"totals": {"input": 1000, "output": 500, "total": 1500},
                "turns": []}

    async def fake_cap(db, session_id):
        calls["cap"] = session_id
        return cap

    monkeypatch.setattr(usage_ledger, "session_usage_summary", fake_summary)
    monkeypatch.setattr(session_model_prefs, "effective_session_token_cap", fake_cap)

    @contextlib.asynccontextmanager
    async def fake_session():
        async with _fake_db_session() as db:
            yield db

    monkeypatch.setattr(db_mod, "async_db_session", fake_session)

    out = await registry.dispatch("webgis_session_budget_status", {}, session_id="sess-b")
    assert calls["summary"] == ("sess-b", 5)
    assert calls["cap"] == "sess-b"
    assert out["totals"]["total"] == 1500
    assert out["budget"] == {"token_cap": cap, "remaining": expected_remaining}


# ── webgis_turn_context_receipt ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_turn_context_receipt_without_session_is_typed(registry):
    out = await registry.dispatch("webgis_turn_context_receipt", {})
    assert out["success"] is False
    assert out["code"] == "SESSION_CONTEXT_UNAVAILABLE"


@pytest.mark.asyncio
async def test_turn_context_receipt_session_without_history(registry, monkeypatch):
    import app.services.turn_context_store as store

    async def no_receipts(session_id, limit=1):
        return []

    monkeypatch.setattr(store, "list_receipts", no_receipts)
    out = await registry.dispatch("webgis_turn_context_receipt", {}, session_id="sess-empty")
    assert out == {"session_id": "sess-empty", "coverage": "none",
                   "note": "本会话尚无持久回执。"}


@pytest.mark.asyncio
async def test_turn_context_receipt_latest_is_bounded_by_limit(registry, monkeypatch):
    import app.services.turn_context_store as store

    async def latest(session_id, limit=1):
        assert (session_id, limit) == ("sess-tc", 1)
        return [_receipt(n_sources=60)]

    async def never_get(session_id, turn_id):
        raise AssertionError("当前 turn 查询不应走 get_receipt")

    monkeypatch.setattr(store, "list_receipts", latest)
    monkeypatch.setattr(store, "get_receipt", never_get)

    out = await registry.dispatch(
        "webgis_turn_context_receipt", {"limit": 5}, session_id="sess-tc")
    assert out["turn_id"] == "t-9"
    assert out["coverage"] == "full"
    assert out["disposition"] == "queued"
    assert len(out["sources"]) == 5
    assert out["counts"] == {
        "included": 60, "omitted": 1, "truncated": 0,
        "sources_total": 61, "planned_tokens": 1200, "actual_tokens": 1100}
    # 回执是有界投影：不带 prompt 全文。
    assert not {"prompt", "messages", "system"} & set(out)


@pytest.mark.asyncio
async def test_turn_context_receipt_named_turn_missing_is_not_fabricated(
    registry, monkeypatch,
):
    import app.services.turn_context_store as store

    async def missing(session_id, turn_id):
        assert (session_id, turn_id) == ("sess-tc", "t-404")
        return None

    monkeypatch.setattr(store, "get_receipt", missing)
    out = await registry.dispatch(
        "webgis_turn_context_receipt", {"turn_id": "t-404"}, session_id="sess-tc")
    assert out["error"] == "receipt_not_found"
    assert out["turn_id"] == "t-404"
    assert "sources" not in out, "缺回执时不得补造清单"


@pytest.mark.asyncio
async def test_turn_context_receipt_legacy_turn_has_limited_coverage(registry, monkeypatch):
    import app.services.turn_context_store as store

    async def legacy(session_id, turn_id):
        return _receipt(turn_id=turn_id, assembly_mode="legacy", n_sources=2)

    monkeypatch.setattr(store, "get_receipt", legacy)
    out = await registry.dispatch(
        "webgis_turn_context_receipt", {"turn_id": "t-old"}, session_id="sess-tc")
    assert out["coverage"] == "limited"
    assert [s["source_id"] for s in out["sources"]] == ["s000", "s001"]
# ── 只读红线（M34）──────────────────────────────────────────────────────


READ_ONLY_TOOLS = {
    "webgis_model_catalog": set(),
    "webgis_session_model_status": set(),
    "webgis_session_budget_status": set(),
    "webgis_turn_context_receipt": {"turn_id", "limit"},
}


@pytest.mark.parametrize("name", sorted(READ_ONLY_TOOLS))
def test_read_only_tools_expose_no_write_parameters(registry, name):
    schemas = {s["function"]["name"]: s["function"] for s in registry.get_schemas()}
    properties = set(schemas[name]["parameters"]["properties"])
    # session_id 由 dispatch 注入（服务器所有），不出现在模型可见参数面。
    assert properties == READ_ONLY_TOOLS[name]
    desc = registry.descriptor(name)
    assert desc.side_effect.value == "pure"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(READ_ONLY_TOOLS))
async def test_read_only_tools_reject_write_shaped_arguments(registry, name):
    out = await registry.dispatch(
        name, {"allowlist": ["x"], "api_key": "k", "exclude_sources": ["s1"]},
        session_id="sess-ro")
    assert out["code"] == "VALIDATION_ERROR"
