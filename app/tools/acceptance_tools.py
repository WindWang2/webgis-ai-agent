"""webgis_map_acceptance_inspect —— 成图验收只读 Pi 工具（GOAL-20261128-03 WP5）。

与 REST（/chat/sessions/{sid}/cartography-acceptance）**同一服务面**
（build_acceptance_report / preview_session_exports / diff_acceptance_reports），
同诊断词表、同四态语义；refs-only 回执（无图像载荷、无 spec 全文）。

纪律：dispatcher 注入 session_id（模型不可指定他人会话）；inspect /
preview / diff 三模式零写路径。修复事务面（GOAL-20261129-04）：
``webgis_map_remediation_plan``（只读 plan/preview）→
``webgis_map_remediation_apply``（显式 approved + CAS 写）—— 权限层级
inspect < plan/preview < apply。healer 四类呈现面（label_collision/
contrast/layer_order/opacity）的用户批准通道是 REST
``/visual-repairs/plan|apply``（无独立 Pi 工具，R1-P2-3 更正此前
docstring 的幽灵工具名），两族互不替代。
"""
from __future__ import annotations

import logging
from typing import List, Optional

from pydantic import BaseModel, Field

from app.tools.registry import ToolRegistry, tool
from app.tools.strict_schema_types import OptDictArg

logger = logging.getLogger(__name__)


class AcceptanceInspectArgs(BaseModel):
    """webgis_map_acceptance_inspect 参数模型（只读）。"""

    mode: str = Field(
        "inspect", pattern="^(inspect|preview|diff)$",
        description="inspect=当前验收投影；preview=只读预检（不产文件）；"
        "diff=修复前后两份报告对照",
    )
    frame_id: str = Field(
        default="", max_length=64,
        description="可选画幅 id（多画幅会话按 frame scope 投影）",
    )
    formats: List[str] = Field(
        default_factory=list, max_length=8,
        description="preview 模式的格式子集（live/canvas_png/browser_svg/"
        "vector_svg/vector_pdf/mixed；缺省全量）",
    )
    before: OptDictArg = Field(
        default=None,
        description="diff 模式：修复前的 acceptance report（inspect 输出的 report 块）",
    )
    after: OptDictArg = Field(
        default=None,
        description="diff 模式：修复后的 acceptance report",
    )
    session_id: str = Field(default="", description="由 dispatcher 注入的会话 id")


def _error_payload(exc) -> dict:
    return {
        "success": False,
        "code": exc.code,
        "message": exc.message,
        **({"details": exc.details} if getattr(exc, "details", None) else {}),
        "correction_hint": (
            "This session has no authoritative MapSpec yet; create the map "
            "first, then inspect acceptance."
        ) if exc.code == "SOURCE_UNAVAILABLE" else "",
    }


def register_acceptance_tools(registry: ToolRegistry) -> None:
    """注册验收只读面 + 修复事务面（inspect < plan/preview < apply）。"""
    _register_remediation_tools(registry)

    @tool(
        registry,
        name="webgis_map_acceptance_inspect",
        domains=["cartography"],
        tier=2,
        args_model=AcceptanceInspectArgs,
        description=(
            "查询当前会话地图的**成图验收状态**（只读）：分层四态"
            "（verified/blocking/degraded/unknown）× 内容/布局/格式，绑定"
            "MapSpec revision+指纹、浏览器渲染观察、导出回执与产物实测；"
            "支持跨格式支持矩阵预检（vector_svg 与 browser_svg 分列，"
            "浏览器 SVG 容器不冒充真矢量）与修复前后对照。"
            "\n何时用：宣称『已成图/已导出完成』之前，判断哪些层/组件/格式"
            "已凭真实证据验收、哪些仍阻塞或未验证；修复后复验。"
            "\n何时不用：执行修复（用 webgis_map_remediation_plan/apply 或 "
            "visual repair 工具族）；导出（用 webgis_map_export）。"
        ),
        # inspect / preview / diff 三模式零写路径（见模块 docstring）：只读类。
        side_effect="pure",
        tags=["成图验收", "acceptance", "验收状态", "inspect", "格式支持矩阵"],
        capabilities=['cartography_acceptance_qa'],
    )
    async def webgis_map_acceptance_inspect(
        mode: str = "inspect",
        frame_id: str = "",
        formats: Optional[List[str]] = None,
        before: OptDictArg = None,
        after: OptDictArg = None,
        session_id: str = "",
    ) -> dict:
        """只读成图验收面：inspect / preview / diff 三模式。"""
        try:
            if mode == "inspect":
                from app.services.cartography_acceptance import (
                    build_acceptance_report,
                )

                body = await build_acceptance_report(
                    session_id, frame_id=frame_id)
                return {
                    "success": True,
                    "mode": mode,
                    "revision": body["report"]["mapspec_revision"],
                    "work_id": body["work_id"],
                    "summary": body["report"]["summary"],
                    "report_stale": body["report"]["stale"],
                    "items": body["report"]["items"],
                    "format_support": body["format_support"],
                }
            if mode == "preview":
                from app.services.cartography_acceptance import (
                    preview_session_exports,
                )

                plan = await preview_session_exports(
                    session_id, list(formats or []))
                return {"success": True, "mode": mode,
                        "session_id": session_id, **plan}
            # diff 模式
            if not isinstance(before, dict) or not isinstance(after, dict):
                return {
                    "success": False, "code": "PAYLOAD_INVALID",
                    "message": "diff mode requires before/after report dicts",
                    "correction_hint": (
                        "Call inspect before and after the repair, then pass "
                        "the two `report` blocks here."),
                }
            from app.lib.cartography.acceptance_projection import (
                diff_acceptance_reports,
            )

            diff = diff_acceptance_reports(before, after)
            return {"success": True, "mode": mode, "session_id": session_id,
                    **diff}
        except Exception as exc:  # noqa: BLE001 — typed 服务错误 → 结构化回执
            from app.services.cartography_acceptance import (
                AcceptanceServiceError,
            )

            if isinstance(exc, AcceptanceServiceError):
                return _error_payload(exc)
            logger.warning("[acceptance-tool] inspect failed: %s", exc,
                           exc_info=True)
            return {
                "success": False, "code": "ACCEPTANCE_INTERNAL",
                "message": str(exc)[:200],
            }


class RemediationPlanArgs(BaseModel):
    """webgis_map_remediation_plan 参数模型（只读 plan/preview）。"""

    mode: str = Field(
        "plan", pattern="^(plan|preview)$",
        description="plan=验收报告→候选计划（持久化提案）；"
        "preview=按 plan_id 计算 before/after 槽位投影（零修改）",
    )
    finding_ids: List[str] = Field(
        default_factory=list, max_length=16,
        description="可选：只为本 finding 编译候选（定向修复）",
    )
    plan_id: str = Field(
        default="", max_length=96,
        description="preview 模式必填：plan 返回的计划 id",
    )
    candidate_ids: List[str] = Field(
        default_factory=list, max_length=16,
        description="preview 模式可选：只投影这些候选",
    )
    session_id: str = Field(default="", description="由 dispatcher 注入的会话 id")


class RemediationApplyArgs(BaseModel):
    """webgis_map_remediation_apply 参数模型（写路径；显式批准门）。"""

    plan_id: str = Field(min_length=1, max_length=96)
    approved: bool = Field(
        default=False,
        description="requires_user 候选必须显式 true（与用户确认后才可传）",
    )
    candidate_ids: List[str] = Field(
        default_factory=list, max_length=16,
        description="可选子集；缺省=全部 executable 候选",
    )
    expected_revision: Optional[int] = Field(
        default=None, ge=0, description="可选 CAS 基线（plan 的 base_revision）")
    session_id: str = Field(default="", description="由 dispatcher 注入的会话 id")


def _remediation_error_payload(exc) -> dict:

    hints = {
        "PLAN_NOT_FOUND": "Plan expired (FIFO <=4) or wrong id; call plan again.",
        "PLAN_STALE": "MapSpec revision moved since plan; call plan again.",
        "PLAN_REJECTED": "User rejected this plan; do not re-apply unprompted.",
        "APPROVAL_REQUIRED": "Ask the user first, then pass approved=true.",
        "REVISION_CONFLICT": "expected_revision drifted; re-read and retry.",
    }
    return {
        "success": False,
        "code": exc.code,
        "message": exc.message,
        **({"details": exc.details} if getattr(exc, "details", None) else {}),
        "correction_hint": hints.get(exc.code, ""),
    }


def _register_remediation_tools(registry: ToolRegistry) -> None:
    """注册修复事务 Pi 工具族（plan/preview 只读 + apply 显式批准写）。"""

    @tool(
        registry,
        name="webgis_map_remediation_plan",
        domains=["cartography"],
        tier=2,
        args_model=RemediationPlanArgs,
        description=(
            "把**成图验收 finding** 编译成可执行修复候选（只读）：每条候选"
            "绑定 finding 证据（revision+指纹）、能力引用（组件 upsert/挪位/"
            "运行时恢复/导出复测）、requires_user 分级、风险与预期不变量；"
            "preview 模式给出组件 before/after 槽位投影（零修改）。"
            "\n何时用：inspect 发现 blocking/degraded 后，向用户解释"
            "「能修什么、怎么修、哪些必须用户确认」之前。"
            "\n何时不用：healer 四类呈现面（label_collision/contrast/"
            "layer_order/opacity）的用户批准修复走 REST /visual-repairs 面。"
        ),
        # plan 模式把提案持久化进会话数据（cartography_remediation._save_plan，
        # ≤4 FIFO）；preview 模式只读。按工具整体取非破坏性的状态变更类。
        side_effect="state_mutation",
        tags=["成图验收", "修复计划", "remediation plan", "修复候选", "preview"],
        capabilities=['cartography_acceptance_qa'],
    )
    async def webgis_map_remediation_plan(
        mode: str = "plan",
        finding_ids: Optional[List[str]] = None,
        plan_id: str = "",
        candidate_ids: Optional[List[str]] = None,
        session_id: str = "",
    ) -> dict:
        try:
            from app.services.cartography_remediation import (
                plan_remediation,
                preview_remediation,
            )

            if mode == "preview":
                if not plan_id:
                    return {
                        "success": False, "code": "PAYLOAD_INVALID",
                        "message": "preview mode requires plan_id",
                        "correction_hint": "Call plan mode first.",
                    }
                body = await preview_remediation(
                    session_id, plan_id,
                    candidate_ids=list(candidate_ids or []))
                return {"success": True, "mode": mode,
                        "session_id": session_id, **body}
            plan = await plan_remediation(
                session_id, finding_ids=list(finding_ids or []))
            return {
                "success": True,
                "mode": mode,
                "plan_id": plan["plan_id"],
                "base_revision": plan["base_revision"],
                "report_stale": plan.get("report_stale", False),
                "summary": plan.get("summary", {}),
                "candidates": plan.get("candidates", []),
                "skipped": plan.get("skipped", []),
            }
        except Exception as exc:  # noqa: BLE001 — typed 错误 → 结构化回执
            from app.services.cartography_acceptance import (
                AcceptanceServiceError,
            )
            from app.services.cartography_remediation import (
                RemediationServiceError,
            )

            if isinstance(exc, (RemediationServiceError,
                                AcceptanceServiceError)):
                return _remediation_error_payload(exc)
            logger.warning("[remediation-tool] plan failed: %s", exc,
                           exc_info=True)
            return {"success": False, "code": "REMEDIATION_INTERNAL",
                    "message": str(exc)[:200]}

    @tool(
        registry,
        name="webgis_map_remediation_apply",
        domains=["cartography"],
        tier=2,
        args_model=RemediationApplyArgs,
        description=(
            "**执行**修复计划（写路径）：requires_user 候选必须先获用户明确"
            "同意再传 approved=true；顺序 CAS 提交（expected_revision + 幂等 "
            "mutation id）、首败即停并如实报部分状态、用户锁定的目标一律"
            "拒绝；导出类候选经 dispatcher 真实导出+字节实测。"
            "\n何时用：用户批准（或纯安全项按既有 policy 自动）之后。"
            "\n何时不用：仅预览（用 plan 工具 preview 模式）；用户否决走 "
            "REST reject 面。"
        ),
        side_effect="state_mutation",
        deterministic=False,
        tags=["成图验收", "执行修复", "remediation apply", "apply", "CAS 提交"],
        capabilities=['cartography_acceptance_qa'],
    )
    async def webgis_map_remediation_apply(
        plan_id: str,
        approved: bool = False,
        candidate_ids: Optional[List[str]] = None,
        expected_revision: Optional[int] = None,
        session_id: str = "",
    ) -> dict:
        try:
            from app.services.cartography_remediation import apply_remediation

            receipt = await apply_remediation(
                session_id, plan_id, approved=approved,
                candidate_ids=list(candidate_ids or []),
                expected_revision=expected_revision)
            return {
                "success": True,
                "plan_id": receipt.get("plan_id"),
                "applied": receipt.get("applied", []),
                "refused": receipt.get("refused", []),
                "partial": receipt.get("partial", False),
                **({"stop_reason": receipt["stop_reason"]}
                   if receipt.get("stop_reason") else {}),
                "mutation_revision": receipt.get("mutation_revision"),
                "reverify": receipt.get("reverify", ""),
                "note": (
                    "Call webgis_map_acceptance_inspect again and diff "
                    "before/after to verify; do not claim resolved without "
                    "fresh evidence."
                ) if receipt.get("applied") else "",
            }
        except Exception as exc:  # noqa: BLE001
            from app.services.cartography_remediation import (
                RemediationServiceError,
            )

            if isinstance(exc, RemediationServiceError):
                return _remediation_error_payload(exc)
            logger.warning("[remediation-tool] apply failed: %s", exc,
                           exc_info=True)
            return {"success": False, "code": "REMEDIATION_INTERNAL",
                    "message": str(exc)[:200]}


__all__ = ["register_acceptance_tools"]
