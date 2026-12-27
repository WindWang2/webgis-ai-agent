"""编排（validate → repair → revalidate，≤ MAX_FINALIZATION_PASSES）+ 章节持久化/披露
— ADR-0081 / ADR-0091。"""
from __future__ import annotations
from app.services.gis_harness.failure_observation import observe_optional_failure

import logging
import asyncio
from typing import Any, Dict, List, Optional

from .contracts import (
    F_COMPONENT_DISABLED,
    F_COMPONENT_MISSING,
    F_EXECUTION_BLOCKED,
    F_LAYER_HIDDEN,
    F_LAYER_MISSING,
    F_NEEDS_EXECUTION,
    F_NO_RESULT_LAYER,
    F_SOURCE_MISSING,
    F_VIEWPORT_NO_BBOX,
    LOOP_STOP_NONE,
    LOOP_STOP_NO_PROGRESS,
    MAX_DISCLOSED_REPAIRS,
    MAX_FINALIZATION_PASSES,
    MAX_FINDINGS,
    MAX_REPAIR_MEMORY,
    RUNTIME_RENDER_CODES,
    STATUS_COMPLETE,
    STATUS_FAILED,
    STATUS_NEEDS_REPAIR,
    STATUS_PENDING,
    VERDICT_READY,
    VERDICT_READY_WITH_WARNINGS,
    MapCompletionFinding,
    MapCompletionResult,
    _spec_layers,
)
from .inputs import gather_completion_inputs
from .repairs import _apply_repairs
from .validators import (
    assess_export_parity,
    derive_result_bbox,
    validate_artifacts,
    validate_components,
    validate_execution,
    validate_layers,
    validate_layout,
    validate_semantics,
)

def _emit_finalization_chain(result: MapCompletionResult, *, passes: int = 0) -> None:
    """终验链发射（阶段 15/16/17；turn 上下文缺席时静默跳过）。"""
    try:
        from app.lib.runtime.chain_emitters import emit_chain, emit_chain_once
        from app.lib.runtime.gis_trace import Stage

        emit_chain_once(
            Stage.VERIFICATION,
            status=result.status,
            render_status=result.render_status,
            finding_codes=sorted({f.code for f in result.findings})[:8],
        )
        if result.repairs_applied:
            emit_chain(
                Stage.REPAIR,
                applied=list(result.repairs_applied[:6]),
                passes=int(passes),
                loop_stop=str(result.loop_stop or "")[:24],
            )
        emit_chain_once(
            Stage.FINAL_VERDICT,
            verdict=result.product_verdict,
            final_map_status=result.final_map_status,
        )
    except Exception:  # noqa: BLE001 — 记录面绝不阻断终验
        logger.debug("[MapFinalizer] final verdict trace unavailable", exc_info=True)


logger = logging.getLogger(__name__)


def _product_completeness_report(chapter: dict[str, object]):
    """章节持久化 product_spec → 语义完整性报告（ADR-0211 统一消费面）。

    纯函数链（load → compile → validate）；编译上下文必须忠实复现生产
    组装路径（spec.template_id → 模板注册表），否则 source_note 等
    上下文相关检查会产生生产路径不会有的虚假警告、错误压低 verdict。
    无 spec / 损坏 spec / 编译异常 → None（finalizer 行为与历史一致，
    零回归面）。
    """
    try:
        from app.services.gis_harness.product_compiler import compile_product_spec
        from app.services.gis_harness.product_completeness import (
            validate_product_completeness,
        )
        from app.services.gis_harness.product_runtime import (
            load_chapter_product_spec,
        )

        spec = load_chapter_product_spec(chapter)
        if spec is None:
            return None
        template = None
        if spec.template_id:
            try:
                from app.services.gis_harness.product_templates import (
                    get_product_template_registry,
                )

                template = get_product_template_registry().get(spec.template_id)
            except Exception:  # noqa: BLE001 — 模板缺席按 None 降级
                template = None
        return validate_product_completeness(
            spec, compile_result=compile_product_spec(spec, template=template))
    except Exception:  # noqa: BLE001 — 增值消费，绝不阻断终验
        return None


def _validate_all(inputs: dict[str, object], chapter: dict[str, object]) -> List[MapCompletionFinding]:
    mapspec = inputs["mapspec"]
    findings: List[MapCompletionFinding] = []
    findings.extend(validate_artifacts(chapter, inputs["descriptors"]))
    findings.extend(validate_layers(chapter, mapspec, inputs["descriptors"]))
    findings.extend(
        validate_components(
            mapspec,
            inputs["required_slots"],
            [str(ly.get("id") or "") for ly in _spec_layers(mapspec)],
        )
    )
    findings.extend(validate_layout(mapspec))
    # ADR-0349 WP3：声明比例圆但主结果层落成 fill（可修复一次）。
    try:
        from app.services.gis_harness.expression_constraint import validate_expression_constraint

        findings.extend(validate_expression_constraint(
            chapter, mapspec, inputs.get("expression_declaration")))
    except Exception:  # noqa: BLE001 — 表达约束是增值披露，绝不阻断终验
        observe_optional_failure(__name__)
    findings.extend(
        validate_semantics(
            chapter,
            mapspec,
            inputs["required_slots"],
            contract=inputs.get("facet_contract"),
            records=inputs.get("artifact_records"),
        )
    )
    # V4 Wave 7（ADR-0104）：completion-time 模型兼容/全透明结构代理审计
    # （warning 级增值披露；validators import 放函数内防环）。
    try:
        from .validators.observation import (
            validate_map_model_compat as _vmmc,
            validate_layer_visibility_quality as _vlvq,
        )

        findings.extend(_vmmc(chapter, mapspec))
        findings.extend(_vlvq(chapter, mapspec))
    except Exception:  # noqa: BLE001 — 增值审计缺席不阻断终验
        observe_optional_failure(__name__)
    # V7（ADR-0134 D5）：地图感知批评（blank map / 出版件完整性 / label
    # collision / 聚合错位 —— 纯函数；增值披露，缺席不阻断终验）。
    try:
        from app.services.gis_harness.map_critique import critique_map_state

        findings.extend(critique_map_state(
            chapter, mapspec, inputs.get("render_observation")))
    except Exception:  # noqa: BLE001 — 增值批评缺席不阻断终验
        observe_optional_failure(__name__)
    # ADR-0211：产品语义完整性并入统一 findings（消费 product_completeness
    # 契约，不建第二验证器）。error 级参与状态阶梯（不撒谎的 complete），
    # 不携带 repair（修复归组装/执行通道）；码前缀 product_ 隔离词表。
    report = _product_completeness_report(chapter)
    if report is not None:
        findings.extend(
            MapCompletionFinding(
                code=f"product_{f.code}"[:48],
                severity=f.severity if f.severity in ("error", "warning") else "warning",
                target=str(f.view_id)[:64],
                detail=str(f.detail)[:160],
            )
            for f in report.findings
        )
    # 返回全量：状态判定（review 终审 F6，:285 起）必须看全量 findings，
    # 截断只是 result.findings 的披露上界 —— 在这里截断会让第 13 条起的
    # error 静默丢失、误判 complete
    return findings


async def run_map_finalization(
    session_id: str,
    *,
    chapter: Optional[dict[str, object]] = None,
    max_passes: int = MAX_FINALIZATION_PASSES,
    reason: str = "manual",
    prior_repairs: Optional[List[str]] = None,
    acceptance_out: Optional[dict[str, object]] = None,
) -> Optional[MapCompletionResult]:
    """对一个会话运行完成度终验。无 GIS 章节 → None（无事可终验）。

    有界：至多 ``max_passes`` 轮 validate→repair→revalidate；每轮 repair
    后重读 MapSpec（修复改变 desired state）。不可修复的 error 直接落
    needs_repair/failed，绝不循环。

    ``acceptance_out``（V7 D6）：可变 dict 出参 —— 调用方传入时回填意图
    验收判定（accepted / intent_verified / unmet），随 map_product 持久化。
    """
    from app.services.session_plan import load_session_plan

    if chapter is None:
        plan = await load_session_plan(session_id)
        chapter = plan.gis_chapter if plan is not None else None
    if not isinstance(chapter, dict) or not chapter:
        return None

    logger.info("[MapFinalizer] finalization_started session=%s reason=%s", session_id, reason)
    result = MapCompletionResult()
    exec_findings = validate_execution(chapter)
    if exec_findings:
        blocked = [f for f in exec_findings if f.code == F_EXECUTION_BLOCKED]
        has_open = any(f.code == F_NEEDS_EXECUTION for f in exec_findings)
        if has_open or not blocked:
            result.status = STATUS_PENDING
            result.findings = exec_findings[:MAX_FINDINGS]
            result.summary = "DAG not terminal — execution still owed"
            result.passes = 0
            return result
        # blocked-only（failed/unavailable 终态行）：DAG 已终态、执行欠账
        # 不会自愈 —— pending 会被静默吞掉（不落块不披露），turn 结束时
        # 零产品级披露（review H-3）。按 failed 披露欠重试/欠降级，交还
        # DAG/重试语义；finalizer 绝不自己重跑算法（ADR-0081）。
        result.status = STATUS_FAILED
        result.findings = blocked[:MAX_FINDINGS]
        result.summary = f"{len(blocked)} blocked nodes await retry/replan"
        result.passes = 0
        result.viewport_status = "not_applicable"
        result.layer_status = "unknown"
        result.component_status = "unknown"
        result.export_status = "unknown"
        return result


    inputs = await gather_completion_inputs(session_id, chapter)
    all_repairs: List[str] = []
    findings: List[MapCompletionFinding] = []
    passes = 0
    repaired_last_pass = False
    loop_stop = LOOP_STOP_NONE
    # W-C 环内 recurrence 记账：finding 指纹 → 本运行内已申请过的修复。
    # 记账发生在申请时（而非落账后）：同一 finding 再度索要同一修复 =
    # 修复未生效（通道拒绝/环境回退）——不在同运行内重复对抗，转
    # no_progress 诚实披露；transient 缺口由下一触发点重试（跨轮防循环
    # 仍归 W11 账本与 user-wins 守卫）。
    attempted: Dict[str, str] = {}

    def _finding_key(f: MapCompletionFinding) -> str:
        return f"{f.code}:{str(f.target)[:64]}"

    if max_passes <= 0:
        # 0 轮修复 ≠ 零校验：仍做一次纯校验，状态不得凭空 complete。
        findings = _validate_all(inputs, chapter)
    while passes < max_passes:
        passes += 1
        findings = _validate_all(inputs, chapter)
        fatal = [
            f
            for f in findings
            if f.severity == "error"
            and f.repair is None
            and f.code in (F_NO_RESULT_LAYER, F_LAYER_MISSING, F_SOURCE_MISSING)
        ]
        if fatal:
            # review P3：存在不可修复的结构性 error 时不再做组件修复 ——
            # 修复只会白付两轮 revision 而 status 仍 failed。
            repaired_last_pass = False
            break
        repairable = [f for f in findings if f.repair is not None]
        if not repairable:
            repaired_last_pass = False
            break
        retry_free = [
            f for f in repairable
            if attempted.get(_finding_key(f)) != str(f.repair)
        ]
        if not retry_free:
            # 全部可修复发现都在索要本运行已申请过的同一修复 —— findings
            # 可能整体未变（修复假成功）也可能部分收敛后剩余项无新修复；
            # 两者都是无进展，停止空转（review #3：该判定同时覆盖 fp 集
            # 合不变与"修复换了药"两种形态，不需要单独的集合相等检查）。
            loop_stop = LOOP_STOP_NO_PROGRESS
            break
        for f in retry_free:
            attempted[_finding_key(f)] = str(f.repair)
        repairs = await _apply_repairs(
            session_id, retry_free, inputs["mapspec"], prior_repairs=prior_repairs
        )
        all_repairs.extend(repairs)
        if not repairs:
            repaired_last_pass = False
            break  # 修复通道全部失败 → 再验也不会变，避免空转
        # 修复改变了 desired state —— 重读输入再验
        inputs = await gather_completion_inputs(session_id, chapter)
        repaired_last_pass = True

    # review P1：末轮刚应用过修复时，findings 还是修复前的快照 —— 用
    # 重读后的输入做一次终验（纯函数，零 I/O），状态才与新 desired state
    # 一致（否则 repairs_applied 与 findings 自相矛盾）。
    if repaired_last_pass:
        findings = _validate_all(inputs, chapter)

    # P9 渲染级校验（ADR-0086）：RenderObservation 是观察不是真相 —— 只产
    # 出披露 findings，无修复动作；stale/unknown 如实降级（不 false
    # complete），runtime 缺席归 needs_repair（可自愈），不落 failed。
    try:
        from app.services.gis_harness.render_observation import (
            validate_render_observation,
        )

        render_status, render_findings = validate_render_observation(
            chapter,
            inputs["mapspec"],
            inputs.get("render_observation"),
            int(inputs.get("mapspec_revision") or 0),
            inputs["required_slots"],
        )
        result.render_status = render_status
        findings = list(findings) + list(render_findings)
    except Exception:  # noqa: BLE001 — 渲染校验是增值披露，绝不阻断终验
        logger.warning("[MapFinalizer] render validation failed session=%s", session_id)
        result.render_status = "unknown"

    result.passes = passes
    result.loop_stop = loop_stop
    result.result_bbox = derive_result_bbox(chapter, inputs["descriptors"])
    result.export_status = assess_export_parity(inputs["mapspec"])

    # W-D 视觉评估（seam 生产接线）：只在 finalization 触发点且评估器已
    # 配置时执行（无配置 = 零行为变化）。发现恒 degradation_only：
    # - 披露面 severity 封顶 warning、code 加 visual_ 命名空间（防与确定性
    #   码撞名翻转 layer/component_status —— review #7）；
    # - 唯一裁决效应是 READY → READY_WITH_WARNINGS 诚实降档（warning
    #   计入 verdict 警告面），永不产生 error/blocked（review #12）。
    # F15（ADR-0263）：ref-only 截图引用仅在评估器已配置时读取（未配置
    # 零 I/O 零行为变化）；评估后做跨运行 recurrence 记账（披露面）。
    _visual_evaluator_ready = False
    try:
        from app.services.gis_harness.visual_evaluator import (
            get_visual_evaluator as _gve,
            should_run_visual_evaluation as _srrve,
        )

        _visual_evaluator_ready = (
            _srrve("finalization") and _gve() is not None
        )
    except Exception:  # noqa: BLE001 — seam 缺席 = 特性关闭
        _visual_evaluator_ready = False

    # C13 stale 硬门（第一道）：desired-state 指纹参与截图匹配 ——
    # revision/指纹任一不一致即诚实缺席（no_screenshot），绝不拿旧像素
    # 归因新 spec（第二道纵深门在 provider._eval_rules）。
    _visual_fingerprint = ""
    try:
        from app.lib.cartography.quality_loop import cartographic_fingerprint

        _visual_fingerprint = cartographic_fingerprint(inputs["mapspec"])
    except Exception:  # noqa: BLE001 — 指纹缺席 = 门退化为 revision 单尺
        _visual_fingerprint = ""

    _screenshot_entry = None
    if _visual_evaluator_ready:
        try:
            from app.services.gis_harness.visual_observation.store import (
                latest_screenshot_for,
            )

            _screenshot_entry = await latest_screenshot_for(
                session_id, int(inputs.get("mapspec_revision") or 0),
                mapspec_fingerprint=_visual_fingerprint)
        except Exception:  # noqa: BLE001 — 截图索引缺席 = 无截图（诚实缺席）
            _screenshot_entry = None

    try:
        visual_findings = await asyncio.wait_for(asyncio.to_thread(
            _maybe_run_visual_evaluation,
            inputs["mapspec"], inputs.get("render_observation"), findings,
            session_id=session_id,
            mapspec_revision=int(inputs.get("mapspec_revision") or 0),
            mapspec_fingerprint=_visual_fingerprint,
            screenshot=_screenshot_entry,
        ), timeout=30.0)
    except asyncio.TimeoutError:
        logger.warning("[MapFinalizer] visual evaluator exceeded finalization budget")
        visual_findings = []


    # F15（ADR-0263 决策五）：跨运行 recurrence 记账（纯披露面，
    # fail-open —— 账本任何异常不阻断终验、不改变 findings）。
    _hard_stopped_fps: set = set()
    if visual_findings:
        try:
            from app.services.gis_harness.visual_observation.recurrence import (
                load_ledger,
                observe_visual_findings,
                save_ledger,
            )

            _revision = int(inputs.get("mapspec_revision") or 0)
            _ledger = await load_ledger(session_id)
            _report = observe_visual_findings(
                _ledger, visual_findings, mapspec_revision=_revision)
            await save_ledger(session_id, _report.ledger)
            _hard_stopped_fps = set(_report.ledger.hard_stopped)
            result.visual_loop = {
                "recorded": len(visual_findings),
                "recurrent": len(_report.recurrent),
                "newly_hard_stopped": [
                    fp[:64] for fp in _report.newly_hard_stopped],
                "hard_stopped": list(_report.ledger.hard_stopped)[:8],
            }
        except Exception:  # noqa: BLE001 — 披露面绝不阻断终验
            result.visual_loop = {}

    if visual_findings:
        # C13：给每条 visual finding 盖上产生它的 mutation revision ——
        # plan/auto 修复面据此做证据新鲜度门（旧观测不得驱动新地图）。
        _stamp_revision = int(inputs.get("mapspec_revision") or 0)
        for _uf in visual_findings:
            try:
                _uf.observed_revision = _stamp_revision
            except Exception:  # noqa: BLE001 — 盖章失败 = 修复面按过期保守处理
                observe_optional_failure(__name__)
        # plan 面：硬停条目不再进入 planner 消费面（不再反复索要同一修复）。
        result.visual_findings = [
            uf for uf in visual_findings
            if str(getattr(uf, "recurrence_fingerprint", "") or "")[:64]
            not in _hard_stopped_fps
        ] or None
        for uf in visual_findings[:4]:
            raw_severity = str(getattr(uf, "severity", ""))
            if raw_severity == "info":
                continue
            raw_code = str(getattr(uf, "code", ""))[:64]
            namespaced = (
                raw_code if raw_code.lower().startswith("visual")
                else f"visual_{raw_code}"
            )
            uf_fp = str(getattr(uf, "recurrence_fingerprint", "") or "")[:64]
            hard_stopped = uf_fp in _hard_stopped_fps
            findings.append(
                MapCompletionFinding(
                    code=namespaced,
                    # 硬停条目披露面降 info（不再贡献 verdict 警告面），
                    # 收据如实入 detail —— 修复请求已两度未生效，继续
                    # 计 warning 是对抗性重复索要（ADR-0263 决策五）。
                    severity="info" if hard_stopped else "warning",
                    target=str(getattr(uf, "affected_entity", "") or "map")[:64],
                    detail=(
                        f"visual: {str(getattr(uf, 'evidence', ''))[:100]} "
                        f"[recurrence hard stop]"
                        if hard_stopped
                        else f"visual: {str(getattr(uf, 'evidence', ''))[:120]}"
                    ),
                )
            )

    has_layers = bool(_spec_layers(inputs["mapspec"]))
    if result.result_bbox:
        # 相机真相在前端：bbox 已导出 → 前端 finalizer 校验并（必要时）修复
        result.viewport_status = "repairable"
    elif has_layers:
        result.viewport_status = "invalid"
        findings.append(
            MapCompletionFinding(
                code=F_VIEWPORT_NO_BBOX,
                severity="warning",
                target="viewport",
                detail="no artifact bbox available to verify result visibility",
            )
        )
    else:
        result.viewport_status = "not_applicable"

    # V3 Final Map Verification（Goal §九）：finalize 前的最终地图状态
    # 裁决 —— 补齐图层顺序 / 结果越界 / 陈旧覆盖层三组校验缺口。warning
    # 级增值披露，不改写既有 status 语义（零回归）；裁决在 result.status
    # 定格后聚合。
    has_planned_layers = bool(_planned_layers_v3(chapter))
    v3_findings: List[MapCompletionFinding] = []
    try:
        from .map_verification import (
            aggregate_final_map_status,
            collect_final_map_findings,
        )
        v3_findings = collect_final_map_findings(
            chapter, inputs["mapspec"],
            descriptors=inputs.get("descriptors"),
            result_bbox=result.result_bbox,
            render_observation=inputs.get("render_observation"),
        )
        findings = list(findings) + list(v3_findings)
    except Exception:  # noqa: BLE001 — V3 校验是增值披露，绝不阻断终验
        logger.warning("[MapFinalizer] v3 map verification failed session=%s", session_id)
        has_planned_layers = False

    # 状态先于披露截断计算（review 终审 F6）：findings[:MAX_FINDINGS] 只是
    # 披露上界 —— 用全量 findings 判状态，否则 >12 条发现时第 13 条起的
    # error 会被静默丢弃、误判 complete。
    all_errors = [f for f in findings if f.severity == "error"]
    result.findings = findings[:MAX_FINDINGS]
    # repairs_applied 承载**全量**本轮修复：披露面（to_dict/SSE 载荷/
    # finalization chain）各自再截断（≤6/≤4），而 durable repair_memory 的
    # 合并（maybe_finalize 的 prior ∪ applied → map_product_block）必须见到
    # 全量 —— 在此截到 MAX_DISCLOSED_REPAIRS 会让单轮 >6 条修复永不进
    # 记忆，后续轮 prior_repairs 缺项 → 重新对抗用户已覆盖的修复
    # （map_product_block all_repairs 契约明示此回归面）。
    result.repairs_applied = list(all_repairs)

    layer_err = [f for f in findings if f.code in (
        F_NO_RESULT_LAYER, F_LAYER_MISSING, F_SOURCE_MISSING, F_LAYER_HIDDEN,
    )]
    result.layer_status = "issues" if layer_err else ("valid" if has_layers else "unknown")
    comp_err = [f for f in findings if f.code in (
        F_COMPONENT_MISSING, F_COMPONENT_DISABLED,
    )]
    result.component_status = "issues" if comp_err else "valid"

    unrepairable = [
        f
        for f in all_errors
        # P9：runtime 渲染缺口（层/源/组件未挂载、观察错误）不进 failed ——
        # 期望态正确、可经 re-render/re-observation 自愈，归 needs_repair。
        if f.repair is None and f.code not in RUNTIME_RENDER_CODES
    ]
    still_repairable = [f for f in all_errors if f.repair is not None]
    runtime_render = [f for f in all_errors if f.code in RUNTIME_RENDER_CODES]
    if not all_errors:
        result.status = STATUS_COMPLETE
        result.summary = "map product validated"
    elif unrepairable:
        # 不可修复 error 在场 → failed 优先于 needs_repair（只靠修复到不了
        # complete，"needs repair" 会误导下一动作）。
        result.status = STATUS_FAILED
        result.summary = f"{len(all_errors)} blocking findings ({len(unrepairable)} unrepairable)"
    elif runtime_render and not still_repairable:
        result.status = STATUS_NEEDS_REPAIR
        result.summary = (
            f"{len(runtime_render)} render findings await runtime re-observation"
        )
    else:
        result.status = STATUS_NEEDS_REPAIR
        result.summary = f"{len(still_repairable)} repairable findings remain"

    # V3 最终裁决聚合（result.status 定格后；goal §九）
    if has_planned_layers:
        try:
            from .map_verification import aggregate_final_map_status
            result.final_map_status = aggregate_final_map_status(
                has_planned_layers=True,
                base_status=result.status,
                render_status=result.render_status,
                v3_findings=v3_findings,
            )
        except Exception:  # noqa: BLE001 — 聚合失败诚实留 unknown
            result.final_map_status = "unknown"

    # V4 Wave 7：裁决快照上 result（SSE task_complete 消费；与
    # map_product_block 的 derive 同源——同一纯函数、同一章节输入）。
    try:
        from .contracts import derive_product_verdict
        result.product_verdict = str(derive_product_verdict(
            result,
            [w for w in chapter.get("methodology_warnings") or [] if isinstance(w, dict)],
            chapter=chapter,
            cartographic_review=inputs.get("cartographic_review"),
        ).get("verdict") or "")
    except Exception:  # noqa: BLE001 — 快照失败留空（旧路径语义）
        result.product_verdict = ""

    # V7（ADR-0134 D6）：意图验收独立判定（打破 intent_verified=complete
    # 的循环论证）。verdict + desired(spec) + observed(渲染证据) 三面核对；
    # acceptance_out 由调用方提供时回填（验收摘要随 map_product 持久化）。
    try:
        from app.services.gis_harness.intent_acceptance import (
            assess_intent_acceptance,
        )

        _acceptance = assess_intent_acceptance(
            chapter, inputs.get("mapspec"), inputs.get("render_observation"),
            product_verdict=result.product_verdict,
        )
        if acceptance_out is not None:
            acceptance_out.clear()
            acceptance_out.update(_acceptance)
    except Exception:  # noqa: BLE001 — 验收缺席退回诚实未知
        if acceptance_out is not None:
            acceptance_out.clear()
            acceptance_out.update({"accepted": False, "intent_verified": False,
                                   "unmet": ["acceptance_failed"]})

    # V4 Wave 8：证据链阶段 15/16/17（VERIFICATION / REPAIR /
    # FINAL_VERDICT）—— 终验事实入链（turn 上下文缺席时静默跳过）。
    _emit_finalization_chain(result, passes=result.passes)

    # H09：critique findings → 任务情境记忆图（本次终验 *就是* 派生——
    # 图行按当前 generation/current 发布并锚定 MapSpec/数据 token；后续
    # turn 的依赖失效与「需重算」披露由此获得精确归因）。best-effort：
    # 无 mission 绑定/无上下文/flag off/任何失败 → 0 记录，终验不受影响。
    try:
        from app.services.gis_context.memory_graph import record_critique_findings

        await record_critique_findings(session_id, findings=result.findings)
    except Exception:  # noqa: BLE001 — 增值捕获，绝不阻断终验
        observe_optional_failure(__name__)

    logger.info(
        "[MapFinalizer] finalization_pass session=%s status=%s passes=%d repairs=%d",
        session_id, result.status, result.passes, len(result.repairs_applied),
    )
    return result


def _planned_layers_v3(chapter: dict[str, object]) -> List[dict[str, object]]:
    """章节计划图层（V3 final map verification 的 has_planned 判定输入）。"""
    return [ly for ly in (chapter.get("map_layers") or [])
            if isinstance(ly, dict) and ly.get("layer_id")]


def _assemble_visual_snapshot(
    mapspec: dict[str, object],
    observation: Optional[dict[str, object]],
    findings: List[MapCompletionFinding],
    *,
    session_id: str = "",
    mapspec_revision: int = 0,
    mapspec_fingerprint: str = "",
    screenshot: Optional[Any] = None,
) -> dict[str, object]:
    """视觉评估 snapshot（有界投影；ref/摘要纪律 —— 无字节/无大 payload）。

    后端无截图字节：snapshot 只携带确定性证据（bounded MapSpec 元数据
    投影 + 观察摘要 + 确定性 findings 清单），由评估器实现自行决定是否
    需要外发（§42 隐私边界归评估器，不归本管线）。

    F15（ADR-0263 决策一）additive：``session_id`` / ``mapspec_revision``
    / ``screenshot`` ref-only 摘要（``VisualScreenshotRef.to_dict`` 形状，
    永无字节）—— 观察契约的稳定键面。
    """
    from app.lib.cartography.quality_loop import cartographic_projection

    observed_layers: List[str] = []
    render_complete = 0
    component_boxes: List[dict[str, object]] = []
    if isinstance(observation, dict):
        raw = observation.get("layers")
        entries = raw if isinstance(raw, list) else list((raw or {}).values())
        for entry in entries[:32]:
            if not isinstance(entry, dict):
                continue
            lid = str(entry.get("id") or entry.get("runtime_store_id") or "")
            if lid:
                observed_layers.append(lid[:64])
            if entry.get("render_complete") is True:
                render_complete += 1
        for comp in (observation.get("components") or [])[:24]:
            if not isinstance(comp, dict):
                continue
            rect = comp.get("rect")
            if not isinstance(rect, dict):
                continue
            component_boxes.append({
                "id": str(comp.get("id") or comp.get("type") or "")[:64],
                "rect": [
                    rect.get("x"), rect.get("y"),
                    rect.get("width"), rect.get("height"),
                ],
            })
    snapshot = {
        "trigger": "finalization",
        "session_id": str(session_id or "")[:64],
        "mapspec_revision": int(mapspec_revision or 0),
        "mapspec_fingerprint": str(mapspec_fingerprint or "")[:96],
        "mapspec_projection": cartographic_projection(mapspec),
        "observation_summary": {
            "layers_present": observed_layers[:32],
            "render_complete_count": render_complete,
            "component_boxes": component_boxes[:24],
            "result_bbox": (
                list(observation.get("result_bbox"))
                if isinstance(observation, dict)
                and isinstance(observation.get("result_bbox"), (list, tuple))
                and len(observation.get("result_bbox")) == 4
                else None
            ),
        },
        "deterministic_findings": [
            {"code": f.code, "severity": f.severity,
             "target": str(f.target)[:64]}
            for f in findings[:12]
        ],
        "screenshot": None,
    }
    if screenshot is not None and hasattr(screenshot, "to_dict"):
        try:
            snapshot["screenshot"] = screenshot.to_dict()
        except Exception:  # noqa: BLE001 — ref 摘要失败 = 无截图（诚实缺席）
            snapshot["screenshot"] = None
    return snapshot


def _maybe_run_visual_evaluation(
    mapspec: dict[str, object],
    observation: Optional[dict[str, object]],
    findings: List[MapCompletionFinding],
    *,
    session_id: str = "",
    mapspec_revision: int = 0,
    mapspec_fingerprint: str = "",
    screenshot: Optional[Any] = None,
) -> List[Any]:
    """视觉评估生产接线（W9 seam 消费；增值披露，绝不阻断终验）。

    触发白名单 ``finalization`` 命中且 ``GIS_VISUAL_EVALUATOR`` 已配置才
    执行；未配置/失败/产出非法 → 空列表（系统行为与无此特性一致 ——
    m1 语义保留：deterministic observation 独立工作）。
    """
    try:
        from app.services.gis_harness.visual_evaluator import (
            get_visual_evaluator,
            run_visual_evaluation,
            should_run_visual_evaluation,
        )

        if not should_run_visual_evaluation("finalization"):
            return []
        evaluator = get_visual_evaluator()
        if evaluator is None:
            return []
        return run_visual_evaluation(
            evaluator,
            _assemble_visual_snapshot(
                mapspec, observation, findings,
                session_id=session_id,
                mapspec_revision=mapspec_revision,
                mapspec_fingerprint=mapspec_fingerprint,
                screenshot=screenshot,
            ),
        )
    except Exception:  # noqa: BLE001 — 视觉评估缺席不阻断终验
        logger.debug("[MapFinalizer] visual evaluation failed", exc_info=True)
        return []


#: READY 裁决集合：final_gate 只对非 READY 会话强制重验（复用 contracts
#: 权威 token，不手写字面量 —— 互锁见 test_product_verdict.py）。
_READY_VERDICTS = (VERDICT_READY, VERDICT_READY_WITH_WARNINGS)


def _dedup_gate_blocks(
    stored: Any,
    chapter: dict[str, object],
    revision: int,
    render_seq: int,
    *,
    force: bool = False,
    final_gate: bool = False,
) -> bool:
    """幂等去重门（纯函数；True = 跳过重验）。

    V3 final_gate：已存裁决非 READY（needs_repair / blocked / 缺失——
    旧块/异常路径）→ turn 收尾强制重验（diagnose → repair → re-observe →
    re-verify 闭环），未解决会话不得靠幂等门滑过 turn 边界。READY 会话
    保持幂等跳过（happy path 零开销）。
    """
    if force:
        return False
    if not isinstance(stored, dict):
        return False
    if stored.get("status") not in (
            STATUS_COMPLETE, STATUS_NEEDS_REPAIR, STATUS_FAILED):
        return False
    if final_gate and _product_verdict_token(stored) not in _READY_VERDICTS:
        # map_product_block 持久化的是 verdict 完整 dict —— 必须经
        # _product_verdict_token 取 token（同文件下方，docstring 即此坑）；
        # 裸 str() 对真实块恒 False，READY 会话的幂等跳过失效
        return False
    return (
        _stored_checked_revision(stored) == revision
        and _stored_render_seq(stored) == render_seq
        and str(stored.get("rows_fingerprint") or "")
        == _rows_fingerprint(chapter)[:2048]
        # F14（ADR-0211 follow-up）第四把钥匙：产品/交付语义状态 —— READY 后
        # 新 export receipt 落章、或 semantic-only 产品编辑（改 product_spec
        # digest、不推 cartographic revision）都打破门，重验把 goal_satisfaction
        # 的 export 评估与新语义纳入裁决（失败方向保守：键只会增加重验，
        # 绝不把未验证状态挡在门外）。旧块无键 → 一次性重验自愈补齐
        # （rows_fingerprint V2 同款兼容语义）。
        and str(stored.get("product_state_fingerprint") or "")
        == _product_state_fingerprint(chapter)[:2048]
    )


def _rows_fingerprint(chapter: dict[str, object]) -> str:
    """行状态指纹（去重门输入）：capability 行的状态/ref/算法/参数变化即改变。

    V4（ADR-0104 Wave 1）：实现移入 workflow_instance.rows_fingerprint
    （单一计算源），并在 V1 的 capability:status:bound_ref 之上纳入
    ``resolved_algorithm`` 与 ``params`` 内容哈希——修复审计 02 §A4 的洞：
    旧签名对 parameter/algorithm 编辑失明，参数-only 编辑后陈旧 verdict
    被门永久保护。指纹内容变化会让旧持久化块一次性打破门重验（设计目的，
    ADR-0104 兼容性节已披露）；同输入同指纹契约由测试钉住。
    """
    from app.services.gis_harness.workflow_instance import rows_fingerprint

    return rows_fingerprint(chapter)


def _product_state_fingerprint(chapter: dict[str, object]) -> str:
    """产品状态指纹（第四把钥匙）：export_receipts + product_spec.digest。

    实现单一源在 workflow_instance.product_state_fingerprint（与
    rows_fingerprint 同款收口）。
    """
    from app.services.gis_harness.workflow_instance import (
        product_state_fingerprint,
    )

    return product_state_fingerprint(chapter)


def map_product_block(
    result: MapCompletionResult,
    checked_revision: int,
    *,
    all_repairs: Optional[List[str]] = None,
    rows_fingerprint: str = "",
    product_state_fingerprint: str = "",
    render_observation_seq: int = 0,
    methodology_warnings: Optional[List[dict[str, object]]] = None,
    chapter: Optional[dict[str, object]] = None,
    repair_plan: Optional[dict[str, object]] = None,
    observation: Optional[dict[str, object]] = None,
    intent_verified: bool = False,
    intent_acceptance: Optional[dict[str, object]] = None,
    continuation: Optional[dict[str, object]] = None,
    cartographic_review: Optional[dict[str, object]] = None,
    session_id: str = "",
    tenant_id: str = "",
    user_hidden_layers: Optional[List[str]] = None,
    workflow_disclosures: Optional[List[str]] = None,
    receipts: Optional[dict[str, object]] = None,
    frame_verification: Optional[dict[str, object]] = None,
) -> dict[str, object]:
    """章节持久化块（additive、bounded、单一键 ``map_product``）。

    ``all_repairs``：跨轮累积修复记忆（prior ∪ 本轮 applied）。one-shot
    语义依赖它跨轮存活 —— 只写本轮 applied 时，下一次无修复运行会把
    记忆清零，finalizer 将隔轮重新对抗用户决策（review B-4）。披露面
    ``repairs`` 有界（≤6）；完整记忆落 ``repair_memory``（≤32 —— 6 条
    上限会在多组件/多层会话里挤掉最老记忆，复活同一回归，review 终审 F7）。

    ``render_observation_seq``（P9）：验证所依据的 render observation 代次 ——
    幂等门的第三把钥匙：新观察到达（seq 前进）即打破门，重验把披露从
    unverified/stale 升级为 verified（或反向暴露 render 缺席）。

    ``chapter``（Workflow V2 / Goal C / C7）：ganchapter 引用，用于读取
    planner 落盘的 ``workflow_contract`` 摘要 —— 七维完成契约与 BLOCKED
    裁决（方法/数据硬违反）参与推导；缺省 None 时行为与历史一致。
    """
    block = result.to_dict()
    if all_repairs is not None:
        merged = list(dict.fromkeys(all_repairs))
        block["repairs"] = merged[:MAX_DISCLOSED_REPAIRS]
        block["repair_memory"] = merged[:MAX_REPAIR_MEMORY]
    block["checked_revision"] = int(checked_revision)
    block["render_observation_seq"] = int(render_observation_seq)
    if rows_fingerprint:
        block["rows_fingerprint"] = rows_fingerprint[:2048]
    # F14 第四把钥匙的持久化面（锁内从最终章节计算 —— receipts mid-run
    # 漂移由调用点的行漂移守卫同款锁内重读覆盖）。
    if product_state_fingerprint:
        block["product_state_fingerprint"] = product_state_fingerprint[:2048]
    block["projection"] = result.projection_line()
    # VNext §14：单字产品裁决（READY / READY_WITH_WARNINGS / NEEDS_REPAIR /
    # BLOCKED_BY_DATA / BLOCKED_BY_METHOD）—— 章节方法论警告参与推导
    # （有披露永不 READY）。additive：旧读者忽略该键零漂移。
    try:
        from app.services.gis_harness.completion.contracts import (
            derive_product_verdict,
        )

        block["product_verdict"] = derive_product_verdict(
            result, methodology_warnings, chapter=chapter,
            cartographic_review=cartographic_review)
    except Exception:  # noqa: BLE001 — 裁决是增值投影，绝不阻断 finalization
        observe_optional_failure(__name__)
    # V6 W10/W11：修复计划快照（additive；finding→分类→护栏→计划的证据面）。
    if repair_plan:
        block["repair_plan"] = repair_plan
    # V7（ADR-0134 D6）：意图验收摘要（additive；accepted/intent_verified/
    # unmet —— 打破 intent_verified=complete 的循环论证的持久化证据面）。
    if isinstance(intent_acceptance, dict):
        block["intent_acceptance"] = {
            "accepted": bool(intent_acceptance.get("accepted")),
            "intent_verified": bool(intent_acceptance.get("intent_verified")),
            "observed_confirmed": bool(
                intent_acceptance.get("observed_confirmed")),
            "unmet": [str(u)[:96]
                      for u in (intent_acceptance.get("unmet") or [])[:8]],
        }
    # V7（ADR-0134 D6）：终验出口 continuation 裁决（decide_continuation
    # 直连 —— V6 follow-up 兑现；repair 不可达时经 request_replan 路由）。
    if isinstance(continuation, dict):
        replan = continuation.get("replan")
        block["continuation"] = {
            "verdict": str(continuation.get("verdict") or "")[:40],
            "loop": str(continuation.get("loop") or "")[:16],
            "reason": str(continuation.get("reason") or "")[:160],
            "replan_pending": bool((replan or {}).get("replan_pending")
                                   if isinstance(replan, dict)
                                   else continuation.get("replan_pending")),
            "disclosure": [str(d)[:160]
                           for d in (continuation.get("disclosure") or ())[:4]],
        }
    # V6（ADR-0119 D9）：observation 状态阶梯摘要 —— mounted/loaded/
    # rendered/data_present/semantically_correct + workflow health 词汇。
    # 恒发射：缺席 observation → aggregate=unknown / health=blocked
    # （诚实缺席，workflow 消费方按三态裁决，绝不假通过）。
    try:
        from app.services.gis_harness.observation_states import (
            build_observation_summary,
        )

        block["observation_health"] = build_observation_summary(
            observation, intent_verified=intent_verified)
    except Exception:  # noqa: BLE001 — 摘要是增值投影，绝不阻断
        observe_optional_failure(__name__)
    # V7（ADR-0134 D6 修复评审 F1）：task_complete 随块持久化 —— 此前
    # 只在 read_stored_map_product 读时折叠，生产块上无此键，导致
    # runtime_state_machine 的 COMMITTED 判定与 commit_runtime_context
    # 守卫恒假（键契约错位，新功能死代码）。同一折叠单一来源。
    # F223：task_complete 必须在 goal_satisfaction 评估之后计算（下方），
    # 否则地图 READY 但目标 partial（导出缺失等）仍会落 task_complete=true。
    # G28（P1/P3 接线）：权威回执摘要 + frame 逐帧终验随块持久化 ——
    # evidence/evaluator 的消费面（``_frame_product_evidence``/frame 闸读
    # ``frame_product`` 键；additive 键，旧读者忽略；输入缺席 → 键省略）。
    if receipts is not None:
        try:
            from app.services.gis_harness.goal_satisfaction.receipts import (
                bounded_capability_receipts,
            )

            receipts_summary = bounded_capability_receipts(receipts)
            if receipts_summary is not None:
                block["capability_receipts"] = receipts_summary
        except Exception:  # noqa: BLE001 — 增值投影，绝不阻断终验
            logger.debug("[MapFinalizer] capability receipts summary failed",
                         exc_info=True)
    if frame_verification is not None:
        try:
            bounded_frame = dict(frame_verification) if isinstance(
                frame_verification, dict) else None
            if bounded_frame is not None and bounded_frame.get("status"):
                bounded_frame["problems"] = [
                    str(p)[:48]
                    for p in (bounded_frame.get("problems") or [])[:24]]
                block["frame_product"] = bounded_frame
        except Exception:  # noqa: BLE001 — 增值投影，绝不阻断终验
            logger.debug("[MapFinalizer] frame verification persist failed",
                         exc_info=True)
    # ADR-0183（G5 接线 W2）：goal satisfaction 评估随块持久化 —— 「地图
    # READY ≠ 任务完成」的任务语义层（比较缺位/导出未兑现/证据不足不
    # PASS）。additive 键，旧读者忽略；评估失败绝不阻断 finalization。
    # G28 P1：评估同时消费锁外预取的权威回执快照（迟到结果不改当前裁决，
    # A20 —— 新回执经下一次终验触发才进入裁决）。
    if chapter:
        try:
            from app.services.gis_harness.goal_satisfaction import (
                evaluate_goal_satisfaction,
            )

            report = evaluate_goal_satisfaction(
                chapter,
                map_product=block,
                cartographic_review=cartographic_review,
                receipts=receipts,
            )
            if report is not None:
                block["goal_satisfaction"] = report.to_bounded_dict()
                # G28 P5：有限修复计划（规则→注册动作映射，纯披露；执行
                # 走既有 mutation/CAS 路径并由消费方过 loop_budget 闸）。
                # user-wins 披露 → blocker 停止（用户锁优先，不驱动强开）。
                from app.services.gis_harness.goal_satisfaction.repair_actions import (
                    repair_plan_for,
                )

                plan = repair_plan_for(
                    report,
                    user_owned_divergence=bool(user_hidden_layers),
                )
                if plan is not None:
                    block["goal_repair_plan"] = plan
        except Exception:  # noqa: BLE001 — 增值投影，绝不阻断终验
            logger.debug("[MapFinalizer] goal satisfaction failed",
                         exc_info=True)
    # F223：task_complete 折叠消费上方已计算的 goal_satisfaction（目标
    # 未显式 satisfied → 任务不算完成；无 goal 契约/旧调用零漂移）。
    try:
        block["task_complete"] = _is_task_complete(block)
    except Exception:  # noqa: BLE001 — 折叠失败按旧形状（缺键）
        observe_optional_failure(__name__)
    # G02-GIS-EXECUTION-COMPILER（C2 验收桥）：族运行披露随块持久化
    # （科学终审未过/未匹配需求/skipped 步骤——additive 键，旧读者忽略）。
    if workflow_disclosures:
        block["workflow_disclosures"] = [
            str(d)[:120] for d in list(workflow_disclosures)[:8]]
    # GOAL 05（ADR-0279 M4）：goal verification 对账随块持久化 ——
    # 「完成回执 ↔ 渲染观察 ↔ 数据资格 ↔ 科学评审」一致性面（false-PASS
    # 守门：观察缺失/科学证据不足不能随 task_complete 混过）。additive
    # 键；只读 goal_satisfaction/observation_health/chapter 既有事实，
    # 不重算 ADR-0183 判定；失败绝不阻断终验。
    if chapter:
        try:
            from app.lib.harness.goal_verification import (
                reconcile_goal_verification,
            )

            review_cartography = (
                cartographic_review.get("cartography")
                if isinstance(cartographic_review, dict)
                and isinstance(cartographic_review.get("cartography"), dict)
                else {}
            )
            verification = reconcile_goal_verification(
                goal_report=block.get("goal_satisfaction"),
                observation_health=block.get("observation_health"),
                chapter=chapter,
                task_complete=block.get("task_complete"),
                quality_review_present=cartographic_review is not None,
                user_hidden_layers=user_hidden_layers,
                current_revision=checked_revision,
                source_revision=checked_revision,
                l4_anchor_passed=review_cartography.get("passed") is True,
            )
            if verification is not None:
                block["goal_verification"] = verification.to_bounded_dict()
        except Exception:  # noqa: BLE001 — 增值对账，绝不阻断终验
            logger.debug("[MapFinalizer] goal verification failed",
                         exc_info=True)
    # ADR-0220：procedure 覆盖随块持久化（「方法步骤是否按技能完成」的
    # 确定性对账面；additive 键，旧读者忽略；skill coverage 不替代
    # science/cartography/final_map 事实；无绑定块零漂移）。
    if chapter:
        try:
            from app.services.gis_harness.skills.procedure_coverage import (
                compute_procedure_coverage,
            )

            proc = compute_procedure_coverage(chapter)
            if proc is not None:
                block["procedure_coverage"] = proc.to_bounded_dict()
        except Exception:  # noqa: BLE001 — 增值投影，绝不阻断终验
            logger.debug("[MapFinalizer] procedure coverage failed",
                         exc_info=True)
    # ADR-0211：产品语义完整性摘要随块持久化（统一 completeness 的消费
    # 证据面；无 product_spec 的章节键缺席，旧块形状零漂移）。与
    # _validate_all 的 findings 同一纯函数源（确定性重算，不传状态）。
    if chapter:
        try:
            report = _product_completeness_report(chapter)
            if report is not None:
                block["product_completeness"] = {
                    "complete": bool(report.complete),
                    "product_type": str(report.product_type)[:32],
                    "finding_codes": sorted(
                        {f.code for f in report.findings})[:8],
                }
        except Exception:  # noqa: BLE001 — 增值摘要，绝不阻断终验
            logger.debug("[MapFinalizer] product completeness summary unavailable", exc_info=True)
    # D04: Evidence/Claim ingest on map settle (fail-closed; never invent SUPPORTED).
    try:
        from app.services.gis_harness.hotpath_convergence import (
            build_hotpath_pi_context,
            get_or_create_claim_store,
            get_turn_context,
            ingest_map_product_settle,
        )
        # #1391: gis_chapter / MapProductPlan never carries session_id —
        # prefer the explicit kwarg from maybe_finalize_map_product so claims
        # land under t:|s:<sid> (same key readers / invalidation use).
        sid = str(session_id or "")[:64]
        tid = str(tenant_id or "")[:64]
        if not sid and isinstance(chapter, dict):
            sid = str(chapter.get("session_id") or "")[:64]
        if not tid and isinstance(chapter, dict):
            tid = str(
                chapter.get("tenant_id")
                or chapter.get("org_id")
                or ""
            )[:64]
        store = get_or_create_claim_store(sid, tenant_id=tid)
        ingest = ingest_map_product_settle(
            block,
            store=store,
            chapter=chapter,
            session_id=sid,
            tenant_id=tid,
        )
        block["claim_ingest"] = ingest.to_bounded_dict()
        ctx = get_turn_context(sid, tenant_id=tid)
        block["hotpath_pi_context"] = build_hotpath_pi_context(
            skill_bundle=ctx.skill_bundle,
            claim_store=store,
            primary_claim_id=(ingest.claim_ids[0] if ingest.claim_ids else ""),
            expected_tenant_id=tid,
        )
    except Exception:  # noqa: BLE001 — additive; never block finalization
        logger.debug("[MapFinalizer] claim ingest failed", exc_info=True)
    return block


async def _current_mapspec_revision(session_id: str) -> int:
    from app.services.session_data import session_data_manager

    try:
        state = await session_data_manager.get_map_state(session_id)
        return int(state.get("_cartographic_mutation_revision") or 0)
    except Exception:  # noqa: BLE001 — revision 读失败按 0 处理（只影响去重）
        return 0


def _stored_checked_revision(stored: dict[str, object]) -> Optional[int]:
    """合法 0 不被误判（review P3：``int(x or -1)`` 把 0 洗成 -1）。"""
    raw = stored.get("checked_revision")
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _stored_render_seq(stored: dict[str, object]) -> int:
    """已存块记录的 render observation 代次（旧块无键 → -1 触发一次重验自愈）。"""
    raw = stored.get("render_observation_seq")
    if isinstance(raw, bool) or raw is None:
        return -1
    try:
        return int(raw)
    except (TypeError, ValueError):
        return -1


async def maybe_finalize_map_product(
    session_id: str,
    *,
    reason: str = "tool_result",
    force: bool = False,
    final_gate: bool = False,
) -> Optional[MapCompletionResult]:
    """Harness 侧触发入口：廉价门 + 终验 + 章节持久化（幂等、有界）。

    去重门（review 加固）：章节已有终态 ``map_product``（不止 complete）
    且 checked_revision 与当前 MapSpec revision 一致、行指纹一致 → 跳过。
    行状态/ref 或 spec revision 任一变化都会打破门 → 重验。

    ``final_gate``（V3 Goal §九）：turn 收尾的强制终验门 —— 已存裁决非
    READY（needs_repair / blocked）时绕过去重门重新诊断（diagnose →
    repair → re-observe → re-verify 闭环的最后一段）；READY 会话保持幂等
    跳过（happy path 零开销）。与 ``force`` 的差别：force 无条件重验，
    final_gate 只对未解决会话强制。

    pending 不持久化、不披露 —— 除非章节里已有终态结论（review A-2/B-3：
    重试把行标 failed 后，陈旧的 "final" 投影必须收回，落降级 pending 块；
    [GIS Plan] 的行投影已披露未完成态，不发 SSE）。

    写入路径复用 SessionPlan 的 per-session lock（fail-closed）；只覆盖
    ``gis_chapter["map_product"]`` 单键，不触碰行状态（无第二事实源）。
    锁内做两道守卫：goal 变化（supersede 竞态）与 revision 漂移（验证后
    突变）都不落块 —— 让下一个触发点对真实状态重新终验。
    """
    from app.services.session_plan import goal_key, load_session_plan, save_session_plan
    from app.services.distributed_lock import session_lock_registry
    from app.services.session_data import session_data_manager
    from app.services.gis_harness.render_observation import (
        load_render_observation,
        observation_sequence,
    )

    if not session_id:
        return None
    plan = await load_session_plan(session_id)
    if plan is None or not isinstance(plan.gis_chapter, dict):
        return None
    chapter = plan.gis_chapter
    # P9：revision + render observation 一次读取（门输入同源，不双拉状态）。
    try:
        map_state = await session_data_manager.get_map_state(session_id)
    except Exception:  # noqa: BLE001 — 状态读失败按 0/None 处理（只影响去重门）
        map_state = None
    try:
        revision = int((map_state or {}).get("_cartographic_mutation_revision") or 0)
    except (TypeError, ValueError):
        revision = 0
    render_obs = await load_render_observation(session_id, map_state)
    render_seq = observation_sequence(render_obs)
    stored = chapter.get("map_product")
    # 去重门（review 加固 + F-4）：任何终态结论（不止 complete）在
    # 「MapSpec revision 一致 + 行指纹一致 + render observation 代次一致」
    # 时跳过重验 —— 行状态/ref 变化、任何 cartographic 突变或新观察到达
    # 都会打破门，交给下一触发点重验。
    # 旧块无 rows_fingerprint 键 → 首次不跳过，重验一次即自愈补齐。
    # 比较双侧截断（review 终审 F2）：存储侧 [:512]，比较侧同宽 ——
    # 此前存储截断/比较全量，≥8 行章节永不匹配 → 门失效、每触发点重跑。
    if _dedup_gate_blocks(
        stored, chapter, revision, render_seq,
        force=force, final_gate=final_gate,
    ):
        return None

    validated_fingerprint = _rows_fingerprint(chapter)
    # F14 review P1-5：第四键同款 pre-capture —— 验证在锁外更早运行，receipt
    # 在「验证开始后、拿锁前」落章时，锁内必须发现 fresh 指纹已偏离验证输入
    # 并拒绝落块（否则验证未见过该 receipt 的裁决被盖上匹配指纹，第四键的
    # 重验触发在该窗口静默失效）。与 rows 漂移守卫同构：漂移 → 留给下一触发点。
    validated_product_fp = _product_state_fingerprint(chapter)
    acceptance: dict[str, object] = {}
    result = await run_map_finalization(
        session_id,
        chapter=chapter,
        reason=reason,
        prior_repairs=(
            list(
                dict.fromkeys(
                    list(stored.get("repair_memory") or [])
                    + list(stored.get("repairs") or [])
                )
            )
            if isinstance(stored, dict)
            else None
        ),
        acceptance_out=acceptance,
    )
    if result is None:
        return None
    stored_terminal = isinstance(stored, dict) and stored.get("status") in (
        STATUS_COMPLETE,
        STATUS_NEEDS_REPAIR,
        STATUS_FAILED,
    )
    if result.status == STATUS_PENDING and not stored_terminal:
        # 不持久化、不披露（见 docstring）；调用方拿 result 只做日志。
        return result
    demoted = result.status == STATUS_PENDING
    if demoted:
        # 回退降级（review A-2/B-3）：已存终态结论的章节出现新的执行缺口
        # （重试把行标 failed / 新增 pending 行）→ 陈旧的 "final" 投影必须
        # 收回。落 pending 块（行投影已表达欠执行，不发 SSE、不 toast）。
        result.summary = "execution re-owed — prior verdict withdrawn"

    validated_goal = goal_key(chapter, plan.user_goal)
    revision_after_run = await _current_mapspec_revision(session_id)

    # G28（P1/P3 接线）：权威回执 bundle + frame 逐帧终验在锁外预取（与
    # awf_runs 同纪律 —— 不拉长最热锁）。只读公开面；任一失败 → 缺席
    # （评估零漂移降级）；bundle 是**评估快照** —— 迟到结果不改本次裁决。
    goal_receipts: Optional[dict[str, object]] = None
    frame_verification: Optional[dict[str, object]] = None
    try:
        from app.services.gis_harness.goal_satisfaction.receipts import (
            collect_capability_receipts,
        )

        goal_started_at = float(getattr(plan, "created_at", 0.0) or 0.0) or None
        goal_receipts = await collect_capability_receipts(
            session_id, chapter, goal_started_at=goal_started_at)
    except Exception:  # noqa: BLE001 — 预取失败按无回执评估（零漂移）
        logger.debug("[MapFinalizer] goal receipts preload failed session=%s",
                     session_id, exc_info=True)
    try:
        from app.services.gis_harness.goal_satisfaction.facets import (
            frame_verification_facet,
        )
        from app.services.mapspec_store import mapspec_store

        _frame_spec: Optional[dict[str, object]] = None
        try:
            _frame_spec = await mapspec_store.get_mapspec(session_id) or None
        except Exception:  # noqa: BLE001 — spec 读失败 → 无 frame 切面
            _frame_spec = None
        frame_verification = await frame_verification_facet(
            session_id,
            spec=_frame_spec,
            mapspec_revision=revision_after_run,
            export_receipts=(
                chapter.get("export_receipts")
                if isinstance(chapter, dict) else None),
        )
    except Exception:  # noqa: BLE001 — 切面失败按缺席（零漂移）
        logger.debug("[MapFinalizer] frame facet preload failed session=%s",
                     session_id, exc_info=True)

    # G02-GIS-EXECUTION-COMPILER（C2 验收桥，review-B P2-4）：族运行加载
    # 只依赖 session_id（与 chapter 无依赖）——在会话锁**外**预取，避免
    # 拉长最热锁的持锁时间（1 次 list_refs + ≤8 次别名解析/get）。
    awf_runs: List[Any] = []
    try:
        from app.services.gis_harness.execution_compiler import (
            load_workflow_runs,
        )

        awf_runs = await load_workflow_runs(session_id)
    except Exception:  # noqa: BLE001 — 桥失败按零运行（零漂移评估）
        logger.debug("[MapFinalizer] workflow runs preload failed",
                     exc_info=True)

    # V6 W10/W11：修复计划（findings 统一投影 → 护栏 → 计划 → 账本落账）。
    # 增值披露：任何失败不影响块写入；锁集读自 mapspec workbench doc。
    repair_plan_dict: Optional[dict[str, object]] = None
    try:
        from app.services.gis_harness.repair_planner import plan_repairs_for_chapter
        from app.services.mapspec_store import mapspec_store

        mapspec_now: Optional[dict[str, object]] = None
        try:
            mapspec_now = await mapspec_store.get_mapspec(session_id) or None
        except Exception:  # noqa: BLE001 — spec 读失败按无锁集处理
            mapspec_now = None
        repair_plan_dict = await plan_repairs_for_chapter(
            session_id, chapter, result, mapspec=mapspec_now)
    except Exception:  # noqa: BLE001 — 修复计划是增值披露，绝不阻断终验
        logger.debug("[MapFinalizer] repair plan failed session=%s", session_id,
                     exc_info=True)

    # V7（ADR-0134 D6）：终验出口直连 decide_continuation（V6 follow-up
    # 兑现）—— needs_repair/failed 时裁决 repair/replan/abort；修复不可达
    # 且 replan 预算有余 → request_replan 生产驱动点（replan_pending 置位 +
    # durable 记账）。增值披露，绝不阻断终验。
    continuation_dict: Optional[dict[str, object]] = None
    if result.status in (STATUS_NEEDS_REPAIR, STATUS_FAILED):
        try:
            continuation_dict = await _finalizer_continuation(
                session_id, result, chapter)
        except Exception:  # noqa: BLE001 — 裁决缺席按既有回路
            logger.debug("[MapFinalizer] continuation decision failed session=%s",
                         session_id, exc_info=True)

    # 持久化（锁内重读——终验本身的 repair 突变可能已推进 revision）
    goal_block: Optional[dict[str, object]] = None
    try:
        async with session_lock_registry.lock(session_id, fail_on_degraded=True) as lock:
            fresh = await load_session_plan(session_id)
            if fresh is not None and isinstance(fresh.gis_chapter, dict):
                if lock.lost:
                    return result
                # supersede/replace 竞态：验证的章节已不是当前章节 → 不落块
                if goal_key(fresh.gis_chapter, fresh.user_goal) != validated_goal:
                    logger.info(
                        "[MapFinalizer] chapter superseded mid-run session=%s — persist skipped",
                        session_id,
                    )
                    return result
                # 验证后 revision 又被并发突变 → complete@R' 会盖住未验证的
                # 状态；留给下一触发点重验。
                if await _current_mapspec_revision(session_id) != revision_after_run:
                    logger.info(
                        "[MapFinalizer] revision moved mid-run session=%s — persist skipped",
                        session_id,
                    )
                    return result
                # 行漂移守卫（review 终审 F1）：终验期间并行工具回调改了行
                # 状态（行不推 revision）—— 旧指纹的结论不得盖上新指纹的
                # 章节（否则陈旧 failed/complete 被门永久保护）。
                if _rows_fingerprint(fresh.gis_chapter)[:2048] != validated_fingerprint[:2048]:
                    logger.info(
                        "[MapFinalizer] rows changed mid-run session=%s — persist skipped",
                        session_id,
                    )
                    return result
                # F14 review P1-5：产品语义状态（export receipts / product digest）
                # mid-run 漂移守卫 —— 同 rows 守卫：旧证据的裁决不得盖上新指纹。
                if _product_state_fingerprint(
                    fresh.gis_chapter
                )[:2048] != validated_product_fp[:2048]:
                    logger.info(
                        "[MapFinalizer] product state changed mid-run session=%s — persist skipped",
                        session_id,
                    )
                    return result
                # P9 观察漂移守卫：验证依据的 render observation 已被更新的
                # 观察覆盖（新 POST 在锁外落账、等锁写入）→ 旧观察的结论不得
                # 盖章 —— 留给下一触发点（含 POST 触发本身）按新观察重验。
                try:
                    fresh_state = await session_data_manager.get_map_state(session_id)
                except Exception:  # noqa: BLE001 — 读失败按无漂移处理
                    fresh_state = None
                # 与原实现同语义：state 读失败 → load_render_observation(sid, None)
                # 内部再读一次（瞬态失败不误判「观察已推进」，审查 R1 M-minor-8）
                current_observation = await load_render_observation(
                    session_id, fresh_state)
                if observation_sequence(
                    current_observation
                ) != render_seq:
                    logger.info(
                        "[MapFinalizer] render observation advanced mid-run session=%s — persist skipped",
                        session_id,
                    )
                    return result
                # 修复记忆合并必须读**锁内 fresh 章节**的已存块：stored 是
                # 锁外快照，并发终验在该窗口落块时其 repair_memory 会被静默
                # 丢弃（lost update —— goal/revision/rows/render-seq 四道
                # 守卫都不覆盖 repair_memory 键）。
                stored_now = fresh.gis_chapter.get("map_product")
                prior_repairs_merged = (
                    list(stored_now.get("repair_memory") or [])
                    + list(stored_now.get("repairs") or [])
                    if isinstance(stored_now, dict)
                    else []
                )
                merged_repairs = list(
                    dict.fromkeys(prior_repairs_merged + list(result.repairs_applied))
                )
                # R1-E：user-wins 隐藏层（spec presentation_owner=user +
                # 不可见）——对账层尊重依据的生产来源。
                try:
                    _spec_snap, _ = await current_mapspec_for_disclosure(
                        session_id)
                except Exception:  # noqa: BLE001 — 快照失败不授予豁免
                    _spec_snap = None
                _user_hidden = _user_hidden_layers_from_spec(
                    _spec_snap, current_observation)
                # G02-GIS-EXECUTION-COMPILER（C2 验收桥）：评估视图合并族
                # 运行行（analysis workflow 步骤回执对 goal 验收可见——
                # 节点成功≠目标达成）。合并只进 map_product_block 的评估
                # 输入，不写回持久 chapter（行指纹守卫消费的是
                # fresh.gis_chapter 原面）；零运行/桥失败 → 零漂移。
                # 运行清单已在锁外预取（awf_runs）——锁内零 store IO。
                awf_eval_chapter = fresh.gis_chapter
                awf_disclosures: List[str] = []
                if awf_runs:
                    try:
                        from app.services.gis_harness.execution_compiler import (
                            merge_workflow_rows,
                            workflow_disclosures,
                        )

                        awf_eval_chapter = merge_workflow_rows(
                            fresh.gis_chapter,
                            [(run, None) for run in awf_runs])
                        for run in awf_runs:
                            awf_disclosures.extend(
                                workflow_disclosures(run))
                        awf_disclosures = awf_disclosures[:8]
                    except Exception:  # noqa: BLE001 — 桥失败按原 chapter 评估
                        logger.debug(
                            "[MapFinalizer] workflow bridge merge failed",
                            exc_info=True)
                fresh.gis_chapter["map_product"] = map_product_block(
                    result,
                    revision_after_run,
                    all_repairs=merged_repairs,
                    rows_fingerprint=_rows_fingerprint(fresh.gis_chapter),
                    product_state_fingerprint=_product_state_fingerprint(
                        fresh.gis_chapter),
                    render_observation_seq=render_seq,
                    methodology_warnings=list(
                        fresh.gis_chapter.get("methodology_warnings") or []),
                    chapter=awf_eval_chapter,
                    repair_plan=repair_plan_dict,
                    observation=current_observation,
                    # V7（D6）：意图验收的独立判定（打破循环论证 —— 渲染
                    # 证据缺席时不再自证 semantically_correct）。
                    intent_verified=bool(acceptance.get("intent_verified")),
                    intent_acceptance=acceptance or None,
                    continuation=continuation_dict,
                    # ADR-0183（G7）：确定性制图评审 checks（map state 快照）
                    # 作为证据源直入评估 —— 只消费，不重算。
                    user_hidden_layers=_user_hidden,
                    cartographic_review=(
                        (fresh_state or {}).get("_cartographic_review")
                        if isinstance(fresh_state, dict) else None
                    ),
                    session_id=session_id,
                    workflow_disclosures=awf_disclosures,
                    receipts=goal_receipts,
                    frame_verification=frame_verification,
                )
                await save_session_plan(fresh)
                # ADR-0183：SSE 透传真源（result 字段只在**持久化成功后**
                # 赋值 —— review P2-9：未落账的块不得驱动 goal-replan /
                # SSE 披露；to_dict 序列化面不含该字段，块是唯一持久化形态）。
                goal_block = fresh.gis_chapter["map_product"].get(
                    "goal_satisfaction")
                result.goal_satisfaction = (
                    goal_block if isinstance(goal_block, dict) else None)
                # GOAL 05（ADR-0279 M4）：对账快照同点透传（SSE 真源 =
                # 已持久化块；未落账不披露 —— 与 P2-9 同纪律）。
                gv_block = fresh.gis_chapter["map_product"].get(
                    "goal_verification")
                result.goal_verification = (
                    gv_block if isinstance(gv_block, dict) else None)
    except Exception:  # noqa: BLE001 — 披露失败不阻断 turn；下一触发点重试
        logger.warning(
            "[MapFinalizer] chapter persist failed session=%s (will retry on next trigger)",
            session_id,
        )
    # V7（ADR-0134 D6）：READY → 上下文提交（九域 checkpoint + commit 标记
    # + 阶段推进 verdict_ready）。受状态机 kill switch 门控（评审 F6 ——
    # 关停时逐位回退，不写任何 V7 键）。增值披露，绝不阻断终验返回。
    if result.status == STATUS_COMPLETE:
        try:
            from app.services.gis_harness.runtime_state_machine import (
                runtime_state_enabled,
            )
            _rsm_on = runtime_state_enabled()
        except Exception:  # noqa: BLE001
            _rsm_on = False
        if _rsm_on:
            try:
                from app.services.gis_harness.context_layers import (
                    checkpoint_context_layers,
                )
                from app.services.gis_harness.runtime_state_machine import (
                    commit_runtime_context,
                )

                _layers_block = await checkpoint_context_layers(session_id)
                await commit_runtime_context(
                    session_id,
                    domains_digest=str(
                        (_layers_block or {}).get("content_fingerprint") or ""),
                )
            except Exception:  # noqa: BLE001 — 提交缺席可由下个触发点补
                logger.debug("[MapFinalizer] context commit failed session=%s",
                             session_id, exc_info=True)
            try:
                from app.services.gis_harness.runtime_state_machine import (
                    maybe_update_runtime_state,
                )

                await maybe_update_runtime_state(
                    session_id, reason=reason, trigger="verdict_ready")
            except Exception:  # noqa: BLE001 — 阶段投影是增值披露
                logger.debug("[MapFinalizer] runtime state update failed session=%s",
                             session_id, exc_info=True)
    # ADR-0183（G5）：goal 信号的生产驱动点 —— 产品 complete 但 goal 评估
    # 为 replan（任务语义缺口：方法不可比/能力缺失）时，路由既有
    # request_replan 生产驱动（durable 记账 + replan_pending）。增值披露，
    # 绝不阻断终验；budget 由 plan_runtime 既有预算约束，不新开循环。
    if goal_block is not None and not (continuation_dict or {}).get("replan") and str(
            goal_block.get("signal") or "") == "replan":
        try:
            from app.services.gis_harness.plan_runtime import request_replan

            await request_replan(
                session_id,
                reason=str(goal_block.get("summary_line") or "")[:160],
                from_verdict=str(result.product_verdict or result.status)[:32],
            )
            logger.info(
                "[MapFinalizer] goal-driven replan requested session=%s "
                "missing=%s", session_id,
                goal_block.get("missing_summary", [])[:3])
        except Exception:  # noqa: BLE001 — 驱动失败保留披露，由下个触发点重试
            logger.debug("[MapFinalizer] goal-driven replan failed session=%s",
                         session_id, exc_info=True)
    # ADR-0088 P7：内部 trace（best-effort，绝不影响业务路径）
    try:
        from app.services.gis_harness.trace import (
            COUNTER_FINALIZATION_REPAIRS,
            COUNTER_FINALIZATIONS,
            STAGE_FINALIZATION,
            get_runtime_trace,
        )
        _trace = get_runtime_trace()
        _trace.record(
            session_id, STAGE_FINALIZATION,
            status=result.status,
            render=result.render_status,
            final_map=result.final_map_status,
            passes=result.passes,
            repairs=len(result.repairs_applied),
        )
        _trace.bump(COUNTER_FINALIZATIONS)
        if result.repairs_applied:
            _trace.bump(COUNTER_FINALIZATION_REPAIRS, len(result.repairs_applied))
    except Exception:  # noqa: BLE001 — trace 故障不影响业务
        observe_optional_failure(__name__)
    # C13 AUTO_SAFE 自动修复通道（终验落块之后；默认关 —— env 开启才
    # 生效；有界/fail-open，绝不阻断终验返回）。
    if result.status == STATUS_COMPLETE and session_id:
        try:
            from app.services.gis_harness.visual_observation.auto_repair import (
                run_auto_repair_pass,
            )

            _auto = await run_auto_repair_pass(session_id)
            if _auto.get("applied"):
                logger.info(
                    "[MapFinalizer] visual auto repair applied session=%s "
                    "proposal=%s revision=%s", session_id,
                    _auto.get("proposal_id"), _auto.get("mutation_revision"))
            elif _auto.get("reason") not in ("", "disabled",
                                             "no_visual_findings",
                                             "no_auto_safe_findings"):
                logger.debug(
                    "[MapFinalizer] visual auto repair skipped session=%s "
                    "reason=%s", session_id, _auto.get("reason"))
        except Exception:  # noqa: BLE001 — 自动修复是增值面，绝不阻断终验
            logger.debug("[MapFinalizer] visual auto repair failed session=%s",
                         session_id, exc_info=True)
    if result.status == STATUS_COMPLETE:
        logger.info("[MapFinalizer] finalization_complete session=%s", session_id)
    else:
        logger.info(
            "[MapFinalizer] finalization_failed session=%s status=%s",
            session_id, result.status,
        )
    return result


async def _finalizer_continuation(
    session_id: str,
    result: MapCompletionResult,
    chapter: dict[str, object],
) -> Optional[dict[str, object]]:
    """终验出口的 continuation 裁决（V7 D6；decide_continuation 直连）。

    - needs_repair/failed → decide_continuation（recovery 预算 + 渲染失败
      分类）；
    - verdict=remediate_and_retry/reobserve → 原样披露（修复回路已由
      repair planner / observation POST 驱动）；
    - verdict=abort_with_disclosure（repair 预算尽）→ request_replan
      生产驱动点（replan 预算有余 → 置 replan_pending；否则诚实 abort）。
    """
    from app.services.gis_harness.continuation import decide_continuation
    from app.services.gis_harness.durable_context import load_recovery_state

    recovery = await load_recovery_state(session_id)
    render_state = str(result.render_status or "")
    failure = {
        "class": "renderer_failure" if render_state in ("stale", "unknown", "error")
        else "tool_error",
        "tool": "render",
        "code": str(result.findings[0].code) if result.findings else "",
    }
    decision = decide_continuation(
        recovery_state=recovery,
        observation={"state": render_state or "unknown"},
        failure=failure,
    )
    payload: dict[str, object] = dict(decision.to_payload())
    if decision.verdict == "abort_with_disclosure":
        # deep/requalify/repair 全耗尽（replan 不参与 abort 门槛 —— 评审
        # F2：它是 abort 的逃生舱）→ 重规划生产驱动点（预算有余则置
        # replan_pending；耗尽则诚实 abort 披露）。不可恢复类（cancelled/
        # budget_exhausted）在规则 2 直接 abort，不经此处 —— 不与用户取消
        # 或资源上限做结构级对抗。
        try:
            from app.services.gis_harness.plan_runtime import request_replan

            replan = await request_replan(
                session_id,
                reason=str(result.summary or "")[:160],
                from_verdict=str(result.product_verdict or result.status)[:32],
            )
            # abort 裁决保持权威 —— replan 路由结果挂子对象（覆盖 verdict
            # 会让 continuation 消费方把「已诚实中止」误读为「已转重规划」）
            payload["replan"] = replan
        except Exception:  # noqa: BLE001 — 驱动点失败保留 abort 披露
            logger.debug("[MapFinalizer] replan driver failed session=%s",
                         session_id, exc_info=True)
    return payload


async def read_stored_map_product(session_id: str) -> Optional[dict[str, object]]:
    """读取已持久化的完成块（turn 收尾的 task_complete 披露兜底）。

    幂等门跳过终验时（complete + revision 一致），task_complete 仍应携带
    完成态 —— 否则 happy path 下该字段永远缺席（review P2）。
    """
    from app.services.session_plan import load_session_plan

    if not session_id:
        return None
    plan = await load_session_plan(session_id)
    # gis_chapter is None for sessions whose plan never opened a GIS chapter
    # (plain chat) — a bare ``plan.gis_chapter.get`` crashed the whole
    # disclosure on every such turn's agent_settled.
    chapter = getattr(plan, "gis_chapter", None) if plan is not None else None
    stored = chapter.get("map_product") if isinstance(chapter, dict) else None
    if not isinstance(stored, dict):
        return None
    payload = {
        # session_id 参与 frontend INV-2 跨会话守卫（review B-P3）：缺 sid
        # 的载荷绕过守卫，可能把别的会话相机 fit 走 / 弹错 toast。
        "session_id": session_id,
        "status": str(stored.get("status") or STATUS_PENDING),
        "summary": str(stored.get("summary") or "")[:120],
        # V4 Wave 7（审计 06 建议 4）：任务级「真完成」判定面 —— 观测/
        # 裁决进入最终完成判定：BLOCKED_* / 渲染未证实的会话不再是
        # disclosure-only 的 complete。additive 键，旧读者忽略。
        "task_complete": _is_task_complete(stored),
    }
    # V7（ADR-0134 D6）：最终显示确认（默认 auto → True，零行为变化；
    # required 模式等待显式 ack —— human confirmation seam）。
    try:
        from app.services.gis_harness.display_confirmation import (
            display_mode,
            is_display_confirmed,
        )

        _required_seq = int(stored.get("render_observation_seq") or 0)
        payload["display_confirmed"] = await is_display_confirmed(
            session_id,
            render_seq=_required_seq,
        )
        # ADR-0278（Track A M8）：required-pending 的 typed 披露 ——
        # 「地图已裁决 ready」与「用户已看到/认可」是两件事；pending 时
        # 下游（task_complete/map_finalization 消费者、前端确认卡）得到
        # needs_user_action 语义而非裸布尔。auto 模式保持旧键形状零漂移。
        if display_mode() == "required":
            payload["display_confirmation"] = {
                "mode": "required",
                "status": "confirmed" if payload["display_confirmed"] else "pending",
                "needs_user_action": not payload["display_confirmed"],
                "required_render_seq": _required_seq,
            }
    except Exception:  # noqa: BLE001 — 确认面缺席按 auto（True）
        payload["display_confirmed"] = True
        logger.warning("Display confirmation unavailable", exc_info=True)
    # ADR-0183（G5 接线 W4）：goal satisfaction 投影随 task_complete 面
    # 下行（additive；块缺席/旧块 → 键省略，零漂移）。
    try:
        from app.services.gis_harness.goal_satisfaction import bounded_payload

        gs_payload = bounded_payload(stored.get("goal_satisfaction"))
        if gs_payload is not None:
            payload["goal_satisfaction"] = gs_payload
    except Exception:  # noqa: BLE001 — 投影失败只少一键
        observe_optional_failure(__name__)
    # GOAL 05（ADR-0279 M4）：goal verification 对账投影随 task_complete
    # 面下行（additive bounded —— overall/矛盾/未完成面；块缺席键省略）。
    try:
        gv = stored.get("goal_verification")
        if isinstance(gv, dict) and gv.get("overall"):
            payload["goal_verification"] = {
                "overall": str(gv.get("overall"))[:16],
                "goal_verdict": str(gv.get("goal_verdict"))[:24],
                "contradictions": [str(c)[:160]
                                   for c in (gv.get("contradictions")
                                             or [])[:4]],
                "failed_slots": [
                    str(s.get("slot"))[:32]
                    for s in (gv.get("slots") or [])
                    if isinstance(s, dict)
                    and s.get("status") == "fail"][:6],
            }
    except Exception:  # noqa: BLE001 — 投影失败只少一键
        observe_optional_failure(__name__)
    return payload


def _product_verdict_token(stored: dict[str, object]) -> str:
    """stored 块的裁决 token（兼容双形状）：map_product_block 持久化的是
    ``derive_product_verdict`` 的完整 dict（含 reasons/dimensions），而
    result.product_verdict / 旧读方语义是字符串 —— 形状错位使字符串
    判定在真实块上恒 False（评审 F1 的深层根因，V4 起既有）。"""
    verdict = stored.get("product_verdict")
    if isinstance(verdict, dict):
        return str(verdict.get("verdict") or "")
    return str(verdict or "")


def _user_hidden_layers_from_spec(
    mapspec: Optional[dict[str, object]],
    observation: Optional[dict[str, object]] = None,
) -> List[str]:
    """R1-E：user-wins 隐藏层的生产来源（纯函数；spec 单一来源）。

    spec 层的 ``cartographic_intent.presentation_owner == "user"`` 且
    layout visibility == "none" → 该层是用户主动隐藏 —— 对账层按尊重
    处理（warning + 说明），不判 fail、不代用户显现。证据不可证明
    （无 spec/无 owner 标记）→ 空列表（不授予豁免，fail-closed）。

    R2 复审 P3-1：观察面层条目无 visible 键（那是 component 级），旧
    观察臂为死代码已移除 —— agent 无法伪造该组合（变异层拒绝反转
    用户显隐，见 gis_world_state.mutation）。
    """
    if not isinstance(mapspec, dict):
        return []
    hidden: List[str] = []
    for layer in (mapspec.get("layers") or []):
        if not isinstance(layer, dict):
            continue
        lid = str(layer.get("id") or "")
        if not lid:
            continue
        intent = layer.get("cartographic_intent")
        owner = (intent or {}).get("presentation_owner") \
            if isinstance(intent, dict) else None
        if owner != "user":
            continue
        layout = layer.get("layout")
        spec_hidden = isinstance(layout, dict) and str(
            layout.get("visibility") or "").lower() == "none"
        if spec_hidden:
            hidden.append(lid)
    return hidden[:8]


_RENDER_PASS = frozenset({"verified", "not_applicable"})


def render_allows_task_complete(stored: dict[str, object]) -> bool:
    """A map task is complete only after a real render observation.

    ``verified`` / ``not_applicable`` pass. A legacy block that already folded
    ``final_map_status=verified`` (that token is only minted when render was
    verified) still passes when ``render_status`` was not stored. Unknown,
    stale, or a degraded status with no verified observation does not.
    """
    render = str(stored.get("render_status") or "")
    if render in _RENDER_PASS:
        return True
    final_status = str(stored.get("final_map_status") or "")
    return not render and final_status == "verified"


def _is_task_complete(stored: dict[str, object]) -> bool:
    """stored map_product 块 → 任务级完成布尔（纯函数，有界输入）。

    完成 = 产品裁决 ∈ {READY, READY_WITH_WARNINGS} 且最终地图状态 ∈
    {verified, verified_with_degradation} 且渲染观察已验证。
    needs_repair / pending / BLOCKED_BY_* / failed / unknown 一律不算完成。
    没有渲染观察的 ``verified_with_degradation`` 只是披露，不是完成。
    """
    from .contracts import (
        FINAL_MAP_DEGRADED,
        FINAL_MAP_VERIFIED,
        VERDICT_READY,
        VERDICT_READY_WITH_WARNINGS,
    )

    # F223：目标评估在场时，任务完成必须显式满足目标（地图 READY 但
    # goal_satisfaction=partial → 未完成）；无 goal_satisfaction 键的旧块
    # / 无契约会话保持既有折叠（零漂移）。
    goal_report = stored.get("goal_satisfaction")
    if isinstance(goal_report, dict):
        from app.services.gis_harness.goal_satisfaction.contracts import (
            GoalVerdict,
        )

        if str(goal_report.get("verdict") or "").strip().lower() != \
                GoalVerdict.SATISFIED.value:
            return False

    verdict = _product_verdict_token(stored)
    final_status = str(stored.get("final_map_status") or "")
    return (
        verdict in (VERDICT_READY, VERDICT_READY_WITH_WARNINGS)
        and final_status in (FINAL_MAP_VERIFIED, FINAL_MAP_DEGRADED)
        and render_allows_task_complete(stored)
    )


def finalization_sse_payload(
    result: MapCompletionResult,
    session_id: str = "",
    *,
    mapspec: Optional[dict[str, object]] = None,
    mutation_revision: Optional[int] = None,
) -> dict[str, object]:
    """前端 finalizer 消费的有界载荷（视口修复需要 bbox 与状态）。

    session_id 参与 frontend INV-2 跨会话守卫（review P1：载荷缺 sid 时
    旧会话的迟到事件会把新会话相机 fit 走）。repair 改写了 desired state
    时携带 mapspec + mutation_revision —— 前端通用 spec 提交通道
    （use-sse-stream 对 data.mapspec 的既有消费）会把修复同步到 live
    chrome/exporter，否则"complete"对着一张用户看不见的 spec 宣称。
    """
    payload = {
        "status": result.status,
        "viewport_status": result.viewport_status,
        "result_bbox": result.result_bbox,
        "summary": result.summary[:120],
        "issues": [f.to_dict() for f in result.findings[:4]],
        "repairs": list(result.repairs_applied[:4]),
    }
    # V4 Wave 7：任务级完成布尔 = 裁决 ∈ READY* 且最终地图状态 ∈ verified*
    # （与 read_stored_map_product 的 task_complete 同一折叠；verdict 来自
    # finalize 管线的推导快照，载荷侧零重复推导；字面量复用 contracts 权威
    # token，见 test_product_verdict.py 互锁）。
    task_snapshot: dict[str, object] = {
        "product_verdict": result.product_verdict,
        "final_map_status": result.final_map_status,
        "render_status": result.render_status,
    }
    gs_snapshot = getattr(result, "goal_satisfaction", None)
    if isinstance(gs_snapshot, dict):
        task_snapshot["goal_satisfaction"] = gs_snapshot
    payload["task_complete"] = _is_task_complete(task_snapshot)
    if session_id:
        payload["session_id"] = session_id
    if mapspec is not None and result.repairs_applied:
        payload["mapspec"] = mapspec
        payload["mutation_revision"] = mutation_revision
    # ADR-0183（G5 接线 W6）：goal 投影随 map_finalization SSE 下行
    # （additive；单一来源 = 终验块上已持久化的 goal_satisfaction，经
    # result.goal_satisfaction 由调用方透传 —— 本函数绝不重算）。
    if getattr(result, "goal_satisfaction", None):
        try:
            from app.services.gis_harness.goal_satisfaction import (
                bounded_payload,
            )

            gs_payload = bounded_payload(result.goal_satisfaction)
            if gs_payload is not None:
                payload["goal_satisfaction"] = gs_payload
        except Exception:  # noqa: BLE001 — 投影失败只少一键
            observe_optional_failure(__name__)
    # GOAL 05（ADR-0279 M4+M6）：对账 + 四段解释随 map_finalization SSE
    # 下行（additive bounded；只读 result.goal_verification 快照；非 clean
    # 处境才携带 —— 全绿零新键）。
    if getattr(result, "goal_verification", None):
        try:
            gv = result.goal_verification
            if isinstance(gv, dict) and gv.get("overall"):
                payload["goal_verification"] = {
                    "overall": str(gv.get("overall"))[:16],
                    "goal_verdict": str(gv.get("goal_verdict"))[:24],
                    "contradictions": [str(c)[:160]
                                       for c in (gv.get("contradictions")
                                                 or [])[:4]],
                }
                from app.services.gis_harness.recovery_policy.explain import (
                    build_recovery_explanation,
                )

                # R1-D：N/A slot（需求族不存在）不进处境推导 —— 纯地图
                # 目标的科学槽缺席不误报 "显示未验证"。
                _gv_counting = dict(
                    gv,
                    slots=[sl for sl in (gv.get("slots") or [])
                           if isinstance(sl, dict)
                           and sl.get("counts_toward_overall", True)])
                exp = build_recovery_explanation(
                    diagnostic=None, decision=None,
                    goal_verification=_gv_counting)
                if exp.situation != "clean":
                    payload["recovery_explanation"] = exp.to_bounded_dict()
        except Exception:  # noqa: BLE001 — 投影失败只少一键
            observe_optional_failure(__name__)
    return payload


async def current_mapspec_for_disclosure(session_id: str) -> tuple[Optional[dict[str, object]], Optional[int]]:
    """修复披露用的当前 spec 快照（只在实际应用过修复时被读取）。"""
    from app.services.mapspec_store import mapspec_store

    try:
        spec = await mapspec_store.get_mapspec(session_id)
        return spec, await _current_mapspec_revision(session_id)
    except Exception:  # noqa: BLE001 — 快照失败只影响附带披露
        return None, None
