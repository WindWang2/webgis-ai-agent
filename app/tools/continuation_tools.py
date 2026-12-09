"""GOAL-20261129-01 WP5 — 续作检视 Agent 工具（只读三合一）。

``webgis_continuation_inspect``：检查点四态位置（已完成/待执行/需重新
验证/无法恢复）+ 世界状态再验证（WP4 词表）+ typed 下一步计划，一次
只读调用全部呈现 —— **计划不是执行**：真正的「继续」由用户下一 turn
的对话驱动（模型读取检查点上下文与计划），本工具绝不触发任何副作用，
写操作仍走 ToolDispatchService 既有 CAS/权限/幂等链。

- capability 绑定既有 ``gis_context_revalidation``（不新增词表）；
- UI/Pi 同服务：聊天工作台经同一 ToolRegistry/ToolDispatchService 调用
  （runtime 路由 ``?revalidate=1`` 是同一投影的 HTTP 面）；
- 有界输出：completed/pending ≤16、refs ≤16、candidates ≤5（检查点
  边界原生有界）；缺席/存储不可用 → typed blocked，不伪造空态。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from pydantic import BaseModel, Field

from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)


class ContinuationInspectArgs(BaseModel):
    # server-owned 隐藏字段：dispatch 剥离调用方输入，注入受信会话上下文
    # （registry #2156 语义）；缺省空串 → 工具内诚实报错，fail closed。
    session_id: str = Field(default="", description="受信会话上下文（dispatch 注入）")


async def _inspect_continuation(session_id: str) -> Dict[str, Any]:
    from app.services.chat.continuation_checkpoint import inspect_continuation

    return await inspect_continuation(session_id)


async def _revalidate_continuation(session_id: str) -> Dict[str, Any]:
    from app.services.chat.continuation_checkpoint import revalidate_continuation

    return await revalidate_continuation(session_id)


def register_continuation_tools(registry: ToolRegistry) -> None:
    """注册续作检视工具（只读；GOAL-20261129-01 WP5）。"""

    @tool(
        registry,
        name="webgis_continuation_inspect",
        capabilities=["gis_context_revalidation"],
        domains=["context", "workbench"],
        tier=2,
        args_model=ContinuationInspectArgs,
        description=(
            "只读检视本会话的**续作位置**：任务四态（已完成/待执行/需重新"
            "验证/无法恢复）、压缩记录、数据 ref 再验证 verdict、durable "
            "job 终态、用户锁存续，以及带建议的下一步计划（resume/replan/"
            "幂等重放建议）。\n"
            "何时用：用户说『继续刚才的分析』『上次做到哪了』、压缩/重启/"
            "换模型后恢复工作、或执行写操作前核对待办是否仍有效。\n"
            "何时不用：只是查地图当前图层用 list_available_tools/"
            "webgis_cartography_status；本工具不执行任何操作——继续工作请"
            "在下一轮对话中按计划推进。"
        ),
        side_effect="cacheable_read",
        network=False,
        # R1 P2-3：读的是**活世界状态**（ref 指纹/job 终态/revision 随时间
        # 变化）——非确定性；cacheable_read 目前只派生 readOnlyHint（无结果
        # 缓存层），若未来引入结果缓存必须先排除本工具。
        deterministic=False,
        latency_class="medium",
        memory_class="light",
        scale_class="small",
        tags=("续作", "恢复", "检查点", "再验证", "continuation"),
        # 结构化状态 dict（status/position/plan typed 视图），与族 face 一致
        # （bind_mission/revalidate 均 json）；原 "text" 为误标（capability_
        # binding_governance suspected_misdeclaration）。
        output_semantic_type="json",
        result_size_policy="inline_small",
        failure_modes=("invalid_args", "checkpoint_absent", "store_unavailable"),
    )
    async def webgis_continuation_inspect(session_id: str = "") -> Dict[str, Any]:
        if not session_id:
            return {
                "status": "blocked",
                "reason_code": "session_context_missing",
                "hint": "dispatch must supply verified session context",
            }
        view = await _inspect_continuation(session_id)
        status = str(view.get("status") or "absent")
        if status != "ok":
            # typed blocked：缺席/存储不可用/版本未知——诚实呈现，不伪造。
            return {
                "status": status,
                "session_id": session_id,
                "reason_code": str(view.get("reason_code") or status),
                "hint": "no continuation checkpoint for this session",
            }
        reval = await _revalidate_continuation(session_id)
        position = view.get("task_position") or {}
        plan = (reval.get("plan") or {}) if reval.get("status") == "ok" else {}
        return {
            "status": "ok",
            "session_id": session_id,
            "checkpoint_id": view.get("checkpoint_id") or "",
            "fingerprint": view.get("fingerprint") or "",
            "sequence": view.get("sequence"),
            "task_position": {
                "completed_count": len(position.get("completed") or []),
                "completed": position.get("completed") or [],
                "pending": position.get("pending") or [],
                "needs_revalidation": position.get("needs_revalidation") or [],
                "unrecoverable": position.get("unrecoverable") or [],
            },
            "next_step_candidates": view.get("next_step_candidates") or [],
            "compaction": view.get("compaction") or {},
            "revalidation": {
                "map_verdict": reval.get("map_verdict") or "unknown",
                "map_verdict_reason": reval.get("map_verdict_reason") or "",
                "ref_verdicts": reval.get("ref_verdicts") or {},
                "job_verdicts": reval.get("job_verdicts") or [],
                "user_lock_verdict": reval.get("user_lock_verdict") or {},
            } if reval.get("status") == "ok" else {
                "status": str(reval.get("status") or "unavailable"),
            },
            "plan": plan,
            "disclosure": "计划是建议不是执行——继续工作请在下一轮对话推进",
        }
