"""WP1 — 真实 Provider 续作检查点旅程（显式凭据门控；无凭据时诚实 skip）。

仅在 ``PI_REAL_PROVIDER_JOURNEY=1`` 且存在真实 ``LLM_API_KEY``（非占位值）时运行；
否则显式 ``pytest.skip``，绝不伪造通过，并在 PR body ``not_run`` 如实披露。
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import uuid

import pytest

_ARMED = os.getenv("PI_REAL_PROVIDER_JOURNEY") == "1"
_LLM_KEY = os.getenv("LLM_API_KEY", "").strip()
_KEY_CONFIGURED = bool(_LLM_KEY) and _LLM_KEY not in {
    "your-api-key-here",
    "test-key-not-real",
    "stub-journey-key",
}


def _vendor_built() -> bool:
    try:
        from app.services.chat.pi_compat import pi_vendor_identity

        return bool(pi_vendor_identity().entry_built)
    except Exception:  # noqa: BLE001
        return False


pytestmark = [
    pytest.mark.heavy,
    pytest.mark.skipif(
        not _ARMED,
        reason="real-provider continuation journey not armed: set PI_REAL_PROVIDER_JOURNEY=1 "
        "(honest not_run in offline/sandbox verification)",
    ),
    pytest.mark.skipif(
        _ARMED and not _KEY_CONFIGURED,
        reason="PI_REAL_PROVIDER_JOURNEY=1 but no real LLM_API_KEY configured",
    ),
    pytest.mark.skipif(
        _ARMED and shutil.which("node") is None,
        reason="real-provider continuation journey requires node on PATH",
    ),
]


@pytest.mark.heavy
@pytest.mark.timeout(300)
async def test_real_provider_continuation_checkpoint_and_revalidation(monkeypatch):
    """真实 provider 两轮对话后：检查点落账、runtime ?revalidate=1 可用且诚实。"""
    if not _vendor_built():
        pytest.skip("vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh`")

    monkeypatch.setenv("PI_AUTOSTART", "true")

    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    session_id = f"real-provider-continuation-p6-{uuid.uuid4().hex[:8]}"
    owner_token = None

    async def _run_turn(client: AsyncClient, prompt: str) -> None:
        nonlocal owner_token
        headers = {"X-Session-Token": owner_token} if owner_token else {}
        async with client.stream(
            "POST",
            "/api/v1/chat/stream",
            json={"message": prompt, "session_id": session_id},
            headers=headers,
            timeout=180.0,
        ) as resp:
            assert resp.status_code == 200
            completed = False
            current_event: str | None = None
            async for line in resp.aiter_lines():
                if not line.strip():
                    current_event = None
                    continue
                if line.startswith("event: "):
                    current_event = line[7:].strip()
                    continue
                if not line.startswith("data: "):
                    continue
                raw = line[6:].strip()
                if raw == "[DONE]":
                    break
                try:
                    payload = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(payload, dict):
                    owner_token = owner_token or payload.get("owner_token")
                if current_event == "task_complete" or (
                    isinstance(payload, dict) and payload.get("event") == "task_complete"
                ):
                    completed = True
                    break
            assert completed, f"task_complete not observed for session {session_id}"

    async with LifespanManager(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            await _run_turn(client, "请用一句话解释什么是空间自相关。")
            await _run_turn(client, "基于上一句继续，用一句话说明 Moran's I 取值含义。")

            headers = {"X-Session-Token": owner_token} if owner_token else {}
            rt = await client.get(
                f"/api/v1/chat/sessions/{session_id}/runtime?revalidate=1",
                headers=headers,
            )
            assert rt.status_code == 200
            cont = rt.json().get("continuation") or {}
            assert cont.get("available") is True
            assert cont.get("checkpoint_id", "").startswith("cc-")
            assert (cont.get("revalidation") or {}).get("map_verdict") in {
                "unchanged", "rebind_required", "stale", "revoked", "unknown",
            }


# ── ADR-0308/0335 WP6：用量入账 / strict 回落 / compaction 事实三断言面 ──────
# P1 的 nightly 接线（production.yml secret-gated lane）指向本文件 —— 本节
# 扩展在同一 armed 门下运行（无凭据时 skip + not_run 如实披露，P1 不改测试）。


@pytest.mark.heavy
@pytest.mark.timeout(300)
async def test_real_provider_usage_strict_fallback_and_compaction_faces(monkeypatch):
    """真实 provider 单轮后三个断言面（ADR-0308/0335 WP6）：

    1. **用量入账**：``session_usage_projection`` 非空（pi_side.available）
       且 ``session_usage_summary.coverage`` 含 host_out_of_band 词；
    2. **strict 回落**：若本进程观测到回落（``strict_fallbacks_observed>0``）
       → decision_log 必含 strict_fallback 结构化事件；未触发 → 诚实地
       ``==0``（信号精化后 context-length 型 400 不再触发降级）；
    3. **compaction 事实块**：若发生 → runtime continuation.compaction 为
       结构化事实；未发生 → typed 空（绝不伪造）。
    """
    if not _vendor_built():
        pytest.skip("vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh`")

    monkeypatch.setenv("PI_AUTOSTART", "true")

    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    session_id = f"real-provider-usage-faces-{uuid.uuid4().hex[:8]}"
    owner_token = None
    completed = False

    async with LifespanManager(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            headers = {}
            async with client.stream(
                "POST",
                "/api/v1/chat/stream",
                json={"message": "请用一句话说明缓冲区分析的定义。",
                      "session_id": session_id},
                headers=headers,
                timeout=180.0,
            ) as resp:
                assert resp.status_code == 200
                async for line in resp.aiter_lines():
                    if not line.strip() or not line.startswith("data: "):
                        continue
                    raw = line[6:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        payload = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(payload, dict):
                        owner_token = owner_token or payload.get("owner_token")
                        if payload.get("event") == "task_complete":
                            completed = True
            assert completed, f"task_complete not observed for session {session_id}"

            # 断言面 1：用量入账（宿主账本 + Pi 台账合流可见）。
            from app.core.database import async_db_session
            from app.services.chat.model_runtime.usage_ledger import (
                session_usage_projection,
                session_usage_summary,
            )

            projection = session_usage_projection(session_id)
            assert projection.get("available") is True, projection
            assert int((projection.get("totals") or {}).get("input") or 0) > 0
            async with async_db_session() as db:
                summary = await session_usage_summary(db, session_id)
            coverage_text = json.dumps(summary.get("coverage") or {}, ensure_ascii=False)
            assert "host_out_of_band" in coverage_text, summary.get("coverage")

            # 断言面 2：strict 回落（触发 → decision_log 留账；未触发 → 0）。
            from app.services.chat import decision_log
            from app.services.chat.model_runtime.strict_compat import (
                fallback_signal_stats,
                strict_fallbacks_observed,
            )

            observed = strict_fallbacks_observed()
            stats = fallback_signal_stats()
            if observed:
                log_path = decision_log._LOG_PATH
                assert log_path.exists(), "fallback observed but decision log missing"
                log_text = log_path.read_text(encoding="utf-8", errors="replace")
                assert "strict_fallback" in log_text
            else:
                assert stats["fallback_applied"] == 0
                assert observed == 0

            # 断言面 3：compaction 事实块（若发生 → 结构化；未发生 → 空）。
            rt = await client.get(
                f"/api/v1/chat/sessions/{session_id}/runtime?revalidate=1",
                headers={"X-Session-Token": owner_token} if owner_token else {},
            )
            assert rt.status_code == 200
            cont = (rt.json() or {}).get("continuation") or {}
            compaction = cont.get("compaction") or {}
            if compaction:
                assert isinstance(compaction, dict)
                # 结构化事实面：事件计数或事实键可读（类型化，非自由文本）。
                assert any(k in compaction for k in (
                    "events", "count", "facts", "latest", "summary"))


# ── ADR-0342 WP6：线上 fallback_signal_precision 样本落盘（armed 即生效）────
# nightly real-provider lane（production.yml secret-gated）在 armed 时运行
# 本文件 → 本测试自动执行：线上台账（strict_compat 进程观测）非空时把
# ``fallback_signal_precision`` 的**线上样本**落盘为 planning 产物
# （``planning/PI_FALLBACK_SIGNAL_LIVE_SAMPLES/latest.md``，附读取说明）；
# 台账为空（本轮无 400 观测）→ 产物如实记录空态（不写假值），docs/
# PI_UPSTREAM_SENTINEL.md §9 说明读取方式。未 armed → 整文件 skip 门
# 诚实 not_run（与旅程测试同门，绝不伪造）。

_LIVE_SAMPLES_DIR = (
    pathlib.Path(__file__).resolve().parents[2]
    / "planning" / "PI_FALLBACK_SIGNAL_LIVE_SAMPLES"
)


@pytest.mark.heavy
@pytest.mark.timeout(300)
async def test_fallback_signal_live_sample_capture(monkeypatch):
    """armed 时捕获线上回落信号样本 → planning 产物落盘（附读取说明）。

    - 真实 provider 一轮（可能触发 strict 400 观测，也可能不触发 ——
      两种都是事实）；
    - ``strict_compat.fallback_signal_stats()`` 非空 → 线上样本
      ``sample_source=live`` 落盘 + 读取说明；
    - 台账为空 → 产物记录 ``sample_source=none_observed`` 空态
      （chaos 兜底口径由 pi_doctor 承担，不混装）。
    """
    if not _vendor_built():
        pytest.skip("vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh`")

    monkeypatch.setenv("PI_AUTOSTART", "true")

    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    session_id = f"real-provider-fb-signal-{uuid.uuid4().hex[:8]}"
    completed = False

    async with LifespanManager(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            async with client.stream(
                "POST",
                "/api/v1/chat/stream",
                json={"message": "请用一句话说明什么是地图投影。",
                      "session_id": session_id},
                headers={},
                timeout=180.0,
            ) as resp:
                assert resp.status_code == 200
                async for line in resp.aiter_lines():
                    if not line.strip() or not line.startswith("data: "):
                        continue
                    raw = line[6:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        payload = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(payload, dict) and payload.get("event") == "task_complete":
                        completed = True
            assert completed, f"task_complete not observed for session {session_id}"

    from datetime import datetime, timezone

    from app.services.chat.model_runtime.strict_compat import (
        fallback_signal_stats,
        strict_fallbacks_observed,
    )

    observed = strict_fallbacks_observed()
    stats = fallback_signal_stats()
    precision = stats.get("precision")
    sample_source = "live" if observed else "none_observed"
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    lines = [
        "# 线上 fallback_signal_precision 样本（armed nightly 自动落盘）",
        "",
        f"- captured_at: {now}",
        f"- sample_source: {sample_source}",
        f"- fallbacks_observed: {observed}",
        f"- precision: {precision if precision is not None else 'unavailable（本轮无 400 观测，不写假值）'}",
        "",
        "## 读取说明",
        "",
        "- 本产物由 `tests/integration/test_continuation_real_provider.py::"
        "test_fallback_signal_live_sample_capture` 在 nightly real-provider",
        "  lane armed（PI_REAL_PROVIDER_JOURNEY=1 + 真实 LLM_API_KEY）时写入，",
        "  每次运行覆盖 `latest.md`。",
        "- `docs/PI_UPSTREAM_SENTINEL.md` §8 说明读取方式：`sample_source=live`",
        "  时本文件的 precision 即线上精度（pi_doctor 同指标线上口径）；",
        "  `none_observed` 表示本轮无 400 观测（非失败），chaos 兜底口径",
        "  （`sample_source=chaos`）由 pi_doctor surface 域承担，不混装。",
        "",
        "## 台账事实（bounded 投影）",
        "",
        "```json",
        json.dumps(stats, ensure_ascii=False, indent=1, default=str)[:4000],
        "```",
        "",
    ]
    _LIVE_SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    (_LIVE_SAMPLES_DIR / "latest.md").write_text(
        "\n".join(lines), encoding="utf-8")

    # 诚实性断言：落盘内容与进程台账一致（不产假值）。
    text = (_LIVE_SAMPLES_DIR / "latest.md").read_text(encoding="utf-8")
    assert f"fallbacks_observed: {observed}" in text
    if not observed:
        assert "none_observed" in text
