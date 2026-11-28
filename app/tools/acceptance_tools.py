"""webgis_map_acceptance_inspect —— 成图验收只读 Pi 工具（GOAL-20261128-03 WP5）。

与 REST（/chat/sessions/{sid}/cartography-acceptance）**同一服务面**
（build_acceptance_report / preview_session_exports / diff_acceptance_reports），
同诊断词表、同四态语义；refs-only 回执（无图像载荷、无 spec 全文）。

纪律：dispatcher 注入 session_id（模型不可指定他人会话）；本工具零写路径
（inspect/preview/diff 全部只读 —— 修复走既有 webgis_visual_repair_plan /
apply 工具族，本工具只给验收事实与可修复性提示）。
"""
from __future__ import annotations

import logging
from typing import List, Optional

from pydantic import BaseModel, Field

from app.tools.registry import ToolRegistry, tool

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
    before: Optional[dict] = Field(
        default=None,
        description="diff 模式：修复前的 acceptance report（inspect 输出的 report 块）",
    )
    after: Optional[dict] = Field(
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
    """注册 webgis_map_acceptance_inspect（只读验收面）。"""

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
            "\n何时不用：执行修复（用既有 visual repair 工具族）；导出"
            "（用 webgis_map_export / webgis_export）。"
        ),
    )
    async def webgis_map_acceptance_inspect(
        mode: str = "inspect",
        frame_id: str = "",
        formats: Optional[List[str]] = None,
        before: Optional[dict] = None,
        after: Optional[dict] = None,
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


__all__ = ["register_acceptance_tools"]
