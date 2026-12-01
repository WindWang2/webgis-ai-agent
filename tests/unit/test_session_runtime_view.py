"""WP4（GOAL-20261127-01）unit：GET /chat/sessions/{id}/runtime 聚合投影。

覆盖：账本 turn/budget 投影、健康表白名单投影、vendor session_stats 对账块
（可达 / 不可达诚实降级）、owner 归属走既有依赖（不重复实现）。
"""
from __future__ import annotations

import json

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.db_model import Base
from app.services.chat.model_runtime.usage_ledger import (
    TurnUsageCollector,
    persist_turn_records,
)


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'runtime.db'}",
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fac = async_sessionmaker(bind=eng, expire_on_commit=False)

    import contextlib

    @contextlib.asynccontextmanager
    async def _patched():
        async with fac() as db:
            yield db

    monkeypatch.setattr(db_mod, "async_db_session", _patched)
    yield fac
    await eng.dispose()


def _message_end_event(model="m-base", usage=None):
    return {
        "type": "message_end",
        "message": {
            "role": "assistant", "provider": "webgis", "model": model,
            "usage": usage or {"input": 12, "output": 8},
            "stopReason": "stop",
        },
    }


class _StubRpc:
    def __init__(self, fail=False, payload=None):
        self.fail = fail
        self.payload = payload or {"turns": 3, "totalTokens": {"input": 999}}

    async def request(self, cmd, data=None):
        if self.fail:
            raise RuntimeError("rpc down")
        return self.payload


@pytest.mark.asyncio
async def test_runtime_projection_full(db_factory, monkeypatch, clean_health):
    collector = TurnUsageCollector("s-rt", "t-rt", "run")
    collector.observe(_message_end_event())
    await persist_turn_records(
        collector,
        provider_retry_attempts=2,
        route_reason_codes="primary_cooldown:30s",
        last_provider_failure_kind="rate_limit",
        finalize=True,
    )

    from app.api.routes.session_model_views import get_session_runtime

    class _StubBridge:
        # R1-P1-1：worker 绑定/活动会话字段（对账块仅在本会话绑定时可用）
        _bound_gis_session_id = "s-rt"
        _active_turn_sid = None

        # GOAL-20261130-01 WP5：epoch 投影读取的 spawn 锚定字段（v2 dump 形态
        # —— 无代际事实 → unknown，诚实降级）
        rpc_spawn_surface_generation = ""

        class rpc:  # noqa: N801
            spawn_surface_generation = ""
            spawn_config_generation = ""

            @staticmethod
            async def request(cmd, data=None):
                assert cmd == "get_session_stats"
                return {"totalMessages": 3, "toolCalls": 1,
                        "tokens": {"input": 999, "output": 5},
                        "sessionFile": "/srv/x.jsonl", "sessionId": "v-1",
                        "unknown_vendor_key": {"deep": {"nested": 1}}}

        def is_alive(self) -> bool:
            return True

    async def _fake_bridge(session_id=None, extension_paths=None):
        return _StubBridge()

    import app.agent_pi_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)
    clean_health.record_failure("webgis", "m-base", kind="rate_limit")

    async with db_factory() as db:
        resp = await get_session_runtime("s-rt", _conv=None, db=db)
    payload = json.loads(resp.model_dump_json())
    assert payload["session_id"] == "s-rt"
    turn = payload["turns"][-1]
    assert turn["provider_retry_attempts"] == 2
    assert turn["route_reason_codes"] == ["primary_cooldown:30s"]
    assert turn["last_provider_failure_kind"] == "rate_limit"
    assert payload["vendor_session_stats"]["available"] is True
    stats = payload["vendor_session_stats"]["stats"]
    assert stats["totalMessages"] == 3
    # GOAL-20261130-01 WP5：能力代际块 —— 用户级只有两个闭词表状态词，
    # 无指纹/worker 计数；v2 dump 形态（无 spawn 事实）→ unknown 诚实降级。
    epoch = payload["capability_epoch"]
    assert epoch["available"] is True
    assert set(epoch.keys()) == {"available", "surface_state", "config_state"}
    assert epoch["surface_state"] == "unknown"
    assert epoch["config_state"] == "unknown"
    # R1-P2-2：路径/内部 id/白名单外字段都不出 API 面
    assert "sessionFile" not in stats and "sessionId" not in stats
    assert "unknown_vendor_key" not in stats
    assert "webgis/m-base" in payload["provider_health"]
    health_entry = payload["provider_health"]["webgis/m-base"]
    assert set(health_entry) <= {
        "available", "cooldown_remaining_s", "consecutive_failures",
        "last_failure_kind", "rate_limited_recently", "capability_mismatch",
        "last_latency_bucket", "total_success", "total_failure",
    }
    assert payload["budget"]["cap"] is None  # 无预算控制如实 unlimited


@pytest.mark.asyncio
async def test_runtime_projection_vendor_unavailable_degrades_honestly(
    db_factory, monkeypatch, clean_health,
):
    collector = TurnUsageCollector("s-rt2", "t-rt2", "run")
    collector.observe(_message_end_event())
    await persist_turn_records(collector, finalize=True)

    from app.api.routes.session_model_views import get_session_runtime

    async def _fake_bridge(session_id=None, extension_paths=None):
        raise RuntimeError("bridge pool down")

    import app.agent_pi_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)
    async with db_factory() as db:
        resp = await get_session_runtime("s-rt2", _conv=None, db=db)
    payload = resp.model_dump()
    assert payload["vendor_session_stats"]["available"] is False
    assert payload["vendor_session_stats"]["reason"]  # 诚实原因码
    assert payload["turns"][-1]["turn_id"] == "t-rt2"


@pytest.mark.asyncio
async def test_runtime_vendor_stats_rejects_unbound_or_foreign_session(
    db_factory, monkeypatch, clean_health,
):
    """R1-P1-1：vendor stats 是 worker 当前绑定会话的统计 —— 绑定不匹配/
    他人会话在飞时必须拒答，绝不把别的 owner 会话用量当对账块返回。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.api.routes.session_model_views import get_session_runtime

    class _StubBridge:
        def __init__(self, bound, active):
            self._bound_gis_session_id = bound
            self._active_turn_sid = active
            self.rpc = SimpleNamespace(request=AsyncMock(return_value={"totalMessages": 99}))

    import app.agent_pi_bridge as bridge_mod

    cases = [
        ("foreign_bound", _StubBridge("someone-else", None), "session_not_bound"),
        ("worker_busy", _StubBridge("s-rt3", "other-active"), "worker_busy"),
    ]
    for name, bridge, reason in cases:
        async def _fake(session_id=None, extension_paths=None, _b=bridge):
            return _b

        monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake)
        async with db_factory() as db:
            resp = await get_session_runtime("s-rt3", _conv=None, db=db)
        payload = resp.model_dump()
        assert payload["vendor_session_stats"] == {
            "available": False, "reason": reason,
        }, (name, payload["vendor_session_stats"])
        bridge.rpc.request.assert_not_awaited()


@pytest.mark.asyncio
async def test_runtime_vendor_stats_whitelisted_projection(
    db_factory, monkeypatch, clean_health,
):
    """R1-P2-2：sessionFile/sessionId 不出 API 面；数值字段保留。"""
    from app.api.routes.session_model_views import get_session_runtime

    class _StubBridge:
        _bound_gis_session_id = "s-rt4"
        _active_turn_sid = None

        class rpc:  # noqa: N801
            @staticmethod
            async def request(cmd, data=None):
                return {
                    "sessionFile": "/srv/secret/path/session.jsonl",
                    "sessionId": "vendor-internal-id",
                    "totalMessages": 7,
                    "tokens": {"input": 10, "output": 5},
                    "toolCalls": 2,
                }

    import app.agent_pi_bridge as bridge_mod

    async def _fake(session_id=None, extension_paths=None):
        return _StubBridge()

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake)
    async with db_factory() as db:
        resp = await get_session_runtime("s-rt4", _conv=None, db=db)
    stats = resp.model_dump()["vendor_session_stats"]["stats"]
    assert "sessionFile" not in stats and "sessionId" not in stats
    assert stats["totalMessages"] == 7
    assert stats["tokens"] == {"input": 10, "output": 5}


def _foreign_session_stderr_ring():
    """worker 级 stderr 环的典型内容：他会话 turn 留下的 provider 观测行、
    模型回退行、扩展文本（池默认 1 —— 所有会话共用一个 worker，环跨会话
    累计），以及一条进程级 models.json 配置诊断。"""
    from app.services.chat.pi_rpc_client import PiStderrDiagnostics

    ring = PiStderrDiagnostics()
    for raw in (
        "[webgis-tools][provider-obs] status=401 retry_after=-",
        "Error: model fallback engaged (tenant-b-gpt -> webgis/tenant-b-other)",
        "[webgis-tools] setActiveTools failed (FOREIGN_RAW_MARKER)",
        "Warning: models.json error: Invalid models.json schema:",
        "  - providers.webgis.models.0.contextWindow: must be number",
        "File: /srv/private/.pi/agent/models.json",
    ):
        ring.record(raw)
    return ring


_FOREIGN_RAW_MARKERS = (
    "status=401", "provider-obs", "tenant-b-gpt", "tenant-b-other",
    "FOREIGN_RAW_MARKER", "/srv/private",
)


@pytest.mark.asyncio
async def test_runtime_vendor_diagnostics_typed_only_for_unbound_session(
    db_factory, monkeypatch, clean_health,
):
    """GOAL-20261128-01 R1-P1-1：stderr 环是 worker 进程级累计状态 ——
    非绑定会话不得拿到原始行/状态码/模型 id，只拿 typed 配置诊断块
    （进程级，对所有会话同样生效，故与 vendor_session_stats 的会话专属
    门控不同：stats 拒答、配置诊断照发）。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.api.routes.session_model_views import get_session_runtime

    bridge = SimpleNamespace(
        _bound_gis_session_id="someone-else",
        _active_turn_sid=None,
        rpc=SimpleNamespace(
            request=AsyncMock(return_value={"totalMessages": 99}),
            stderr_diagnostics=_foreign_session_stderr_ring(),
        ),
    )

    async def _fake(session_id=None, extension_paths=None):
        return bridge

    import app.agent_pi_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake)
    async with db_factory() as db:
        resp = await get_session_runtime("s-rt5", _conv=None, db=db)
    payload = json.loads(resp.model_dump_json())
    diag = payload["vendor_diagnostics"]
    assert diag["available"] is True
    assert diag["window_lines"] == 6
    assert diag["vendor_diagnostic_lines"] == 2
    assert diag["models_config"] == {
        "category": "schema_invalid",
        "severity": "warning",
        "detail": [
            "- providers.webgis.models.0.contextWindow: must be number",
            "File: <path>",
        ],
    }
    # 会话专属数据仍被既有门控拒答（对照），且未为 stats 发起 RPC
    assert payload["vendor_session_stats"] == {
        "available": False, "reason": "session_not_bound",
    }
    bridge.rpc.request.assert_not_awaited()
    # 整个响应不得携带环内任何原始行文本；原始环键不存在
    assert "recent" not in diag
    blob = json.dumps(payload, ensure_ascii=False)
    for marker in _FOREIGN_RAW_MARKERS:
        assert marker not in blob, marker


@pytest.mark.asyncio
async def test_runtime_vendor_diagnostics_bound_session_gets_same_typed_block(
    db_factory, monkeypatch, clean_health,
):
    """绑定会话拿到的是同一个 typed 块 —— 绑定不改变「原始行不出进程」
    （环跨会话累计，绑定门控本身挡不住被绑定会话读到此前他会话的行）。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.api.routes.session_model_views import get_session_runtime

    bridge = SimpleNamespace(
        _bound_gis_session_id="s-rt6",
        _active_turn_sid=None,
        rpc=SimpleNamespace(
            request=AsyncMock(return_value={"totalMessages": 3}),
            stderr_diagnostics=_foreign_session_stderr_ring(),
        ),
    )

    async def _fake(session_id=None, extension_paths=None):
        return bridge

    import app.agent_pi_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake)
    async with db_factory() as db:
        resp = await get_session_runtime("s-rt6", _conv=None, db=db)
    payload = json.loads(resp.model_dump_json())
    assert payload["vendor_session_stats"]["available"] is True
    assert payload["vendor_diagnostics"]["available"] is True
    assert payload["vendor_diagnostics"]["models_config"]["detail"][-1] == "File: <path>"
    blob = json.dumps(payload, ensure_ascii=False)
    for marker in _FOREIGN_RAW_MARKERS:
        assert marker not in blob, marker


@pytest.mark.asyncio
async def test_runtime_vendor_diagnostics_bridge_absent_is_honest(
    db_factory, monkeypatch, clean_health,
):
    """桥缺席 → available=false + reason（不伪造空集冒充「无诊断」）。"""
    from app.api.routes.session_model_views import get_session_runtime

    async def _fake_bridge(session_id=None, extension_paths=None):
        raise RuntimeError("bridge pool down")

    import app.agent_pi_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)
    async with db_factory() as db:
        resp = await get_session_runtime("s-rt7", _conv=None, db=db)
    payload = resp.model_dump()
    assert payload["vendor_diagnostics"] == {
        "available": False, "reason": "bridge_unavailable",
    }
    # C3（R1-C）：capability_epoch 同样如实 available=false（不伪造）
    assert payload["capability_epoch"] == {
        "available": False, "reason": "bridge_unavailable",
    }
    # 其余块照常（诊断块绝不阻断聚合视图）
    assert payload["vendor_session_stats"]["available"] is False
    assert payload["session_id"] == "s-rt7"


@pytest.mark.asyncio
async def test_runtime_vendor_diagnostics_ring_unreadable_degrades(
    db_factory, monkeypatch, clean_health,
):
    """环不可读 → diagnostics_unavailable；stats 不受影响。"""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.api.routes.session_model_views import get_session_runtime

    bridge = SimpleNamespace(  # rpc 无 stderr_diagnostics（旧桩/异常桥）
        _bound_gis_session_id="s-rt8",
        _active_turn_sid=None,
        rpc=SimpleNamespace(request=AsyncMock(return_value={"totalMessages": 1})),
    )

    async def _fake(session_id=None, extension_paths=None):
        return bridge

    import app.agent_pi_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake)
    async with db_factory() as db:
        resp = await get_session_runtime("s-rt8", _conv=None, db=db)
    payload = resp.model_dump()
    assert payload["vendor_diagnostics"] == {
        "available": False, "reason": "diagnostics_unavailable",
    }
    assert payload["vendor_session_stats"]["available"] is True


@pytest.fixture
def clean_health():
    from app.services.chat.model_runtime.health import get_llm_provider_health

    health = get_llm_provider_health()
    health.reset()
    yield health
    health.reset()
