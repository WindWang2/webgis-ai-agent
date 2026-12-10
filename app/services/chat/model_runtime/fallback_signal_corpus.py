"""回落信号精度的 chaos 实测语料（GOAL-20261209-P5 WP2，ADR-0337）。

``fallback_signal_precision`` 此前只有进程台账口径（pi_doctor 独立进程
无线上 stderr 观测 → 诚实 ``unavailable``，ADR-0308/0335 WP1）。本模块
给出**合成事件流实测**：五类真实上游 400 文本形态（strict 声明违规 /
json schema 参数越界 / tool schema 定义违规 / context_length / other）
各 ≥3 例，经宿主单源分类器 :func:`provider.classify_status_failure`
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

#: 五类 × 3 例的合成 400 语料（category, text, expected）。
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
