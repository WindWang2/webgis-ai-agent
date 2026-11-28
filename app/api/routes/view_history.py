"""视图历史 REST 端点（GOAL-20261128-04 WP3/WP4）。

端点（全部 ``require_owned_session`` owner 门 —— 与 interaction-events /
situation 同族，不属主 404 不泄存在性）：

- ``GET    /chat/sessions/{sid}/view-history`` —— 有界只读投影：自动视图
  史代（≤8，新→旧）+ 命名锚点（≤12）+ 导航游标 + 淘汰/畸形/恢复落定披
  露。前端历史面板与 Pi 情境投影共用同一投影函数（非平行实现）。
- ``POST   /chat/sessions/{sid}/view-history/anchors`` —— 保存命名锚点
  （用户显式资产；容量 ≤12 typed 拒绝；只写锚点注册表，绝不触数据
  artifact）。
- ``DELETE /chat/sessions/{sid}/view-history/anchors/{anchor_id}`` ——
  删除自己的锚点。
- ``POST   /chat/sessions/{sid}/view-history/restore/preview`` —— 零突变
  预览：view=相机命令载荷；content=checkpoint 可用性 + 与当前 spec 的
  有界 diff 摘要（不可用 → typed `content_checkpoint_unavailable` + 替代）。
- ``POST   /chat/sessions/{sid}/view-history/restore`` —— view=返回相机
  命令（前端执行后以 origin=restore 上报落定；不产生 MapSpec 业务突变）
  + 写导航游标；content=必须 ``confirmed=true``（UI 显式确认后）才经既有
  ``RollbackIntent`` CAS 链回滚到该版本 checkpoint —— 服务端绝不因「自动
  执行」绕过产品运行时确认要求。

红线：解析/投影权威在 gis_situation.view_history（纯函数）；本文件只做
IO 壳与鉴权；响应面全部有界（无 payload/无全量 id 集/无 GeoJSON）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.models.db_model import Conversation
from app.services.auth_history_bridge import require_owned_session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["AI对话"])


class AnchorSaveRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=64)
    note: str = Field("", max_length=160)
    view_ref: str = Field("", max_length=80)


class RestoreRequest(BaseModel):
    view_ref: str = Field(..., min_length=1, max_length=80)
    mode: str = Field("view", description="view | content")
    confirmed: bool = Field(
        False,
        description="content 模式必须 true（UI 显式确认）；view 模式忽略",
    )


async def _view_history_readings(session_id: str) -> Dict[str, Any]:
    from app.services.gis_situation.view_history import (
        load_view_anchors,
        load_view_cursor,
        project_view_history,
    )
    from app.services.session_data import session_data_manager

    try:
        ledger = await session_data_manager.get_state_field(
            session_id, "_interaction_ir_ledger")
        ledger_events = ledger if isinstance(ledger, list) else []
    except Exception:  # noqa: BLE001 — 史面是增值披露，缺席为空
        ledger_events = []
    projection = project_view_history(ledger_events)
    corrupt: List[str] = []
    try:
        anchors = await load_view_anchors(session_id, corrupt=corrupt)
    except Exception:  # noqa: BLE001
        anchors, corrupt = {}, []
    try:
        cursor = await load_view_cursor(session_id)
    except Exception:  # noqa: BLE001
        cursor = None
    return {
        "projection": projection,
        "anchors": anchors,
        "cursor": cursor,
        "corrupt": corrupt,
    }


def _anchor_items(anchors: Dict[str, Any]) -> List[Dict[str, Any]]:
    items = []
    for a in sorted(anchors.values(), key=lambda x: x.epoch["epoch_seq"], reverse=True):
        items.append({
            "anchor_id": a.anchor_id,
            "label": a.label,
            "note": a.note,
            "epoch_seq": a.epoch["epoch_seq"],
            "origin": a.epoch["origin"],
            "camera": dict(a.epoch["camera"]),
            "bounds": a.epoch["bounds"],
            "crosses_antimeridian": a.epoch["crosses_antimeridian"],
            "map_revision": a.epoch["map_revision"],
            "camera_quality": a.epoch["camera_quality"],
            "pinned_refs": len(a.data_revisions),
            "created_at_seq": a.created_at_seq,
        })
    return items


def _epoch_items(projection: Dict[str, Any]) -> List[Dict[str, Any]]:
    items = []
    for e in projection["epochs"]:
        items.append({
            "epoch_seq": e["epoch_seq"],
            "origin": e["origin"],
            "camera": dict(e["camera"]),
            "bounds": e["bounds"],
            "crosses_antimeridian": e["crosses_antimeridian"],
            "map_revision": e["map_revision"],
            "selection_epoch_seq": e["selection_epoch_seq"],
            "camera_quality": e["camera_quality"],
        })
    return items


def _resolve_epoch(session_id: str, view_ref: str, readings: Dict[str, Any]) -> Dict[str, Any]:
    from app.services.gis_situation.view_history import resolve_view_ref

    resolution = resolve_view_ref(
        readings["projection"]["epochs"], view_ref,
        cursor=readings["cursor"], anchors=readings["anchors"],
    )
    return dict(resolution)


@router.get("/sessions/{session_id}/view-history")
async def get_view_history(
    session_id: str,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """有界视图历史只读投影（自动史代 + 锚点 + 游标 + 披露）。"""
    readings = await _view_history_readings(session_id)
    cursor = readings["cursor"]
    return {
        "schema_version": "view_history.v1",
        "session_id": session_id,
        "epochs": _epoch_items(readings["projection"]),
        "anchors": _anchor_items(readings["anchors"]),
        "cursor": ({"epoch_seq": cursor.epoch_seq, "base_seq": cursor.base_seq}
                   if cursor is not None else None),
        "disclosures": {
            "evicted": readings["projection"]["evicted"],
            "skipped_malformed": readings["projection"]["skipped_malformed"],
            "restore_settlements": readings["projection"]["restore_settlements"],
            "corrupt_anchor_entries": readings["corrupt"][:8],
            "max_epochs": 8,
            "max_anchors": 12,
        },
    }


@router.post("/sessions/{session_id}/view-history/anchors")
async def post_view_anchor(
    session_id: str,
    body: AnchorSaveRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """保存命名锚点（map_state 注册表；容量 ≤12 typed 拒绝）。"""
    from app.services.gis_situation.view_history import (
        ViewHistoryError,
        save_view_anchor,
    )

    readings = await _view_history_readings(session_id)
    # 缺省语义（与工具一致）：缺省 = 最新一张（命名当前图）。
    ref = str(body.view_ref or "").strip()
    if not ref and readings["projection"]["epochs"]:
        ref = str(readings["projection"]["epochs"][0]["epoch_seq"])
    resolution = _resolve_epoch(session_id, ref, readings)
    if resolution.get("status") != "ok":
        reason = str(resolution.get("reason") or "unknown_ref")
        raise _http(422, f"VIEW_REF_UNRESOLVABLE:{reason}", resolution.get("candidates"))
    epoch = dict(resolution["epoch"])
    try:
        from app.services.gis_situation.view_history import (
            collect_data_revisions,
        )

        data_revisions = await collect_data_revisions(session_id)
        anchor = await save_view_anchor(
            session_id,
            label=body.label,
            epoch=epoch,
            note=body.note,
            created_at_seq=int(epoch.get("epoch_seq") or 0),
            data_revisions=data_revisions,
        )
    except ViewHistoryError as exc:
        code = "VIEW_ANCHOR_LIMIT" if exc.code == "view_anchor_limit" else "ANCHOR_ERROR"
        raise _http(409 if exc.code == "view_anchor_limit" else 422, code, exc.message)
    return {
        "schema_version": "view_history.v1",
        "saved": True,
        "anchor": {
            "anchor_id": anchor.anchor_id,
            "label": anchor.label,
            "note": anchor.note,
            "epoch_seq": anchor.epoch["epoch_seq"],
            "map_revision": anchor.epoch["map_revision"],
            "pinned_refs": len(anchor.data_revisions),
        },
    }


@router.delete("/sessions/{session_id}/view-history/anchors/{anchor_id}")
async def delete_view_anchor(
    session_id: str,
    anchor_id: str,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """删除自己的命名锚点（只影响锚点本身，绝不触数据 artifact）。"""
    from app.services.gis_situation.view_history import delete_view_anchor as _delete

    removed = await _delete(session_id, anchor_id)
    if not removed:
        raise _http(404, "ANCHOR_NOT_FOUND", anchor_id)
    return {"schema_version": "view_history.v1", "deleted": True,
            "anchor_id": anchor_id}


def _http(status: int, code: str, detail: Any = None) -> Any:
    from fastapi import HTTPException

    return HTTPException(status_code=status, detail={
        "code": code,
        "message": str(detail)[:240] if detail is not None else code,
    })


def _camera_command(epoch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    camera = epoch.get("camera") or {}
    center = camera.get("center")
    zoom = camera.get("zoom")
    if not (isinstance(center, list) and len(center) == 2
            and isinstance(zoom, (int, float))
            and not isinstance(zoom, bool)):
        return None
    params: Dict[str, Any] = {"center": list(center), "zoom": float(zoom)}
    if isinstance(camera.get("bearing"), (int, float)):
        params["bearing"] = float(camera["bearing"])
    if isinstance(camera.get("pitch"), (int, float)):
        params["pitch"] = float(camera["pitch"])
    bounds = epoch.get("bounds")
    if isinstance(bounds, list) and len(bounds) == 4:
        params["bounds"] = list(bounds)
    return {"command": "set_map_view", "params": params, "view_origin": "restore"}


async def _probe_content_checkpoint(
    session_id: str,
    revision: Optional[int],
) -> Dict[str, Any]:
    """探测「revision R 时的 spec」checkpoint。

    agent_undo 撤销点（map_state ``_agent_undo_points``，FIFO 有界）的
    ``revision == R+1`` 条目携带 ``pre_checkpoint_id`` = R 世代提交后的
    spec 快照。找不到 / R 缺失 / R 已是当前版本 → typed 结论（不伪造）。
    """
    from app.services.mapspec import agent_undo
    from app.services.session_data import session_data_manager

    if revision is None:
        return {
            "available": False, "code": "content_revision_unknown",
            "message": "该历史视图没有记录数据版本（旧事件），无法恢复内容",
        }
    try:
        state = await session_data_manager.get_map_state(session_id)
    except Exception:  # noqa: BLE001 — 读失败 = 不可验证（fail-closed）
        state = {}
    points = agent_undo.undo_points_of(state if isinstance(state, dict) else {})
    try:
        rev_now_raw = (state or {}).get("_cartographic_mutation_revision")
        rev_now = int(rev_now_raw) if isinstance(rev_now_raw, (int, float)) else None
    except Exception:  # noqa: BLE001
        rev_now = None
    if rev_now is not None and revision == rev_now:
        return {
            "available": False, "code": "already_current",
            "message": "该视图的地图版本就是当前版本（无需恢复内容）",
        }
    entry = next((p for p in points if int(p.get("revision") or 0) == revision + 1), None)
    if entry is None or not entry.get("pre_checkpoint_id"):
        return {
            "available": False, "code": "content_checkpoint_unavailable",
            "message": (
                f"revision {revision} 的地图快照已不在有界撤销点内；替代：只恢复"
                "视图（mode=view），或基于当前数据按历史范围重新分析"
            ),
        }
    return {
        "available": True, "code": "ok",
        "checkpoint_id": str(entry["pre_checkpoint_id"]),
        "message": f"revision {revision} 的快照可用",
    }


async def _content_diff_summary(
    session_id: str, checkpoint_id: str,
) -> Dict[str, Any]:
    """checkpoint spec vs 当前 spec 的有界 diff 摘要（只读；预览面零突变）。

    只比图层 id 集与 revision —— 不展开样式/数据 payload（有界 + 隐私）。
    """
    import asyncio
    import json

    from app.services.mapspec.store import mapspec_store_instance

    def _read_json_sync(path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — 缺失/损坏按 None（typed 下游）
            return None

    session_dir = mapspec_store_instance.get_session_dir(session_id)
    ckpt_spec = await asyncio.to_thread(
        _read_json_sync,
        session_dir / "checkpoints" / checkpoint_id / "mapspec.json",
    )
    if not isinstance(ckpt_spec, dict):
        return {"readable": False, "message": "checkpoint spec 不可读（已损坏/被裁剪）"}
    current = await mapspec_store_instance.get_mapspec(session_id)
    current_layers = (
        [str(layer.get("id")) for layer in current.get("layers", [])]
        if isinstance(current, dict) and isinstance(current.get("layers"), list)
        else []
    )
    ckpt_layers = (
        [str(layer.get("id")) for layer in ckpt_spec.get("layers", [])]
        if isinstance(ckpt_spec.get("layers"), list) else []
    )
    added = [lid for lid in current_layers if lid not in set(ckpt_layers)][:8]
    removed = [lid for lid in ckpt_layers if lid not in set(current_layers)][:8]
    return {
        "readable": True,
        "checkpoint_layer_count": len(ckpt_layers),
        "current_layer_count": len(current_layers),
        "layers_removed_by_restore": removed,
        "layers_added_by_restore": added,
        "note": "恢复内容将把地图回到该版本的图层与表达状态（数据 ref 一并恢复）",
    }


@router.post("/sessions/{session_id}/view-history/restore/preview")
async def post_restore_preview(
    session_id: str,
    body: RestoreRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """零突变恢复预览：view=相机命令载荷；content=checkpoint 可用性+diff。"""
    readings = await _view_history_readings(session_id)
    resolution = _resolve_epoch(session_id, body.view_ref, readings)
    if resolution.get("status") != "ok":
        reason = str(resolution.get("reason") or "unknown_ref")
        raise _http(422, f"VIEW_REF_UNRESOLVABLE:{reason}", resolution.get("candidates"))
    epoch = dict(resolution["epoch"])
    preview: Dict[str, Any] = {
        "schema_version": "view_history.v1",
        "epoch_seq": epoch["epoch_seq"],
        "mode": body.mode,
        "zero_mutation": True,
    }
    if body.mode == "view":
        command = _camera_command(epoch)
        if command is None:
            raise _http(422, "NO_VERIFIED_CAMERA", "该视图代没有完整相机状态")
        preview["command"] = command
        preview["note"] = "只移动相机/范围；不改变图层、样式、用户锁与科学结果"
        return preview
    if body.mode != "content":
        raise _http(422, "INVALID_MODE", "mode 词表：view / content")
    probe = await _probe_content_checkpoint(session_id, epoch.get("map_revision"))
    preview["checkpoint"] = probe
    if probe.get("available"):
        preview["diff"] = await _content_diff_summary(
            session_id, str(probe["checkpoint_id"]))
        preview["note"] = (
            "恢复内容将改变地图（见 diff）；确认后经 MapSpec CAS 回滚执行"
        )
    else:
        preview["alternatives"] = [
            "mode=view 只恢复相机/范围",
            "按历史范围 + 当前数据重新分析（webgis_view_scope）",
        ]
    return preview


@router.post("/sessions/{session_id}/view-history/restore")
async def post_view_restore(
    session_id: str,
    body: RestoreRequest,
    _conv: Conversation = Depends(require_owned_session),
) -> Dict[str, Any]:
    """视图恢复：view=相机命令+游标（零 MapSpec 业务突变）；
    content=必须 confirmed=true 才经 RollbackIntent CAS 链执行。"""
    from app.services.gis_situation.view_history import save_view_cursor

    readings = await _view_history_readings(session_id)
    resolution = _resolve_epoch(session_id, body.view_ref, readings)
    if resolution.get("status") != "ok":
        reason = str(resolution.get("reason") or "unknown_ref")
        raise _http(422, f"VIEW_REF_UNRESOLVABLE:{reason}", resolution.get("candidates"))
    epoch = dict(resolution["epoch"])
    epoch_seq = int(epoch["epoch_seq"])

    result: Dict[str, Any] = {
        "schema_version": "view_history.v1",
        "epoch_seq": epoch_seq,
        "mode": body.mode,
    }

    if body.mode == "view":
        command = _camera_command(epoch)
        if command is None:
            raise _http(422, "NO_VERIFIED_CAMERA", "该视图代没有完整相机状态")
        result["command"] = command
        result["note"] = "前端执行后以 origin=restore 上报落定（导航不开新史代）"
    elif body.mode == "content":
        if not body.confirmed:
            raise _http(428, "CONFIRMATION_REQUIRED", "content 恢复必须显式确认")
        probe = await _probe_content_checkpoint(session_id, epoch.get("map_revision"))
        if not probe.get("available"):
            raise _http(409, str(probe.get("code") or "content_checkpoint_unavailable"),
                        probe.get("message"))
        checkpoint_id = str(probe["checkpoint_id"])
        from app.services.mapspec_store import mapspec_store
        rb = await mapspec_store.rollback(
            session_id, checkpoint_id,
            origin="user_view_history_restore", actor="view_history_restorer",
        )
        if not rb.get("success"):
            raise _http(409, "ROLLBACK_FAILED", rb.get("summary") or rb.get("message"))
        result["checkpoint_id"] = checkpoint_id
        result["applied"] = True
        # 预览时效收口：回执携带**执行时刻**的 checkpoint 内容摘要（预览与
        # 确认之间 checkpoint 可能被裁剪/替换 —— 以执行时实读为准）。
        try:
            applied_diff = await _content_diff_summary(session_id, checkpoint_id)
            result["applied_diff"] = applied_diff
        except Exception:  # noqa: BLE001 — 回执摘要失败不阻断已成功的回滚
            pass
        result["note"] = "已回滚到该版本快照（MapSpec CAS；回执见 map-operations）"
    else:
        raise _http(422, "INVALID_MODE", "mode 词表：view / content")

    # 导航游标（view/content 都写：恢复导航语义一致；previous/next 相对游标）
    newest = max(readings["projection"]["epochs"], key=lambda e: e["epoch_seq"])
    await save_view_cursor(session_id, epoch_seq=epoch_seq,
                           base_seq=int(newest["epoch_seq"]))
    result["cursor_epoch_seq"] = epoch_seq
    return result
