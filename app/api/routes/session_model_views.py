"""G37（会话模型运行配置）—— 会话级模型目录/preference/用量视图路由。

挂载方式与 ``chat_session_views`` 相同（``chat.router.include_router``，
继承 ``/chat`` 前缀）—— 所有端点经 ``require_owned_session`` 做 owner 归
属校验（M33：跨用户/猜 id 一律 404，不泄漏目录/账本存在性之外的任何信
息；目录本身是管理员公开面，但会话状态面严格 owner-scoped）。

端点：
- ``GET  /chat/sessions/{id}/model``  目录 + 当前 preference + 实际生效/
  待生效状态 + 思考档（来自最近 turn 回执，不乐观推算）；
- ``PUT  /chat/sessions/{id}/model``  设置/恢复 preference（CAS，M11）；
  active turn 期间返回 pending_next_turn（M04）；
- ``GET  /chat/sessions/{id}/usage``  会话累计 + 最近 turn 用量 + coverage
  /completeness（来源与未知如实分层）；
- ``GET  /chat/sessions/{id}/runtime`` 运行质量聚合投影（WP4）：attempt 链
  最近 turn + 路由健康快照（有界白名单）+ vendor session_stats 对账块
  （D6：宿主账本视角 vs vendor 视角，差额如实呈现，不建第二事实源）。

不提供任何凭证读写：目录/能力来自服务器配置，客户端字符串不解释为
endpoint/key（M07/M34）。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.auth import get_current_user, get_current_user_optional, get_owner_token
from app.core.database import get_async_db
from app.models.db_model import Conversation
from app.services.auth_history_bridge import (
    require_owned_session,
    verify_session_owner,
)
from app.services.distributed_lock import (
    LockContentionError,
    LockDegradedError,
    LockLostError,
)
from app.schemas.session_context_views_schema import (
    PiObservabilityResponse,
    PortableSessionExportResponse,
    PortableSessionImportRequest,
    PortableSessionImportResponse,
    SessionForkCompareResponse,
    SessionForkMergeRequest,
    SessionForkMergeResponse,
    SessionForkRequest,
    SessionForkResponse,
    SessionModelPutResponse,
    SessionModelViewResponse,
    SessionUsageResponse,
)
from app.services.chat.model_runtime import session_catalog
from app.services.chat.model_runtime.session_model_prefs import (
    RevisionConflict,
    get_pref,
    set_pref,
)
from app.services.chat.model_runtime.session_model_service import (
    resolve_session_target,
)
from app.services.chat.model_runtime.usage_ledger import (
    session_usage_summary,
)
from app.schemas.session_context_views_schema import SessionRuntimeResponse

logger = logging.getLogger(__name__)
router = APIRouter()  # 前缀/tags 由挂载方（chat.router）提供


class ModelPreferenceUpdate(BaseModel):
    mode: str = Field(..., description="inherit | explicit")
    model_id: Optional[str] = None
    thinking_level: Optional[str] = None
    session_token_cap: Optional[int] = None
    expected_revision: int = Field(..., ge=0, description="CAS：当前已知 revision")


def _active_turn_pending(session_id: str) -> bool:
    """该会话是否有在飞 turn（preference 只对下一 turn 生效，M04）。"""
    try:
        from app.agent_pi_bridge import get_active_turn_entry

        return get_active_turn_entry(session_id) is not None
    except Exception:  # noqa: BLE001 — 状态面失败按无在飞 turn（保守披露）
        return False


async def _latest_receipt(db: AsyncSession, session_id: str):
    from sqlalchemy import select

    from app.models.db_model import ChatTurnRuntime

    return (
        await db.execute(
            select(ChatTurnRuntime)
            .where(ChatTurnRuntime.session_id == session_id)
            .order_by(ChatTurnRuntime.created_at.desc(), ChatTurnRuntime.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


@router.get("/sessions/{session_id}/model", response_model=SessionModelViewResponse)
async def get_session_model(
    session_id: str,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> SessionModelViewResponse:
    """目录 + preference + 实际生效状态（读真实回执，不从 UI 乐观态反推）。"""
    catalog = session_catalog.build_catalog()
    target = await resolve_session_target(db, session_id)
    pref = target["pref"]
    receipt = await _latest_receipt(db, session_id)

    return {
        "session_id": session_id,
        "catalog_generation": session_catalog.catalog_generation(),
        "catalog": [item.public_payload() for item in catalog],
        "preference": {
            "mode": pref.mode,
            "model_id": pref.catalog_item_id,
            "thinking_level": pref.thinking_level,
            "session_token_cap": pref.session_token_cap,
            "revision": pref.revision,
        },
        # 目标解析结果（含不可选原因 —— M08/M09 语义的服务器真值）
        "target": {
            "ok": target["ok"],
            "reason_code": target["reason_code"] or None,
            "reason_detail": target["reason_detail"] or None,
            "model_id": target["item"].item_id if target["item"] else None,
        },
        # 最近一个 turn 的真实运行回执（effective 以 get_state 回读为准）
        "last_turn": (
            {
                "turn_id": receipt.turn_id,
                "status": receipt.status,
                "mode": receipt.mode,
                "requested_model": receipt.requested_model,
                "effective_model": receipt.effective_model,
                "thinking_requested": receipt.thinking_requested,
                "thinking_effective": receipt.thinking_effective,
                "response_model": receipt.response_model,
                "catalog_generation": receipt.catalog_generation,
                "created_at": receipt.created_at.isoformat() if receipt.created_at else None,
            }
            if receipt is not None else None
        ),
        "pending_next_turn": _active_turn_pending(session_id),
        # 思考档可控性（当前端点契约 supportsReasoningEffort=False → 不可控）
        "thinking_controllable": False,
        "budget": {
            "token_cap_max": settings.SESSION_MODEL_TOKEN_CAP_MAX,
            "token_cap_default": settings.SESSION_MODEL_TOKEN_CAP_DEFAULT,
        },
    }


@router.put("/sessions/{session_id}/model", response_model=SessionModelPutResponse)
async def put_session_model(
    session_id: str,
    req: ModelPreferenceUpdate,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> SessionModelPutResponse:
    """设置/恢复 preference（CAS + owner + 目录重验证）。

    写入只持久「目录项 identity + 请求档位」—— 实际生效永远以 turn 期
    set_model→get_state 回读为准（本端点不触碰 Pi，绝不宣称已生效）。
    """
    from app.core.config import settings

    # 目录重验证：explicit 必须引用当前管理员目录内可选项（M07/M08/M12）。
    if req.mode == "explicit":
        if not req.model_id:
            raise HTTPException(status_code=400, detail="explicit preference requires model_id")
        try:
            session_catalog.validate_model_id(req.model_id)
        except session_catalog.CatalogItemIdError:
            raise HTTPException(status_code=400, detail="invalid model id")
        item = session_catalog.find_item(req.model_id)
        if item is None:
            raise HTTPException(
                status_code=404,
                detail="model is not in the administered catalog",
            )
        if not item.available:
            raise HTTPException(
                status_code=409,
                detail=f"model unavailable: {item.unavailable_reason}",
            )
    elif req.mode != "inherit":
        raise HTTPException(status_code=400, detail="mode must be inherit or explicit")

    # 预算上限钳制：只能在 admin 上限内收紧（不得抬高全局授权）。
    cap = req.session_token_cap
    if cap is not None:
        cap = int(cap)
        if cap <= 0:
            raise HTTPException(
                status_code=400,
                detail="session token cap must be a positive integer",
            )
        admin_max = int(settings.SESSION_MODEL_TOKEN_CAP_MAX or 0)
        if cap is not None and admin_max > 0 and cap > admin_max:
            raise HTTPException(
                status_code=409,
                detail=f"session token cap exceeds the admin limit ({admin_max})",
            )
        if cap is not None and admin_max <= 0:
            raise HTTPException(
                status_code=409,
                detail="session token caps are not enabled by the administrator",
            )

    thinking = req.thinking_level
    if thinking is not None:
        from app.services.chat.model_runtime.session_model_prefs import THINKING_LEVELS

        if thinking not in THINKING_LEVELS:
            raise HTTPException(status_code=400, detail="invalid thinking level")
        # review-P3 修复：当前端点契约（compat.supportsReasoningEffort=false）
        # 不支持档位控制 —— 存储「请求档位」只会让消费者误以为会生效。明确
        # 拒绝，待端点确证支持后再放开（M14）。
        raise HTTPException(
            status_code=409,
            detail=(
                "thinking level control is not supported by the current "
                "endpoint contract; reasoning output may occur but a specific "
                "level cannot be requested"
            ),
        )

    try:
        pref = await set_pref(
            db,
            session_id,
            mode=req.mode,
            catalog_item_id=req.model_id if req.mode == "explicit" else None,
            thinking_level=thinking if req.mode == "explicit" else None,
            session_token_cap=cap,
            expected_revision=req.expected_revision,
        )
    except RevisionConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "REVISION_CONFLICT",
                "message": "preference was updated concurrently; refresh and retry",
                "current_revision": (await get_pref(db, session_id)).revision,
            },
        ) from exc

    return {
        "session_id": session_id,
        "preference": {
            "mode": pref.mode,
            "model_id": pref.catalog_item_id,
            "thinking_level": pref.thinking_level,
            "session_token_cap": pref.session_token_cap,
            "revision": pref.revision,
        },
        # 本端点不应用 Pi —— 生效发生在下一 turn 边界（active turn 不打断，
        # 其结束即应用点）
        "effective_when": (
            "active_turn_end" if _active_turn_pending(session_id) else "next_turn"
        ),
        "pending_next_turn": _active_turn_pending(session_id),
        "thinking_controllable": False,
    }


@router.get("/sessions/{session_id}/usage", response_model=SessionUsageResponse)
async def get_session_usage(
    session_id: str,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> SessionUsageResponse:
    """会话用量：累计 + 最近 turn + coverage/completeness（诚实分层）。"""
    return await session_usage_summary(db, session_id)


#: vendor session_stats 对账 RPC 的有界预算（诊断路径；超时 → 如实降级披露）。
_RUNTIME_VENDOR_STATS_TIMEOUT_S = 3.0

#: vendor session_stats 白名单（R1-P1-1/P2-2：路径与内部会话 id 不出 API 面）。
_VENDOR_STATS_FIELDS = (
    "userMessages", "assistantMessages", "toolCalls", "toolResults",
    "totalMessages", "tokens", "cost", "contextUsage",
)

#: 健康快照投影的白名单字段（有界，无内容存储语义）。
_HEALTH_SNAPSHOT_FIELDS = (
    "available", "cooldown_remaining_s", "consecutive_failures",
    "last_failure_kind", "rate_limited_recently", "capability_mismatch",
    "last_latency_bucket", "total_success", "total_failure",
)


#: ADR-0337 WP4：import bundle 体积上限（2 MiB；checkpoint 构造纪律下
#: 合法包 ≪ 此界——超限是畸形请求，413 拒绝而非静默截断）。
_MAX_IMPORT_BUNDLE_BYTES = 2 * 1024 * 1024


@router.get(
    "/sessions/{session_id}/export",
    response_model=PortableSessionExportResponse,
)
async def export_session_endpoint(
    session_id: str,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> PortableSessionExportResponse:
    """会话导出（ADR-0337 WP4）：portable bundle（checkpoint + 用量摘要 +
    决策摘要；脱敏 token / 内网地址 / 用户标识）。守卫沿用会话归属。"""
    from app.services.chat.portable_session import export_session

    bundle = await export_session(session_id, db=db)
    return PortableSessionExportResponse(**bundle)


@router.post(
    "/sessions/import",
    response_model=PortableSessionImportResponse,
)
async def import_session_endpoint(
    request: PortableSessionImportRequest,
    db: AsyncSession = Depends(get_async_db),
    # 守卫回归修复（12-12 P1 WP1）：导入是 mutating 面，必须经
    # get_current_user（匿名不可写）；导入后的会话 owner = 调用者。
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> PortableSessionImportResponse:
    """会话导入（ADR-0337 WP4）：校验（format/version/schema）→ 冲突策略
    （skip/rename/overwrite）→ checkpoint 写入 + 新会话归属当前 caller。
    体积超限 413；校验失败 typed 422；overwrite 越权 404（存在性不泄漏）。
    匿名在依赖层 401（服务层 owner_token 纪律保留给内部调用面）。"""
    import json as _json

    from fastapi import HTTPException, status

    from app.services.chat.portable_session import import_session

    try:
        raw_len = len(_json.dumps(request.bundle, ensure_ascii=False,
                                  default=str).encode("utf-8"))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="bundle is not JSON-serializable",
        )
    if raw_len > _MAX_IMPORT_BUNDLE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"bundle exceeds {_MAX_IMPORT_BUNDLE_BYTES} bytes",
        )
    user_id = user.get("user_id") if isinstance(user, dict) else None
    try:
        result = await import_session(
            request.bundle,
            conflict_policy=request.conflict_policy,
            user_id=user_id,
            owner_token=owner_token,
            db=db,
        )
    except ValueError as exc:
        # 校验失败（format/version/schema/策略）vs 越权覆写分型：
        # ownership 词 → 404（与既有守卫同方向），其余 → 422。
        if "not owned" in str(exc):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Session not found",
            )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc)[:200],
        )
    return PortableSessionImportResponse(**result)


#: ADR-0342 WP3：会话分叉 —— 检查点继承 absent 时的 typed 语义透传给
#: 服务层（本端点只做守卫 + 状态码映射，不复制服务逻辑）。
_FORK_REFUSAL_STATUS = {
    "turn_not_found": 404,        # 存在性不泄漏（与 owner 守卫同方向）
    "fork_family_mismatch": 422,  # 结构化原因（workflow compare 同款）
}


@router.post("/sessions/{session_id}/fork", response_model=SessionForkResponse)
async def fork_session_endpoint(
    session_id: str,
    req: SessionForkRequest,
    _conv: Conversation = Depends(require_owned_session),
    # mutating 面（检查点/元数据/Conversation 行写入）：强制登录（import
    # 端点同款守卫纪律 —— 匿名在依赖层 401）。
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> SessionForkResponse:
    """会话分叉（ADR-0342 WP3）：从某一 turn 创建新会话并继承该时刻的
    续作检查点（revalidate：unchanged → resumed / 漂移 → requires_replan
    披露 / 缺席 → absent 如实空位）；用量起点清零（成本不继承，分叉时刻
    source 用量仅作披露）；决策日志记分叉点与来源会话；同 (source, turn)
    重复分叉幂等返回既有分叉。分叉后的两个会话独立演进。"""
    from app.services.chat.session_fork import (
        FORK_REFUSAL_TURN_NOT_FOUND,
        SessionForkRefused,
        fork_session_from_turn,
    )

    try:
        result = await fork_session_from_turn(
            db,
            source_session_id=session_id,
            turn_id=req.turn_id,
            user_id=user.get("user_id") if isinstance(user, dict) else None,
            owner_token=owner_token,
        )
    except SessionForkRefused as exc:
        status_code = _FORK_REFUSAL_STATUS.get(
            exc.code, 422 if exc.code != FORK_REFUSAL_TURN_NOT_FOUND else 404)
        raise HTTPException(
            status_code=status_code,
            detail={"code": exc.code, "message": str(exc)[:200]},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "fork_invalid", "message": str(exc)[:200]},
        ) from exc
    except (LockContentionError, LockDegradedError, LockLostError) as exc:
        # F335：分叉在 source 的 mutation_session_lock 内判重/建行/落索引；
        # 锁争用/丢失不降级为无锁执行（否则幂等失效）—— 503 让调用方重试，
        # 重试经幂等判重返回既有分叉。
        raise HTTPException(status_code=503, detail=f"Session busy: {exc}")
    return SessionForkResponse(**result)


@router.get(
    "/sessions/{session_id}/fork-compare",
    response_model=SessionForkCompareResponse,
)
async def fork_compare_endpoint(
    session_id: str,
    other: str = Query(default="", max_length=255),
    _conv: Conversation = Depends(require_owned_session),
    _user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> SessionForkCompareResponse:
    """分叉对比（ADR-0342 WP4，只读）：同族会话的决策日志（分叉后新增
    条目）、用量与成本（含 cost delta）、检查点状态。``other`` 归属校验
    走生产谓词（verify_session_owner）：越权/缺席统一 404（存在性不泄漏）；
    族判定失败 → 422 结构化原因（workflow compare 的 RUN_WORKFLOW_MISMATCH
    同款）。"""
    from app.services.auth_history_bridge import verify_session_owner
    from app.services.chat.session_fork import (
        SessionForkRefused,
        compare_fork_sessions,
    )

    if not other:
        raise HTTPException(
            status_code=422,
            detail={"code": "other_context_missing",
                    "message": "provide ?other= of the same fork family"},
        )
    await verify_session_owner(
        db=db, session_id=other,
        user_id=(_user.get("user_id") if isinstance(_user, dict) else None),
        owner_token=owner_token,
    )
    try:
        result = await compare_fork_sessions(
            db, session_id=session_id, other_session_id=other)
    except SessionForkRefused as exc:
        raise HTTPException(
            status_code=_FORK_REFUSAL_STATUS.get(exc.code, 422),
            detail={"code": exc.code, "message": str(exc)[:200]},
        ) from exc
    return SessionForkCompareResponse(**result)


@router.post(
    "/sessions/{session_id}/fork-merge",
    response_model=SessionForkMergeResponse,
)
async def fork_merge_endpoint(
    session_id: str,
    req: SessionForkMergeRequest,
    _conv: Conversation = Depends(require_owned_session),
    # mutating 面（决策日志/用量台账/产物账本写入）：强制登录（fork 端点
    # 同款守卫纪律 —— 匿名在依赖层 401）。
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> SessionForkMergeResponse:
    """分叉族合并（ADR-0347 WP5）：把一个或多个同族分叉会话在分叉点之后
    产生的决策日志条目、用量与成本、登记的产物血缘合并回本会话。冲突
    策略：决策日志按时间追加并标注来源（``tool_args.fork_merge``）；产物
    以来源登记为准重建血缘边；续作检查点**不合并**（本会话保持自己的
    检查点，对来源检查点只给 revalidate 披露）。幂等：同一来源重复合并
    不重复计入。typed 拒绝：来源不存在/非本人 → 404（存在性不泄漏）；
    非同族（来源非分叉或族根不等）/ 来源=自身 → 422。"""
    from app.services.chat.session_fork import (
        SessionForkRefused,
        merge_fork_sessions,
    )

    try:
        result = await merge_fork_sessions(
            db,
            session_id=session_id,
            source_session_ids=list(req.source_session_ids),
            user_id=user.get("user_id") if isinstance(user, dict) else None,
            owner_token=owner_token,
        )
    except SessionForkRefused as exc:
        raise HTTPException(
            status_code=_FORK_REFUSAL_STATUS.get(exc.code, 422),
            detail={"code": exc.code, "message": str(exc)[:200]},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "fork_merge_invalid", "message": str(exc)[:200]},
        ) from exc
    return SessionForkMergeResponse(**result)


@router.get(
    "/sessions/{session_id}/runtime",
    response_model=SessionRuntimeResponse,
)
async def get_session_runtime(
    session_id: str,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
    revalidate: bool = False,
    restore: bool = False,
    source: str = Query(default="", max_length=255),
    _user: dict = Depends(get_current_user_optional),
    owner_token: Optional[str] = Depends(get_owner_token),
) -> SessionRuntimeResponse:
    """运行质量聚合投影（WP4，只读）：既有权威的有界投影，非第二事实源。

    - turns：账本最近 turn（含 WP3 attempt 链列）；
    - provider_health：进程内路由健康表快照的白名单投影（进程级运营元数据，
      无用户内容；UI/API 双入口共用）；
    - vendor_session_stats：vendor 视角 usage 汇总对账块 —— RPC 不可达时
      ``{"available": false, "reason": ...}`` 如实降级（不伪造空值）；
    - vendor_diagnostics：vendor stderr 诊断的 typed 投影（进程级配置诊断，
      与 provider_health 同类；原始 stderr 行不出进程）—— 桥缺席/环不可读
      时同样 ``available=false + reason``。

    ADR-0337 WP3：``?restore=1&source=<session_id>`` —— fork/tree 恢复的
    HTTP 产品入口：source 经生产授权谓词（``verify_session_owner``，与
    ``require_owned_session`` 同源）校验归属（越权/缺席统一 404，不泄漏
    存在性），恢复结果为 ``continuation.restore`` **加性键**（typed 四态
    ``resumed / requires_replan / absent / blocked``；恢复只读——不写
    target 检查点，alias 不继承）。``source`` 缺席 → ``restore=blocked +
    source_context_missing``（typed 披露，不伪造恢复）。
    """
    summary = await session_usage_summary(db, session_id)

    health_view: dict = {}
    try:
        from app.services.chat.model_runtime.health import get_llm_provider_health

        for key, state in get_llm_provider_health().snapshot().items():
            health_view[key] = {f: state.get(f) for f in _HEALTH_SNAPSHOT_FIELDS}
    except Exception:  # noqa: BLE001 — 投影绝不阻断
        logger.debug("[session-runtime] health snapshot unavailable", exc_info=True)

    vendor_stats: dict = {"available": False, "reason": "bridge_unavailable"}
    bridge = None
    try:
        from app.agent_pi_bridge import get_pi_bridge

        bridge = await get_pi_bridge(session_id=session_id)
        # R1-P1-1：RPC 无 session 参数，vendor stats 是 **worker 当前绑定的
        # vendor 会话** 统计。共享 worker 上请求他人会话/有活动 turn 时必须
        # 拒答（available=false），绝不把别的 owner 会话的用量当对账块返回。
        bound = getattr(bridge, "_bound_gis_session_id", None)
        active = getattr(bridge, "_active_turn_sid", None)
        if bound != session_id:
            vendor_stats = {"available": False, "reason": "session_not_bound"}
        elif active not in (None, session_id):
            vendor_stats = {"available": False, "reason": "worker_busy"}
        else:
            state = await asyncio.wait_for(
                bridge.rpc.request("get_session_stats", {}),
                timeout=_RUNTIME_VENDOR_STATS_TIMEOUT_S,
            )
            if isinstance(state, dict):
                # R1-P2-2：白名单投影 —— sessionFile（服务器绝对路径）与
                # vendor sessionId 不出 API 面。
                vendor_stats = {
                    "available": True,
                    "stats": {
                        k: state[k] for k in _VENDOR_STATS_FIELDS
                        if isinstance(state.get(k), (int, float, str, dict))
                    },
                }
            else:
                vendor_stats = {"available": False, "reason": "unreadable_payload"}
    except Exception as exc:  # noqa: BLE001 — 诚实降级（超时/桥缺席/RPC 失败）
        vendor_stats = {"available": False, "reason": type(exc).__name__[:40]}

    # WP3（GOAL-20261128-01）/ R1-P1-1：vendor stderr 诊断的 **typed** 投影。
    # stderr 环是 worker 进程级累计状态（池默认 1，所有会话共用；含他会话 turn
    # 的 provider 观测行与扩展文本）—— 原始行**不出进程**，API 只拿
    # typed_projection() 的封闭词表结果（配置诊断块 + 计数；行在入环时已经
    # redact_paths + sanitize_error_msg，出投影前再过 URL/秘密形态净化）。
    # 投影内容是进程级配置诊断，与同一响应里的 provider_health 同属「进程级
    # 运营元数据、无用户内容」一类，故不设会话绑定门控（门控只针对会话专属
    # 数据，见上 vendor_session_stats）—— models.json 配置错误对所有会话同样
    # 生效，把它藏在"当前是否绑定 worker"之后只会让受影响用户看不到根因。
    # 桥缺席/环不可读 → 如实 available=false，不伪造空集冒充「无诊断」。
    vendor_diagnostics: dict = {"available": False, "reason": "bridge_unavailable"}
    if bridge is not None:
        try:
            vendor_diagnostics = {
                "available": True,
                **bridge.rpc.stderr_diagnostics.typed_projection(),
            }
        except Exception:  # noqa: BLE001 — 诊断投影绝不阻断聚合视图
            vendor_diagnostics = {"available": False, "reason": "diagnostics_unavailable"}
            logger.debug("[session-runtime] vendor diagnostics unavailable", exc_info=True)

    # GOAL-20261130-01 WP5：能力代际状态（用户级有界投影 —— 只两个闭词表状
    # 态词，无指纹/worker 计数；见 pi_capability_epoch.session_epoch_summary）。
    # 桥缺席 → 如实 available=false（不伪造 up_to_date）。
    capability_epoch: dict = {"available": False, "reason": "bridge_unavailable"}
    if bridge is not None:
        try:
            from app.services.chat.pi_capability_epoch import session_epoch_summary

            capability_epoch = {"available": True, **session_epoch_summary(bridge)}
        except Exception:  # noqa: BLE001 — 观测面绝不阻断运行时聚合视图
            capability_epoch = {"available": False, "reason": "epoch_unavailable"}
            logger.debug("[session-runtime] epoch projection unavailable", exc_info=True)

    continuation = await _continuation_view(
        session_id, vendor_stats=vendor_stats, revalidate=revalidate,
    )
    # ADR-0337 WP3：restore 结果为 continuation 加性键（Dict 零漂移）。
    if restore:
        continuation["restore"] = await _restore_view(
            db, session_id, source,
            user_id=(_user.get("user_id") if isinstance(_user, dict) else None),
            owner_token=owner_token,
        )
    # ADR-0329（goal P5 WP2/WP3）：用量闭环可见面 —— continuation 新增加性
    # 字段 usage_summary（合流后的会话用量：宿主 turn + 宿主带外 + Pi 台账；
    # 披露块分列）。continuation 为 Dict[str, Any] —— OpenAPI/字段契约快照
    # 零漂移（ADR-0326 last_usage 同款加性方式）。
    continuation["usage_summary"] = {
        "totals": summary.get("totals", {}),
        "cost_total_micro_usd": summary.get("cost_total_micro_usd"),
        "cost_source": summary.get("cost_source"),
        "out_of_band": summary.get("out_of_band", {}),
        "pi_side": summary.get("pi_side", {}),
    }
    # ADR-0349 WP5：回合收口事实（自动取景是否执行 / 收尾窗口豁免是否使用 /
    # 表达修复是否触发）—— 只读投影，continuation 加性键零 schema 漂移。
    try:
        from app.services.chat.pi_turn_closing import turn_closing_facts

        continuation["turn_closing"] = await turn_closing_facts(session_id)
    except Exception:  # noqa: BLE001 — 观测面绝不阻断运行时聚合视图
        logger.debug("[session-runtime] turn closing facts unavailable", exc_info=True)

    return SessionRuntimeResponse(
        session_id=session_id,
        turns=summary.get("recent_turns", []),
        totals=summary.get("totals", {}),
        budget=summary.get("budget", {}),
        provider_health=health_view,
        vendor_session_stats=vendor_stats,
        vendor_diagnostics=vendor_diagnostics,
        capability_epoch=capability_epoch,
        continuation=continuation,
    )


@router.get(
    "/sessions/{session_id}/pi-observability",
    response_model=PiObservabilityResponse,
)
async def get_session_pi_observability(
    session_id: str,
    _conv: Conversation = Depends(require_owned_session),
    db: AsyncSession = Depends(get_async_db),
) -> PiObservabilityResponse:
    """Pi 运行时可观测聚合（ADR-0339 WP1，只读）：provider 健康表、strict
    回落计数、provider 切换披露、用量与 cache 命中率、续作检查点状态。

    全部块为既有权威的有界投影（与 runtime/usage 端点同源，非第二事实源）；
    只读——零写入。进程级块（provider_health / strict_fallback /
    provider_switch 全局计数）是运营元数据，无用户内容；会话专属块
    （usage_summary / provider_switch 会话事件 / continuation_checkpoint）
    已由 ``require_owned_session`` owner 门控。
    """
    # 1) provider 健康表（进程级，白名单投影与 runtime 端点同一字段集）。
    health_view: dict = {}
    try:
        from app.services.chat.model_runtime.health import get_llm_provider_health

        for key, state in get_llm_provider_health().snapshot().items():
            health_view[key] = {f: state.get(f) for f in _HEALTH_SNAPSHOT_FIELDS}
    except Exception:  # noqa: BLE001 — 投影绝不阻断
        logger.debug("[pi-observability] health snapshot unavailable", exc_info=True)

    # 2) strict 回落计数（strict_compat 进程台账 + 信号统计，不产假值）。
    strict_fallback: dict = {"available": False, "reason": "ledger_unavailable"}
    try:
        from app.services.chat.model_runtime.strict_compat import (
            fallback_signal_stats,
            strict_fallbacks_observed,
        )

        strict_fallback = {
            "available": True,
            "fallbacks_observed": strict_fallbacks_observed(),
            "signal": fallback_signal_stats(),
        }
    except Exception as exc:  # noqa: BLE001 — typed 降级
        strict_fallback = {"available": False, "reason": type(exc).__name__[:40]}
        logger.debug("[pi-observability] strict fallback stats unavailable",
                     exc_info=True)

    # 3) provider 切换披露（ADR-0339 WP2）：会话过滤事件 + 全局计数。
    provider_switch: dict = {"available": False, "reason": "stats_unavailable"}
    try:
        from app.services.chat.model_runtime.routing import provider_switch_stats

        stats = provider_switch_stats()
        # 严格会话过滤（review P1-2）：session_events 只含**本会话归属**的
        # 事件；无归属事件（session_id=""，如 failback 进程级事件）不进任何
        # 会话的明细 —— 只计入全局 total（运营面如实分列）。
        recent = [e for e in stats.get("recent", [])
                  if isinstance(e, dict)
                  and e.get("session_id") == session_id]
        provider_switch = {
            "available": True,
            "session_count": len(recent),
            "session_events": recent[:16],
            "total": stats.get("total", 0),
            # ADR-0342 WP1：归属三桶 + 归属率（加性键；分母 0 → None 不写
            # 假值；unattributed_by_design=failback 进程级事实，单列不进分母）。
            "attributed": stats.get("attributed", 0),
            "unattributed": stats.get("unattributed", 0),
            "unattributed_by_design": stats.get("unattributed_by_design", 0),
            "attributed_ratio": stats.get("attributed_ratio"),
        }
    except Exception as exc:  # noqa: BLE001 — typed 降级
        provider_switch = {"available": False, "reason": type(exc).__name__[:40]}
        logger.debug("[pi-observability] provider switch stats unavailable",
                     exc_info=True)

    # 4) 用量与 cache 命中率（WP3：cache_hit_rate 加性视图随 summary 走）。
    usage_block: dict = {"available": False, "reason": "summary_unavailable"}
    cache_hit_rate: dict = {"state": "unknown", "rate": None}
    try:
        summary = await session_usage_summary(db, session_id)
    except Exception:  # noqa: BLE001 — 诚实降级（不伪造空值）
        logger.debug("[pi-observability] usage summary unavailable", exc_info=True)
    else:
        usage_block = {
            "available": True,
            "totals": summary.get("totals", {}),
            "cost_total_micro_usd": summary.get("cost_total_micro_usd"),
            "cost_source": summary.get("cost_source"),
            "turns_recorded": summary.get("turns_recorded"),
            "turns_incomplete": summary.get("turns_incomplete"),
            "budget": summary.get("budget", {}),
        }
        cache_view = summary.get("cache_hit_rate")
        if isinstance(cache_view, dict):
            cache_hit_rate = cache_view

    # 5) 续作检查点四态（absent/blocked/ok；只读零副作用）。
    checkpoint_view: dict = {"available": False, "status": "absent"}
    try:
        from app.services.chat.continuation_checkpoint import inspect_continuation

        inspection = await inspect_continuation(session_id)
        checkpoint_view = {
            "available": inspection.get("status") == "ok",
            **inspection,
        }
    except Exception as exc:  # noqa: BLE001 — typed 降级
        checkpoint_view = {
            "available": False, "status": "blocked",
            "reason_code": type(exc).__name__[:40],
        }
        logger.debug("[pi-observability] continuation inspect unavailable",
                     exc_info=True)

    # 6) 工具面预算（ADR-0347 WP3，只读）：两道 schema 预算的占用/余量/
    #    被挤出名单（单一测量源 pi_surface_budget_report）。观测查询 =
    #    canonical 单域代表（structural gate 同源）—— 治理面是**代码树
    #    事实**而非会话事实，故不做会话过滤；registry 缺席（桥未注入）
    #    → available=false typed 降级（不产假值）。
    tool_budget: dict = {"available": False, "reason": "registry_unavailable"}
    import asyncio

    try:
        from app.agent_pi_bridge import get_tool_registry
        from app.services.chat.pi_surface_budget_report import (
            CANONICAL_QUERY,
            dynamic_surface_budget_report,
            tier2_budget_report,
        )
        from app.services.tool_catalog import ToolCatalog

        registry = get_tool_registry()
        budget_catalog = ToolCatalog(registry)
        # 测量经 to_thread（spy 替换 + registry 遍历是同步重活，绝不阻塞
        # 事件循环；模块级测量锁对并发探测 typed measurement_busy）。
        t2 = await asyncio.to_thread(
            tier2_budget_report, budget_catalog, CANONICAL_QUERY,
            session_id="pi-observability", turn_id="t-obs-budget")
        dyn = await asyncio.to_thread(
            dynamic_surface_budget_report, CANONICAL_QUERY,
            session_id="pi-observability",
            turn_id="t-obs-budget", registry=registry)
        if t2.get("available") and dyn.get("available"):
            tool_budget = {
                "available": True,
                "canonical_query": CANONICAL_QUERY,
                "tier2": {
                    k: t2[k] for k in (
                        "budget_chars", "used_chars", "headroom_chars",
                        "packed_count", "evicted_count",
                    )
                },
                "tier2_evicted": list(t2["evicted"])[:12],
                "dynamic": {
                    k: dyn[k] for k in (
                        "budget_chars", "used_chars", "headroom_chars",
                        "active_count", "dropped_count",
                    )
                },
                "dynamic_dropped": list(dyn["dropped"])[:12],
            }
        else:
            tool_budget = {"available": False,
                           "reason": "measurement_unavailable"}
    except Exception as exc:  # noqa: BLE001 — 观测面绝不阻断运行时聚合视图
        tool_budget = {"available": False, "reason": type(exc).__name__[:40]}
        logger.debug("[pi-observability] tool budget unavailable",
                     exc_info=True)

    # 7) 决策辅助触发观测（ADR-0366 组 C，只读）：会话过滤最近观测 + 进程
    #    合计/延迟分位；触发原因码直出（决策触发原因可观测）。
    decision_assist: dict = {"available": False, "reason": "observations_unavailable"}
    try:
        from app.services.chat.pi_decision_observations import (
            decision_observation_stats,
            recent_decision_observations,
        )

        stats = decision_observation_stats()
        recent = recent_decision_observations(session_id, limit=12)
        decision_assist = {
            "available": stats.get("total", 0) > 0 or bool(recent),
            "totals": stats,
            "session_recent": recent,
            "session_observations": len(recent),
            "session_tokens_total": sum(
                o.get("usage_total_tokens", 0) for o in recent),
            # 成本锚点：usage_summary 块的 cost_total_micro_usd 已含决策
            # 带外调用（caller=decision_assist）——此处不重复计价，只引用。
            "cost_note": "cost_total_micro_usd 见 usage_summary（含 decision_assist 带外入账）",
        }
    except Exception as exc:  # noqa: BLE001 — typed 降级
        decision_assist = {"available": False, "reason": type(exc).__name__[:40]}
        logger.debug("[pi-observability] decision assist stats unavailable",
                     exc_info=True)

    # 8) 直呼面观测（ADR-0366 组 C，只读）：deferred 长尾直呼的宿主可见
    #    代理/拒绝/直调计数。vendor 侧 directCallError 回答（types.ts 钩子）
    #    在 vendor 进程内完成、不经宿主遥测 —— note 字段如实标注口径，
    #    绝不把宿主计数伪装成 vendor directCallError 事件数。
    direct_call_surface: dict = {"available": False, "reason": "metrics_unavailable"}
    try:
        from app.services.chat.pi_surface_metrics import (
            catalog_heal_stats as _heal_stats,  # noqa: F401 — 引用面统一
        )
        from app.services.chat import pi_surface_metrics as surface_metrics

        counters = dict(getattr(surface_metrics, "_counters", {}) or {})
        direct_call_surface = {
            "available": True,
            "counters": {
                k: counters.get(k, 0)
                for k in ("proxy_wrapped", "direct_surface", "invalid_tool_name",
                          "composition_rejected", "duplicate_tool_end_dropped")
            },
            "note": (
                "vendor directCallError 应答发生在 vendor 进程内（ToolDefinition."
                "directCallError 钩子，ADR-0362 C37 消费面），不经宿主遥测；"
                "本块为宿主可见的代理包装/拒绝/直调计数"
            ),
        }
    except Exception as exc:  # noqa: BLE001 — typed 降级
        direct_call_surface = {"available": False, "reason": type(exc).__name__[:40]}
        logger.debug("[pi-observability] direct call surface unavailable",
                     exc_info=True)

    # 9) catalog 自愈观测（ADR-0366 组 B，只读）：进程计数/最近样本 + 会话
    #    过滤的持久化审计事件（迁移 0134 表；表缺席 → 诚实降级）。
    catalog_selfheal: dict = {"available": False, "reason": "stats_unavailable"}
    try:
        from app.services.chat.pi_runtime_audit import (
            recent_pi_runtime_audit_events,
        )
        from app.services.chat.pi_surface_metrics import catalog_heal_stats

        heal = catalog_heal_stats()
        audit_rows = await recent_pi_runtime_audit_events(session_id, limit=8)
        catalog_selfheal = {
            "available": True,
            "counters": heal.get("counters", {}),
            "recent": heal.get("recent", [])[:8],
            "session_audit_events": audit_rows,
            "audit_available": bool(audit_rows) or bool(heal.get("counters")),
        }
    except Exception as exc:  # noqa: BLE001 — typed 降级
        catalog_selfheal = {"available": False, "reason": type(exc).__name__[:40]}
        logger.debug("[pi-observability] catalog selfheal stats unavailable",
                     exc_info=True)

    return PiObservabilityResponse(
        session_id=session_id,
        provider_health=health_view,
        strict_fallback=strict_fallback,
        provider_switch=provider_switch,
        usage_summary=usage_block,
        cache_hit_rate=cache_hit_rate,
        continuation_checkpoint=checkpoint_view,
        tool_budget=tool_budget,
        decision_assist=decision_assist,
        direct_call_surface=direct_call_surface,
        catalog_selfheal=catalog_selfheal,
    )


async def _restore_view(
    db: AsyncSession,
    session_id: str,
    source: str,
    *,
    user_id: Optional[str],
    owner_token: Optional[str],
) -> dict:
    """ADR-0337 WP3：``?restore=1`` 的恢复投影（只读 typed 四态披露）。

    - source 缺席 → ``blocked + source_context_missing``（不伪造恢复）；
    - source 归属校验走生产谓词 ``verify_session_owner``（与路径会话的
      ``require_owned_session`` 同源）：越权/缺席统一 404（存在性不泄露）；
    - 恢复本体 = ``restore_continuation(target, source)``（服务层只读——
      load + revalidate，不写 target 检查点、alias 不继承）。
    """
    if not source:
        return {
            "restore": "blocked",
            "reason_code": "source_context_missing",
            "restore_vocabulary": ["resumed", "requires_replan", "absent", "blocked"],
            "hint": "provide source query param of the same-owner source session",
        }
    await verify_session_owner(
        db=db, session_id=source, user_id=user_id, owner_token=owner_token,
    )
    from app.services.chat.continuation_checkpoint import restore_continuation

    result = await restore_continuation(session_id, source)
    result.setdefault(
        "restore_vocabulary", ["resumed", "requires_replan", "absent", "blocked"],
    )
    return result


async def _continuation_view(
    session_id: str, *, vendor_stats: dict, revalidate: bool = False,
) -> dict:
    """GOAL-20261129-01 WP3：续作位置 + token 可见性（只读加性投影）。

    - continuation 检查点四态位置（owner-scoped；缺席/不可用 typed 如实）；
    - token_visibility：estimated（``plan_budget`` 确定性规划，窗口未知 →
      保守 8k + window_unknown，绝不编造厂商规格）分列 actual（vendor
      ``contextUsage`` 对账块指针——本响应 vendor_session_stats 已含）。
    """
    view: dict = {"available": False}
    inspection_status = "unavailable"
    try:

        inspection = await _continuation_inspection(session_id)
        inspection_status = str(inspection.get("status") or "absent")
        if inspection.get("status") == "ok":
            view.update({
                "available": True,
                "checkpoint_id": inspection.get("checkpoint_id") or "",
                "fingerprint": inspection.get("fingerprint") or "",
                "sequence": inspection.get("sequence"),
                # ADR-0342 WP3：检查点定位的 turn（分叉动作事实源；加性键）。
                "turn_id": inspection.get("turn_id") or "",
                "compaction": inspection.get("compaction") or {},
                "task_position": inspection.get("task_position") or {},
                "next_step_candidates": inspection.get("next_step_candidates") or [],
            })
            # ADR-0326（goal P5 WP3）：最近一次带外用量（加性字段；闭合词表
            # 事实块来自检查点 usage 块）。缺席时按能力态区分
            # usage_recorder_unavailable（vendor < v1.8.0）与 no_usage_observed。
            usage_block = inspection.get("usage")
            if isinstance(usage_block, dict) and usage_block:
                view["last_usage"] = {"available": True, **usage_block}
            if revalidate:
                # GOAL-20261129-01 WP5：``?revalidate=1`` → 附 WP4 全量
                # 再验证 verdicts + typed 计划（同一只读投影；计划不是
                # 执行——写操作仍走 dispatch 既有 CAS/权限/幂等链）。
                from app.services.chat.continuation_checkpoint import (
                    revalidate_continuation,
                )

                reval = await revalidate_continuation(session_id)
                if reval.get("status") == "ok":
                    view["revalidation"] = {
                        "map_verdict": reval.get("map_verdict"),
                        "map_verdict_reason": reval.get("map_verdict_reason") or "",
                        "ref_verdicts": reval.get("ref_verdicts") or {},
                        "job_verdicts": reval.get("job_verdicts") or [],
                        "user_lock_verdict": reval.get("user_lock_verdict") or {},
                    }
                    view["plan"] = reval.get("plan") or {}
        else:
            view["reason"] = str(inspection.get("status") or "absent")
    except Exception as exc:  # noqa: BLE001 — 投影绝不阻断聚合视图
        view = {"available": False, "reason": type(exc).__name__[:40]}
        logger.debug("[session-runtime] continuation view unavailable", exc_info=True)

    # token 可见性（estimated vs actual 分列）。
    estimated: dict = {}
    window_unknown = True
    try:
        from app.core.config import settings
        from app.services.chat.context_budget import plan_budget

        window = getattr(settings, "LLM_CONTEXT_WINDOW", None)
        max_output = int(getattr(settings, "LLM_MAX_TOKENS", 0) or 0)
        plan = plan_budget(window, max_output)
        window_unknown = not plan.window_known
        estimated = {
            "context_window": plan.context_window,
            "reserved_output": plan.reserved_output,
            "usable": plan.usable,
            "category_budgets": dict(plan.category_budgets),
        }
    except Exception:  # noqa: BLE001
        logger.debug("[session-runtime] token plan unavailable", exc_info=True)

    stats = vendor_stats.get("stats") if isinstance(vendor_stats, dict) else None
    context_usage = stats.get("contextUsage") if isinstance(stats, dict) else None
    view["token_visibility"] = {
        "window_unknown": window_unknown,
        "estimated": estimated,
        "actual": {
            "available": isinstance(vendor_stats, dict)
            and vendor_stats.get("available") is True
            and isinstance(context_usage, dict),
            "contextUsage": context_usage if isinstance(context_usage, dict) else None,
        },
    }

    # ADR-0326：last_usage 在所有路径都有诚实出口 —— 检查点缺席/不可用时
    # 回落进程内台账快照（worker 内存事实），再缺席按能力态给闭词表 reason。
    if "last_usage" not in view:
        try:
            from app.services.chat.pi_usage_ledger import (
                session_usage_projection,
                vendor_usage_api_state,
            )

            proj = session_usage_projection(session_id)
            ledger_last = (
                proj.get("last_usage") if isinstance(proj, dict) else None
            )
            state = vendor_usage_api_state()
            if isinstance(ledger_last, dict) and ledger_last:
                view["last_usage"] = {"available": True, **ledger_last}
            elif state == "unavailable":
                # 运行时无 appendUsage（vendor < v1.8.0）—— 无量可记是确定性事实
                view["last_usage"] = {
                    "available": False, "reason": "usage_recorder_unavailable",
                }
            elif state == "available":
                view["last_usage"] = {
                    "available": False, "reason": "no_usage_observed",
                }
            else:
                # 能力态未知（探针失败）→ 诚实给续作位置态，不猜
                view["last_usage"] = {
                    "available": False,
                    "reason": inspection_status[:40],
                }
        except Exception:  # noqa: BLE001 — 投影绝不阻断聚合视图
            view["last_usage"] = {"available": False, "reason": "ledger_unavailable"}
            logger.debug("[session-runtime] last_usage projection unavailable", exc_info=True)
    return view


async def _continuation_inspection(session_id: str) -> dict:
    from app.services.chat.continuation_checkpoint import inspect_continuation

    return await inspect_continuation(session_id)
