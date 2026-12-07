"""strict-capable provider 上送（GOAL-20261205-P4 WP1，ADR-0328）。

锁四条路径（stub provider = httpx.MockTransport 捕获真实请求体）：

1. 能力表 + 开关默认启用 → 请求体 strict_clean 工具带 ``strict:true``；
2. 未声明支持的 provider 家族 → 请求体零 ``strict`` 字段；
3. kill-switch（``PI_PROVIDER_STRICT_TOOLS=0``）→ 全部无 ``strict``，
   vendor compat 合并键为空（两通道同源回退）；
4. strict 400 → 单次去 strict 回落 → 成功 + decision_log 结构化事件
   （tool/reason/attempt=2）；回落仍失败 → 既有错误通道原样上抛、
   无第三次尝试；非 strict 语义的 400 → 不触发回落。

vendor 通道（models.json compat）的 ``supportsStrictMode`` 合并键与本模块
同源，单独断言合并形状。
"""
from __future__ import annotations

import json

import httpx
import pytest

from app.services.chat import llm_client
from app.services.chat.llm_client import LLMConfig
from app.services.chat.model_runtime.strict_compat import (
    DEFAULT_PROVIDER_FAMILY,
    ENV_SWITCH,
    apply_strict_flags,
    build_strict_tool_flags,
    call_llm_with_strict_fallback,
    reset_strict_compat_for_tests,
    strict_compat_overrides,
    strict_fallbacks_observed,
    strict_upload_enabled,
)

_BASE = "http://provider-fake.example/v1"

#: 合成 manifest（不依赖仓库 manifest 的具体内容 —— 门槛由
#: test_strict_tool_manifest.py 与 pi_doctor 把守）。
_MANIFEST = {
    "clean_tool": {"strict_clean": True, "bucket": "clean"},
    "second_clean_tool": {"strict_clean": True, "bucket": "clean"},
    "open_dict_tool": {"strict_clean": False, "bucket": "typed_non_strict"},
}


def _tools() -> list[dict]:
    return [
        {"type": "function", "function": {
            "name": "clean_tool", "description": "d",
            "parameters": {"type": "object", "properties": {}}}},
        {"type": "function", "function": {
            "name": "second_clean_tool", "description": "d",
            "parameters": {"type": "object", "properties": {}}}},
        {"type": "function", "function": {
            "name": "open_dict_tool", "description": "d",
            "parameters": {"type": "object", "properties": {}}}},
    ]


def _cfg() -> LLMConfig:
    return LLMConfig(base_url=_BASE, model="fake-model", api_key="k-test")


def _ok_response() -> httpx.Response:
    body = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
    return httpx.Response(200, content=json.dumps(body).encode(),
                          headers={"content-type": "application/json"})


_STRICT_400_TEXT = (
    "Invalid 'tools[0].function.parameters': In strict mode, "
    "'additionalProperties' must be set to false. "
    "Tool 'clean_tool' declares strict: true."
)


@pytest.fixture()
def captured_llm(monkeypatch):
    """池化客户端 → MockTransport；捕获每个请求的 tools 严格形态。"""
    reset_strict_compat_for_tests()
    llm_client._registry._reset_for_tests()
    requests: list[dict] = []
    holder = {"handler": None}

    def _route(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.read().decode("utf-8"))
        requests.append(payload)
        return holder["handler"](request)

    real_async_client = httpx.AsyncClient

    def _factory(*args, **kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(_route))
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(llm_client.httpx, "AsyncClient", _factory)
    yield holder, requests
    llm_client._registry._reset_for_tests()
    reset_strict_compat_for_tests()


@pytest.fixture()
def fallback_events(monkeypatch):
    """捕获 decision_log 写入（回落事件断言面）。"""
    events: list = []
    from app.services.chat import decision_log

    def _capture(record, **kwargs):
        events.append(record)

    monkeypatch.setattr(decision_log, "log_tool_decision", _capture)
    return events


# ── 路径 1：能力表 + 开关默认启用 → strict 字段真实上送 ────────────────────

@pytest.mark.asyncio
async def test_enabled_family_sends_strict_field(captured_llm, monkeypatch):
    """openai-completions（能力表 True）+ 显式 opt-in（``=1``）→ 请求体
    strict_clean 工具带 ``strict:true``；非 strict_clean 工具不新增键
    （缺席 = 上游默认 false）。缺省（未设）不上送 —— 见 kill-switch 测试。"""
    holder, requests = captured_llm
    holder["handler"] = lambda req: _ok_response()
    monkeypatch.setenv(ENV_SWITCH, "1")
    result = await call_llm_with_strict_fallback(
        llm_client.call_llm, _cfg(), [{"role": "user", "content": "hi"}],
        _tools(), manifest=_MANIFEST,
    )
    assert result["choices"][0]["finish_reason"] == "stop"
    assert len(requests) == 1
    sent = {t["function"]["name"]: t["function"] for t in requests[0]["tools"]}
    assert sent["clean_tool"]["strict"] is True
    assert sent["second_clean_tool"]["strict"] is True
    assert "strict" not in sent["open_dict_tool"]


# ── 路径 2：未声明支持的家族 → 零 strict 上送 ─────────────────────────────

@pytest.mark.asyncio
async def test_unsupported_family_omits_strict(captured_llm, monkeypatch):
    """anthropic-messages 不在能力表（无公开文档声明）→ 默认关闭；
    请求体与今日行为逐键一致。运维可用显式 =1 强制开（声明优先）。"""
    holder, requests = captured_llm
    holder["handler"] = lambda req: _ok_response()
    monkeypatch.delenv(ENV_SWITCH, raising=False)
    assert strict_upload_enabled("anthropic-messages") is False
    await call_llm_with_strict_fallback(
        llm_client.call_llm, _cfg(), [{"role": "user", "content": "hi"}],
        _tools(), provider_family="anthropic-messages", manifest=_MANIFEST,
    )
    assert len(requests) == 1
    for fn in requests[0]["tools"]:
        assert "strict" not in fn
    assert strict_compat_overrides("anthropic-messages") == {}


# ── 路径 3：kill-switch → 全局零上送（含 vendor compat 合并键） ────────────

@pytest.mark.asyncio
async def test_kill_switch_omits_all_strict(captured_llm, monkeypatch):
    """``PI_PROVIDER_STRICT_TOOLS=0``：支持家族也不上送；compat 合并键为空
    （models.json 字节面回退今日）；无回落语义（400 直接走既有通道）。"""
    holder, requests = captured_llm
    holder["handler"] = lambda req: _ok_response()
    monkeypatch.setenv(ENV_SWITCH, "0")
    assert strict_upload_enabled(DEFAULT_PROVIDER_FAMILY) is False
    await call_llm_with_strict_fallback(
        llm_client.call_llm, _cfg(), [{"role": "user", "content": "hi"}],
        _tools(), manifest=_MANIFEST,
    )
    assert len(requests) == 1
    for fn in requests[0]["tools"]:
        assert "strict" not in fn
    assert strict_compat_overrides() == {}


def test_switch_overrides_and_capability_table(monkeypatch):
    """开关语义（ADR-0332 WP2 修订）：未设 = **按能力表缺省**（声明支持的
    家族 openai-completions 默认上送；闭合风险由 manifest ``strict_upload``
    变换安全门结构性收窄 —— 裸 object 工具不进 vendor opt-in 名单，direct
    通道被拒走 400 单次整剥回落）；``=1`` = 显式启用（且家族必须在能力表
    内，未知家族拒绝）；``=0`` = kill-switch 全局关，压过显式启用。"""
    monkeypatch.delenv(ENV_SWITCH, raising=False)
    assert strict_upload_enabled(DEFAULT_PROVIDER_FAMILY) is True
    assert strict_upload_enabled("unknown-family") is False  # 未声明家族保守关
    assert strict_compat_overrides() == {"supportsStrictMode": True}
    monkeypatch.setenv(ENV_SWITCH, "1")
    assert strict_upload_enabled(DEFAULT_PROVIDER_FAMILY) is True
    assert strict_compat_overrides() == {"supportsStrictMode": True}
    assert strict_upload_enabled("unknown-family") is False  # 家族未声明
    monkeypatch.setenv(ENV_SWITCH, "0")
    assert strict_upload_enabled(DEFAULT_PROVIDER_FAMILY) is False
    monkeypatch.setenv(ENV_SWITCH, "false")
    assert strict_upload_enabled(DEFAULT_PROVIDER_FAMILY) is False
    assert strict_compat_overrides() == {}  # models.json 字节面同未启用


# ── 路径 4：strict 400 → 单次回落 → 成功 + decision_log 结构化事件 ─────────

@pytest.mark.asyncio
async def test_strict_400_single_fallback_success(
    captured_llm, fallback_events, monkeypatch,
):
    """首试 strict 400（文本命中 strict 分类 + 工具名可提取）→ 仅对被拒
    工具去 strict 重试一次 → 成功；decision_log 含
    ``strict_fallback_non_strict_retry`` 事件（tool/reason/attempt=2）；
    其余 strict 工具保持 strict 上送。"""
    holder, requests = captured_llm
    responses = [
        httpx.Response(400, content=json.dumps(
            {"error": {"message": _STRICT_400_TEXT}}).encode()),
        _ok_response(),
    ]
    holder["handler"] = lambda req: responses.pop(0)
    monkeypatch.setenv(ENV_SWITCH, "1")
    result = await call_llm_with_strict_fallback(
        llm_client.call_llm, _cfg(), [{"role": "user", "content": "hi"}],
        _tools(), manifest=_MANIFEST,
    )
    assert result["choices"][0]["message"]["content"] == "ok"
    assert len(requests) == 2  # 单次回落，不循环
    first = {t["function"]["name"]: t["function"] for t in requests[0]["tools"]}
    second = {t["function"]["name"]: t["function"] for t in requests[1]["tools"]}
    assert first["clean_tool"]["strict"] is True
    # 整请求剥除全部 strict（direct 通道发原始 schema，per-tool 剥离会在
    # 多 strict 工具请求上级联 400 —— ADR-0328 修订）；offending 仅作事件归因。
    assert "strict" not in second["clean_tool"]
    assert "strict" not in second["second_clean_tool"]
    assert "strict" not in second["open_dict_tool"]
    # 回落事件：结构化字段 tool / reason / attempt=2，decision_log 可见。
    assert strict_fallbacks_observed() == 1
    assert len(fallback_events) == 1
    ev = fallback_events[0]
    assert ev.tool_chosen == "clean_tool"
    assert ev.failure_class == "invalid_tool_schema"
    assert ev.recovery_action == "strict_fallback_non_strict_retry"
    assert ev.tool_args["strict_fallback"]["attempt"] == 2
    assert ev.tool_args["strict_fallback"]["reason"] == "invalid_tool_schema"
    assert ev.result_quality == "ok"


# ── 路径 5：回落仍失败 → 既有错误通道原样上抛，无第三次尝试 ────────────────

@pytest.mark.asyncio
async def test_fallback_exhausted_raises_via_existing_channel(
    captured_llm, fallback_events, monkeypatch,
):
    """回落请求仍 400 → 原样上抛（既有错误通道），总请求数恒为 2；decision_log
    记 ``strict_fallback_exhausted``（result_quality=error）。"""
    holder, requests = captured_llm
    monkeypatch.setenv(ENV_SWITCH, "1")

    def _always_400(req):
        return httpx.Response(400, content=json.dumps(
            {"error": {"message": _STRICT_400_TEXT}}).encode())

    holder["handler"] = _always_400
    with pytest.raises(httpx.HTTPStatusError):
        await call_llm_with_strict_fallback(
            llm_client.call_llm, _cfg(), [{"role": "user", "content": "hi"}],
            _tools(), manifest=_MANIFEST,
        )
    assert len(requests) == 2  # 首试 + 单次回落；绝无第三次
    assert strict_fallbacks_observed() == 1
    assert len(fallback_events) == 1
    ev = fallback_events[0]
    assert ev.recovery_action == "strict_fallback_exhausted"
    assert ev.result_quality == "error"
    assert ev.tool_args["strict_fallback"]["outcome"] == "exhausted"


@pytest.mark.asyncio
async def test_non_strict_400_does_not_fall_back(captured_llm, fallback_events):
    """对照：与 strict 无关的普通 400（UNSUPPORTED 分类）→ 不触发回落，
    单请求原样上抛（回落只对 invalid_tool_schema 语义负责）。"""
    holder, requests = captured_llm
    holder["handler"] = lambda req: httpx.Response(400, content=json.dumps(
        {"error": {"message": "Invalid request: missing required field 'query'."}}).encode())
    with pytest.raises(httpx.HTTPStatusError):
        await call_llm_with_strict_fallback(
            llm_client.call_llm, _cfg(), [{"role": "user", "content": "hi"}],
            _tools(), manifest=_MANIFEST,
        )
    assert len(requests) == 1
    assert strict_fallbacks_observed() == 0
    assert fallback_events == []


# ── 纯函数面：旗标构建/应用（chaos 车道复用同一词汇） ──────────────────────

def test_build_and_apply_flags_pure():
    """纯函数契约：strict_clean ∧ 启用 → True；manifest 缺席工具（proxy）
    → False；apply 只对 True 旗标注入 ``strict:true`` 且不改入参。"""
    flags = build_strict_tool_flags(_tools(), _MANIFEST)
    assert flags == {
        "clean_tool": True, "second_clean_tool": True, "open_dict_tool": False,
    }
    tools = _tools()
    prepared = apply_strict_flags(tools, flags)
    assert "strict" not in tools[0]["function"]  # 入参不被改写
    assert prepared[0]["function"]["strict"] is True
    assert "strict" not in prepared[2]["function"]
    # kill-switch 语义：全 False 旗标 → 输出与输入逐键相等。
    off = apply_strict_flags(tools, {name: False for name in flags})
    assert off == tools
