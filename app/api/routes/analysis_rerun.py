"""交互式分析重算端点（qa-cases-v2，compute 型参数滑块的后端半通道）。

背景：/tools/execute 直执端点是 admin-only（tier-3 RCE 类工具审计纪律，
S30）。而 compute 型交互控件（DBSCAN eps/minPts 滑块、瞭望塔高滑块等）
需要**终端用户级**的实时重算通道——拖动 → 重算 → 前端 user-mutation
写回 spec 单一真相（本端点不写 spec，职责止于此）。

安全收敛：
- 白名单仅空间/地形分析计算族（tier<=2，无写盘/无 RCE 面；tier-3 永不放行）；
- 会话归属鉴权与 admin 端点同一纪律（owner_token/user 归属 + 审计）；
- tier-3 或白名单外一律 typed 403，绝不透传任意工具名。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user, get_owner_token
from app.core.database import get_async_db

logger = logging.getLogger(__name__)

router = APIRouter()

#: 可交互重算的分析工具白名单（tier-1 计算族；评审纪律：新增成员须同档——
#: 纯计算、无网络出口、无文件写副作用、结果有界）。
RERUN_ALLOWED_TOOLS = frozenset({
    "spatial_cluster",       # DBSCAN（case12 eps/minPts 滑块）
    "concave_hull",          # 簇凹包边界（case12）
    "convex_hull",           # 凸包对照
    "viewshed_analysis",     # 视域通视（case13 塔高/观察点重算）
    "line_of_sight_analysis",  # 单线通视（scene_orchestration 同实名）
    "terrain_profile",       # 地形剖面
    "terrain_derivatives",   # 坡度坡向（case14 Horn 算子）
    "nearest_distance_to_lines",  # 点线最近邻（case04 类）
    "standard_deviational_ellipse",  # SDE（case11 σ 切换）
    "central_feature",       # 中心要素（含 mean/median center 方法族）
})


class AnalysisRerunRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    tool: str = Field(min_length=1, max_length=96)
    arguments: Dict[str, Any] = Field(default_factory=dict)
    #: 交互重算的服务端一体化写回目标层（compute 型滑块闭环）：
    #: 在场且 dispatch 成功时，以同 id 替换语义把重算产物重新 upsert
    #: 进该层的数据源（paint/layout/visible 原样保留——只换数据）。
    target_layer_id: Optional[str] = Field(default=None, max_length=256)


def _tool_param_names(registry: Any, tool: str) -> frozenset:
    """工具 schema 的契约参数名（OpenAI properties 面）。

    schema 缺席 → 空集（调用方跳过校验——无声明即无失配可断言）。
    """
    try:
        for schema in registry.get_schemas():
            fn = schema.get("function") if isinstance(schema, dict) else None
            if not isinstance(fn, dict) or fn.get("name") != tool:
                continue
            props = (fn.get("parameters") or {}).get("properties") or {}
            if isinstance(props, dict):
                return frozenset(props.keys())
            return frozenset()
    except Exception:  # noqa: BLE001 — 校验面故障不阻断重算（fail-open）
        return frozenset()
    return frozenset()


def _unknown_argument_names(
    registry: Any, tool: str, arguments: Dict[str, Any],
) -> set:
    """arguments 键 ∉ 工具 schema 参数名 → 未知键集（schema 缺席 → 空集）。"""
    valid = _tool_param_names(registry, tool)
    if not valid:
        return set()
    if not isinstance(arguments, dict):
        return set()
    return {str(k) for k in arguments.keys() if str(k) not in valid}


def _extract_geojson_payload(result: Any) -> tuple:
    """从重算工具结果提取可写回的 geojson 载荷。

    返回 ("inline", FeatureCollection) / ("ref", "ref:xxx") / (None, None)。
    白名单工具的结果形状不一（ref_offload 政策族可能被 dispatch 包装），
    按诚实级联逐形判决；皆不命中时如实 None——端点不伪造写回。
    """
    if not isinstance(result, dict):
        return (None, None)

    def _as_fc(v: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(v, dict):
            return None
        if v.get("type") == "FeatureCollection" and isinstance(v.get("features"), list):
            return v
        # 信封解包（{"geojson": <FC>} —— 上传/字段计算产物惯用形状）。
        inner = v.get("geojson")
        if isinstance(inner, dict) and inner.get("type") == "FeatureCollection":
            return inner
        return None

    for key in ("data", "geojson", "result"):
        fc = _as_fc(result.get(key))
        if fc is not None:
            return ("inline", fc)
    # ref 形态：显式 ref 字段或 data 本身是 ref 字符串。
    for key in ("ref", "result_ref", "data_ref"):
        v = result.get(key)
        if isinstance(v, str) and v.startswith("ref:"):
            return ("ref", v)
    data = result.get("data")
    if isinstance(data, str) and data.startswith("ref:"):
        return ("ref", data)
    # 内层载荷容器（data/geojson/result）的 ref 键一并判决——工具结果
    # 的 ref 落点因族而异，级联宁可宽判不可漏判（漏判=写回静默弃权）。
    for outer in ("data", "geojson", "result"):
        inner = result.get(outer)
        if isinstance(inner, dict):
            for key in ("ref", "result_ref"):
                v = inner.get(key)
                if isinstance(v, str) and v.startswith("ref:"):
                    return ("ref", v)
    return (None, None)


class AnalysisRerunResponse(BaseModel):
    ok: bool
    tool: str
    result: Any = None
    error: Optional[str] = None
    #: 服务端一体化写回回执（target_layer_id 在场时必填）：
    #: attempted/success/layer_id/error——失败如实披露，绝不静默。
    writeback: Optional[Dict[str, Any]] = None


@router.post("/analysis/rerun", response_model=AnalysisRerunResponse)
async def analysis_rerun(
    req: AnalysisRerunRequest,
    user: dict = Depends(get_current_user),
    owner_token: Optional[str] = Depends(get_owner_token),
    db: AsyncSession = Depends(get_async_db),
) -> AnalysisRerunResponse:
    """tier-1 白名单分析工具的终端用户级重算通道（滑块/参数控件专用）。

    与 admin /tools/execute 的区别：仅白名单 tier-1 计算族、无
    confirm_destructive 面、不审计为 admin 动作（仍为普通会话归属校验）。
    """
    if req.tool not in RERUN_ALLOWED_TOOLS:
        raise HTTPException(
            status_code=403,
            detail=f"工具 {req.tool} 不在交互重算白名单（仅限 tier-1 空间/地形分析族）",
        )

    from app.api.chat_tool_access import authorize_and_audit_tool_execution
    from app.services.chat.engine_instance import try_get_app_registry

    registry = try_get_app_registry()
    if registry is None:
        raise HTTPException(status_code=503, detail="工具注册表尚未就绪")
    if not registry.has(req.tool):
        raise HTTPException(status_code=404, detail=f"未知工具 {req.tool}")
    tier = registry.metadata(req.tool).get("tier", 1)
    if tier >= 3:
        raise HTTPException(
            status_code=403,
            detail=f"工具 {req.tool} tier={tier} 属破坏/RCE 档，交互重算通道永不放行",
        )
    # #qa25（C3/A5 参数名铁律）：baseArgsJson 键 × 工具 schema 参数名交叉
    # 校验——失配 typed 422 + 有效参数名清单（可操作），不再静默无渲染
    # （QA-25 case12 r6 死渲实证）。schema 缺席（无 properties 面）不校验。
    _unknown_args = _unknown_argument_names(registry, req.tool, req.arguments)
    if _unknown_args:
        _valid = _tool_param_names(registry, req.tool)
        raise HTTPException(
            status_code=422,
            detail={
                "code": "UNKNOWN_ARGUMENT_NAMES",
                "tool": req.tool,
                "unknown": sorted(_unknown_args)[:16],
                "valid_parameters": sorted(_valid)[:32],
                "message": (
                    f"参数名 {'、'.join(sorted(_unknown_args)[:4])} 不在工具"
                    f" {req.tool} 的契约参数中——重算参数必须使用工具 schema"
                    " 原名（见 valid_parameters），失配即渲染死绑定。"
                ),
            },
        )

    await authorize_and_audit_tool_execution(
        db, session_id=req.session_id, user=user, owner_token=owner_token,
        tool_name=req.tool, tier=tier, action="analysis.rerun",
    )
    await db.close()

    try:
        result = await registry.dispatch(req.tool, dict(req.arguments), session_id=req.session_id)
    except Exception as exc:  # noqa: BLE001 — 工具异常如实 typed 披露，不吞
        logger.warning("[analysis_rerun] %s failed: %s", req.tool, exc)
        return AnalysisRerunResponse(ok=False, tool=req.tool, error=str(exc)[:300])

    # registry 是 error-as-value 契约：工具失败不抛出，返回
    # std_error_response（{"success": False, "code", "error"/"message"}）。
    # 端点如实翻译该形状——前端据 ok 决定是否写回图层，绝不把失败
    # 结果当成功载荷透传。
    if isinstance(result, dict) and result.get("success") is False:
        message = str(result.get("error") or result.get("message") or "tool execution failed")
        return AnalysisRerunResponse(
            ok=False, tool=req.tool, error=message[:300], result=result,
        )

    # ── 服务端一体化写回（qa-cases-v2 writeback 设计在案）────────────
    # 滑块闭环：重算产物 → 同 id 替换目标层数据源（paint/layout 原样保留）。
    # 复用 agent 写入面（webgis_layer_upsert 内部再派）——零新 mutation
    # 机制，CAS/审计/指纹链路与 agent 挂载完全同轨。
    writeback: Optional[Dict[str, Any]] = None
    if req.target_layer_id:
        writeback = {"attempted": True, "success": False, "layer_id": req.target_layer_id}
        try:
            from app.services.mapspec_store import mapspec_store

            spec = await mapspec_store.get_mapspec(req.session_id)
            layers = (spec or {}).get("layers") or []
            current = next(
                (ly for ly in layers if isinstance(ly, dict) and ly.get("id") == req.target_layer_id),
                None,
            )
            if current is None:
                writeback["error"] = f"目标层 {req.target_layer_id} 不在当前 spec"
            else:
                kind, payload = _extract_geojson_payload(result)
                if kind is None:
                    writeback["error"] = "重算结果无可写回的 geojson 载荷（形状级联皆未命中）"
                else:
                    upsert_layer = dict(current)
                    upsert_args: Dict[str, Any] = {
                        "layer": upsert_layer,
                        "source_data": payload,
                    }
                    wb = await registry.dispatch(
                        "webgis_layer_upsert", upsert_args, session_id=req.session_id,
                    )
                    if isinstance(wb, dict) and wb.get("success"):
                        writeback["success"] = True
                        rev = (wb.get("mapspec") or {}).get("mutation_revision")
                        if rev is not None:
                            writeback["mutation_revision"] = rev
                    else:
                        msg = (wb or {}).get("message") if isinstance(wb, dict) else str(wb)
                        writeback["error"] = f"upsert 写回被拒：{str(msg)[:200]}"
        except Exception as exc:  # noqa: BLE001 — 写回异常 typed 披露，不吞
            logger.warning("[analysis_rerun] writeback failed: %s", exc)
            writeback["error"] = str(exc)[:300]
    return AnalysisRerunResponse(ok=True, tool=req.tool, result=result, writeback=writeback)
