"""Map Comparison API（GOAL-20261201-06）—— 与 Pi 工具面同一服务函数。

鉴权同 situation_views / scenario 族（``require_owned_session``）：全部路由都以
**父会话**所有权为门；候选分支会话 id 永远不由客户端提供（只收 ``candidate_id``，
分支由注册表派生并核对）。

路由面（全部有界响应；审阅用途 ≠ 发布授权）：
- GET /chat/sessions/{sid}/map-comparison/candidates/{cid}/preview   候选只读预览
- GET /chat/sessions/{sid}/map-comparison/candidates/{cid}/refs/{ref}  受约束 ref 读取

（场景同步 / 可比性 / 命名现场路由见后续增量。）
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.services.auth_history_bridge import require_owned_session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["AI对话"])

#: 路径段闭合字符集（与 contracts.ID_PATTERN 同源；路径穿越/空白直接按不存在处理）。
_PATH_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,96}$")
_DERIVED_SESSION_SEGMENT = "__wif_"


def _http(status: int, code: str, message: str = "", **extra: Any) -> HTTPException:
    detail: dict[str, Any] = {"error": code}
    if message:
        detail["message"] = message[:200]
    detail.update(extra)
    return HTTPException(status_code=status, detail=detail)


def _preview_status(code: str) -> int:
    if code in {"candidate_not_found", "ref_not_referenced", "ref_unavailable"}:
        return 404
    if code in {"candidate_ownership_invalid"}:
        return 403
    if code == "ref_id_invalid":
        return 400
    return 409


def _valid_path_id(value: str) -> bool:
    return bool(_PATH_ID.match(value or "")) and _DERIVED_SESSION_SEGMENT not in value


@router.get(
    "/sessions/{session_id}/map-comparison/candidates/{candidate_id}/preview",
    response_model=dict[str, object],
)
async def get_candidate_preview(
    session_id: str,
    candidate_id: str,
    _conv: Any = Depends(require_owned_session),
) -> dict[str, object]:
    """候选只读预览：分支当前 MapSpec + 状态/漂移/影响分级（零突变）。"""
    if not _valid_path_id(candidate_id):
        raise _http(404, "candidate_not_found", "候选不存在")
    from app.services.map_comparison.candidate_preview import (
        PreviewError,
        candidate_preview,
    )
    from app.services.scenario_harness.store import RegistryError

    try:
        return await candidate_preview(session_id, candidate_id)  # type: ignore[return-value]
    except PreviewError as exc:
        raise _http(_preview_status(exc.code), exc.code, exc.message) from exc
    except RegistryError as exc:
        raise _http(404, str(exc.code), str(exc.message)) from exc


@router.get(
    "/sessions/{session_id}/map-comparison/candidates/{candidate_id}/refs/{ref_id}",
    # GeoJSON bytes 定制 Response（sha256 ETag + 304 语义）——与上方 preview
    # 同款 docs-only 宽模型（返回 Response 时 response_model 不参与序列化，
    # 字节零风险）。
    response_model=dict[str, object],
)
async def get_candidate_ref(
    session_id: str,
    candidate_id: str,
    ref_id: str,
    request: Request,
    _conv: Any = Depends(require_owned_session),
) -> Response:
    """受约束 ref 读取：仅限被该候选当前分支 MapSpec 引用的数据。

    与 ``/layers/data/{ref_id}`` 同款预算/序列化/ETag 纪律；授权来自父会话
    所有权 + 引用关系核对（分支会话没有客户端持有的 owner token）。
    """
    if not _valid_path_id(candidate_id):
        raise _http(404, "candidate_not_found", "候选不存在")
    from app.api.routes.layer import _etag_matches, _layer_data_budget
    from app.lib.geojson_serializer import serialize_geojson
    from app.services.map_comparison.candidate_preview import (
        PreviewError,
        resolve_candidate_ref,
    )
    from app.services.scenario_harness.store import RegistryError

    try:
        data, resolution = await resolve_candidate_ref(session_id, candidate_id, ref_id)
    except PreviewError as exc:
        raise _http(_preview_status(exc.code), exc.code, exc.message) from exc
    except RegistryError as exc:
        raise _http(404, str(exc.code), str(exc.message)) from exc
    await _layer_data_budget(session_id)
    # 响应侧序列化在事件循环外（多 MB GeoJSON 同 #590 纪律）。
    body = await serialize_geojson(data, pretty=False)
    vary = {"Vary": "Accept-Encoding", "X-Content-Type-Options": "nosniff"}
    etag = '"%s"' % hashlib.sha256(body).hexdigest()[:16]
    if_none_match = request.headers.get("if-none-match") if request is not None else None
    headers = {"ETag": etag, "X-Map-Comparison-Ref-Resolution": resolution, **vary}
    if _etag_matches(if_none_match, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)
