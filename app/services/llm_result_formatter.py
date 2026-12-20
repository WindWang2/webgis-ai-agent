"""LLM Result Formatter (app/services/llm_result_formatter.py).

Deep domain module for formatting tool execution results, payload slimming,
GeoJSON feature property sampling, self-healing error formatting, and event log trimming.
"""
from __future__ import annotations

from app.lib.tool_result_errors import is_error_like_result

import json
import logging
import math
from typing import Any, Optional

from app.utils.geojson import geojson_bbox

logger = logging.getLogger(__name__)

# ─── 结果脱敏与元数据提取常量 ─────────────────────────

MSG_MAX_CHARS = 2500
# Successful model payloads have a UTF-8 byte budget. Keep the separate
# character constant for legacy presentation/error-text callers.
MSG_MAX_BYTES = 2500
VALUE_MAX_CHARS = 80
SAMPLE_FEATURES = 5
PROPERTY_KEYS_MAX = 15
#: 单层 label.authoring 的 SSE 字节帽（schema 已有 256 条 / 文本 / 偏移业务上限）。
_MAX_LABEL_AUTHORING_BYTES = 65536


_PRESERVED_META_KEYS = (
    "bbox",
    "layer_id",
    "feature_count",
    "alias",
    "command",
    "status",
    "ref_id",
    "result_ref",
    "resolved_layer_id",
    "message",
    "mapspec_fingerprint",
    "runtime_observation_seq",
    # audit4 #979: harness 计划类工具的有界裁决投影（capability→resolved_tool
    # 表）。summary 分支此前把它整包丢弃 —— 计划骨架永远到不了 LLM。
    "guidance",
    # V2 P9：分析质量证据（input/output/dropped/working_crs，有界 dict，
    # app/lib/geo_analysis/evidence.py）。summary 分支此前丢弃它 —— 计数
    # 与工作 CRS 正是 LLM 引用数值结论时要的证据。
    "quality_evidence",
    # Kriging slice：不确定面（克里金标准差）的独立 ref。工具 summary 声称
    # 已输出不确定面 —— 没有这个键 LLM 永远拿不到 ref，声明就是假的。
    "uncertainty_ref",
    # carto-design M2：设计候选紧凑投影（webgis_map_product 的
    # design_digest；全量 design_candidates 走 details/raw 面）。Agent
    # 解释「为何选/为何弃」的通道——summary 分支此前整包丢弃。
    "design_digest",
    # G13 / WP07：分析产物封套（capability-artifact/v2）的主 ref 与
    # 有界 artifact 声明（ref/stored/fingerprint/rows）。summary 分支
    # 此前丢弃它们 —— LLM 拿不到 ref 就无法在下一轮把上一次结果当
    # 输入传回，封套宣称的「可复用」就是假的。
    "data_ref",
    "artifact",
    "read_back_hint",
)


# ── #439: 最终体积闸（Zero-Big-Data-Context 的最后一道防线） ──────────────────
# slim_tool_result 是常规工具结果进入 LLM 上下文前的闸口
# (tool_dispatch_service.llm_payload)；错误文案走 bound_llm_text。
# 旧实现只对特定形状/键
# (geojson/image/features) 做了削减：
#   (a) 纯字符串结果超长时原样返回（return result_str 兜底）；
#   (b) dict 分支里 data/rows/chart 等非 geojson 键全量保留
#       （web_search 每次就这样塞进 ~10KB snippets）。
# 这里加一道与形状/键名无关的总量钳制：任何 LLM-bound payload ≤ MSG_MAX_CHARS。
_SLIM_KEY_VALUE_MAX_CHARS = 600   # 非保留字符串值的初始钳制长度
_SLIM_LIST_MAX_ITEMS = 20         # 列表初始保留条数
_SLIM_DICT_MAX_KEYS = 30          # dict 初始保留键数（与 _truncate_properties 同思路）
_SLIM_HARD_FLOOR = 40             # 折半下限；到顶仍超预算则硬切并打标
_SLIM_TRUNCATION_SUFFIX = "…[已截断]"
_SLIM_MAX_DEPTH = 8


def bound_llm_text(text: str, *, max_chars: int = MSG_MAX_CHARS) -> str:
    """Bound presentation text only, preserving small messages verbatim.

    Callers may reserve space for a bounded suffix such as a recovery note.
    This character budget does not apply to raw diagnostics or result data.
    """
    max_chars = max(0, max_chars)
    if len(text) <= max_chars:
        return text
    marker = _SLIM_TRUNCATION_SUFFIX[:max_chars]
    return text[:max_chars - len(marker)] + marker


def _has_nonfinite_float(value: Any, depth: int = 0) -> bool:
    if depth > _SLIM_MAX_DEPTH:
        return False
    if isinstance(value, float):
        return math.isnan(value) or math.isinf(value)
    if isinstance(value, dict):
        return any(_has_nonfinite_float(v, depth + 1) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_nonfinite_float(v, depth + 1) for v in value)
    return False


def _clamp_sized_value(v: Any, str_limit: int, list_limit: int, depth: int = 0) -> Any:
    """递归钳制一个 JSON-ish 值：字符串→str_limit，列表→list_limit 条
    （省略数打标），dict→前 list 个键（省略数打标）。非有限浮点转 None；
    正常大小的元数据（bbox 四元组、feature_count、短 message 等）在任何
    轮次都不会被触碰。
    """
    if depth > _SLIM_MAX_DEPTH:
        return _SLIM_TRUNCATION_SUFFIX
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if isinstance(v, str):
        if len(v) > str_limit:
            return v[: str_limit - 1] + "…"
        return v
    if isinstance(v, list):
        out = [
            _clamp_sized_value(item, str_limit, list_limit, depth + 1)
            for item in v[:list_limit]
        ]
        omitted = len(v) - list_limit
        if omitted > 0:
            out.append(f"(…另有 {omitted} 项因上下文预算省略)")
        return out
    if isinstance(v, dict):
        out = {}
        for i, (k, val) in enumerate(v.items()):
            if i >= _SLIM_DICT_MAX_KEYS:
                out["__more_keys__"] = len(v) - _SLIM_DICT_MAX_KEYS
                break
            out[k] = _clamp_sized_value(val, str_limit, list_limit, depth + 1)
        return out
    return v


def _bound_utf8_text(text: str) -> str:
    """Truncate without splitting a code point or exceeding the byte cap."""
    encoded = text.encode("utf-8")
    if len(encoded) <= MSG_MAX_BYTES:
        return text
    suffix = _SLIM_TRUNCATION_SUFFIX
    prefix = encoded[:MSG_MAX_BYTES - len(suffix.encode("utf-8"))]
    return prefix.decode("utf-8", errors="ignore") + suffix


def scope_disclosure_metadata(result: Any) -> dict:
    """Small mandatory scope evidence, independent of truncatable summaries."""
    scope = result.get("scope_geography") if isinstance(result, dict) else None
    if not isinstance(scope, dict) or scope.get("verdict") not in (
        "matched", "mismatched", "unverified",
    ):
        return {}
    projected = {"verdict": scope["verdict"]}
    for key, limit in (("reason", 120), ("evidence", 20)):
        if isinstance(scope.get(key), str):
            projected[key] = scope[key][:limit]
    required = {"scope_geography": projected}
    if scope["verdict"] == "unverified":
        # Fixed wording cannot be displaced by long diagnostics or a scope
        # name. The full localized disclosure remains in raw/SSE evidence.
        required["warnings"] = [
            "scope_unverified: Data location is not verified against the requested scope. "
            "Do not claim the scope has been checked."
        ]
    return required


def _serialize_under_budget(value: Any, *, required: Optional[dict] = None) -> str:
    """序列化并强制 ≤ MSG_MAX_BYTES（UTF-8）；required 证据不参与裁剪。

    策略：先用宽松钳制（600 字符/20 条/30 键）序列化——常规结果完全不受
    影响；仍超预算则对字符串/列表限额逐轮折半（JSON 始终保持合法），
    到下限仍超（病态宽而浅的结构）才硬切并追加截断标记，保证不变量
    绝对成立。
    """
    str_limit = _SLIM_KEY_VALUE_MAX_CHARS
    list_limit = _SLIM_LIST_MAX_ITEMS
    while True:
        try:
            projected = _clamp_sized_value(value, str_limit, list_limit)
            if required:
                warnings = projected.get("warnings") if isinstance(projected, dict) else None
                projected = {**projected, **required}
                if isinstance(warnings, list) and required.get("warnings"):
                    # Reserve the scope warning without erasing other safety
                    # findings. Only optional diagnostic detail is clamped.
                    projected["warnings"] = required["warnings"] + [
                        warning for warning in warnings if warning not in required["warnings"]
                    ]
            payload = json.dumps(projected, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            if required:
                return json.dumps({**required, "truncated": True}, ensure_ascii=False, allow_nan=False)
            return _bound_utf8_text(str(value))
        if len(payload.encode("utf-8")) <= MSG_MAX_BYTES:
            return payload
        if str_limit <= _SLIM_HARD_FLOOR and list_limit <= 1:
            if required:
                # A pathological wide object must not chop off mandatory
                # scope evidence, or turn its JSON into an incomplete string.
                return json.dumps({**required, "truncated": True}, ensure_ascii=False, allow_nan=False)
            return _bound_utf8_text(payload)
        str_limit = max(_SLIM_HARD_FLOOR, str_limit // 2)
        list_limit = max(1, list_limit // 2)


def _slim_cartographic_review(value: Any) -> Optional[dict]:
    """Keep actionable review evidence bounded for the agent/frontend."""
    if not isinstance(value, dict):
        return None
    review = value.get("review") if isinstance(value.get("review"), dict) else {}
    checks = []
    for check in (review.get("checks") or []):
        if not isinstance(check, dict) or check.get("status") == "pass":
            continue
        projected = {
            key: check.get(key)
            for key in (
                "rule", "status", "severity", "message", "layer_id",
                "source_id", "evidence_class", "evidence", "repairability",
                "suggested_fix",
            )
            if check.get(key) is not None
        }
        try:
            if len(json.dumps(projected, ensure_ascii=False).encode("utf-8")) <= 4096:
                checks.append(projected)
        except (TypeError, ValueError):
            continue
        if len(checks) >= 12:
            break
    return {
        "stage": value.get("stage"),
        "status": value.get("status"),
        "termination_reason": value.get("termination_reason"),
        "repair_count": value.get("repair_count", 0),
        "checks": checks,
    }


_ACTION_INSTRUCTION_MAX_CHARS = 600
_ACTION_MAX_ITEMS = 24


def _bound_action_value(v: Any, depth: int = 0) -> Any:
    """next_action.arguments 的有界投影：字符串截断、容器限长、深度 ≤ 3。"""
    if isinstance(v, str):
        return _truncate_value(v)
    if not isinstance(v, (dict, list)) or depth >= 3:
        return v if isinstance(v, (int, float, bool)) or v is None else _truncate_value(str(v))
    if isinstance(v, dict):
        items = list(v.items())
        out = {str(k): _bound_action_value(val, depth + 1) for k, val in items[:_ACTION_MAX_ITEMS]}
        if len(items) > _ACTION_MAX_ITEMS:
            out["__more_keys__"] = len(items) - _ACTION_MAX_ITEMS
        return out
    out_list = [_bound_action_value(item, depth + 1) for item in v[:_ACTION_MAX_ITEMS]]
    if len(v) > _ACTION_MAX_ITEMS:
        out_list.append(f"…(+{len(v) - _ACTION_MAX_ITEMS})")
    return out_list


def _slim_next_action(action: Any) -> Optional[dict]:
    if not isinstance(action, dict) or not isinstance(action.get("tool"), str):
        return None
    return {
        "tool": action["tool"][:64],
        "arguments": _bound_action_value(action.get("arguments")),
        "instruction": _truncate_value(action.get("instruction"), _ACTION_INSTRUCTION_MAX_CHARS),
    }


def _truncate_value(v: Any, limit: int = VALUE_MAX_CHARS) -> Any:
    if isinstance(v, str) and len(v) > limit:
        return v[: limit - 1] + "…"
    return v


def _truncate_properties(props: dict, value_limit: int = VALUE_MAX_CHARS, max_keys: int = PROPERTY_KEYS_MAX) -> dict:
    if not isinstance(props, dict):
        return props
    out: dict = {}
    for i, (k, v) in enumerate(props.items()):
        if i >= max_keys:
            out["__more_keys__"] = len(props) - max_keys
            break
        out[k] = _truncate_value(v, value_limit)
    return out


def normalize_tool_args(raw: Any) -> str:
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        return json.dumps(parsed, ensure_ascii=False, sort_keys=True)
    except (json.JSONDecodeError, TypeError):
        return str(raw)


def is_error_dict(result: Any) -> bool:
    return isinstance(result, dict) and result.get("success") is False and "code" in result




def is_tool_error_result(result: Any) -> bool:
    """#529: unified tool-failure classification — canonical
    ``std_error_response`` shape OR the ``{"error": <str>}`` normal-return
    shape. Use this everywhere a consumer classifies a tool result as failed.
    """
    return is_error_dict(result) or is_error_like_result(result)


def wrap_error_dict_for_llm(tool_name: str, result: dict) -> str:
    from app.services.chat.prompt import construct_self_healing_message
    code = result.get("code", "TOOL_ERROR")
    message = result.get("message", "")
    # `or code`：error_type 键存在但值为 None 的失败 dict（GeoAnalysisResult
    # 族经 to_llm_response 携带 error_type=None）此前把 None 一路传进
    # construct_self_healing_message，对 None 做 `in` 判断 TypeError 崩溃。
    error_type = result.get("error_type") or code
    hint = result.get("correction_hint")
    if hint and hint not in message:
        message = f"{message}\n({hint})"
    return construct_self_healing_message(tool_name, message, error_type)


_ZONE_LABEL_KEYS = (
    "name", "NAME", "district", "adname", "cityname", "zone_name", "label", "名称",
)
_ZONE_VALUE_KEYS = (
    "rate", "numerator", "denominator", "point_count", "count", "value", "mean", "sum",
)
_ZONE_ROW_CAP = 16


def _zone_value_projection(result: dict) -> Optional[dict]:
    """Numeric per-zone rows from a summary result's FeatureCollection.

    ``summary`` keeps only the zone count. The rates live on ``data`` features,
    which the summary branch otherwise drops even when the payload is short.
    Geometry is not copied.
    """
    summary = result.get("summary")
    zonal = isinstance(summary, dict) and (
        "zones" in summary or "rate_kind" in summary
    )
    data = result.get("data")
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        return None
    features = data.get("features")
    if not isinstance(features, list) or not features:
        return None
    if not zonal:
        sample = features[0] if isinstance(features[0], dict) else None
        props = sample.get("properties") if isinstance(sample, dict) else None
        if not isinstance(props, dict) or "rate" not in props:
            return None
    rows: list[dict] = []
    for feature in features:
        if len(rows) >= _ZONE_ROW_CAP:
            break
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties")
        props = props if isinstance(props, dict) else {}
        row: dict = {}
        for key in _ZONE_LABEL_KEYS:
            value = props.get(key)
            if isinstance(value, str) and value.strip():
                row["name"] = value.strip()[:64]
                break
        if "name" not in row and feature.get("id") not in (None, ""):
            row["name"] = str(feature.get("id"))[:64]
        for key in _ZONE_VALUE_KEYS:
            if key not in props:
                continue
            value = props.get(key)
            if isinstance(value, bool):
                continue
            if value is None or isinstance(value, (int, float)):
                row[key] = value
        if any(key in row for key in _ZONE_VALUE_KEYS):
            rows.append(row)
    if not rows:
        return None
    projected: dict = {"rows": rows}
    omitted = len(features) - len(rows)
    if omitted > 0:
        projected["omitted"] = omitted
    return projected


_FEATURE_ROW_CAP = 16
_FEATURE_ROW_KEYS_MAX = 6


def _feature_rows_projection(features: list) -> tuple[list[dict], int]:
    """要素列表的属性行投影（几何不复制）—— 超预算降级用。

    返回 (行列表, 未列出的要素数)。每行 = 要素 id + 截断后的属性。
    """
    rows: list[dict] = []
    for feature in features[:_FEATURE_ROW_CAP]:
        if not isinstance(feature, dict):
            continue
        row: dict = {}
        if feature.get("id") not in (None, ""):
            row["id"] = feature.get("id")
        props = feature.get("properties")
        if isinstance(props, dict):
            row.update(_truncate_properties(props, max_keys=_FEATURE_ROW_KEYS_MAX))
        rows.append(row)
    return rows, max(0, len(features) - _FEATURE_ROW_CAP)


_PYTHON_STDOUT_MAX_CHARS = 800
_PYTHON_STDERR_MAX_CHARS = 600
_PYTHON_WORKSPACE_CONTENT_MAX_CHARS = 1200


def _bound_str_preserve(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[: max(0, limit - 1)] + "…", True


def _preserve_python_result_fields(result: dict, slim: dict) -> None:
    """Explicit bounded projection for execute_python / python_workspace results.

    Keeps stdout/stderr outside the 80-char _PRESERVED_META_KEYS loop so the
    LLM retains real script output, tracebacks, result_data, artifacts, and
    workspace file contents while still passing through _serialize_under_budget.
    """
    is_python_exec = (
        isinstance(result.get("exit_code"), int)
        or isinstance(result.get("timed_out"), bool)
    )
    if is_python_exec:
        if "exit_code" in result:
            slim["exit_code"] = result["exit_code"]
        if "timed_out" in result:
            slim["timed_out"] = bool(result["timed_out"])
        if isinstance(result.get("script"), str) and result["script"]:
            slim["script"] = result["script"][:120]

        stdout = result.get("stdout")
        if isinstance(stdout, str) and stdout:
            bounded_out, out_trunc = _bound_str_preserve(stdout, _PYTHON_STDOUT_MAX_CHARS)
            slim["stdout"] = bounded_out
            if out_trunc or result.get("stdout_truncated"):
                slim["stdout_truncated"] = True
        elif result.get("stdout_truncated"):
            slim["stdout_truncated"] = True

        stderr = result.get("stderr")
        if isinstance(stderr, str) and stderr:
            bounded_err, err_trunc = _bound_str_preserve(stderr, _PYTHON_STDERR_MAX_CHARS)
            slim["stderr"] = bounded_err
            if err_trunc or result.get("stderr_truncated"):
                slim["stderr_truncated"] = True
        elif result.get("stderr_truncated"):
            slim["stderr_truncated"] = True

        if "result_data" in result and result["result_data"] is not None:
            slim["result_data"] = _clamp_sized_value(result["result_data"], 300, 12)

        for list_key, cap in (("created_files", 16), ("modified_files", 16), ("geojson_refs", 8)):
            raw_list = result.get(list_key)
            if isinstance(raw_list, list) and raw_list:
                slim[list_key] = [str(item)[:160] for item in raw_list[:cap]]

        artifacts = result.get("artifacts")
        if isinstance(artifacts, list) and artifacts:
            brief_artifacts = []
            for item in artifacts[:8]:
                if not isinstance(item, dict):
                    continue
                entry: dict[str, object] = {}
                for ak in ("workspace_path", "ref_id", "download_url", "media_type", "bytes", "geojson_ref"):
                    if item.get(ak) is not None:
                        entry[ak] = item[ak]
                if entry:
                    brief_artifacts.append(entry)
            if brief_artifacts:
                slim["artifacts"] = brief_artifacts
        return

    action = result.get("action")
    if (
        action in ("list", "read", "write", "delete")
        and "success" in result
        and ("files" in result or "content" in result or "path" in result)
    ):
        slim["action"] = action
        if result.get("path") is not None:
            slim["path"] = str(result["path"])[:160]
        if isinstance(result.get("bytes"), int):
            slim["bytes"] = result["bytes"]
        if result.get("truncated") is True:
            slim["truncated"] = True
        files = result.get("files")
        if isinstance(files, list):
            brief_files = []
            for entry in files[:30]:
                if isinstance(entry, dict) and entry.get("path") is not None:
                    brief_files.append({
                        "path": str(entry["path"])[:160],
                        "bytes": entry.get("bytes", 0),
                    })
            slim["files"] = brief_files
        content = result.get("content")
        if isinstance(content, str):
            bounded_content, content_trunc = _bound_str_preserve(
                content, _PYTHON_WORKSPACE_CONTENT_MAX_CHARS
            )
            slim["content"] = bounded_content
            if content_trunc:
                slim["truncated"] = True


def slim_tool_result(result: Any, result_str: str, session_geojson_ref: Optional[str]) -> str:
    required = scope_disclosure_metadata(result)
    if isinstance(result, dict) and "summary" in result:
        slim = {"summary": result["summary"]}
        if required and isinstance(result.get("warnings"), list):
            slim["warnings"] = result["warnings"]
        if session_geojson_ref:
            slim["ref_id"] = session_geojson_ref
        zone_values = _zone_value_projection(result)
        if zone_values is not None:
            slim["zone_values"] = zone_values["rows"]
            if zone_values.get("omitted"):
                slim["zone_values_omitted"] = zone_values["omitted"]
        for k in _PRESERVED_META_KEYS:
            v = result.get(k)
            if v is not None and k not in slim:
                slim[k] = _truncate_value(v) if isinstance(v, str) else v
        _preserve_python_result_fields(result, slim)
        # next_action 是协议的引导通道：带 summary 的结果（计划类工具等）
        # 此前在 summary 分支被整包丢弃，工具给了下一步模型也看不到。
        action = _slim_next_action(result.get("next_action"))
        if action is not None:
            slim["next_action"] = action
        if "error_type" in result and result["error_type"]:
            slim["error_type"] = result["error_type"]
        if "correction_hint" in result and result["correction_hint"]:
            slim["correction_hint"] = result["correction_hint"]
        review = _slim_cartographic_review(result.get("cartographic_review"))
        if review is not None:
            slim["cartographic_review"] = review
        # #439：summary 分支同样过总量闸 —— 病态超长的 summary/保留键也不能
        # 突破上下文预算。
        return _serialize_under_budget(slim, required=required)

    # ui_actions 携带者不得直通——result_str 是含 ui_actions 的预序列化全文
    # （widget 通道永不进 LLM 上下文）；落入下方 dict 投影安全剥离。
    _carries_ui_actions = isinstance(result, dict) and "ui_actions" in result
    if not _carries_ui_actions and not required and len(result_str.encode("utf-8")) <= MSG_MAX_BYTES and not _has_nonfinite_float(result):
        return result_str

    if isinstance(result, dict):
        geojson = result.get("geojson")
        is_direct_fc = result.get("type") == "FeatureCollection" and "features" in result
        if is_direct_fc:
            geojson = result

        # ui_actions 是 widget 挂载通道（ADR-0194），绝不进 LLM 上下文。
        slim = {k: v for k, v in result.items() if k not in ("geojson", "image", "features", "ui_actions")}

        if isinstance(geojson, dict) and "features" in geojson:
            features = geojson["features"]
            feature_count = len(features)
            from app.utils.geojson import summarize_feature_properties
            typed_properties, raw_samples = summarize_feature_properties(
                features,
                sample_size=max(SAMPLE_FEATURES, 10),
                max_keys=PROPERTY_KEYS_MAX,
                ignored_keys=set(),
            )
            sample = []
            for props in raw_samples[:SAMPLE_FEATURES]:
                sample.append({"properties": _truncate_properties(props)})

            ref_hint = (
                f"如需进一步空间分析，请调用工具并将 geojson 参数设为 \"{session_geojson_ref}\"。"
                if session_geojson_ref
                else ""
            )
            slim["geojson_summary"] = {
                "feature_count": feature_count,
                "typed_properties": typed_properties,
                "sample_properties": sample,
                "note": f"数据已推送至前端（共 {feature_count} 个要素）。{ref_hint}",
            }
        elif result.get("type") == "heatmap_raster":
            slim["note"] = "栅格热力图已推送至前端，bbox=" + str(result.get("bbox"))

        features_list = result.get("features")
        if (
            isinstance(features_list, list) and features_list
            and not is_direct_fc and not isinstance(geojson, dict)
        ):
            # 要素页 / 要素列表（features 与分页等元数据并列，不是
            # FeatureCollection 载体）：体积超限时几何是大头 —— 先降级成
            # 「只留属性」的有界行，而不是把要素整段丢掉。此前这里静默丢弃
            # features，top-N 分页只剩分页元数据，模型拿不到「前 N 是谁」
            # （视觉闭环 QA Case 3 r12 / r14：转而给整层描边）。
            rows, omitted = _feature_rows_projection(features_list)
            if rows:
                slim["feature_rows"] = rows
                slim["feature_rows_note"] = (
                    f"结果体积超限，几何已省略；以上为前 {len(rows)} 个要素的属性"
                    + (f"（另有 {omitted} 个未列出）" if omitted else "")
                )

        # #439：非 geojson 键（data/rows/chart/untrusted blocks…）不再全量放行，
        # 统一过总量闸；geojson 摘要路径行为不变（正常大小不触发钳制）。
        return _serialize_under_budget(slim, required=required)

    # #439 (a)：纯字符串/裸列表兜底 —— 超长时也必须截断到预算内。
    if isinstance(result, str):
        return _bound_utf8_text(result)
    return _serialize_under_budget(result)


def _label_authoring_for_event(raw: Any) -> Any:
    """G16 label.authoring 的有界 SSE 投影（非法 / 超大 → None）。

    标量 label 补丁原本会把 authoring 整个丢掉，导致 live spec 只有居中自动
    注记、没有 offset / pinned（Open-2 r13）。这里复用 schema 与业务边界校验，
    不另建字段词表；最多 256 条覆写、每条文本 / 偏移均有既有上限，再按 64 KiB
    总量封顶。调用方对省略显式打 ``authoringOmitted``，不做部分覆写投影。
    """
    if raw is None:
        return None
    try:
        from app.lib.cartography.label_authoring import validate_override_bounds
        from app.lib.cartography.mapspec_schema import LabelAuthoringConfig

        payload = LabelAuthoringConfig.model_validate(raw).model_dump(
            mode="json", exclude_none=True,
        )
        for override in payload.get("overrides") or []:
            if validate_override_bounds(override):
                return None
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        return None
    return payload if len(encoded) <= _MAX_LABEL_AUTHORING_BYTES else None


def _with_layer_labels(projected: Any, spec: Any) -> Any:
    """step 结果摘要补带层的 ``label`` 契约（视觉闭环 QA Case 2 缺口 G）。

    指纹投影（``cartographic_projection``）是地图状态的身份，键集保持稳定，
    不含 label；但标注子层 / 仅标注覆盖层要靠摘要里的 label 才知道该层有
    标注 —— 此前摘要到前端后恒为「无标注」。标量成员 + 有界 G16 authoring；
    其它嵌套对象与要素体不上 SSE。
    """
    src_layers = spec.get("layers") if isinstance(spec, dict) else None
    out_layers = projected.get("layers") if isinstance(projected, dict) else None
    if not isinstance(src_layers, list) or not isinstance(out_layers, list):
        return projected
    labels: dict[Any, dict[str, object]] = {}
    for layer in src_layers:
        label = layer.get("label") if isinstance(layer, dict) else None
        if isinstance(label, dict) and layer.get("id") is not None:
            projected_label = {
                str(k): v for k, v in label.items()
                if isinstance(k, str) and isinstance(v, (str, int, float, bool))
            }
            raw_authoring = label.get("authoring")
            authoring = _label_authoring_for_event(raw_authoring)
            if authoring is not None:
                projected_label["authoring"] = authoring
            elif raw_authoring is not None:
                # 非法 / 超帽：整组省略并显式披露，绝不投半份覆写制造位置漂移。
                projected_label["authoringOmitted"] = True
            if projected_label:
                labels[layer["id"]] = projected_label
    if not labels:
        return projected
    return {
        **projected,
        "layers": [
            {**layer, "label": labels[layer["id"]]}
            if isinstance(layer, dict) and layer.get("id") in labels
            else layer
            for layer in out_layers
        ],
    }


def slim_event_result(result: Any) -> Any:
    if not isinstance(result, dict):
        return result

    bbox = result.get("bbox")
    if not bbox:
        if "geojson" in result:
            bbox = geojson_bbox(result["geojson"])
        elif result.get("type") == "FeatureCollection" and "features" in result:
            bbox = geojson_bbox(result)

    if isinstance(bbox, str) and bbox:
        import math
        try:
            parts = [float(x) for x in bbox.split(",") if x.strip()]
        except (ValueError, TypeError, OverflowError):
            parts = []
        bbox = None
        if len(parts) == 4 and all(math.isfinite(value) for value in parts):
            # GIS-P3-6: every producer in the repo emits [w,s,e,n] — parse in
            # that canonical order (the old s,w,n,e unpacking transposed a
            # canonical string into [s,w,n,e]).
            west, south, east, north = parts
            bbox = [west, south, east, north]

    # G36（ADR-0291）：result_images 的 base64 只走原生 content 通道
    # （abi_tool_response 窄投影给 vendor）——SSE/重放缓冲绝不携带
    # 图像字节（回执已有 derived_sha256 可追溯）。
    exclude = {"geojson", "features", "data_list", "grid", "data", "result_images"}
    slim = {k: v for k, v in result.items() if k not in exclude}

    if isinstance(result.get("mapspec"), dict):
        # Preserve only the same metadata projection used for deterministic
        # review; feature bodies never ride the SSE evidence path.
        from app.lib.cartography.quality_loop import cartographic_projection
        slim["mapspec"] = _with_layer_labels(
            cartographic_projection(result["mapspec"]), result["mapspec"]
        )
    review = _slim_cartographic_review(result.get("cartographic_review"))
    if review is not None:
        slim["cartographic_review"] = review

    if bbox:
        slim["bbox"] = bbox
    else:
        slim.pop("bbox", None)

    if "geojson" in result or "features" in result:
        slim["_streaming_note"] = "大体积要素数据已过滤，仅保留元数据。完整图层已自动加载。"

    return slim
