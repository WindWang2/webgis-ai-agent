"""视图历史工具族（GOAL-20261128-04 WP2/WP3）。

三个只读/受控工具，把「刚才那张图 / 上一张地图 / 回到武侯那片 / 按那时的
图层」类历史指代变成**可验证句柄**：

- ``webgis_view_scope``：历史视图 → 经验证的**可执行分析范围**。三层诚实
  区分：camera-only（无 bounds，不可分析）/ verified extent（有 bounds，
  当前数据在历史范围内）/ pinned（数据版本冻结 —— 仅当版本仍可达）。
  相机 bounding box 不是自动授权分析范围：bbox 来自服务端 ledger（模型
  不可传参伪造），消费时数据可达性按模式再验证，版本不可用 → typed 拒绝
  + 明确替代，绝不静默换数据。
- ``webgis_view_restore``：``mode=view`` 仅移动相机/范围（返回与
  fly_to/zoom_to_bbox 同族的 typed 相机命令 —— 不动图层/样式/用户锁/
  科学结果，MapSpec 零业务突变）；``mode=content`` 必须经 preview +
  显式确认走既有 checkpoint 回滚链（见 REST restore-preview/restore）。
  恢复落定由前端以 ``origin=restore`` 上报（导航不是新观测 —— 无限环根
  源切断），服务端写导航游标。
- ``webgis_view_anchor``：用户显式命名锚点 save/list/delete（map_state
  注册表 ≤12；只影响锚点本身，绝不触数据 artifact）。

解析与投影的权威在 :mod:`app.services.gis_situation.view_history`（纯函
数）；本模块只做 IO 壳与工具契约（与 webgis_selection_scope 同款纪律）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

_DATA_MODES = frozenset({"current_in_extent", "pinned"})


class WebViewScopeArgs(BaseModel):
    """webgis_view_scope 的 LLM 参数模型（显式 args_model，future annotations）。"""

    view_ref: str = Field(
        ...,
        description=(
            "视图句柄：previous=上一张图；epoch_seq 数字=视图史指定代；"
            "anchor:<名称>=用户命名锚点（重名会返回候选，不要猜）"
        ),
    )
    data_mode: str = Field(
        "current_in_extent",
        description=(
            "数据模式：current_in_extent=当前数据 × 历史范围（推荐）；"
            "pinned=当时的数据版本（只在**命名锚点**上强成立 —— 锚点保存时"
            "服务端快照了数据集版本；自动视图史的 pinned 会被如实拒绝并"
            "引导先存锚点）"
        ),
    )


class WebViewRestoreArgs(BaseModel):
    view_ref: str = Field(..., description="视图句柄（同 webgis_view_scope）")
    mode: str = Field(
        "view",
        description=(
            "view=仅移动相机/范围（不动图层与数据）；content=恢复当时的地图"
            "内容（必须先向用户说明并获确认，走 checkpoint，缺 checkpoint "
            "时如实 unavailable）"
        ),
    )


class WebViewAnchorArgs(BaseModel):
    action: str = Field(..., description="save | list | delete")
    label: str = Field("", max_length=64, description="save 时必填：锚点名称")
    note: str = Field("", max_length=160, description="save 时的备注（可选）")
    anchor_id: str = Field("", max_length=64, description="delete 时必填：锚点 id")
    view_ref: str = Field(
        "", max_length=80,
        description="save 时可选：要命名的历史视图句柄（缺省=最新一张）",
    )


async def _load_view_history_inputs(session_id: str) -> Dict[str, Any]:
    """一次定向读齐 ledger / anchors / cursor（三个 map_state 字段）。"""
    from app.services.gis_situation.view_history import (
        load_view_anchors,
        load_view_cursor,
    )
    from app.services.session_data import session_data_manager

    ledger_failed = False
    try:
        ledger = await session_data_manager.get_state_field(
            session_id, "_interaction_ir_ledger")
        ledger_events = ledger if isinstance(ledger, list) else []
    except Exception:  # noqa: BLE001 — 读失败 ≠ 空史（如实分型，P3）
        ledger_events = []
        ledger_failed = True
    corrupt: List[str] = []
    try:
        anchors = await load_view_anchors(session_id, corrupt=corrupt)
    except Exception:  # noqa: BLE001
        anchors = {}
    try:
        cursor = await load_view_cursor(session_id)
    except Exception:  # noqa: BLE001
        cursor = None
    return {"ledger": ledger_events, "anchors": anchors, "cursor": cursor,
            "corrupt": corrupt, "ledger_read_failed": ledger_failed}


def _unresolvable_result(
    resolution: Dict[str, Any], view_ref: str,
) -> Dict[str, Any]:
    """unresolvable → typed 工具错误面（最小澄清/候选，绝不随机挑）。"""
    reason = str(resolution.get("reason") or "unknown_ref")
    hints = {
        "empty_history": "会话还没有可指代的视图历史（用户先浏览/缩放地图）",
        "unknown_ref": "视图句柄词表：previous / epoch_seq 数字 / anchor:<名称>",
        "epoch_unavailable": "该视图代已不在有界历史中（被淘汰或从未存在）",
        "no_older_view": "已经在最早的视图，没有更旧的视图可回退",
        "no_newer_view": "已经在最新的视图",
        "no_cursor": "还没有可前进的导航游标（先执行一次回到上一视图）",
        "unknown_anchor": "没有这个名称的锚点",
        "anchor_evicted": "锚点引用的自动史代已被淘汰（锚点快照仍可恢复）",
    }
    result: Dict[str, Any] = {
        "success": False,
        "status": "unresolvable",
        "reason": reason,
        "correction_hint": hints.get(reason, "视图句柄不可解析"),
        "view_ref": view_ref,
    }
    if resolution.get("candidates"):
        result["candidates"] = resolution["candidates"]
    return result


def _bbox_of_epoch(epoch: Dict[str, Any]) -> Optional[List[float]]:
    """epoch bounds → WGS84 合法 4 元 bbox（越域 → None：不可作为分析输入）。"""
    bounds = epoch.get("bounds")
    if not isinstance(bounds, list) or len(bounds) != 4:
        return None
    w, s, e, n = (float(v) for v in bounds)
    if not (-180.0 <= w <= 180.0 and -180.0 <= e <= 180.0
            and -90.0 <= s <= 90.0 and -90.0 <= n <= 90.0):
        return None
    return [w, s, e, n]


def register_view_history_tools(registry: ToolRegistry) -> None:
    """注册视图历史工具族（scope / restore / anchor）。"""

    @tool(
        registry,
        name="webgis_view_scope",
        domains=["statistics"],
        tier=2,
        args_model=WebViewScopeArgs,
        description=(
            "把用户提到的历史视图（『刚才那张图』『上一张地图』『回到武侯那片"
            "的范围』）解析成**经验证的分析范围**。"
            "\n何时用：用户指代之前的视图/范围要做分析（密度、统计、缓冲…）"
            "时——先取经验证的 extent（bbox 或拆分后的跨反子午线 boxes），再"
            "把结果显式传给分析工具的 bbox/extent 参数。"
            "\n返回语义：status=usable（附 bbox/data_mode/数据版本证据）；"
            "unusable（无范围/句柄不可解析/历史数据版本不可达，附 reason 与"
            "correction_hint，绝不静默换成当前范围或整层分析）。"
            "\n数据模式：current_in_extent=当前数据 × 历史范围（推荐）；"
            "pinned=当时的数据版本 —— 只在命名锚点上强成立（锚点保存时快照"
            "数据版本）；自动史的 pinned 拒绝并引导先存锚点。"
            "\n何时不用：用户指**选择集**（『刚才选的那些学校』）用 "
            "webgis_selection_scope；用户直接给了 bbox 直接用。"
        ),
        side_effect="pure",
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=("视图历史", "历史范围", "多轮指代", "view history", "情境"),
        output_semantic_type="text",
        result_size_policy="inline_small",
        required_context=("map_state",),
        map_mutations=(),
        data_mutations=(),
        failure_modes=("empty_history", "unknown_ref", "epoch_unavailable",
                       "no_older_view", "no_newer_view", "no_cursor",
                       "unknown_anchor", "anchor_ambiguous",
                       "view_history_unavailable",
                       "no_verified_extent", "data_version_unavailable",
                       "invalid_data_mode"),
                       capabilities=['map_viewport_control'],
    )
    async def webgis_view_scope(
        view_ref: str,
        data_mode: str = "current_in_extent",
        session_id: str = "",
    ) -> Dict[str, Any]:
        """历史视图 → 经验证的分析范围（只读）。"""
        if not session_id:
            return {"error": "Missing session_id context"}
        if data_mode not in _DATA_MODES:
            return {
                "success": False, "status": "unusable",
                "reason": "invalid_data_mode",
                "correction_hint": "data_mode 词表：current_in_extent / pinned",
            }

        from app.services.gis_situation.view_history import (
            project_view_history,
            resolve_view_ref,
        )

        inputs = await _load_view_history_inputs(session_id)
        if inputs.get("ledger_read_failed"):
            # 存储读失败 ≠ 空史 —— fail-closed 分型（不误导「先浏览地图」）。
            return {
                "success": False, "status": "unusable",
                "reason": "view_history_unavailable",
                "correction_hint": "视图历史存储暂不可读，请稍后重试",
                "view_ref": view_ref,
            }
        projection = project_view_history(inputs["ledger"])
        resolution = resolve_view_ref(
            projection["epochs"], view_ref,
            cursor=inputs["cursor"], anchors=inputs["anchors"],
        )
        if resolution.get("status") != "ok":
            return _unresolvable_result(resolution, view_ref)
        epoch = dict(resolution["epoch"])

        bbox = _bbox_of_epoch(epoch)
        result: Dict[str, Any] = {
            "success": True,
            "kind": "extent",
            "epoch_seq": epoch["epoch_seq"],
            "origin": epoch["origin"],
            "camera_quality": epoch.get("camera_quality", "ok"),
            "crosses_antimeridian": bool(epoch.get("crosses_antimeridian")),
            "map_revision_then": epoch.get("map_revision"),
            "selection_epoch_seq": epoch.get("selection_epoch_seq"),
        }
        if bbox is None:
            # camera-only 层级：无已验证范围 —— 不从 center/zoom 猜 bbox
            #（视口尺寸不可知，猜出的范围是伪造的"验证"）。
            result.update({
                "success": False,
                "status": "unusable",
                "reason": "no_verified_extent",
                "correction_hint": (
                    "该历史视图只有相机状态、没有已验证的可见范围（旧事件）；"
                    "请让用户重新定位，或显式给出 bbox"
                ),
            })
            return result
        if bbox[0] > bbox[2]:  # 跨反子午线（w>e）：拆两箱（selection_handles 同语义）
            # 只带拆分后的 boxes —— 不再同时返回 raw bbox（w>e 形状喂给
            # 只认 w<e 的空间工具会静默求反，属误用面；P3）。
            result["boxes"] = [
                [bbox[0], bbox[1], 180.0, bbox[3]],
                [-180.0, bbox[1], bbox[2], bbox[3]],
            ]
        else:
            result["bbox"] = bbox
        if epoch.get("camera_quality") == "degraded":
            result["disclosures"] = [
                "该视图相机状态（极端缩放/大俯仰/跨反子午线）下可见范围仅作"
                "粗略参考",
            ]

        # 数据模式证据面：版本不可达 → pinned 拒绝 + 明确替代（不静默换数据）
        # 当前 revision 权威 = map_state._cartographic_mutation_revision
        # （MapSpec CAS 令牌；spec dict 本身不带 revision）。
        try:
            from app.services.session_data import session_data_manager
            rev_raw = await session_data_manager.get_state_field(
                session_id, "_cartographic_mutation_revision")
            revision_now = (
                int(rev_raw)
                if isinstance(rev_raw, (int, float)) and not isinstance(rev_raw, bool)
                else None
            )
        except Exception:  # noqa: BLE001 — 读失败 = 不可验证（fail-closed）
            revision_now = None
        result["map_revision_now"] = revision_now
        revision_then = epoch.get("map_revision")
        if revision_then is not None and revision_now is not None:
            result["map_drifted"] = int(revision_then) != int(revision_now)
        else:
            # 显式 unknown（旧事件无版本记录 / 当前版本不可读）——
            # 不冒充"未漂移"（fail-closed）。
            result["map_drifted"] = None
        if data_mode == "pinned":
            # 分级裁决（诚实）：数据版本 pin 只在**锚点面**强成立 —— 锚点
            # 保存时服务端快照了数据集 revision，可逐 ref 对账；自动史只有
            # 相机/MapSpec revision 弱证据，不能冒充数据版本 pin（MapSpec
            # 变更与数据内容变更互不蕴含）。
            anchor_id = resolution.get("anchor_id")
            anchor = (inputs["anchors"] or {}).get(anchor_id) if anchor_id else None
            if anchor is not None and anchor.data_revisions:
                from app.services.gis_situation.view_history import (
                    verify_pinned_data_revisions,
                )

                pin = await verify_pinned_data_revisions(
                    session_id, anchor.data_revisions)
                if not pin.get("pinned"):
                    result.update({
                        "success": False, "status": "unusable",
                        "reason": "data_version_unavailable",
                        "drifted_refs": pin.get("drifted", [])[:8],
                        "missing_refs": pin.get("missing", [])[:8],
                        "correction_hint": (
                            "锚点保存后的数据已刷新/不可达；替代："
                            "current_in_extent（当前数据 × 历史范围）"
                        ),
                    })
                    return result
                result["data_freshness"] = "pinned"
                result["pinned_refs"] = len(anchor.data_revisions)
            else:
                result.update({
                    "success": False, "status": "unusable",
                    "reason": "data_version_unavailable",
                    "correction_hint": (
                        "自动视图史不能证明当时的数据版本（只有相机/地图"
                        "revision 弱证据）；要按当时数据 pin，请先命名锚点"
                        "（webgis_view_anchor action=save，服务端会快照数据"
                        "版本），或改用 current_in_extent"
                    ),
                })
                return result
        else:
            result["data_freshness"] = "current"
            # 数据可及性证据（有界）：当前 MapSpec sources 绑定的 ref 逐个
            # 探活（descriptor 可读即在场；读失败如实计入 missing）。
            try:
                from app.services.mapspec.store import mapspec_store_instance
                from app.services.session_data import session_data_manager
                from app.services.mapspec_source import ref as source_ref

                spec = await mapspec_store_instance.get_mapspec(session_id)
                sources = spec.get("sources") if isinstance(spec, dict) else None
                checked, missing = 0, []
                if isinstance(sources, dict):
                    for source in list(sources.values())[:8]:
                        if not isinstance(source, dict):
                            continue
                        host_ref = source_ref(source)
                        if not (isinstance(host_ref, str) and host_ref.startswith("ref:")):
                            continue
                        checked += 1
                        try:
                            descriptor = await session_data_manager.get_ref_descriptor(
                                session_id, host_ref)
                        except Exception:  # noqa: BLE001 — 探活失败 = 缺席
                            descriptor = None
                        if not isinstance(descriptor, dict) or not descriptor:
                            missing.append(host_ref)
                result["datasets_checked"] = checked
                if missing:
                    result["datasets_missing"] = missing[:8]
                    result["disclosures"] = (result.get("disclosures") or []) + [
                        f"{len(missing)} 个数据集不可达（已随当前地图绑定时点披露）",
                    ]
            except Exception:  # noqa: BLE001 — 证据面失败不阻断范围解析
                pass
        result["data_mode"] = data_mode
        result["status"] = "usable"
        return result

    # ── restore ──────────────────────────────────────────────────────────

    @tool(
        registry,
        name="webgis_view_restore",
        domains=["mapspec"],
        tier=2,
        args_model=WebViewRestoreArgs,
        description=(
            "回到用户提到的历史视图。"
            "\nmode=view（默认/推荐）：只移动当前地图的相机/范围 —— 不改图层、"
            "样式、用户锁或任何科学结果；返回 typed 相机命令（前端执行）。"
            "\nmode=content：恢复当时的地图内容 —— 必须先向用户说明将改变什么"
            "并获确认；服务端只在存在该版本的 checkpoint 时执行，否则如实"
            " unavailable 并给出替代（只恢复视图 / 重绑定当前版本）。"
            "\n何时用：『回到刚才那张图』『回到上一个视图』『恢复之前的那张"
            "地图』。何时不用：用户只想分析历史范围 —— 用 webgis_view_scope。"
        ),
        side_effect="state_mutation",
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=("视图恢复", "历史导航", "restore", "view history"),
        output_semantic_type="text",
        result_size_policy="inline_small",
        required_context=("map_state",),
        map_mutations=("camera",),
        data_mutations=(),
        failure_modes=("empty_history", "unknown_ref", "epoch_unavailable",
                       "no_older_view", "no_newer_view", "no_cursor",
                       "unknown_anchor", "anchor_ambiguous",
                       "invalid_mode", "content_checkpoint_unavailable"),
                       capabilities=['map_viewport_control'],
    )
    async def webgis_view_restore(
        view_ref: str,
        mode: str = "view",
        session_id: str = "",
    ) -> Dict[str, Any]:
        """历史视图恢复（view=相机命令；content=受控 checkpoint 链）。"""
        if not session_id:
            return {"error": "Missing session_id context"}
        if mode not in ("view", "content"):
            return {
                "success": False, "reason": "invalid_mode",
                "correction_hint": "mode 词表：view / content",
            }

        from app.services.gis_situation.view_history import (
            project_view_history,
            resolve_view_ref,
            save_view_cursor,
        )

        inputs = await _load_view_history_inputs(session_id)
        projection = project_view_history(inputs["ledger"])
        resolution = resolve_view_ref(
            projection["epochs"], view_ref,
            cursor=inputs["cursor"], anchors=inputs["anchors"],
        )
        if resolution.get("status") != "ok":
            return _unresolvable_result(resolution, view_ref)
        epoch = dict(resolution["epoch"])

        epoch_seq = int(epoch["epoch_seq"])
        result: Dict[str, Any] = {
            "success": True,
            "epoch_seq": epoch_seq,
            "origin": epoch["origin"],
            "restored_mode": mode,
        }

        if mode == "view":
            # 相机命令面（与 fly_to/zoom_to_bbox 同族）：不动图层/样式/锁。
            camera = epoch.get("camera") or {}
            center = camera.get("center")
            zoom = camera.get("zoom")
            bounds = epoch.get("bounds")
            if isinstance(center, list) and len(center) == 2 and isinstance(zoom, (int, float)):
                params: Dict[str, Any] = {"center": list(center), "zoom": float(zoom)}
                if isinstance(camera.get("bearing"), (int, float)):
                    params["bearing"] = float(camera["bearing"])
                if isinstance(camera.get("pitch"), (int, float)):
                    params["pitch"] = float(camera["pitch"])
                if isinstance(bounds, list) and len(bounds) == 4:
                    params["bounds"] = list(bounds)
                result["command"] = "set_map_view"
                result["params"] = params
                result["view_origin"] = "restore"  # 前端落定后以 origin=restore 上报
                result["message"] = (
                    f"已下发视图恢复命令（epoch {epoch_seq}）；等待前端执行"
                )
            else:
                result.update({
                    "success": False, "reason": "no_verified_extent",
                    "correction_hint": "该视图代没有完整相机状态，无法恢复",
                })
                return result
        else:
            # content 恢复必须走受控 checkpoint 链（REST preview→confirm；
            # 工具面不做静默回滚）。checkpoint 探测：restore-preview REST
            # 端点承担（`_find_content_checkpoint`）；这里给出明确的走法。
            result["command"] = None
            result["message"] = (
                "内容恢复需要用户确认：请通过视图历史面板执行（先 preview "
                "差异，用户确认后才应用 checkpoint 回滚）"
            )
            result["confirmation_required"] = True

        # 导航游标（有界单条；previous/next 相对它单调游走 —— 无限环切断）。
        # P2-3：只 view 模式写 —— content 在工具面尚未发生（REST 确认门），
        # 未发生的恢复不得占据导航位置（REST content 路径在回滚成功后自写）。
        if mode == "view":
            try:
                newest = max(projection["epochs"], key=lambda e: e["epoch_seq"])
                await save_view_cursor(
                    session_id,
                    epoch_seq=epoch_seq,
                    base_seq=int(newest["epoch_seq"]),
                )
                result["cursor_epoch_seq"] = epoch_seq
            except Exception:  # noqa: BLE001 — 游标写失败不阻断恢复命令
                logger.warning("[webgis_view_restore] cursor write failed", exc_info=True)
        return result

    # ── anchor ───────────────────────────────────────────────────────────

    @tool(
        registry,
        name="webgis_view_anchor",
        domains=["mapspec"],
        tier=2,
        args_model=WebViewAnchorArgs,
        description=(
            "用户显式命名/管理视图锚点（保存当前或指定历史视图，供『回到"
            "XX』长期指代）。"
            "\naction=save：label 必填（如『武侯学区』）；view_ref 缺省=最新"
            "一张图。action=list：列出锚点（名称不是身份，重名会给出候选）。"
            "action=delete：按 anchor_id 删除（只删锚点，绝不动数据）。"
            "\n上限 12 个；超限返回 typed 错误（先删后存）。"
        ),
        side_effect="state_mutation",
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=("视图锚点", "命名视图", "anchor", "view history"),
        output_semantic_type="text",
        result_size_policy="inline_small",
        required_context=("map_state",),
        map_mutations=(),
        data_mutations=("session_state",),
        failure_modes=("empty_history", "unknown_ref", "epoch_unavailable",
                       "unknown_anchor", "invalid_action", "label_required",
                       "view_anchor_limit"),
                       capabilities=['map_viewport_control'],
    )
    async def webgis_view_anchor(
        action: str,
        label: str = "",
        note: str = "",
        anchor_id: str = "",
        view_ref: str = "",
        session_id: str = "",
    ) -> Dict[str, Any]:
        """命名锚点管理（save/list/delete；会话注册表，owner 隔离）。"""
        if not session_id:
            return {"error": "Missing session_id context"}

        from app.services.gis_situation.view_history import (
            ViewHistoryError,
            delete_view_anchor,
            load_view_anchors,
            project_view_history,
            resolve_view_ref,
            save_view_anchor,
        )

        try:
            if action == "list":
                anchors = await load_view_anchors(session_id)
                items = []
                for a in sorted(
                    anchors.values(), key=lambda x: x.epoch["epoch_seq"], reverse=True
                ):
                    items.append({
                        "anchor_id": a.anchor_id,
                        "label": a.label,
                        "note": a.note,
                        "epoch_seq": a.epoch["epoch_seq"],
                        "map_revision": a.epoch["map_revision"],
                        "camera_quality": a.epoch["camera_quality"],
                    })
                return {"success": True, "action": "list", "anchors": items,
                        "count": len(items), "max": 12}

            if action == "delete":
                if not anchor_id:
                    return {
                        "success": False, "reason": "invalid_action",
                        "correction_hint": "delete 需要 anchor_id（先 list）",
                    }
                removed = await delete_view_anchor(session_id, anchor_id)
                if not removed:
                    return {
                        "success": False, "reason": "unknown_anchor",
                        "correction_hint": f"锚点 {anchor_id} 不存在（先 list）",
                    }
                return {"success": True, "action": "delete", "anchor_id": anchor_id}

            if action == "save":
                if not str(label or "").strip():
                    return {
                        "success": False, "reason": "label_required",
                        "correction_hint": "请为锚点提供一个名称（label）",
                    }
                inputs = await _load_view_history_inputs(session_id)
                projection = project_view_history(inputs["ledger"])
                # 缺省语义（与工具描述一致）：缺省 = **最新一张**（命名当前
                # 图）—— 不是 previous（那是「上一张」，命名相邻更旧代）。
                ref = str(view_ref or "").strip()
                if not ref and projection["epochs"]:
                    ref = str(projection["epochs"][0]["epoch_seq"])
                resolution = resolve_view_ref(
                    projection["epochs"], ref,
                    cursor=inputs["cursor"], anchors=inputs["anchors"],
                )
                if resolution.get("status") != "ok":
                    return _unresolvable_result(resolution, view_ref or ref)
                epoch = dict(resolution["epoch"])
                from app.services.gis_situation.view_history import (
                    collect_data_revisions,
                )

                data_revisions = await collect_data_revisions(session_id)
                anchor = await save_view_anchor(
                    session_id,
                    label=label,
                    epoch=epoch,
                    note=note,
                    created_at_seq=int(epoch.get("epoch_seq") or 0),
                    data_revisions=data_revisions,
                )
                return {
                    "success": True,
                    "action": "save",
                    "anchor_id": anchor.anchor_id,
                    "label": anchor.label,
                    "epoch_seq": anchor.epoch["epoch_seq"],
                    "pinned_refs": len(anchor.data_revisions),
                    "message": f"锚点已保存：{anchor.label}（视图代 {anchor.epoch['epoch_seq']}）",
                }

            return {
                "success": False, "reason": "invalid_action",
                "correction_hint": "action 词表：save / list / delete",
            }
        except ViewHistoryError as exc:
            return {
                "success": False, "reason": exc.code,
                "correction_hint": exc.message,
            }
        except Exception as exc:  # noqa: BLE001 — 工具错误契约
            logger.warning("[webgis_view_anchor] failed", exc_info=True)
            return {"success": False, "error": f"anchor 操作失败：{str(exc)[:120]}"}
