"""回落信号精度的 chaos 实测语料（GOAL-20261209-P5 WP2，ADR-0337；
ADR-0342 WP6 扩容到五类 × ≥10 例）。

``fallback_signal_precision`` 此前只有进程台账口径（pi_doctor 独立进程
无线上 stderr 观测 → 诚实 ``unavailable``，ADR-0308/0335 WP1）。本模块
给出**合成事件流实测**：五类真实上游 400 文本形态（strict 声明违规 /
json schema 参数越界 / tool schema 定义违规 / context_length / other）
各 ≥10 例（ADR-0342 WP6：3→10 扩容 —— 线上 nightly 未 armed 期间把
chaos 口径的样本量提到与线上抽样同量级），经宿主单源分类器
:func:`provider.classify_status_failure`
（词表与扩展侧 ``classifyStrict400Text`` 对齐——共享样例由
``tests/unit/chat/test_pi_vendor_strict_fallback.py`` 钉住，对齐非同源，
review P2-2 口径不变）得到混淆矩阵；``precision = 命中数 / 400 总数``。

- pi_doctor surface 域在线上台账为空（fresh 进程恒空）时用它实测填充，
  ``sample_source=chaos`` 显式披露——**不与线上样本混装**；线上数据
  （``strict_compat.fallback_signal_stats``）非空时优先线上
  （``sample_source=live``），合成值降为披露性事实。
- 语料是**声明性常量**（真实 provider 公开错误形态抄录，不含用户数据），
  确定性产出；分类器词表漂移会立即表现为 precision < 1（诊断可见），
  精度测试逐类钉住期望码。
"""
from __future__ import annotations

from typing import Any

#: 五类 × ≥10 例的合成 400 语料（category, text, expected）。
#: expected 用 provider.FailureKind 值（宿主单源词表）；vendor 通道
#: ``[strict-observed]`` 词表的映射：invalid_tool_schema / context_too_large
#: 同名，UNSUPPORTED ↔ other（对照 chaos 测试既有口径）。
FALLBACK_SIGNAL_CORPUS: tuple[tuple[str, str, str], ...] = (
    # ── strict：strict 模式声明违规（OpenAI/vLLM 公开形态） ──────────────
    ("strict",
     "Invalid 'tools[0].function.parameters': In strict mode, "
     "'additionalProperties' must be set to false for object schemas.",
     "invalid_tool_schema"),
    ("strict",
     "400 - Tool 'heatmap_data' declares strict: true but its schema "
     "contains an unsupported keyword 'oneOf'.",
     "invalid_tool_schema"),
    ("strict",
     "In strict mode, 'required' must be included in the schema and every "
     "key inside 'properties' must be listed.",
     "invalid_tool_schema"),
    ("strict",
     "Invalid parameter: 'tools[2].function.parameters' is not valid "
     "under strict mode: 'anyOf' is not permitted.",
     "invalid_tool_schema"),
    ("strict",
     "strict mode violation: tool 'buffer_analysis' uses $ref which is "
     "not supported by structured outputs.",
     "invalid_tool_schema"),
    ("strict",
     "Invalid request: 'tools[0].function.parameters.properties.center' "
     "must set 'additionalProperties' to false in strict mode.",
     "invalid_tool_schema"),
    ("strict",
     "Structured Outputs error: unsupported schema keyword "
     "'prefixItems' in strict mode for tool 'od_flow_edges'.",
     "invalid_tool_schema"),
    ("strict",
     "400: tool schema rejected under strict=true — bare object node "
     "without 'properties' at tools[1].function.parameters.",
     "invalid_tool_schema"),
    ("strict",
     "Invalid 'tools': strict function calling requires all object "
     "schemas to declare 'required'; tool 'spatial_join' missing it.",
     "invalid_tool_schema"),
    ("strict",
     "The response format for tool 'heatmap_data' is not supported in "
     "strict mode: 'type': ['object', 'null'] unions are disallowed.",
     "invalid_tool_schema"),
    ("strict",
     "vLLM guided decoding: strict json_schema for tool "
     "'webgis_design_spec_create' failed to compile (keyword 'if' "
     "unsupported).",
     "invalid_tool_schema"),
    # ── json schema：strict 工具参数越界（constrained decoding 后验拒绝） ─
    ("json_schema",
     "Invalid value: 'bounds' does not match the JSON schema of tool "
     "'heatmap_data' (strict). Expected array of numbers, got string.",
     "invalid_tool_schema"),
    ("json_schema",
     "Argument 'layers' does not match the JSON schema of tool "
     "'buffer_analysis': expected object, received integer.",
     "invalid_tool_schema"),
    ("json_schema",
     "JSON schema validation failed for tool call arguments: 'radius' "
     "violates schema of tool 'heatmap_data'.",
     "invalid_tool_schema"),
    ("json_schema",
     "Invalid 'arguments': tool 'spatial_join' does not match the JSON "
     "schema — 'left_layer' expected string, got number.",
     "invalid_tool_schema"),
    ("json_schema",
     "Argument validation error: 'options' does not match the JSON schema "
     "of tool 'overlay_analysis' — additional property 'mode2' not "
     "allowed.",
     "invalid_tool_schema"),
    ("json_schema",
     "400: arguments for tool 'compute_ndvi' failed JSON schema "
     "validation at 'bands': minimum 1 item required, got empty array.",
     "invalid_tool_schema"),
    ("json_schema",
     "Tool call rejected: 'radius_km' exceeds the maximum defined in the "
     "strict JSON schema of tool 'buffer_analysis'.",
     "invalid_tool_schema"),
    ("json_schema",
     "Invalid tool arguments: 'coordinates' does not match the JSON schema "
     "of tool 'reproject_coordinates': expected [number, number] pair, "
     "got object.",
     "invalid_tool_schema"),
    ("json_schema",
     "Arguments do not conform to the tool's JSON schema: 'scene_id' "
     "pattern mismatch for tool 'search_imagery' (strict).",
     "invalid_tool_schema"),
    ("json_schema",
     "400: 'steps' does not match the JSON schema of tool 'propose_plan' "
     "— expected array of step objects.",
     "invalid_tool_schema"),
    ("json_schema",
     "Parameter 'bbox' failed enum validation against the strict JSON "
     "schema of tool 'clip_analysis': expected one of [wgs84, "
     "webmercator].",
     "invalid_tool_schema"),
    # ── tool schema：工具定义面违规（网关/Provider 拒收 tools 定义） ──────
    ("tool_schema",
     "Invalid 'tools[1].function.parameters': schema of tool "
     "'webgis_design_spec_create' is not valid JSON Schema.",
     "invalid_tool_schema"),
    ("tool_schema",
     "invalid tools: tool schema for 'od_flow_edges' failed to parse "
     "(unsupported keyword at properties.edges.items).",
     "invalid_tool_schema"),
    ("tool_schema",
     "Unsupported parameter: 'tools[0].function.strict' is not accepted "
     "by this endpoint's tools definition.",
     "invalid_tool_schema"),
    ("tool_schema",
     "Invalid tools definition: tool 'heatmap_data' parameters must be "
     "a JSON object with 'type': 'object'.",
     "invalid_tool_schema"),
    ("tool_schema",
     "400: unable to parse tools[3].function.parameters for tool "
     "'spatial_aggregate' — malformed JSON schema.",
     "invalid_tool_schema"),
    ("tool_schema",
     "Invalid request: tools[0].function.name is required — invalid tools "
     "definition supplied.",
     "invalid_tool_schema"),
    ("tool_schema",
     "Tool registration rejected: invalid tools — 'reproject_coordinates' "
     "schema uses cyclic $ref which this endpoint does not support.",
     "invalid_tool_schema"),
    ("tool_schema",
     "invalid_request_error: invalid tools — 'tools[5].function."
     "parameters' for 'buffer_analysis' exceeds the maximum schema depth "
     "of 32.",
     "invalid_tool_schema"),
    ("tool_schema",
     "Bad request: invalid tool schema for 'query_local_poi' — the "
     "'parameters' field is missing from the tool definition.",
     "invalid_tool_schema"),
    ("tool_schema",
     "400: invalid tools — 'tools' must be an array of function "
     "definitions; got object at index 2.",
     "invalid_tool_schema"),
    ("tool_schema",
     "Unsupported keyword 'dependencies' in the tool schema of tool "
     "'least_cost_path_analysis' (tools definition rejected).",
     "invalid_tool_schema"),
    # ── context_length：上下文超限（不得触发 strict 降级） ────────────────
    ("context_length",
     "This model's maximum context length is 8192 tokens. However, your "
     "messages resulted in 9123 tokens. Please reduce the length of the "
     "messages.",
     "context_too_large"),
    ("context_length",
     "prompt is too long: 201536 tokens > 200000 maximum context; "
     "context_length_exceeded.",
     "context_too_large"),
    ("context_length",
     "400 input too long: too many tokens for this model "
     "(context window 32768).",
     "context_too_large"),
    ("context_length",
     "Invalid request: maximum context length exceeded — 150000 input "
     "tokens against a 128000 token limit. Trim the conversation and "
     "retry.",
     "context_too_large"),
    ("context_length",
     "maximum context length exceeded: request used 4097 tokens but "
     "model 'gpt-4o-mini' supports at most 4096.",
     "context_too_large"),
    ("context_length",
     "Azure OpenAI error: 400 - input too long: the combined token "
     "count of 'messages' exceeds the model's context window.",
     "context_too_large"),
    ("context_length",
     "400 Bad Request: prompt is too long — 98304 tokens of prompt "
     "plus 4096 requested completion exceeds the 100000 context "
     "window (too many tokens for this model).",
     "context_too_large"),
    ("context_length",
     "Request rejected: too many tokens — your prompt exceeds the "
     "context length limit (8k tokens) for this deployment.",
     "context_too_large"),
    ("context_length",
     "Error: too many tokens — input_tokens=221000 above the maximum "
     "context of 200000; reduce history or enable compaction.",
     "context_too_large"),
    ("context_length",
     "400: context length exceeded — this model supports at most "
     "200000 tokens of context, but the current request carries "
     "214752 tokens.",
     "context_too_large"),
    ("context_length",
     "Prompt is too long: 205112 tokens > 200000 maximum context "
     "length; reduce the prompt and retry.",
     "context_too_large"),
    # ── other：普通 400 参数错误（不进入任何 strict 语义） ────────────────
    ("other",
     "Invalid request: missing required field 'query'.",
     "unsupported"),
    ("other",
     "Invalid parameter: 'temperature' must be between 0 and 2.",
     "unsupported"),
    ("other",
     "Unrecognized request argument supplied: top_k_recent.",
     "unsupported"),
    ("other",
     "400: 'model' field is required but was not provided.",
     "unsupported"),
    ("other",
     "Invalid value for 'n': must be at least 1.",
     "unsupported"),
    ("other",
     "Bad request: unsupported response_format value 'xml'.",
     "unsupported"),
    ("other",
     "Invalid request: 'stream_options' is only supported for streaming "
     "requests.",
     "unsupported"),
    ("other",
     "400: 'max_tokens' must be a positive integer, got -5.",
     "unsupported"),
    ("other",
     "Unrecognized request argument supplied: logit_bias_null.",
     "unsupported"),
    ("other",
     "Invalid parameter: 'frequency_penalty' must be between -2 and 2.",
     "unsupported"),
    ("other",
     "400 Bad Request: the 'user' field must be a string identifier.",
     "unsupported"),
)

_CORPUS_CATEGORIES = ("strict", "json_schema", "tool_schema",
                      "context_length", "other")


def measure_fallback_signal_precision() -> dict[str, Any]:
    """chaos 语料 → 分类器混淆矩阵 + precision（命中数 / 400 总数）。

    返回 ``{"precision", "hits", "total", "sample_source": "chaos",
    "per_category": {category: {"samples", "hits", "predicted": {code: n}}}}``。
    分类异常按该样本未命中计（诊断恒可产出，不产假满分）。
    """
    from app.services.chat.model_runtime.provider import classify_status_failure

    per_category: dict[str, Any] = {}
    hits = 0
    total = 0
    for category, text, expected in FALLBACK_SIGNAL_CORPUS:
        bucket = per_category.setdefault(category, {
            "samples": 0, "hits": 0, "predicted": {},
        })
        bucket["samples"] += 1
        total += 1
        try:
            kind = classify_status_failure(400, text)
            predicted = str(getattr(kind, "value", kind))
        except Exception:  # noqa: BLE001 — 单样本异常按未命中计
            predicted = "classifier_error"
        bucket["predicted"][predicted] = bucket["predicted"].get(predicted, 0) + 1
        if predicted == expected:
            hits += 1
            bucket["hits"] += 1
    return {
        "precision": (hits / total) if total else None,
        "hits": hits,
        "total": total,
        "sample_source": "chaos",
        "per_category": per_category,
    }
