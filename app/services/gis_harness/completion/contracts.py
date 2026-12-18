"""Completion runtime 契约（constants + dataclasses）— ADR-0081 / ADR-0091。

本模块是完成度词表的单一来源：validator 族
（``app.services.gis_harness.completion.validators``）、pipeline、渲染观察侧
（``render_observation``）与外部调用方都从这里取 finding codes / 状态词表 /
repair action codes，不建第二份字面量表。完整设计（性能契约、有界修复、
幂等门）见 ADR-0081 与 ADR-0091（Runtime V4 §33 包拆分说明）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ADR-0216：render-apply 归因词表与 bounded finding 载体归位
# app/contracts/completion（lib/cartography/render_apply_ack 跨层消费方
# 直取 kernel）；此处 re-export 保持既有 import path。
from app.contracts.completion import (  # noqa: F401
    F_RENDER_APPLY_FAILED,
    MAX_FINDING_DETAIL,
    MapCompletionFinding,
)
# ── 契约常量（有界，确定性）─────────────────────────────────────────
MAX_FINALIZATION_PASSES = 2
MAX_FINDINGS = 12
MAX_DISCLOSED_REPAIRS = 6
# 修复记忆上限（> 披露上限：记忆是 one-shot 语义的载体，多组件/多层会话
# 需要 >6 条 —— 挤掉最老记忆会复活 B-4 回归；披露面仍按 6 条有界）。
MAX_REPAIR_MEMORY = 32
# planner 的 role 词表是 primary | secondary | reference（planner.py 的
# PlannedLayer.role）；"result" 只是历史防御值。secondary 是结果通道
# （如成都场景的行政区统计 choropleth）—— 漏掉它会让副结果层整体逃逸
# 校验、假 complete（review H-1）。reference 是语境层，不算结果。
RESULT_LAYER_ROLES = ("primary", "secondary", "result")

# 完成态：pending（DAG 未终态）→ needs_repair（存在可修复发现）→
# complete（无 error 发现；warning 允许）/ failed（存在不可修复 error）。
STATUS_PENDING = "pending"
STATUS_NEEDS_REPAIR = "needs_repair"
STATUS_COMPLETE = "complete"
STATUS_FAILED = "failed"

# finding codes（machine-readable，前端/测试依赖这些字面量）
F_NEEDS_EXECUTION = "needs_execution"
# 终态阻塞（failed/unavailable 行）：DAG 不会再自愈 —— 与 needs_execution
# （turn 中段的 open 行）分开披露，否则 blocked 场景被 pending 吞掉、
# 零产品级披露（review H-3）。
F_EXECUTION_BLOCKED = "execution_blocked"
F_ARTIFACT_MISSING = "artifact_missing"
F_ARTIFACT_EXPIRED = "artifact_expired"
F_EMPTY_RESULT = "empty_result"
F_NO_RESULT_LAYER = "no_result_layer"
F_LAYER_MISSING = "layer_missing"
F_SOURCE_MISSING = "source_missing"
F_LAYER_HIDDEN = "layer_hidden"
F_COMPONENT_MISSING = "component_missing"
F_COMPONENT_DISABLED = "component_disabled"
F_LAYOUT_CONFLICT = "layout_conflict"
F_ORPHAN_BINDING = "orphan_binding"
F_VIEWPORT_NO_BBOX = "viewport_no_bbox"

# P9 渲染级 finding codes（validator 在 render_observation.py —— 单一词表
# 定义在此，避免两处漂移）。runtime 渲染缺口可自愈（re-render/re-observation
# 收敛），状态归 needs_repair 而非 failed（transient semantics）。
F_RENDER_UNVERIFIED = "render_unverified"
F_RENDER_REVISION_STALE = "render_revision_stale"
F_RENDER_LAYER_MISSING = "render_layer_missing"
F_RENDER_SOURCE_MISSING = "render_source_missing"
F_RENDER_COMPONENT_MISSING = "render_component_missing"
F_RENDER_ERROR = "render_error"
# V5 W5（ADR-0248 D5）：rendered-state telemetry 深化 —— requested intent ↔
# actual rendered state 的逐层核对照 面。全部 optional-telemetry 门控：
# 旧客户端不带新字段 → 不产生新 finding（向后兼容，诚实缺席披露）。
F_RENDER_INCOMPLETE = "render_incomplete"
F_RENDER_STYLE_NOT_APPLIED = "render_style_not_applied"
F_CHART_DATA_MISSING = "chart_data_missing"

# 语义级 QA（desired-state 语义，非槽位在场性）：组合路径被绕过
# （webgis_component_update 手工增删组件）时，槽位校验看不见
# 「图层语义 ↔ 图例类型」的匹配。
F_SEMANTIC_LEGEND_MISSING = "semantic_legend_missing"
F_SEMANTIC_LEGEND_MISMATCH = "semantic_legend_mismatch"
F_TITLE_MISSING_REPORT = "title_missing_report_product"
F_CRS_NOT_WGS84 = "crs_not_wgs84"

# V3 final map verification finding codes（map_verification.py 消费）：
# 图层顺序 / 结果越界 / 陈旧覆盖层 —— 均为 warning 级增值披露（不推翻
# 既有 status 语义，V3 聚合进 final_map_status）。
F_LAYER_ORDER = "layer_order_issue"
F_EXTENT_MISMATCH = "result_outside_viewport"
F_STALE_OVERLAY = "stale_overlay"

# V4 Wave 7（ADR-0104）completion-time 审计 finding codes：
# - 地图模型兼容性此前只在组合期（component_resolver）过滤，完成期不
#   复核 —— 组合被绕过（手工组件/图层改动）时无披露。
F_MAP_MODEL_MISMATCH = "map_model_mismatch"
# - 「全透明结果层」的**结构代理**检查：spec 层 paint 不透明度为 0 且
#   enabled+visible —— 像素级空白画布验证仍是 agent 工具
#   （heuristic_visual_proxies，不进判定门），本码只做诚实披露。
F_LAYER_TRANSPARENT = "layer_transparent"
# ADR-0349 WP3：数量对比图声明比例圆但主结果层落成 fill（可修复一次）。
F_EXPRESSION_PROPORTIONAL_MISMATCH = "expression_proportional_declared_fill"

# H01（K4）：任务语义存续 —— 受保护分析任务（intent 层 hint 护栏的
# 完成层对偶）不得由纯视觉族交付：定量密度被降级为视觉热力是语义违约，
# 不能被「渲染完美」掩盖。family 词表 = recipe_packs 的 workflow_family。
# 值 = 小写 snake 机器码（本模块词表约定；随 verdict reasons 外泄给
# 前端/测试，不能是常量名本身）。
F_TASK_SEMANTIC_DOWNGRADED = "task_semantic_downgraded"
TASK_SEMANTIC_FAMILY_GUARDS: Dict[str, Tuple[str, ...]] = {
    "analytical_density": ("visual_density",),
}

RUNTIME_RENDER_CODES = frozenset({
    F_RENDER_LAYER_MISSING,
    F_RENDER_SOURCE_MISSING,
    F_RENDER_COMPONENT_MISSING,
    F_RENDER_ERROR,
    F_RENDER_INCOMPLETE,
    F_RENDER_STYLE_NOT_APPLIED,
    F_CHART_DATA_MISSING,
    F_RENDER_APPLY_FAILED,
})

# render_status 词表（P9；validator 在 render_observation.py，词表同址定义）
RENDER_VERIFIED = "verified"              # 匹配 revision 的观察在场且校验通过
RENDER_ISSUES = "issues"                  # 匹配 revision 但结果层/源/必需组件缺席
RENDER_STALE = "stale"                    # observation revision ≠ 当前 revision
RENDER_UNKNOWN = "unknown"                # 无观察 / 旧客户端 / pre-revision 观察
RENDER_NOT_APPLICABLE = "not_applicable"  # 无可观察的产品面

# V3 final map verification 词表（Goal §九）：任何「要求成图」的 workflow
# 在 finalize 前必须给出最终地图状态裁决 —— verified（全绿）/
# verified_with_degradation（成图但带披露：stale/unknown 观察、顺序/越界/
# 陈旧覆盖层警告）/ failed（结果层缺失或渲染缺口）/ unknown（无可验证面）。
FINAL_MAP_VERIFIED = "verified"
FINAL_MAP_DEGRADED = "verified_with_degradation"
FINAL_MAP_FAILED = "failed"
FINAL_MAP_UNKNOWN = "unknown"

# ── Product Verdict（VNext §14 —— 专业产品裁决词表）────────────────
# 完成管线之上的**单字产品裁决**：前端/评估/发布门消费的最终状态面。
# 词表冻结（机器读契约）；推导是纯函数（derive_product_verdict）。
VERDICT_READY = "READY"
VERDICT_READY_WITH_WARNINGS = "READY_WITH_WARNINGS"
VERDICT_NEEDS_REPAIR = "NEEDS_REPAIR"
VERDICT_BLOCKED_BY_DATA = "BLOCKED_BY_DATA"
VERDICT_BLOCKED_BY_METHOD = "BLOCKED_BY_METHOD"

#: 数据族阻断码（不可自愈的数据缺席/过期/空结果/执行终态阻塞）。
_DATA_BLOCK_CODES = frozenset({
    F_ARTIFACT_MISSING,
    F_ARTIFACT_EXPIRED,
    F_EMPTY_RESULT,
    F_EXECUTION_BLOCKED,
    F_SOURCE_MISSING,
    F_RENDER_SOURCE_MISSING,
})


#: Workflow V2（Goal C / C7）完成契约维度词表 —— 与
#: workflow_schema.COMPLETION_DIMENSIONS 同词表（此处平铺避免循环 import；
#: parity 测试锁定两表一致）。
COMPLETION_DIMENSION_VOCAB = (
    "data", "analysis", "science", "cartography",
    "observed_map", "methodology_disclosure", "uncertainty_disclosure",
)


def _resumed_verify_stale_nodes(chapter: Dict[str, Any]) -> List[str]:
    """恢复后验证的 stale 节点（review A/MAJOR-2(b) 首选硬输入）。

    仅 ``resumed_from.verify`` 结论非 unknown 时采纳其 ``stale_nodes``；
    unknown = 验证无证据（旧版锚点/快照失败），不断言重算 —— 该面由
    终验入口的行缺席 pending 披露覆盖（review A/MAJOR-2(c)）。
    """
    resumed = chapter.get("resumed_from")
    verify = (resumed or {}).get("verify") if isinstance(resumed, dict) else None
    if not isinstance(verify, dict):
        return []
    if str(verify.get("workflow_verdict") or "unknown") == "unknown":
        return []
    return [str(n)[:64] for n in (verify.get("stale_nodes") or [])
            if str(n or "")][:8]


def evaluate_completion_contract(
    result: "MapCompletionResult",
    methodology_warnings: Optional[List[Dict[str, Any]]] = None,
    chapter: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """七维完成契约评估（C7）：从「工具跑过」到可审计的完成语义。

    纯函数、确定性、有界。chapter 携带 planner 落盘的 ``workflow_contract``
    （workflow 契约评估摘要）；无该键（纯 V1 recipe / 旧会话）时维度按
    经典管线证据推导 —— 不虚构满足，也不倒退历史行为。
    """
    mw = [w for w in (methodology_warnings or []) if isinstance(w, dict)]
    chapter = chapter if isinstance(chapter, dict) else {}
    wf_contract = chapter.get("workflow_contract")
    wf_contract = wf_contract if isinstance(wf_contract, dict) else {}

    errors = result.error_findings
    obligations = wf_contract.get("obligations") or []
    method_blockers = [str(b) for b in (wf_contract.get("method_blockers") or [])]
    data_blockers = [str(b) for b in (wf_contract.get("data_blockers") or [])]

    disclosed_codes = {str(w.get("code")) for w in mw if w.get("code")}
    obligation_codes = {
        str(o.get("warning_code")) for o in obligations
        if o.get("warning_code") and o.get("status") in ("warning", "degraded", "blocked")
    }
    # R1-A2：not_allowed 语义降级（声明 blocks_completion 的工作流回退）
    # 是 science 维的硬违反 —— 触发证据在章节 fallbacks 的
    # evidence.downgrade_class == "not_allowed"。
    blocking_fallbacks = [
        str(fb.get("reason_code") or "")
        for fb in chapter.get("fallbacks") or []
        if isinstance(fb, dict)
        and isinstance(fb.get("evidence"), dict)
        and fb["evidence"].get("downgrade_class") == "not_allowed"
        and fb.get("reason_code")
    ]

    # H01（K2/K3）：五态资格 + 回退档消费（finalize 契约的加性键；旧章节
    # 无该键 → 全部按缺席处理，零漂移）。blocked 资格若被**已声明允许的
    # 降级**（downgrade_class != not_allowed 的 fallback decision，如分母
    # 缺失 → raw_counts）覆盖，则交由方法论披露压档，不判 BLOCKED。
    data_quals = [
        q for q in (wf_contract.get("data_qualifications") or [])
        if isinstance(q, dict) and q.get("role")
    ]
    fallback_tier = str(wf_contract.get("fallback_tier") or "")
    allowed_downgrade_codes = {
        str(fb.get("reason_code") or "")
        for fb in chapter.get("fallbacks") or []
        if isinstance(fb, dict)
        and isinstance(fb.get("evidence"), dict)
        and str(fb["evidence"].get("downgrade_class") or "") != "not_allowed"
        and fb.get("reason_code")
    }
    blocking_data_quals = [
        q for q in data_quals
        if str(q.get("state")) == "blocked"
        and not (
            set(str(c) for c in (q.get("reason_codes") or []))
            & allowed_downgrade_codes
        )
    ]
    # tier=blocked 必然蕴含 blocked 资格状态在场（fallback_v3 的 tier 推导
    # 以 data_states 为输入），未覆盖者已进 blocking_data_quals —— 单一
    # 事实源，不重复推导。
    data_qualification_blocked = bool(blocking_data_quals)

    # ── 七维推导（缺证据的维度诚实置 False）──────────────────────────
    # V6 Wave 7：workflow runtime 的 stale 节点是 analysis 维硬输入 ——
    # 「工具执行成功」不再充分：证据漂移/reuse unsafe 的节点必须重算
    # （统一 findings 投影单点读取；无运行态块的旧章节零漂移）。
    from app.services.gis_harness.completion.unified_findings import (
        stale_runtime_nodes,
    )
    from app.services.gis_harness.runtime_bridge import WORKFLOW_RUNTIME_KEY

    runtime_stale = stale_runtime_nodes(chapter.get(WORKFLOW_RUNTIME_KEY))
    # V6 W14 Resume VNext（review A/MAJOR-2）：恢复后验证的 stale 节点是
    # analysis 维硬输入 —— 跨 session 恢复后行证据缺席时运行态块为空，
    # 统一 findings 投影看不见漂移，首选 resumed_from.verify.stale_nodes；
    # 仅 verify 结论非 unknown 时采纳（unknown = 无证据，不断言重算）。
    resumed_stale = _resumed_verify_stale_nodes(chapter)

    data_ok = (
        not data_blockers
        and not data_qualification_blocked
        and not any(f.code in _DATA_BLOCK_CODES for f in errors)
    )
    analysis_ok = not any(f.code == F_NEEDS_EXECUTION for f in errors) \
        and result.status != STATUS_PENDING \
        and not runtime_stale and not resumed_stale
    science_ok = (
        not method_blockers
        and not blocking_fallbacks
        and not any(
            str(o.get("status")) == "blocked"
            and str(o.get("on_violation")) == "block_method"
            for o in obligations)
    )
    cartography_ok = (
        result.layer_status == "valid" and result.component_status == "valid"
        and not any(f.code in (F_LAYER_MISSING, F_NO_RESULT_LAYER, F_COMPONENT_MISSING)
                    for f in errors)
    )
    observed_ok = result.render_status in ("verified", "not_applicable")
    methodology_ok = obligation_codes.issubset(disclosed_codes)
    # V4 Wave 7（审计 06）：uncertainty 维此前只检测 blocked 义务 ——
    # 「欠不确定性披露但仅 warning」的义务照样过维。收紧： owed 义务
    # （warning/degraded/blocked）在场时必须有**匹配 owed 码**的披露证据：
    # - 显式通道：chapter["uncertainty_disclosures"]（[{code, text}]）；
    # - 既有披露通道：methodology_warnings 中与 owed 义务 warning_code
    #   相同的码（planner 义务联动会自动写入 —— review R2 MAJOR-6：
    #   此前该键无任何生产写者 → 结构性 false-REJECT；且无码匹配校验
    #   → 证据可伪造。两处一并修复）。
    uncertainty_owed = [
        o for o in obligations
        if str(o.get("kind")) == "uncertainty"
        and str(o.get("status")) in ("warning", "degraded", "blocked")
    ]
    owed_codes = {
        str(o.get("warning_code")) for o in uncertainty_owed if o.get("warning_code")
    }
    owed_ids = {str(o.get("obligation_id")) for o in uncertainty_owed}
    explicit_codes = {
        str(d.get("code") or "")
        for d in chapter.get("uncertainty_disclosures") or []
        if isinstance(d, dict)
    }
    disclosed_warning_codes = {str(w.get("code")) for w in mw if w.get("code")}
    # re-review LOW：owed 义务可能无 warning_code（schema 允许空串）——
    # 退化到 obligation_id 匹配（义务联动的 warnings 载荷携带 id）；两者
    # 皆无机器标识的 owed 义务以「任意显式披露在场」作保守证据。
    disclosed_ids = {
        str(w.get("obligation_id") or "")
        for w in mw if isinstance(w, dict) and w.get("obligation_id")
    }
    if owed_codes:
        uncertainty_evidence = bool(
            (owed_codes & explicit_codes) or (owed_codes & disclosed_warning_codes)
            or (owed_ids & disclosed_ids)
        )
    else:
        uncertainty_evidence = bool(explicit_codes) or bool(disclosed_ids)
    uncertainty_evidence = uncertainty_evidence and bool(uncertainty_owed)
    uncertainty_ok = not any(
        str(o.get("kind")) == "uncertainty" and str(o.get("status")) == "blocked"
        for o in obligations
    ) and (not uncertainty_owed or uncertainty_evidence)

    dimensions = {
        "data": data_ok,
        "analysis": analysis_ok,
        "science": science_ok,
        "cartography": cartography_ok,
        "observed_map": observed_ok,
        "methodology_disclosure": methodology_ok,
        "uncertainty_disclosure": uncertainty_ok,
    }
    return {
        "dimensions": dimensions,
        "method_blockers": method_blockers[:8],
        "data_blockers": data_blockers[:8],
        "blocking_fallbacks": blocking_fallbacks[:8],
        "workflow_present": bool(wf_contract),
        "uncertainty_owed": len(uncertainty_owed),
        "uncertainty_disclosed": int(uncertainty_evidence),
        "runtime_stale_nodes": runtime_stale,
        "resumed_stale_nodes": resumed_stale,
        # H01（K2/K3/K4）：资格/回退档/语义存续的裁决输入面（additive）。
        "data_qualification_states": {
            str(q["role"]): str(q.get("state")) for q in data_quals
        },
        "fallback_tier": fallback_tier,
        "data_qualification_blocked": data_qualification_blocked,
        "workflow_family": str(wf_contract.get("workflow_family") or ""),
    }


def derive_product_verdict(
    result: "MapCompletionResult",
    methodology_warnings: Optional[List[Dict[str, Any]]] = None,
    *,
    chapter: Optional[Dict[str, Any]] = None,
    cartographic_review: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """MapCompletionResult (+章节方法论警告 + workflow 契约) → 产品裁决。

    ``cartographic_review``（V7 Goal 08，additive 可选）：quality_loop 的
    ``CartographicLoopResult.to_dict()``。缺省 None = 不参与裁决（既有
    调用零漂移）；传入时投影 additive ``cartography`` 摘要
    （status/blocking_rules/warning_rules/auto_repairable），且 deterministic
    fail（``no_deterministic_failures=False``）压低 READY 档位 ——
    「布局破损不能被 Ready 掩盖」，与 runtime_stale 同序。

    纯函数、确定性、有界：
    - failed 且错误全部是数据族 → BLOCKED_BY_DATA；
    - failed 且存在非数据族错误 → BLOCKED_BY_METHOD（方法/表达层无法
      在修复预算内收敛）；
    - needs_repair / pending → NEEDS_REPAIR（修复中，未到裁决）；
    - complete 且零警告（含方法论警告）→ READY；
    - complete 带警告（含方法论警告）→ READY_WITH_WARNINGS —— 方法论
      披露永远压低裁决档位，不允许「带分母缺失披露的 READY」。
    - Workflow V2（Goal C / C7）：``chapter["workflow_contract"]`` 的
      block_method 违反（science 维不满足）→ 即使渲染完美也裁决
      BLOCKED_BY_METHOD ——「方法不成立不能被漂亮地图掩盖」；block 策略
      数据角色缺失 → BLOCKED_BY_DATA。输出附七维完成契约
      （``completion_dimensions``），additive：旧读者忽略零漂移。
    """
    errors = result.error_findings
    warnings = [f for f in result.findings if f.severity == "warning"]
    mw = [w for w in (methodology_warnings or []) if isinstance(w, dict)]
    data_errors = [f.code for f in errors if f.code in _DATA_BLOCK_CODES]
    method_errors = [f.code for f in errors if f.code not in _DATA_BLOCK_CODES]

    contract = evaluate_completion_contract(result, mw, chapter)

    if result.status == STATUS_FAILED:
        # 双族并存时数据先行（上游因）—— method_errors 仍随行披露。
        verdict = VERDICT_BLOCKED_BY_DATA if data_errors else VERDICT_BLOCKED_BY_METHOD
        reasons = sorted(set(data_errors + method_errors))[:6]
    elif result.status in (STATUS_NEEDS_REPAIR, STATUS_PENDING):
        verdict = VERDICT_NEEDS_REPAIR
        reasons = sorted({f.code for f in result.findings if f.severity == "error"})[:6]
    else:
        verdict = (
            VERDICT_READY if not warnings and not mw
            else VERDICT_READY_WITH_WARNINGS
        )
        reasons = sorted({f.code for f in warnings})[:6]

    # V2 追加裁决：workflow 契约的数据维/科学维硬违反压过 complete 档位
    # （数据族先行，与 failed 分支同序）。
    if verdict in (VERDICT_READY, VERDICT_READY_WITH_WARNINGS):
        if contract["data_blockers"]:
            verdict = VERDICT_BLOCKED_BY_DATA
            reasons = sorted(set(contract["data_blockers"]))[:6]
        elif contract["method_blockers"] or contract["blocking_fallbacks"]:
            verdict = VERDICT_BLOCKED_BY_METHOD
            reasons = sorted(
                set(contract["method_blockers"]) | set(contract["blocking_fallbacks"])
            )[:6]

    # V6 Wave 7 追加裁决：workflow runtime 存在 stale 节点时不得 READY ——
    # 「工具执行成功」不足以为据：证据漂移/reuse unsafe 的节点必须先重算
    # （统一 findings 投影：runtime_node_stale → blocks_completion）。
    runtime_stale = list(contract.get("runtime_stale_nodes") or [])
    if runtime_stale and verdict in (VERDICT_READY, VERDICT_READY_WITH_WARNINGS):
        verdict = VERDICT_NEEDS_REPAIR
        reasons = sorted(set(reasons) | {"runtime_node_stale"})[:6]

    # H01（K2/K3）追加裁决：资格/回退档消费 —— blocked 资格（未被声明
    # 允许的降级覆盖）压过 complete 档位（BLOCKED_BY_DATA）；degraded/
    # minimal 档压 READY 为 READY_WITH_WARNINGS（回退披露义务，
    # 「降级交付不得伪装首选完成」）。旧章节无该键 → 零漂移。
    fallback_tier = str(contract.get("fallback_tier") or "")
    if verdict in (VERDICT_READY, VERDICT_READY_WITH_WARNINGS):
        if contract.get("data_qualification_blocked"):
            verdict = VERDICT_BLOCKED_BY_DATA
            reasons = sorted(set(reasons) | {"data_qualification_blocked"})[:6]
        elif fallback_tier in ("degraded", "minimal") and verdict == VERDICT_READY:
            verdict = VERDICT_READY_WITH_WARNINGS
            reasons = sorted(
                set(reasons) | {f"fallback_tier:{fallback_tier}"})[:6]

    # H01（K4）追加裁决：任务语义存续 —— 受保护分析任务（如定量密度）
    # 由纯视觉族交付 = 语义违约（用户问「每平方公里多少」，交付「哪里
    # 红」）→ BLOCKED_BY_METHOD，不能被渲染质量掩盖。intent/family 缺席
    # （V1 recipe / 旧章节）→ 不参与，零漂移。
    semantic_downgraded = False
    if verdict in (VERDICT_READY, VERDICT_READY_WITH_WARNINGS):
        chapter_intent = (
            chapter.get("intent") if isinstance(chapter, dict) else None
        )
        intent_task = (
            str(chapter_intent.get("task") or "")
            if isinstance(chapter_intent, dict) else ""
        )
        family = str(contract.get("workflow_family") or "")
        semantic_downgraded = bool(
            intent_task
            and family
            and intent_task in TASK_SEMANTIC_FAMILY_GUARDS
            and family in TASK_SEMANTIC_FAMILY_GUARDS[intent_task]
        )
        if semantic_downgraded:
            verdict = VERDICT_BLOCKED_BY_METHOD
            reasons = sorted(
                set(reasons) | {F_TASK_SEMANTIC_DOWNGRADED})[:6]

    # V6 W14 Resume VNext 追加裁决（review A/MAJOR-2(b)）：恢复后验证判
    # stale 的节点同样不得 READY —— 恢复后行证据缺席时运行态块为空，
    # 上一分支看不见漂移，此处以 resumed_from.verify 为准（同码披露，
    # 不新增产品级理由码）。
    resumed_stale = list(contract.get("resumed_stale_nodes") or [])
    if resumed_stale and verdict in (VERDICT_READY, VERDICT_READY_WITH_WARNINGS):
        verdict = VERDICT_NEEDS_REPAIR
        reasons = sorted(set(reasons) | {"runtime_node_stale"})[:6]

    # V7（Goal 08 Phase I）追加裁决：cartographic review 的 deterministic
    # fail 压低 READY（additive 参数 —— 缺省 None 不参与，零漂移）。
    # 降档以 blocking_rules 非空为准（= 真实 deterministic fail 清单）；
    # 键缺失的手工 dict 不得凭布尔缺省误降档。
    cartography_summary = _cartography_review_summary(cartographic_review)
    if (
        cartography_summary is not None
        and cartography_summary["blocking_rules"]
        and verdict in (VERDICT_READY, VERDICT_READY_WITH_WARNINGS)
    ):
        verdict = VERDICT_NEEDS_REPAIR
        reasons = sorted(
            set(reasons)
            | {f"cartography:{r}" for r in cartography_summary["blocking_rules"]}
        )[:6]

    payload = {
        "verdict": verdict,
        "reasons": reasons,
        "methodology_warning_count": len(mw),
        "methodology_warning_codes": sorted({
            str(w.get("code")) for w in mw if w.get("code")
        })[:8],
        "finding_counts": {
            "errors": len(errors),
            "warnings": len(warnings),
        },
        "completion_dimensions": contract["dimensions"],
        "workflow_contract_present": contract["workflow_present"],
        "runtime_stale_nodes": runtime_stale,
        "resumed_stale_nodes": resumed_stale,
        # H01（K2/K3/K4）：资格/回退档/语义存续的裁决披露面（additive）。
        "fallback_tier": fallback_tier,
        "task_semantic_downgraded": semantic_downgraded,
    }
    if cartography_summary is not None:
        payload["cartography"] = cartography_summary
    return payload


#: 制图评审摘要里各清单的 Disclosure 上界（有界载荷纪律）。
_CARTOGRAPHY_RULE_LIMIT = 8


def _cartography_review_summary(
    review: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """quality_loop 产物 → 有界裁决摘要（blocking/advisory 分离）。

    接受两种形状：``CartographicLoopResult.to_dict()``（review 嵌套 +
    attempts）或内层 ``CartographyReport.to_dict()``（checks 直挂）。
    """
    if not isinstance(review, dict):
        return None
    inner = review.get("review") if isinstance(review.get("review"), dict) else review
    checks = [c for c in inner.get("checks", []) if isinstance(c, dict)]
    if not checks and "checks" not in inner:
        # 两种合法形状都不携带 checks → 不是评审产物，不参与裁决
        # （空 dict 不得伪装成「有失败证据」而误降档）。
        return None
    blocking = sorted({
        str(c["rule"]) for c in checks
        if c.get("rule") and c.get("status") == "fail"
        and c.get("evidence_class") == "deterministic"
    })
    warnings = sorted({
        str(c["rule"]) for c in checks
        if c.get("rule") and c.get("status") == "warning"
    })[:_CARTOGRAPHY_RULE_LIMIT]
    auto_ops: List[str] = []
    for attempt in (review.get("attempts") or []):
        if not isinstance(attempt, dict):
            continue
        for repair in (attempt.get("repairs") or []):
            if isinstance(repair, dict) and repair.get("operation"):
                op = str(repair["operation"])[:32]
                if op not in auto_ops:
                    auto_ops.append(op)
    return {
        "status": str(review.get("status") or inner.get("status")
                      or "unknown")[:24],
        "no_deterministic_failures": bool(
            inner.get("no_deterministic_failures")),
        "blocking_rules": blocking[:_CARTOGRAPHY_RULE_LIMIT],
        "warning_rules": warnings,
        "auto_repairable": auto_ops[:_CARTOGRAPHY_RULE_LIMIT],
    }


# repair action codes（repairs_applied 里的字面量）
R_ADD_COMPONENT = "add_component"
R_ENABLE_COMPONENT = "enable_component"
R_SHOW_LAYER = "show_layer"
# ADR-0349 WP3：声明比例圆但落成 fill → 圆层 + 数据驱动半径（有界一次）。
R_EXPRESSION_PROPORTIONAL = "restore_proportional_symbol"

# 环内修复停止原因词表（W-C）：同一 finding 指纹在同一次终验运行内
# 复现且重复索要同一修复（或全量 findings 集合在修复后不变）→
# no_progress —— 诚实 needs_repair 披露，不在同运行内重复对抗
# （跨轮防循环仍归 W11 账本 + user-wins 守卫）。
LOOP_STOP_NONE = ""
LOOP_STOP_NO_PROGRESS = "no_progress"

# 组件 upsert 的默认 id（与 gis_harness.components 工厂一致；不引入第二
# 套默认值 —— 修复走 mutate_component 的同一工厂入口）。
# 与 gis_harness.components 工厂的默认 id 同表（review P2：categorical_legend
# 工厂默认 legend-categorical、statistics_panel 工厂默认 statistics —— 此前
# 手抄表与工厂漂移，add_component 修复会错配到别的组件 id 上）。
_COMPONENT_DEFAULT_IDS: Dict[str, str] = {
    "title": "title",
    "subtitle": "subtitle",
    "legend": "legend-main",
    "categorical_legend": "legend-categorical",
    "continuous_colorbar": "colorbar-main",
    "scale_bar": "scale-bar",
    "north_arrow": "north-arrow",
    "attribution": "attribution",
    "statistics_panel": "statistics",
    "chart_panel": "chart-panel",
}

# 单例组件（重复出现本身就是布局错误 —— 与 layout_constraints 同表）
_SINGLETON_TYPES = ("title", "subtitle", "north_arrow", "scale_bar", "attribution")


@dataclass
class MapCompletionResult:
    """完成态契约（deterministic / serializable / bounded）。

    不要求 LLM 解析长文本：``summary`` 单行有界，Pi 侧只消费投影行
    （``projection_line``），完整结构供 SessionPanel/测试/日志使用。
    """

    status: str = STATUS_PENDING
    findings: List[MapCompletionFinding] = field(default_factory=list)
    repairs_applied: List[str] = field(default_factory=list)
    viewport_status: str = "unknown"  # valid | repairable | invalid | not_applicable | unknown
    layer_status: str = "unknown"  # valid | issues | unknown
    component_status: str = "unknown"  # valid | issues | unknown
    export_status: str = "unknown"  # parity | divergent | unknown
    # P9 render observation：verified | issues | stale | unknown | not_applicable
    # （render_observation.py 词表；unknown = 无观察/旧客户端，向后兼容披露）
    render_status: str = "unknown"
    # V3 final map verification（Goal §九）：verified |
    # verified_with_degradation | failed | unknown —— 最终地图状态裁决，
    # 由 map_verification.verify_final_map 在 finalize 管线内聚合。
    final_map_status: str = FINAL_MAP_UNKNOWN
    passes: int = 0
    result_bbox: Optional[List[float]] = None
    summary: str = ""
    # V4 Wave 7（ADR-0104）：finalize 管线推导的单字产品裁决快照（与
    # map_product_block["product_verdict"] 同源）—— SSE 载荷的
    # task_complete 折叠直接消费，避免载荷侧重复推导。空 = 旧路径。
    product_verdict: str = ""
    # ADR-0183（G5）：终验点上已持久化的 goal satisfaction 块快照（单一
    # 来源 = map_product["goal_satisfaction"]；仅供 SSE 载荷透传，不入
    # ``to_dict`` 序列化面 —— 该面已由块承载）。None = 旧路径/评估缺席。
    goal_satisfaction: Optional[Dict[str, Any]] = None
    # GOAL 05（ADR-0279 M4）：终验点上已持久化的 goal verification 对账
    # 块快照（来源/纪律同上 —— 持久化成功才赋值；None = 旧路径/缺席）。
    goal_verification: Optional[Dict[str, Any]] = None
    # 环内修复停止原因（W-C）：``""``（未触发）| ``no_progress``（同运行内
    # 同 finding 复现 / findings 集合修复后不变 —— 诚实停止，不空转轮数）。
    loop_stop: str = LOOP_STOP_NONE
    # 视觉评估发现（W-D，seam 白名单产物；degradation_only 恒成立）。
    # 对象面供 repair planner 消费；``to_dict`` 序列化为有界 dict 列表。
    # None/空 = 评估器未配置或未触发（零行为变化）。
    visual_findings: Optional[List[Any]] = None
    # 视觉观察环披露（F15/ADR-0263）：跨运行 recurrence 记账摘要
    # {"recorded","recurrent","hard_stopped":[fp…]}。空 dict = 未记账
    # （评估器未配置/记账异常 —— ``to_dict`` 缺键不写，零漂移）。
    visual_loop: Dict[str, Any] = field(default_factory=dict)

    # ── 派生 ─────────────────────────────────────────────────────────
    @property
    def error_findings(self) -> List[MapCompletionFinding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def repairable_findings(self) -> List[MapCompletionFinding]:
        return [f for f in self.findings if f.repair is not None]

    def to_dict(self) -> Dict[str, Any]:
        """序列化投影（bounded：findings ≤ MAX_FINDINGS，repairs ≤ 6）。"""
        out = {
            "status": self.status,
            "summary": self.summary[:120],
            "viewport_status": self.viewport_status,
            "layer_status": self.layer_status,
            "component_status": self.component_status,
            "export_status": self.export_status,
            "render_status": self.render_status,
            "final_map_status": self.final_map_status,
            "passes": self.passes,
            "result_bbox": self.result_bbox,
            "repairs": list(self.repairs_applied[:MAX_DISCLOSED_REPAIRS]),
            "issues": [f.to_dict() for f in self.findings[:MAX_FINDINGS]],
        }
        # additive 披露（缺席不写键 —— 旧读者/旧形状零漂移）。
        if self.loop_stop:
            out["loop_stop"] = str(self.loop_stop)[:24]
        if self.visual_findings:
            out["visual_findings"] = [
                uf.to_dict() for uf in self.visual_findings[:8]
                if hasattr(uf, "to_dict")
            ]
        if self.visual_loop:
            loop = dict(self.visual_loop)
            loop["hard_stopped"] = [
                str(fp)[:64] for fp in (loop.get("hard_stopped") or [])[:8]
            ]
            out["visual_loop"] = loop
        return out

    def projection_line(self) -> str:
        """Pi 投影行（单行、有界；只进 [GIS Plan] 块尾部）。"""
        codes = sorted({f.code for f in self.error_findings})[:3]
        tail = f" ({','.join(codes)})" if codes else ""
        if self.status == STATUS_COMPLETE:
            # P9：stale 观察下的 final 是诚实披露（瞬态、re-observation 自愈）；
            # unknown（无观察能力）保持旧行文案 —— 旧客户端完成语义零漂移。
            if self.render_status == RENDER_STALE:
                return "Map product: final (render:stale)"
            return "Map product: final"
        if self.status == STATUS_NEEDS_REPAIR:
            return f"Map product: needs repair{tail}"
        if self.status == STATUS_FAILED:
            return f"Map product: incomplete{tail}"
        return "Map product: pending"


def _spec_layers(mapspec: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [ly for ly in (mapspec.get("layers") or []) if isinstance(ly, dict)]
