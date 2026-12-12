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



ADR-0337 WP3：新增 ``action="restore"`` —— fork/tree 恢复加载检查点的

宿主产品入口之一（与 runtime ``?restore=1&source=`` / ContinuationPanel

同源）。恢复仍是**只读披露**：``restore_continuation`` 只 load + revalidate

source 检查点（无写副作用；target 不继承 alias），返回 typed 四态

``resumed / requires_replan / absent / blocked``。``source_session_id``

是调用方字段（dispatch 只剥字面量 ``session_id`` 键）→ 工具内以 target

会话的已证归属为身份，经 ``AsyncHistoryService.get_session_meta``（生产

授权谓词 ``_authorize`` 单一来源）校验 source 归属：不属同一 owner →

typed ``blocked + cross_owner_restore_refused``（与 404 同方向的「不区分

存在性/越权」口径，杜绝跨会话读）。

"""

from __future__ import annotations



import logging

from contextlib import suppress

from typing import Any, Dict, Literal



from pydantic import BaseModel, Field



from app.tools.registry import ToolRegistry, tool



logger = logging.getLogger(__name__)





class ContinuationInspectArgs(BaseModel):

    # server-owned 隐藏字段：dispatch 剥离调用方输入，注入受信会话上下文

    # （registry #2156 语义）；缺省空串 → 工具内诚实报错，fail closed。

    session_id: str = Field(default="", description="受信会话上下文（dispatch 注入）")

    # ADR-0337 WP3：动作词表（缺省保持既有检视语义；restore 是只读恢复

    # 披露——加载并再验证 source 检查点，绝不执行写副作用）。

    action: Literal["inspect", "restore"] = Field(

        default="inspect",

        description=("inspect=检视本会话续作位置（缺省）；"

                     "restore=从 source 会话检查点做只读恢复披露"),

    )

    source_session_id: str = Field(

        default="", max_length=255,

        description="restore 动作的来源会话 id（须属同一 owner；inspect 时忽略）",

    )





async def _inspect_continuation(session_id: str) -> Dict[str, Any]:

    from app.services.chat.continuation_checkpoint import inspect_continuation



    return await inspect_continuation(session_id)





async def _revalidate_continuation(session_id: str) -> Dict[str, Any]:

    from app.services.chat.continuation_checkpoint import revalidate_continuation



    return await revalidate_continuation(session_id)





async def _same_owner_source(

    target_session_id: str, source_session_id: str,

) -> bool:

    """source 会话与 target 会话同一 owner（与生产授权谓词逐条对齐）。



    target 的归属在 dispatch 链上游已证（``session_id`` 是可信注入）。

    两行元数据（id/user_id/owner_token）对位比较——语义与

    ``AsyncHistoryService._authorize`` 逐条一致：user 绑定会话 → user 相等；

    匿名会话 → 双方 owner_token 均非空且**常量时间 digest 相等**（库里存的

    与加载的都是 ``OwnerTokenDigest``——不能把 digest 传给

    ``owner_token_matches`` 的 presented 位，该位设计上只接受 raw token，

    传 digest 恒 False）；legacy NULL/NULL（#1109）fail-closed。工具层不区分

    「不存在」与「他人会话」（与 HTTP 404 同方向，杜绝存在性泄露）。

    """

    if source_session_id == target_session_id:

        return True  # 自恢复：同一会话天然同 owner（语义 = 只读 revalidate 披露）

    gen = None

    db = None

    try:

        from sqlalchemy import select



        from app.core.database import get_async_db

        from app.models.db_model import Conversation



        gen = get_async_db()

        db = await gen.__anext__()

        _cols = (Conversation.id, Conversation.user_id,

                 Conversation.owner_token)

        target_row = (await db.execute(

            select(*_cols).where(Conversation.id == target_session_id)

        )).first()

        if target_row is None:

            return False

        source_row = (await db.execute(

            select(*_cols).where(Conversation.id == source_session_id)

        )).first()

        if source_row is None:

            return False

        if target_row.user_id is not None:

            return source_row.user_id == target_row.user_id

        # 匿名 target：source 必须同为 token 匿名会话且 digest 相等。

        import hmac



        if (

            source_row.user_id is not None

            or target_row.owner_token is None

            or source_row.owner_token is None

        ):

            return False

        return hmac.compare_digest(

            str(source_row.owner_token), str(target_row.owner_token),

        )

    except Exception:  # noqa: BLE001 — 守卫失败 fail closed（不伪造可恢复）

        logger.debug("[continuation-tool] ownership probe failed",

                     exc_info=True)

        return False

    finally:

        if db is not None:

            # StopAsyncIteration 是生成器耗尽哨兵——suppress 显式形态

            # （WP7 棘轮：静默 except 收敛）。

            with suppress(StopAsyncIteration):

                await gen.__anext__()  # 驱动 get_async_db 的清理分支





async def _restore_entry(

    session_id: str, source_session_id: str,

) -> Dict[str, Any]:

    """restore 动作：typed 四态恢复披露（只读；ADR-0337 WP3）。"""

    from app.services.chat.continuation_checkpoint import restore_continuation



    if not source_session_id:

        return {

            "status": "blocked",

            "restore": "blocked",

            "reason_code": "source_context_missing",

            "hint": "provide source_session_id of the same-owner source session",

            "restore_vocabulary": ["resumed", "requires_replan", "absent", "blocked"],

        }

    if not await _same_owner_source(session_id, source_session_id):

        # 与 HTTP 404 同方向：不区分不存在/越权，杜绝存在性泄露。

        return {

            "status": "blocked",

            "restore": "blocked",

            "reason_code": "cross_owner_restore_refused",

            "hint": "source session must belong to the same owner",

            "restore_vocabulary": ["resumed", "requires_replan", "absent", "blocked"],

        }

    result = await restore_continuation(session_id, source_session_id)

    result.setdefault("status", str(result.get("restore") or "blocked"))

    return result





def register_continuation_tools(registry: ToolRegistry) -> None:

    """注册续作检视工具（只读；GOAL-20261129-01 WP5 + ADR-0337 WP3）。"""



    @tool(

        registry,

        capabilities=["gis_context_revalidation"],

        name="webgis_continuation_inspect",

        domains=["context", "workbench"],

        tier=2,

        args_model=ContinuationInspectArgs,

        description=(

            "只读检视本会话的**续作位置**：任务四态（已完成/待执行/需重新"

            "验证/无法恢复）、压缩记录、数据 ref 再验证 verdict、durable "

            "job 终态、用户锁存续，以及带建议的下一步计划（resume/replan/"

            "幂等重放建议）。\n"

            "action=\"restore\"：从 source 会话的续作检查点做**只读恢复披"

            "露**（typed resumed/requires_replan/absent/blocked + 再验证 "

            "verdicts）——加载并核对检查点与世界状态，不执行任何写操作；"

            "source 会话必须属同一 owner。\n"

            "何时用：用户说『继续刚才的分析』『上次做到哪了』、压缩/重启/"

            "换模型后恢复工作、fork 出的新会话要接续原会话进度、或执行写"

            "操作前核对待办是否仍有效。\n"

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

        failure_modes=("invalid_args", "checkpoint_absent", "store_unavailable",

                       "source_context_missing", "cross_owner_restore_refused"),

    )

    async def webgis_continuation_inspect(

        session_id: str = "",

        action: str = "inspect",

        source_session_id: str = "",

    ) -> Dict[str, Any]:

        if not session_id:

            return {

                "status": "blocked",

                "reason_code": "session_context_missing",

                "hint": "dispatch must supply verified session context",

            }

        if action == "restore":

            return await _restore_entry(session_id, source_session_id)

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
