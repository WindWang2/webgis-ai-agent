"""Pi 工具回调的应答整形（纯函数面；从 agent_pi_bridge 拆出）。

桥接本体是行数棘轮盯着的 God module；这里只放不依赖桥接内部状态的应答
构造：details 瘦身、组合 admission 的 typed 拒绝、嵌套路径的重复拦截提示、
结果超限的结构化错误。ABI 类型取自 ``pi_abi_models`` —— 本模块顶层不
import ``agent_pi_bridge``（防环）。桥接模块以原名单名重导出这些函数。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from app.services.chat.pi_abi_models import PiToolRequest, PiToolResponse

logger = logging.getLogger(__name__)

#: details 的 JSON 上限；超出只保留模型 / 前端还要读的键。
_DETAILS_MAX_BYTES = 65536
_DETAILS_OVERFLOW_KEEP = frozenset({
    "type", "result_ref", "imageRef", "mapspec_fingerprint", "success",
    "summary", "status", "feature_count", "bbox", "command", "layer_id",
    "source_id", "design_candidates", "webgis_interaction_request",
    # qa-classic-gis Open-15：widget 挂载通道——溢出裁剪也不得丢（有界小对象）。
    "ui_actions",
})


def slim_pi_details_payload(result: Any) -> Any:
    """Cap details payload to 64KB and strip large images/features."""
    details_payload: Any = getattr(result, "raw_result", result)
    if isinstance(details_payload, dict):
        details_payload = dict(details_payload)
        # G36（ADR-0291）：result_images 的字节走原生 content 通道
        # （abi_tool_response 窄投影）——details 不重复携带 base64。
        if "result_images" in details_payload:
            details_payload.pop("result_images", None)
        # Raster data URL is not needed — frontend mounts via result_ref / imageRef
        if "image" in details_payload and isinstance(details_payload.get("image"), str):
            img = details_payload["image"]
            if img.startswith("data:image/") and len(img) > 1024:
                details_payload.pop("image", None)
                ref = getattr(result, "geojson_ref", None) or details_payload.get("result_ref")
                if ref:
                    details_payload["imageRef"] = ref
        # GeoJSON body already stored as ref — strip from details too
        if "geojson" in details_payload:
            details_payload.pop("geojson", None)
        if isinstance(details_payload.get("data"), dict) and details_payload["data"].get("type") == "FeatureCollection":
            # keep summary, drop heavy features array
            data_fc = details_payload["data"]
            if isinstance(data_fc.get("features"), list) and len(data_fc["features"]) > 100:
                details_payload["data"] = {k: v for k, v in data_fc.items() if k != "features"}
                details_payload["data"]["feature_count"] = len(data_fc["features"])
        # Cap details to 64KB JSON
        try:
            encoded = json.dumps(details_payload, ensure_ascii=False)
            if len(encoded.encode("utf-8")) > _DETAILS_MAX_BYTES:
                # Keep only essential keys
                keep = {k: v for k, v in details_payload.items() if k in _DETAILS_OVERFLOW_KEEP}
                # Scope uncertainty must survive the details overflow path,
                # just as it survives the model content formatter.
                from app.services.llm_result_formatter import scope_disclosure_metadata
                keep.update(scope_disclosure_metadata(details_payload))
                if keep:
                    details_payload = keep
                else:
                    details_payload = {"summary": str(details_payload.get("summary", ""))[:2000], "result_ref": details_payload.get("result_ref") or details_payload.get("imageRef")}
        except Exception:  # noqa: BLE001
            logger.debug("[PiBridge] slim details payload failed", exc_info=True)
    return details_payload


def nested_repeat_payload(note: str) -> str:
    """嵌套（codemode）路径的重复拦截提示 → 可 JSON.parse 的对象字符串。

    嵌套结果是给脚本消费的字符串：裸文本提示会让脚本的 JSON.parse 先抛错，
    模型读不到「同参不再执行」而原样重试（视觉闭环 QA Case 10：同一调用连撞
    4 次）。顶层提示保持人读文本不变。
    """
    return json.dumps({
        "success": True, "repeated": True, "note": "Loop blocked",
        "message": note,
        "correction_hint": "同参调用不会再执行：复用上一次的结果（已 store 的用 load 取回），或改变参数后再调用",
    }, ensure_ascii=False)


def composition_reject_response(
    request: PiToolRequest, tool_name: str, admission: Any
) -> PiToolResponse:
    """GOAL-20261201-01（WP03/WP04/WP05）：组合 admission 的 typed 拒绝。

    reason 封闭词表（tracker.REJECT_*）；guidance 指明合法出路（顶层直呼 /
    收窄组合 / 等已运行分支完成），绝不伪造部分成功。指标计数 best-effort。
    """
    try:
        from app.services.chat.pi_surface_metrics import record_composition_reject

        record_composition_reject(
            tool_name, reason=admission.reason_code, depth=admission.depth
        )
    except Exception:  # noqa: BLE001 — 指标绝不阻断拒绝返回
        logger.debug("[PiBridge] composition reject metric skipped", exc_info=True)
    reason = admission.reason_code
    if reason == "NESTED_TOOL_BLOCKED":
        text = (
            f"Tool '{tool_name}' is not available inside a nested composition "
            "(unknown / restricted / currently unavailable tool). Discover it "
            "first, or call it at the top level."
        )
    elif reason == "MUTATING_NESTED_REJECTED":
        text = (
            f"Tool '{tool_name}' mutates state and cannot be called inside a "
            "nested composition (codemode script / nested tool call). Let the "
            "composition finish, then call this tool directly at the top level, "
            "where the normal confirmation gates apply. Do not wrap it in "
            f"webgis_execute either — call `{tool_name}` itself as the tool name "
            "with its own arguments."
        )
    elif reason == "COMPOSITION_DEPTH_EXCEEDED":
        text = (
            f"Composition depth budget exceeded (depth {admission.depth}). "
            "Narrow the composition or call this tool at the top level."
        )
    elif reason == "COMPOSITION_CHILDREN_EXCEEDED":
        text = (
            "Composition sub-call budget exceeded for this turn. Finish the "
            "current composition first, or split the work across turns."
        )
    elif reason == "COMPOSITION_OUTPUT_BUDGET_EXCEEDED":
        text = (
            "Composition output budget exceeded (aggregate bounded results). "
            "Consume existing refs instead of issuing more sub-calls, or "
            "finish the composition."
        )
    elif reason == "COMPOSITION_WALL_BUDGET_EXCEEDED":
        text = (
            "Composition wall-clock budget exceeded for this turn: nested "
            "calls (codemode, webgis_execute) are now rejected until the turn "
            "ends. Do not retry them — issue every further tool call directly "
            "at the top level."
        )
    else:
        text = f"Composition budget exceeded ({reason}). Call this tool at the top level."
    details: dict[str, object] = {
        "error": reason,
        "tool": str(tool_name)[:128],
        "depth": int(admission.depth),
    }
    reasons = tuple(getattr(admission, "reasons", ()) or ())
    if reasons:
        details["reasons"] = [str(r)[:48] for r in reasons[:4]]
    return PiToolResponse(
        toolCallId=request.toolCallId,
        content=[{"type": "text", "text": text}],
        details=details,
        isError=True,
    )


def _fmt_bytes(n: Optional[int]) -> str:
    mb = (n or 0) / (1024 * 1024)
    return f"{mb:.1f}MB" if mb >= 1 else f"{(n or 0) / 1024:.0f}KB"


def result_too_large_payload(
    payload_bytes: Optional[int], max_bytes: Optional[int]
) -> tuple[str, str, dict[str, object]]:
    """工具结果超过会话单产物字节上限时的结构化错误 → (正文, 缩小建议, details)。

    视觉闭环 QA Case 4 实测：982 所学校的双环缓冲一个结果就超过上限，此前
    冒泡成 /pi-tools/execute 500 —— 模型只看到 "HTTP 500"，既不知道是结果
    太大，也不知道怎么缩小。这是结果规模问题而非服务故障。
    """
    scale = (
        f"{_fmt_bytes(payload_bytes)} 超过会话单产物上限 {_fmt_bytes(max_bytes)}"
        if max_bytes and payload_bytes else "超过会话单产物字节上限"
    )
    text = f"工具结果过大（{scale}），未能保存为地图可用的数据引用。"
    hint = (
        "缩小这次输出后重试：缓冲区 / 环带用 merge_rings=true，"
        "只对研究区内的要素做，降低几何分辨率（如 quad_segs），或按区县分批。"
    )
    return text, hint, {
        "success": False, "code": "RESULT_TOO_LARGE",
        "error": text, "correction_hint": hint,
    }
