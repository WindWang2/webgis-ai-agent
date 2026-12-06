"""strict 工具上游拒绝 chaos（GOAL-20261204-P4 WP4，ADR-0325）。

扩展侧 ``constrainedSampling`` opt-in 落地后，strict 工具线上以
``strict:true`` 上送。chaos 面锁定「上游拒绝 → 宿主记录结构化原因 →
回落既有错误通道」的完整语义，**不静默降级**：

1. stub 复现上游拒绝形态（OpenAI strict 400 文本两类：schema 声明违规 /
   参数越界）→ ``classify_status_failure`` 归 ``INVALID_TOOL_SCHEMA``
   （结构化原因码，不是 unknown/unsupported 混入）；
2. 健康表记录该原因码：``capability_mismatch`` 置位、**不开冷却**
   （等待不会自愈，重试同模型无意义），一次成功即证伪清除；
3. 路由回落语义：不匹配候选进 degraded 链并留痕
   （``health_deprioritize:<model>:mismatch``），绝不无声换模型、
   也绝不无声坚持 —— 主模型的 operator 权威语义保持不变。
"""
from __future__ import annotations

import pytest

from app.services.chat.model_runtime.health import LLMProviderHealth
from app.services.chat.model_runtime.provider import FailureKind, classify_status_failure
from app.services.chat.model_runtime.routing import ModelRouter, RouteRequest
from app.services.chat.model_runtime.descriptors import ModelDescriptor, ModelDescriptorRegistry


# ── stub：上游 strict 拒绝形态（400 文本按上游公开错误形态构造） ────────────

#: strict schema **声明**违规（工具定义不过谓词 / additionalProperties 未关）。
STRICT_SCHEMA_DECL_BODY = (
    "Invalid 'tools[0].function.parameters': In strict mode, "
    "'additionalProperties' must be set to false for object schemas. "
    "Tool 'heatmap_data' declares strict: true."
)

#: strict 工具**参数越界**（模型产出不合规实参被上游 constrained decoding /
#: 后验校验拒绝 —— vLLM/网关类形态）。
STRICT_ARG_VIOLATION_BODY = (
    "Invalid value: 'bounds' does not match the JSON schema of tool "
    "'heatmap_data' (strict). Expected array of numbers, got string."
)

#: 对照：与 strict 无关的普通 400 参数错误 → UNSUPPORTED（不得误入
#: invalid_tool_schema 的「不自愈」语义）。
PLAIN_BAD_PARAM_BODY = "Invalid request: missing required field 'query'."

#: 对照：context 超限优先于 schema 提示（400 双关文本 → CONTEXT_TOO_LARGE）。
CONTEXT_BODY = (
    "This model's maximum context length is 8192 tokens, ... strict tools "
    "were listed in the request."
)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (STRICT_SCHEMA_DECL_BODY, FailureKind.INVALID_TOOL_SCHEMA),
        (STRICT_ARG_VIOLATION_BODY, FailureKind.INVALID_TOOL_SCHEMA),
        (PLAIN_BAD_PARAM_BODY, FailureKind.UNSUPPORTED),
        (CONTEXT_BODY, FailureKind.CONTEXT_TOO_LARGE),
    ],
    ids=["strict-schema-decl", "strict-arg-violation", "plain-400", "context-priority"],
)
def test_strict_rejection_classifies_invalid_tool_schema(body, expected):
    """上游 400 + strict 文本 → 结构化原因码 INVALID_TOOL_SCHEMA（chaos 第 1 环）。

    回落通道的第一跳就是失败分类：strict 拒绝必须落进「不自愈、标能力
    不匹配」的桶，而不是 unknown/UNSUPPORTED（那会进冷却退避——对
    schema/参数类失败是无意义的等待）。context 双关文本优先级保持不变。
    """
    assert classify_status_failure(400, body) is expected


# ── vendor auto_retry 兜底通道：errorMessage 文本可达宿主（P1-3 清偿） ──────

def test_vendor_retry_channel_classifies_strict_rejection():
    """vendor 通道（strict 工具唯一线上通路）的兜底分类：auto_retry 事件的
    errorMessage 文本 → ``invalid_tool_schema``（此前落 unknown → 冷却退避，
    对不自愈类失败是无意义等待）。词表与 provider._SCHEMA_HINTS 对齐。
    """
    from app.agent_pi_bridge import PiBridge

    classify = PiBridge.classify_retry_error_text
    assert classify(
        "Invalid 'tools[0].function.parameters': In strict mode, "
        "'additionalProperties' must be set to false."
    ) == "invalid_tool_schema"
    assert classify(
        "Invalid value: 'bounds' does not match the JSON schema of tool "
        "'heatmap_data' (strict)."
    ) == "invalid_tool_schema"
    # 非 strict 语义保持既有词表不变（对照）。
    assert classify("HTTP 429 too many requests") == "rate_limit"
    assert classify("503 service unavailable") == "provider_unavailable"
    assert classify("connection timed out") == "timeout"
    assert classify("Invalid request: missing required field 'query'.") == "unknown"


# ── 健康表：结构化原因落账 + 不开冷却 + 可证伪清除 ─────────────────────────

def test_strict_rejection_records_reason_without_cooldown():
    """chaos 第 2 环：invalid_tool_schema 记账**不进冷却退避**。

    连续失败远超阈值也必须 available()=True（等再久不会自愈），但
    capability_mismatch 置位、last_failure_kind 结构化留痕 —— 路由与
    /health 消费这份快照，而不是各自 grep 错误文本。
    """
    h = LLMProviderHealth(failure_threshold=2, base_cooldown_s=60.0)
    for _ in range(5):
        h.record_failure("webgis", "strict-model", kind="invalid_tool_schema")
    snap = h.snapshot()["webgis/strict-model"]
    assert snap["available"] is True  # 不开冷却 —— 等待不会自愈
    assert snap["cooldown_remaining_s"] == 0.0
    assert snap["consecutive_failures"] == 0  # 不自愈类不进退避计数
    assert snap["capability_mismatch"] is True
    assert snap["last_failure_kind"] == "invalid_tool_schema"
    # 对照：同次数的 transport 失败按阈值开冷却（语义分流真实存在）。
    for _ in range(5):
        h.record_failure("webgis", "transport-model", kind="transport")
    assert h.available("webgis", "transport-model") is False


def test_strict_rejection_mismatch_is_falsifiable_by_success():
    """结构化原因可被证伪：一次成功即清不匹配位（R1 语义，对 strict 拒绝同样
    适用 —— 换了更合规的请求后该模型仍可用，不永久劣化）。last_failure_kind
    是历史留痕（成功不清除），消费方以 capability_mismatch 为准。"""
    h = LLMProviderHealth()
    h.record_failure("webgis", "m", kind="invalid_tool_schema")
    assert h.has_capability_mismatch("webgis", "m") is True
    h.record_success("webgis", "m", latency_s=0.2)
    assert h.has_capability_mismatch("webgis", "m") is False
    snap = h.snapshot()["webgis/m"]
    assert snap["capability_mismatch"] is False
    assert snap["last_failure_kind"] == "invalid_tool_schema"  # 历史留痕，非现役


# ── 路由回落：degraded 链 + 结构化 reason code，不无声降级 ─────────────────

def _stack() -> tuple[ModelRouter, ModelDescriptorRegistry, LLMProviderHealth]:
    reg = ModelDescriptorRegistry()
    health = LLMProviderHealth(failure_threshold=2, base_cooldown_s=60.0)
    reg.upsert_override(ModelDescriptor(
        provider_id="webgis", model_id="main-model", tool_calling=True,
        context_window=128000, fallback_group="default",
    ))
    reg.upsert_override(ModelDescriptor(
        provider_id="webgis", model_id="cheap-model", tool_calling=True,
        context_window=32000, fallback_group="default", cost_class="low",
    ))
    router = ModelRouter(registry=reg, health=health)
    return router, reg, health


def test_strict_rejection_fallback_is_structured_not_silent(monkeypatch):
    """chaos 第 3 环：strict 拒绝后的回落走既有降级链，留痕可见。

    - fallback 候选带 invalid_tool_schema 不匹配标记 → 排到健康候选之后
      （degraded 链），reason code ``health_deprioritize:<model>:mismatch``
      结构化披露（不是无声换序，也不是无声剔除）；
    - 主模型带不匹配标记但未冷却 → **保持主模型**（operator 权威语义，
      失败证据在健康快照里，路由不越权换模型）——不静默降级的另一面是
      不静默替换。primary 经 prefer_model 钉定（显式偏好对冷却也权威）。
    """
    router, _, health = _stack()
    # fallback 候选（cheap-model）刚被 strict 拒绝 → 排后但留在链上。
    health.record_failure("webgis", "cheap-model", kind="invalid_tool_schema")
    d = router.route(RouteRequest(
        role="execution", prefer_model="main-model",
        candidate_models=("cheap-model",),
    ))
    assert d.model_id == "main-model"  # 主模型健康，选择不变
    assert "health_deprioritize:cheap-model:mismatch" in d.reason_codes
    assert d.fallback_chain == ("cheap-model",)  # 排后 ≠ 剔除（链上可见）
    # 主模型自身被 strict 拒绝：无冷却 → 仍主模型（诚实单次尝试 + 快照留痕）。
    health.record_failure("webgis", "main-model", kind="invalid_tool_schema")
    d2 = router.route(RouteRequest(
        role="execution", prefer_model="main-model",
        candidate_models=("cheap-model",),
    ))
    assert d2.model_id == "main-model"
    assert "primary_cooldown" not in d2.reason_codes  # 未冷却，权威不摇
    snap = health.snapshot()["webgis/main-model"]
    assert snap["capability_mismatch"] is True
    assert snap["last_failure_kind"] == "invalid_tool_schema"
    # 主模型被冷却 + fallback 不匹配 → fallback_first_capable 结构化回落
    # （无 prefer_model：配置主模型不再被冷却位强制，走健康链）。
    import app.services.chat.model_runtime.routing as _routing

    class _Cfg:
        model = "main-model"
        max_tokens = None

    monkeypatch.setattr(_routing, "resolve_llm_config", lambda *_a, **_k: _Cfg())
    for _ in range(2):
        health.record_failure("webgis", "main-model", kind="transport")
    d3 = router.route(RouteRequest(role="execution", candidate_models=("cheap-model",)))
    assert d3.model_id == "cheap-model"
    assert "fallback_first_capable" in d3.reason_codes
    assert "health_deprioritize:cheap-model:mismatch" in d3.reason_codes


# ── provider 层 strict 上送（GOAL-20261205-P4 WP3，ADR-0328） ───────────────
# chaos 第 4/5 环：上送成功路径与 kill-switch 零上送（与 provider 通道
# strict_compat 共用同一词汇；请求体断言的完整三条路径住
# test_pi_provider_strict_upload.py，这里锁纯函数面的降级语义不变式）。

def _chaos_tools() -> list[dict]:
    return [
        {"type": "function", "function": {
            "name": "heatmap_data", "description": "d",
            "parameters": {"type": "object", "properties": {}}},
        },
        {"type": "function", "function": {
            "name": "open_tool", "description": "d",
            "parameters": {"type": "object", "properties": {}}},
        },
    ]


_CHAOS_MANIFEST = {
    "heatmap_data": {"strict_clean": True, "bucket": "clean"},
    "open_tool": {"strict_clean": False, "bucket": "typed_non_strict"},
}


def test_provider_strict_upload_success_path(monkeypatch):
    """chaos 第 4 环：能力表 + 开关启用 → strict_clean 工具注入
    ``strict: true``（上送成功路径的声明面），非 clean 工具不新增键。"""
    from app.services.chat.model_runtime.strict_compat import (
        build_strict_tool_flags, apply_strict_flags,
    )

    from app.services.chat.model_runtime.strict_compat import (
        strict_upload_enabled,
    )

    monkeypatch.setenv("PI_PROVIDER_STRICT_TOOLS", "1")  # 显式 opt-in（缺省关）
    assert strict_upload_enabled() is True  # 能力表声明 openai-completions
    flags = build_strict_tool_flags(_chaos_tools(), _CHAOS_MANIFEST)
    assert flags == {"heatmap_data": True, "open_tool": False}
    prepared = apply_strict_flags(_chaos_tools(), flags)
    assert prepared[0]["function"]["strict"] is True
    assert "strict" not in prepared[1]["function"]
    # 入参不被改写（纯函数契约）。
    assert "strict" not in _chaos_tools()[0]["function"]


@pytest.mark.asyncio
async def test_provider_strict_kill_switch_zero_upload(monkeypatch):
    """chaos 第 5 环：``PI_PROVIDER_STRICT_TOOLS=0`` → 零上送 —— vendor compat
    合并键为空（models.json 字节面回退今日行为），strict 包装入口下发的工具
    定义零 ``strict`` 键。kill-switch 必须压过能力表默认启用。"""
    from app.services.chat.model_runtime.strict_compat import (
        call_llm_with_strict_fallback,
        strict_compat_overrides,
        strict_upload_enabled,
    )

    monkeypatch.setenv("PI_PROVIDER_STRICT_TOOLS", "0")
    assert strict_upload_enabled() is False
    assert strict_compat_overrides() == {}
    captured: dict = {}

    async def _call_fn(_cfg, _messages, tools):
        captured["tools"] = tools
        return {"ok": True}

    await call_llm_with_strict_fallback(
        _call_fn, None, [{"role": "user", "content": "hi"}],
        _chaos_tools(), manifest=_CHAOS_MANIFEST,
    )
    sent = captured["tools"]
    assert sent == _chaos_tools()  # 零上送：请求面工具定义逐键等于入参
    for t in sent:
        assert "strict" not in t["function"]
