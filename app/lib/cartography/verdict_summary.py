"""Bounded LLM rendering of the session cartography harness verdict.

Agent ↔ harness 双向闭环的两个消费面共用：
- turn 开始注入（chat 路由组装，bridge 附着在用户消息尾部）；
- ``webgis_cartography_status`` 只读工具的 summary。

渲染是证据投影，不是数据通道：字段逐项封顶，整体再硬截断，防止把
verdict 变相当成 MapSpec/观测数据的搬运口。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

# 注入针对当前 MapSpec 代的一切 verdict：pass / fail / not_evaluated 都注入
# 微型三态 token——沉默不再是 pass（#657）。superseded 属于被新意图取代的
# 旧代（用户已向前走），无制图活动的会话不注入。
_SKIP_STATUSES = {"superseded"}
_SKIP_REASONS = {"no_session_harness", "no_mapspec_mutation"}
_PASS_STATUSES = {"passed", "passed_with_warnings"}

_VERDICT_MARKER = "CARTOGRAPHY_VERDICT"
_MAX_FAILED_CHECKS = 3
_MAX_MESSAGE_CHARS = 200
_MAX_TOTAL_CHARS = 1500
_STATUS_TOOL_NAME = "webgis_cartography_status"


def _clip(value: Any, limit: int) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def should_inject_verdict(
    review: Optional[Dict[str, Any]],
    current_fingerprint: Optional[str] = None,
) -> bool:
    """Return whether the stored verdict should enter the next Pi prompt.

    指纹守卫：verdict 的 ``mapspec_fingerprint`` 必须与当前 MapSpec 一致。
    跨代 verdict（指纹不匹配或缺失）描述的是旧地图状态，注入只会误导
    本 turn 的修正决策。当前指纹不可得（None）时同样不注入——无法验证
    就不当证据用，与 harness 的诚实语义一致。
    """
    if not isinstance(review, dict):
        return False
    cartography = review.get("cartography")
    if not isinstance(cartography, dict):
        return False
    if cartography.get("status") in _SKIP_STATUSES:
        return False
    if cartography.get("termination_reason") in _SKIP_REASONS:
        return False
    fingerprint = cartography.get("mapspec_fingerprint")
    if not fingerprint or not current_fingerprint:
        return False
    return str(fingerprint) == str(current_fingerprint)


def _verdict_token(status: str) -> str:
    """归一化为 #657 的三态注入 token：pass | fail | not_evaluated。

    #778: ``partial`` 意为「证据不完整」（desired 证据未齐或 runtime 观测
    未到达），不是失败 —— 映射为 not_evaluated（ADR-0061：无证据 ≠ 修正
    压力），避免对正确的地图注入假 fail 训练 agent 反复重做。只有
    failed_* / repair_exhausted 等真实失败态才映射 fail。
    """
    if status in _PASS_STATUSES:
        return "pass"
    if status == "not_evaluated" or status == "partial":
        return "not_evaluated"
    return "fail"


def _project_failed_checks(checks: Any) -> List[Dict[str, Any]]:
    """最多 3 条 fail/not_evaluated check 的 LLM 投影。"""
    projected: List[Dict[str, Any]] = []
    if not isinstance(checks, list):
        return projected
    for check in checks:
        if not isinstance(check, dict):
            continue
        if check.get("status") not in ("fail", "not_evaluated"):
            continue
        entry: Dict[str, Any] = {
            "rule": _clip(check.get("rule"), 80),
            "status": str(check.get("status") or ""),
            "message": _clip(check.get("message"), _MAX_MESSAGE_CHARS),
        }
        suggested_fix = check.get("suggested_fix")
        if isinstance(suggested_fix, dict) and suggested_fix:
            fix_text = json.dumps(suggested_fix, ensure_ascii=False, sort_keys=True)
            entry["suggested_fix"] = (
                suggested_fix if len(fix_text) <= _MAX_MESSAGE_CHARS
                else _clip(fix_text, _MAX_MESSAGE_CHARS)
            )
        elif suggested_fix:
            entry["suggested_fix"] = _clip(suggested_fix, _MAX_MESSAGE_CHARS)
        projected.append(entry)
        if len(projected) >= _MAX_FAILED_CHECKS:
            break
    return projected


def _project_visual_summary(cartography: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """视觉评审摘要投影（模型优先、规则兜底；只披露，不改三态 token）。"""
    rows = [
        item for item in cartography.get("visual_evidence") or []
        if isinstance(item, dict)
        and item.get("source") in ("visual_judge", "rule_visual_judge")
    ]
    if not rows:
        return None
    selected = None
    for source in ("visual_judge", "rule_visual_judge"):
        evaluated = [
            item for item in rows
            if item.get("source") == source and item.get("status") == "evaluated"
        ]
        if evaluated:
            selected = evaluated[-1]
            break
    if selected is None:
        selected = rows[-1]
    return {
        "status": str(selected.get("status") or "not_evaluated"),
        "source": str(selected.get("source") or ""),
        "reason": _clip(selected.get("reason"), 80),
        "error_count": int(selected.get("error_count") or 0),
        "warning_count": int(selected.get("warning_count") or 0),
    }


def _project_selfheal_suggestions(cartography: Dict[str, Any]) -> List[Dict[str, Any]]:
    """ADR-0158：未授权自愈动作的建议投影（≤3 条，供 agent 显式决策）。"""
    projected: List[Dict[str, Any]] = []
    for suggestion in cartography.get("selfheal_suggestions") or []:
        if not isinstance(suggestion, dict):
            continue
        projected.append({
            "action_id": _clip(suggestion.get("action_id"), 60),
            "risk": _clip(suggestion.get("risk"), 40),
            "reason": _clip(suggestion.get("reason"), 60),
        })
        if len(projected) >= 3:
            break
    return projected


def _project_feedback_axes(cartography: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Project unified feedback axes (visual / template_codegen / gis_semantics).

    Always disclose scores when the feedback blob exists — including on pass —
    so the agent sees both visual and template fitness, not only the three-state
    token. Bounded: status + score + reason per axis; no MapSpec payloads.
    """
    feedback = cartography.get("feedback")
    if not isinstance(feedback, dict) or not feedback:
        return None
    axes_in = feedback.get("axes") if isinstance(feedback.get("axes"), dict) else {}
    scores_in = feedback.get("scores") if isinstance(feedback.get("scores"), dict) else {}
    projected_axes: Dict[str, Any] = {}
    for name in ("visual", "template_codegen", "gis_semantics"):
        axis = axes_in.get(name) if isinstance(axes_in.get(name), dict) else {}
        projected_axes[name] = {
            "status": str(axis.get("status") or "not_evaluated"),
            "score": axis.get("score", scores_in.get(name)),
            "evaluated": bool(axis.get("evaluated")) if "evaluated" in axis else axis.get("score") is not None,
            "reason": _clip(axis.get("reason"), 80),
        }
    return {
        "overall_status": str(feedback.get("overall_status") or "not_evaluated"),
        "scores": {
            "visual": projected_axes["visual"]["score"],
            "template_codegen": projected_axes["template_codegen"]["score"],
            "gis_semantics": projected_axes["gis_semantics"]["score"],
        },
        "axes": projected_axes,
    }


def render_verdict_for_llm(review: Dict[str, Any]) -> str:
    """Render one bounded ``[CARTOGRAPHY_VERDICT]`` block for the model.

    输入是 ``_cartographic_review`` 存储形态（``session_id`` / ``cartography``
    / ``gate`` / ``overall_passed``）。调用方负责先过 :func:`should_inject_verdict`
    （prompt 注入路径）；工具路径直接渲染，把完整判定交还给 agent。

    #657：body 一律携带三态 ``verdict`` token（pass | fail | not_evaluated），
    省略 ``overall_passed``；pass 只渲染微型 token，原始 status、
    termination_reason、失败检查项与修复进度只出现在非 pass 上。
    """
    cartography = review.get("cartography") if isinstance(review.get("cartography"), dict) else {}
    token = _verdict_token(str(cartography.get("status") or "not_evaluated"))
    # Unified feedback axes (visual / template_codegen / gis_semantics) — always
    # project when present so pass is not silent on scored dimensions.
    feedback_axes = _project_feedback_axes(cartography)
    # Fail-closed (#1325): never inject pass + "No corrective action" while
    # feedback.overall_status=fail (template/codegen or other axis failed).
    if (
        feedback_axes is not None
        and str(feedback_axes.get("overall_status") or "") == "fail"
        and token == "pass"
    ):
        token = "fail"
    body: Dict[str, Any] = {
        "verdict": token,
        "mapspec_fingerprint": cartography.get("mapspec_fingerprint"),
    }
    if feedback_axes is not None:
        body["feedback"] = feedback_axes

    if token != "pass":
        body.update({
            "status": str(cartography.get("status") or "not_evaluated"),
            "termination_reason": str(cartography.get("termination_reason") or ""),
            "desired_status": str(cartography.get("desired_status") or "not_evaluated"),
            "runtime_status": str(cartography.get("runtime_status") or "not_evaluated"),
        })
        failed_checks = _project_failed_checks(cartography.get("checks"))
        if failed_checks:
            body["failed_checks"] = failed_checks
        repair_attempts = cartography.get("repair_attempts")
        if isinstance(repair_attempts, list) and repair_attempts:
            body["repair_attempts"] = [
                {
                    "iteration": attempt.get("iteration"),
                    "status": str(attempt.get("status") or ""),
                    "repairability": str(attempt.get("repairability") or ""),
                    # ADR-0158 增量字段：新动作类型/回退/改善判定可见。
                    **(
                        {"action_name": _clip(attempt.get("action_name"), 48)}
                        if attempt.get("action_name") else {}
                    ),
                    **(
                        {"improved": bool(attempt.get("improved"))}
                        if attempt.get("improved") is not None else {}
                    ),
                }
                for attempt in repair_attempts[-2:]
                if isinstance(attempt, dict)
            ]
        visual_summary = _project_visual_summary(cartography)
        if visual_summary is not None:
            body["visual"] = visual_summary
        selfheal_suggestions = _project_selfheal_suggestions(cartography)
        if selfheal_suggestions:
            body["selfheal_suggestions"] = selfheal_suggestions
    serialized = json.dumps(body, ensure_ascii=False, sort_keys=True)
    if len(serialized) > _MAX_TOTAL_CHARS:
        # 兜底：逐级丢弃可选投影后再序列化 —— 绝不 slice JSON 文本
        # （硬截断产出非法 JSON，注入 prompt 后模型无法解析）。
        for key in ("failed_checks", "selfheal_suggestions", "feedback",
                    "repair_attempts", "visual"):
            body.pop(key, None)
            serialized = json.dumps(body, ensure_ascii=False, sort_keys=True)
            if len(serialized) <= _MAX_TOTAL_CHARS:
                break
    if len(serialized) > _MAX_TOTAL_CHARS:
        serialized = json.dumps(
            {"verdict": token, "truncated": True},
            ensure_ascii=False, sort_keys=True,
        )
    if token == "pass":
        hint = "No corrective action needed."
    elif str(cartography.get("termination_reason") or "") == "stale_mapspec_fingerprint":
        # 审查属于更早的 MapSpec 代（后续变更未重新审查）：这里的 fail 只说明这份
        # 审查已过期，不代表地图有错。引导刷新审查而不是「纠正」——后者实测会让
        # 模型反复改版式 / 找模板，直到回合被循环保护中止。
        hint = (
            "This review is superseded by a newer MapSpec generation (not a cartography "
            "defect): refresh it with ONE webgis_map_product on the current layers, then "
            "answer. Do not re-fetch data, re-mount layers, or change templates. "
        )
    else:
        hint = "Plan a corrective webgis_* action."
    return (
        f"[{_VERDICT_MARKER}]\n"
        f"{serialized}\n"
        "Server-verified cartography harness verdict for the CURRENT map state. "
        f"{hint} "
        f"Query `{_STATUS_TOOL_NAME}` for full details."
    )
