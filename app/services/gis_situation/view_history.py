"""View History —— 有界视图史代投影与历史指代解析（GOAL-20261128-04）。

契约留白来源：``docs/SITUATED_WORKBENCH_CONTRACT.md`` §2.3（视口史代
「不在本契约，留待后续」）+ ADR-0297 Consequences（「不建视口史代——留待
后续」）。本模块即该后续：把 ledger 环中的 ``viewport_settled`` 事件投影为
有界「视图史代」（epoch），并给出 typed 指代解析（``previous`` / ``next`` /
``<epoch_seq>`` / ``anchor:<label>``）——「刚才那张图」「上一张地图」从此有
可验证句柄。

与 ``selection_history.py`` 同纪律：
- 零 IO（ledger 列表输入）；序号驱动（server_seq）不读时钟；有界；绝不猜
  （不可解析句柄返回 typed unresolvable，由调用方给最小澄清，绝不随机挑）；
- 选择真相仍在 selection_history —— 视图代只**引用**激活选择代的
  server_seq（``selection_epoch_seq``），绝不复制 id 集；引用被环淘汰时
  如实 ``None``（诚实 unavailable，不重建假全量）；
- 层级区分：相机 bounding box（bounds）只是**观测事实**，不是自动授权的
  分析范围 —— 分析消费必须经 :mod:`app.services.gis_situation.analysis_scope`
  同族再验证（本模块不写任何权威状态、不注入隐式 scope）。

provenance 三分（摄入词表 additive 键 ``origin``，contracts.py 权威）：
- ``user``：用户手势落定（旧事件缺席亦 user）；
- ``agent``：Agent 相机命令落定（前端程序性相机应用显式申报）；
- ``restore``：历史恢复导航落定。
**restore 落定不开新代** —— 恢复是导航不是新观测；配合
:func:`resolve_view_ref` 的游标语义（``_situation_view_cursor``），
「返回上一视图」单调向旧游走，无无限导航环。

显著性合并（中间帧不占历史）：ingest 的 replace_pending 只合并未发的
pending 批；一次手势的多次 flush 仍会在环内留下多个相邻 settled 事件。
投影层用**确定性阈值**再合并（无 wall-clock）：
|Δzoom| ≥ 0.5、中心位移 ≥ 可见 span 的 25%、|Δbearing| ≥ 15°、
|Δpitch| ≥ 10° 满足其一才开新代；微动原地更新当前代相机（最新状态胜出，
epoch_seq 保持开代序号）。

有界（可证明）：自动史 ≤ :data:`MAX_VIEW_EPOCHS`（8）条，每条相机/范围
摘要 ≤~400B（投影面 ≤~3KB）；环淘汰使更早视图如实消失（``evicted`` 披露）。
用户显式锚点是另一层级：map_state 注册表 ≤ :data:`MAX_VIEW_ANCHORS`（12）
条、会话锁内写、保存的是开代时刻的有界快照 —— 环淘汰不破坏锚点；删除/清
理只影响锚点本身，绝不触数据 artifact。
"""
from __future__ import annotations

import math
import secrets
from typing import Any, Dict, Iterable, List, Mapping, Optional
from typing_extensions import TypedDict

from pydantic import BaseModel, ConfigDict, Field

from app.services.gis_situation.analysis_scope import record_fields

__all__ = [
    "MAX_VIEW_EPOCHS",
    "MAX_VIEW_ANCHORS",
    "ANCHOR_REGISTRY_KEY",
    "CURSOR_REGISTRY_KEY",
    "VIEW_REF_REASONS",
    "ViewEpoch",
    "ViewHistoryProjection",
    "ViewAnchor",
    "ViewAnchorRecord",
    "ViewCursor",
    "ViewResolution",
    "project_view_history",
    "resolve_view_ref",
    "load_view_anchors",
    "save_view_anchor",
    "delete_view_anchor",
    "load_view_cursor",
    "save_view_cursor",
    "mint_anchor_id",
    "collect_data_revisions",
    "verify_pinned_data_revisions",
]

# ── 有界常量（投影面/注册表面；用户旅程与字节预算论证见模块尾注）────────

#: 自动视图史条数上限（「回看几步」旅程覆盖 + 有界投影面）。
MAX_VIEW_EPOCHS = 8
#: 用户显式命名锚点容量（map_state 注册表；超限 typed 拒绝）。
MAX_VIEW_ANCHORS = 12
#: 显著性合并阈值（确定性；不读时钟）。
SIGNIFICANT_ZOOM_DELTA = 0.5
SIGNIFICANT_CENTER_FRACTION = 0.25
SIGNIFICANT_BEARING_DELTA = 15.0
SIGNIFICANT_PITCH_DELTA = 10.0
#: 相机质量披露域（J8：极端 zoom / 3D 大 pitch 的 footprint 不可靠须如实
#: 披露，不冒充可靠范围）。
CAMERA_ZOOM_MIN = 2.0
CAMERA_ZOOM_MAX = 22.0
CAMERA_PITCH_RELIABLE_MAX = 60.0

#: map_state 注册表键（与 scenario_harness 同款：独立键分表，schema 演进
#: 互不干扰；会话锁内写）。
ANCHOR_REGISTRY_KEY = "_situation_view_anchors"
#: 导航游标键（单条记录；restore 落定后写入，previous/next 相对它游走）。
CURSOR_REGISTRY_KEY = "_situation_view_cursor"

#: 解析失败封闭 reason 词表（调用方据此给最小澄清/候选）。
VIEW_REF_REASON_EMPTY_HISTORY = "empty_history"
VIEW_REF_REASON_UNKNOWN_REF = "unknown_ref"
VIEW_REF_REASON_EPOCH_UNAVAILABLE = "epoch_unavailable"
VIEW_REF_REASON_NO_OLDER_VIEW = "no_older_view"
VIEW_REF_REASON_NO_NEWER_VIEW = "no_newer_view"
VIEW_REF_REASON_NO_CURSOR = "no_cursor"
VIEW_REF_REASON_UNKNOWN_ANCHOR = "unknown_anchor"
VIEW_REF_REASON_ANCHOR_AMBIGUOUS = "anchor_ambiguous"
VIEW_REF_REASON_ANCHOR_EVICTED = "anchor_evicted"
#: 存储读失败（≠ 空史 —— 诚实分型，P3）。
VIEW_REF_REASON_HISTORY_UNAVAILABLE = "view_history_unavailable"
VIEW_REF_REASONS = frozenset({
    VIEW_REF_REASON_EMPTY_HISTORY, VIEW_REF_REASON_UNKNOWN_REF,
    VIEW_REF_REASON_EPOCH_UNAVAILABLE, VIEW_REF_REASON_NO_OLDER_VIEW,
    VIEW_REF_REASON_NO_NEWER_VIEW, VIEW_REF_REASON_NO_CURSOR,
    VIEW_REF_REASON_UNKNOWN_ANCHOR, VIEW_REF_REASON_ANCHOR_AMBIGUOUS,
    VIEW_REF_REASON_ANCHOR_EVICTED,
    VIEW_REF_REASON_HISTORY_UNAVAILABLE,
})

_ORIGINS = frozenset({"user", "agent"})
# restore 不开代（导航不是新观测）；词表校验在摄入层（VIEWPORT_ORIGINS）。


class ViewCamera(TypedDict, total=False):
    center: list[float]
    zoom: float
    bearing: float
    pitch: float


class ViewEpoch(TypedDict):
    """一个视图史代（开代事实 + 最新相机状态；有界，无 payload/无 id 集）。"""

    epoch_seq: int
    origin: str
    camera: ViewCamera
    bounds: list[float] | None
    crosses_antimeridian: bool
    map_revision: int | None
    selection_epoch_seq: int | None
    camera_quality: str  # "ok" | "degraded"


class ViewHistoryProjection(TypedDict):
    epochs: List[ViewEpoch]          # 新 → 旧输出
    evicted: int                     # 环内超出条数上限被淘汰的旧代数（诚实披露）
    skipped_malformed: int           # 相机/范围数值非法被跳过的事件数
    restore_settlements: int         # origin=restore 落定数（导航，不开代）


class ViewAnchorRecord(TypedDict):
    """锚点保存的 epoch 有界快照（保存时刻冻结；环淘汰不影响）。"""

    epoch_seq: int
    origin: str
    camera: ViewCamera
    bounds: list[float] | None
    crosses_antimeridian: bool
    map_revision: int | None
    camera_quality: str


class ViewAnchor(BaseModel):
    """用户显式命名锚点（map_state 注册表条目；extra=forbid）。

    数据 pin 面（GOAL-20261128-04 分级裁决）：``data_revisions`` 是保存
    时刻**服务端**记录的数据集版本快照（ref_id → content_revision，≤8 条
    有界）—— 锚点是唯一能诚实提供 pinned 历史数据语义的层级；自动史只有
    相机/MapSpec revision 弱证据，不冒充数据版本 pin。
    """

    model_config = ConfigDict(extra="forbid")

    anchor_id: str
    label: str = Field(min_length=1, max_length=64)
    note: str = Field(default="", max_length=160)
    epoch: ViewAnchorRecord
    #: 保存时刻的数据集版本快照（ref_id → content_revision；有界 ≤8）。
    data_revisions: Dict[str, int] = Field(default_factory=dict)
    #: 锚定视图代的 ledger 序号（= epoch.epoch_seq；无 wall-clock，确定性
    #: 审计面。非「保存动作」的序号 —— 非 IR 动作无 server_seq 可用）。
    created_at_seq: int = 0


class ViewCursor(BaseModel):
    """导航游标（restore 落定写入；previous/next 相对它游走，防无限环）。

    - ``epoch_seq``：恢复目标代（游标位置）；
    - ``base_seq``：恢复动作发生时的最新代 —— 用户此后又手动导航（出现
      更新代）时基准回落最新代（指代相对当前可观测位置）；无新活动时
      previous 单调向旧游走，无 ping-pong。
    """

    model_config = ConfigDict(extra="forbid")

    epoch_seq: int
    base_seq: int = 0


class ViewResolution(TypedDict, total=False):
    """typed 解析结果：ok 携带 epoch；unresolvable 携带 reason(+candidates)。"""

    status: str  # "ok" | "unresolvable"
    reason: str
    epoch: ViewEpoch
    anchor_id: str
    candidates: list[dict]


# ── 纯投影 ────────────────────────────────────────────────────────────────

_SELECTION_OPENERS = frozenset({"feature_selected", "table_selection_changed"})


def _finite(value: object) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _camera_of(payload: Mapping[str, object]) -> Optional[ViewCamera]:
    """载荷 → 合法相机（center 2 元有限 + zoom 有限；非法 → None）。"""
    center_raw = payload.get("center")
    if not isinstance(center_raw, list) or len(center_raw) != 2:
        return None
    lon, lat = _finite(center_raw[0]), _finite(center_raw[1])
    zoom = _finite(payload.get("zoom"))
    if lon is None or lat is None or zoom is None:
        return None
    camera: ViewCamera = {"center": [lon, lat], "zoom": zoom}
    bearing = _finite(payload.get("bearing"))
    if bearing is not None:
        camera["bearing"] = bearing
    pitch = _finite(payload.get("pitch"))
    if pitch is not None:
        camera["pitch"] = pitch
    return camera


def _bounds_of(payload: Mapping[str, object]) -> Optional[list[float]]:
    """载荷 bounds → 规范化 4 元 [w,s,e,n] 或 None（非法 → None，不猜）。

    s>n 视为客户端坐标序抖动，规范化交换（与 selection_handles._normalise_bbox
    同语义）；w>e 保留（跨反子午线是合法几何状态，另行披露）。
    """
    raw = payload.get("bounds")
    if not isinstance(raw, list) or len(raw) != 4:
        return None
    values = [_finite(v) for v in raw]
    if any(v is None for v in values):
        return None
    w, s, e, n = (float(v) for v in values)  # type: ignore[arg-type]
    if s > n:
        s, n = n, s
    return [w, s, e, n]


def _camera_quality(camera: ViewCamera, bounds: Optional[list[float]]) -> str:
    """J8 披露面：极端 zoom / 大 pitch / 跨反子午线 / 越域值 → degraded（如实）。"""
    zoom = camera.get("zoom", 0.0)
    pitch = camera.get("pitch", 0.0)
    if zoom < CAMERA_ZOOM_MIN or zoom > CAMERA_ZOOM_MAX or pitch > CAMERA_PITCH_RELIABLE_MAX:
        return "degraded"
    center = camera.get("center") or []
    if len(center) == 2 and not (
        -180.0 <= center[0] <= 180.0 and -90.0 <= center[1] <= 90.0
    ):
        return "degraded"
    if bounds is not None:
        west, south, east, north = bounds
        if west > east:  # 跨反子午线（w>e）：bbox 语义需拆箱处理
            return "degraded"
        if not (-180.0 <= west <= 180.0 and -180.0 <= east <= 180.0
                and -90.0 <= south <= 90.0 and -90.0 <= north <= 90.0):
            return "degraded"
    return "ok"


def _visible_span(camera: ViewCamera, bounds: Optional[list[float]]) -> float:
    """可见跨度（度）：bounds 在场用真实 span；缺席用 360/2^zoom 几何代理
    （zoom z 下全经度世界可见宽度的确定性尺度量；非近似 Claimed，仅用于
    显著性阈值的归一）。"""
    if bounds is not None:
        west, south, east, north = bounds
        span_w = abs(east - west) if east >= west else abs(180.0 - west) + abs(east + 180.0)
        span_h = abs(north - south)
        return max(span_w, span_h, 1e-6)
    zoom = max(0.0, camera.get("zoom", 0.0))
    return max(360.0 / (2.0 ** zoom), 1e-6)


def _is_significant(
    prev_cam: ViewCamera,
    prev_bounds: Optional[list[float]],
    camera: ViewCamera,
    bounds: Optional[list[float]],
) -> bool:
    """确定性显著性判据（满足其一即开新代）。

    基线 = 该代**开代相机/范围**（P2-2）：微动更新不推进基线，否则增量式
    缓慢平移永不越过「相对基线 25%」，长距离漂移不开代。
    """
    if prev_cam is None:
        return True
    if abs(camera.get("zoom", 0.0) - prev_cam.get("zoom", 0.0)) >= SIGNIFICANT_ZOOM_DELTA:
        return True
    prev_bearing = prev_cam.get("bearing")
    if prev_bearing is not None and camera.get("bearing") is not None:
        delta = abs(float(camera["bearing"]) - prev_bearing) % 360.0
        if min(delta, 360.0 - delta) >= SIGNIFICANT_BEARING_DELTA:
            return True
    prev_pitch = prev_cam.get("pitch")
    if prev_pitch is not None and camera.get("pitch") is not None:
        if abs(float(camera["pitch"]) - prev_pitch) >= SIGNIFICANT_PITCH_DELTA:
            return True
    prev_center = prev_cam.get("center") or [0.0, 0.0]
    center = camera.get("center") or [0.0, 0.0]
    # 跨反子午线中心位移取经度环面最短弧。
    dlon = abs(center[0] - prev_center[0]) % 360.0
    if dlon > 180.0:
        dlon = 360.0 - dlon
    dlat = abs(center[1] - prev_center[1])
    displacement = math.hypot(dlon, dlat)
    span = _visible_span(prev_cam, prev_bounds if prev_bounds is not None else bounds)
    return displacement >= SIGNIFICANT_CENTER_FRACTION * span


def _selection_tracker():
    """环序选择代追踪（**引用面**：只记激活选择代的 server_seq；权威史仍
    在 selection_history）。镜像 selection_history 的开/闭词表（简化镜像：
    部分取消不终结当前代）。"""
    state = {"seq": None}

    def feed(kind: str, payload: Mapping[str, object], seq: int) -> None:
        if kind in _SELECTION_OPENERS:
            ids = payload.get("selected_ids")
            single = payload.get("feature_id")
            has_ids = isinstance(ids, list) and bool(ids)
            if kind == "table_selection_changed" and payload.get("action") == "clear":
                state["seq"] = None
            elif has_ids or single is not None:
                state["seq"] = seq
            elif kind == "table_selection_changed":
                state["seq"] = None  # 无 id table 事件按 clear 终结（同 selection_history）
        elif kind == "feature_deselected":
            ids = payload.get("selected_ids")
            single = payload.get("feature_id")
            has_ids = isinstance(ids, list) and bool(ids)
            if not has_ids and single is None:
                state["seq"] = None  # 空载荷 deselect = 清除当前代
            # 带 id 部分取消：保留代引用（id 集真相在 selection_history）
        elif kind == "chart_selection_changed":
            state["seq"] = None if payload.get("action") == "clear" else seq

    return state, feed


def project_view_history(
    ledger_events: Iterable[Mapping[str, object]],
    *,
    max_entries: int = MAX_VIEW_EPOCHS,
) -> ViewHistoryProjection:
    """ledger 环 → 视图史代投影（纯函数；新 → 旧输出）。

    - restore 落定不开代、不改代（导航不是新观测 —— 无限环的根源切断）；
    - 显著性合并：微动原地更新当前代相机/范围/revision（epoch_seq 不变）；
    - 有界：只保留最近 ``max_entries`` 代，淘汰数 ``evicted`` 如实披露。
    """
    bounded = max(1, min(int(max_entries), MAX_VIEW_EPOCHS))
    events = [rec for rec in ledger_events if isinstance(rec, dict)]
    # server_seq 规范序（摄入已保证单调；防御性排序对乱序输入收敛同一投影
    # —— property test oracle：同集合乱序输入 ≡ 排序输入）。
    def _seq_of(rec: Mapping[str, object], fallback: int) -> int:
        seq = rec.get("server_seq")
        return int(seq) if isinstance(seq, (int, float)) else fallback

    order = sorted(range(len(events)), key=lambda i: _seq_of(events[i], len(events) + i))
    epochs: List[ViewEpoch] = []
    # 与 epochs 平行：各代 (开代相机, 开代范围) —— 显著性基线（P2-2）。
    openings: List[tuple] = []
    skipped = 0
    restores = 0
    sel_state, sel_feed = _selection_tracker()
    for idx in order:
        record = events[idx]
        kind = str(record.get("kind") or "")
        seq = _seq_of(record, len(events) + idx)
        payload = record_fields(record.get("payload"))
        sel_feed(kind, payload, seq)
        if kind != "viewport_settled":
            continue
        camera = _camera_of(payload)
        if camera is None:
            skipped += 1
            continue
        origin = str(payload.get("origin") or "user")
        if origin == "restore":
            restores += 1
            continue
        bounds = _bounds_of(payload)
        revision_raw = payload.get("map_revision")
        revision = (
            int(revision_raw)
            if isinstance(revision_raw, int) and not isinstance(revision_raw, bool)
            and 0 <= revision_raw <= 10_000_000
            else None
        )
        baseline_cam, baseline_bounds = (
            openings[-1] if openings else (None, None))
        if epochs and not _is_significant(
            baseline_cam, baseline_bounds, camera, bounds,
        ):
            # 微动：原地更新当前代（最新状态胜出；开代序号/来源不变）。
            # 显著性基线 = 开代相机（见 _is_significant docstring）。
            current = epochs[-1]
            current["camera"] = camera
            current["bounds"] = bounds
            current["crosses_antimeridian"] = bool(
                bounds is not None and bounds[0] > bounds[2])
            current["map_revision"] = revision
            current["selection_epoch_seq"] = sel_state["seq"]
            current["camera_quality"] = _camera_quality(camera, bounds)
            continue
        epochs.append({
            "epoch_seq": seq,
            "origin": origin if origin in _ORIGINS else "user",
            "camera": camera,
            "bounds": bounds,
            "crosses_antimeridian": bool(bounds is not None and bounds[0] > bounds[2]),
            "map_revision": revision,
            "selection_epoch_seq": sel_state["seq"],
            "camera_quality": _camera_quality(camera, bounds),
        })
        openings.append((camera, bounds))
    # P2-4：当前停留代的选择归属回填 —— 开代之后、下一显著代之前的
    # 选择事件属于**当前代**的停留期（框选发生在当前视口内）。
    if epochs:
        epochs[-1]["selection_epoch_seq"] = sel_state["seq"]
    evicted = 0
    if len(epochs) > bounded:
        evicted = len(epochs) - bounded
        epochs = epochs[-bounded:]
        openings = openings[-bounded:]
    epochs.reverse()  # 新 → 旧输出（与 selection_history 同约定）
    return {
        "epochs": epochs,
        "evicted": evicted,
        "skipped_malformed": skipped,
        "restore_settlements": restores,
    }


# ── typed 指代解析 ────────────────────────────────────────────────────────

def resolve_view_ref(
    epochs: List[ViewEpoch],
    view_ref: str,
    *,
    cursor: Optional[ViewCursor] = None,
    anchors: Optional[Mapping[str, ViewAnchor]] = None,
) -> ViewResolution:
    """句柄 → 视图史代（纯函数；不可解析 → typed unresolvable，绝不随机挑）。

    词表：
    - ``previous``：上一张。基准裁决（确定性、无环）：
      ① 无游标或游标失效 → 最新代的列表相邻更旧代；
      ② 游标在场且无更新活动（最新代 ≤ 恢复时点基准）→ 从游标位置继续
      向旧单调游走（恢复导航无 ping-pong）；
      ③ 游标在场且最新代紧随恢复时点基准（恢复后首次手动导航）→ 用户刚
      离开的恢复目标即「上一张」。
    - ``next``：更新的一张（只在游标在场且仍有更新代时可解析）。
    - ``<epoch_seq>``：指定代（数字，≤20 字符）。
    - ``anchor:<label>``：命名锚点（名称不是身份：0 命中 → unknown_anchor；
      多命中 → anchor_ambiguous + 候选，绝不随机挑）。
    """
    ref = str(view_ref or "").strip()
    if not epochs:
        return {"status": "unresolvable", "reason": VIEW_REF_REASON_EMPTY_HISTORY}

    def _epoch_at(seq: int) -> Optional[ViewEpoch]:
        return next((e for e in epochs if e["epoch_seq"] == seq), None)

    def _older_than(seq: int) -> Optional[ViewEpoch]:
        older = [e for e in epochs if e["epoch_seq"] < seq]
        return max(older, key=lambda e: e["epoch_seq"]) if older else None

    def _newer_than(seq: int) -> Optional[ViewEpoch]:
        newer = [e for e in epochs if e["epoch_seq"] > seq]
        return min(newer, key=lambda e: e["epoch_seq"]) if newer else None

    if ref == "previous":
        newest = max(epochs, key=lambda e: e["epoch_seq"])
        adjacent_older = _older_than(newest["epoch_seq"])
        target: Optional[ViewEpoch] = adjacent_older
        if cursor is not None:
            cursor_epoch = _epoch_at(int(cursor.epoch_seq))
            if cursor_epoch is not None:
                if newest["epoch_seq"] <= int(cursor.base_seq or 0):
                    # 无新活动（最新代 ≤ 恢复时点基准）：从游标位置继续
                    # 向旧单调游走 —— 恢复导航无 ping-pong。
                    target = _older_than(int(cursor.epoch_seq))
                elif (
                    adjacent_older is not None
                    and adjacent_older["epoch_seq"] == int(cursor.base_seq)
                ):
                    # 恢复后首次手动导航：用户刚离开的正是恢复目标视图，
                    # 「上一张」= 该恢复目标（而非列表相邻代）。
                    target = cursor_epoch
                # 其余（恢复后多次导航）：常规列表相邻更旧代。
        if target is None:
            return {"status": "unresolvable", "reason": VIEW_REF_REASON_NO_OLDER_VIEW}
        return {"status": "ok", "epoch": target}
    if ref == "next":
        if cursor is None:
            return {"status": "unresolvable", "reason": VIEW_REF_REASON_NO_CURSOR}
        cursor_epoch = _epoch_at(int(cursor.epoch_seq))
        if cursor_epoch is None:
            return {"status": "unresolvable", "reason": VIEW_REF_REASON_EPOCH_UNAVAILABLE}
        # 恢复后用户又手动前进（出现比恢复时点基准更新的代）：前进链已被
        # 手动导航覆盖 —— 如实不可解析（不绕回旧代假装前进，P2-1）。
        newest_seq = max(e["epoch_seq"] for e in epochs)
        if cursor.base_seq and newest_seq > int(cursor.base_seq):
            return {"status": "unresolvable", "reason": VIEW_REF_REASON_NO_NEWER_VIEW}
        target = _newer_than(int(cursor.epoch_seq))
        if target is None:
            return {"status": "unresolvable", "reason": VIEW_REF_REASON_NO_NEWER_VIEW}
        return {"status": "ok", "epoch": target}
    if len(ref) <= 20 and ref.isascii() and ref.isdigit():
        target = _epoch_at(int(ref))
        if target is None:
            return {"status": "unresolvable", "reason": VIEW_REF_REASON_EPOCH_UNAVAILABLE}
        return {"status": "ok", "epoch": target}
    if ref.startswith("anchor:"):
        label = ref[len("anchor:"):].strip()
        if not label or anchors is None:
            return {"status": "unresolvable", "reason": VIEW_REF_REASON_UNKNOWN_ANCHOR}
        matches = [a for a in anchors.values() if a.label == label]
        if not matches:
            return {"status": "unresolvable", "reason": VIEW_REF_REASON_UNKNOWN_ANCHOR}
        if len(matches) > 1:
            candidates = [
                {"anchor_id": a.anchor_id, "label": a.label,
                 "epoch_seq": a.epoch["epoch_seq"], "note": a.note[:64]}
                for a in sorted(matches, key=lambda x: x.epoch["epoch_seq"])
            ]
            return {
                "status": "unresolvable",
                "reason": VIEW_REF_REASON_ANCHOR_AMBIGUOUS,
                "candidates": candidates,
            }
        anchor = matches[0]
        target = _epoch_at(anchor.epoch["epoch_seq"])
        if target is None:
            # 环淘汰后自动史里已无该代 —— 锚点自带冻结快照仍可恢复相机
            # （快照面），但活体代引用如实缺失。
            return {
                "status": "ok",
                "anchor_id": anchor.anchor_id,
                "epoch": {
                    "epoch_seq": anchor.epoch["epoch_seq"],
                    "origin": anchor.epoch["origin"],
                    "camera": dict(anchor.epoch["camera"]),
                    "bounds": anchor.epoch["bounds"],
                    "crosses_antimeridian": anchor.epoch["crosses_antimeridian"],
                    "map_revision": anchor.epoch["map_revision"],
                    "selection_epoch_seq": None,
                    "camera_quality": anchor.epoch["camera_quality"],
                },
            }
        return {"status": "ok", "epoch": target, "anchor_id": anchor.anchor_id}
    return {"status": "unresolvable", "reason": VIEW_REF_REASON_UNKNOWN_REF}


# ── 锚点/游标注册表（IO 层；map_state 独立键 + 会话锁写）─────────────────

class ViewHistoryError(Exception):
    """typed 错误（code 封闭词表；路由/工具层映射，绝不静默）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


def mint_anchor_id(session_id: str) -> str:
    """确定性可读 id：``vwa-{sid8}-{short}``（短随机段防并发撞）。"""
    return f"vwa-{session_id[:8]}-{secrets.token_hex(3)}"


def _epoch_snapshot(epoch: Mapping[str, object]) -> ViewAnchorRecord:
    return {
        "epoch_seq": int(epoch.get("epoch_seq") or 0),  # type: ignore[arg-type]
        "origin": str(epoch.get("origin") or "user"),
        "camera": dict(epoch.get("camera") or {}),  # type: ignore[arg-type]
        "bounds": epoch.get("bounds"),  # type: ignore[arg-type]
        "crosses_antimeridian": bool(epoch.get("crosses_antimeridian", False)),
        "map_revision": epoch.get("map_revision"),  # type: ignore[arg-type]
        "camera_quality": str(epoch.get("camera_quality") or "ok"),
    }


async def load_view_anchors(
    session_id: str,
    *,
    store: Any = None,
    corrupt: Optional[List[str]] = None,
) -> Dict[str, ViewAnchor]:
    """读锚点注册表 → {anchor_id: ViewAnchor}；坏条目跳过并披露。"""
    if store is None:
        from app.services.session_data import session_data_manager as store
    raw = await store.get_state_field(session_id, ANCHOR_REGISTRY_KEY)
    out: Dict[str, ViewAnchor] = {}
    if not isinstance(raw, dict):
        return out
    for entry_id, entry in raw.items():
        if not isinstance(entry, dict):
            if corrupt is not None:
                corrupt.append(f"{ANCHOR_REGISTRY_KEY}.{entry_id}:not_dict")
            continue
        try:
            parsed = ViewAnchor.model_validate(entry)
        except Exception:
            if corrupt is not None:
                corrupt.append(f"{ANCHOR_REGISTRY_KEY}.{entry_id}:schema")
            continue
        out[str(parsed.anchor_id)] = parsed
    return out


async def collect_data_revisions(
    session_id: str,
    *,
    store: Any = None,
    mapspec_store: Any = None,
    max_refs: int = 8,
) -> Dict[str, int]:
    """保存时刻的数据集版本快照（服务端权威；有界 ≤8 条）。

    来源 = 当前 MapSpec sources 绑定的 session ref descriptor
    ``content_revision``。读失败/缺席的 ref 如实跳过（不在快照里 = 该 ref
    不参与 pinned 校验，消费面据此如实披露）。
    """
    if store is None:
        from app.services.session_data import session_data_manager as store
    if mapspec_store is None:
        from app.services.mapspec.store import mapspec_store_instance as mapspec_store

    try:
        spec = await mapspec_store.get_mapspec(session_id)
    except Exception:  # noqa: BLE001 — 快照是增值面，失败 = 空快照
        spec = None
    sources = spec.get("sources") if isinstance(spec, dict) else None
    if not isinstance(sources, dict):
        return {}
    from app.services.mapspec_source import ref as source_ref

    revisions: Dict[str, int] = {}
    for source in sources.values():
        if len(revisions) >= max_refs:
            break
        if not isinstance(source, dict):
            continue
        host_ref = source_ref(source)
        if not isinstance(host_ref, str) or not host_ref.startswith("ref:"):
            continue
        desc_getter = getattr(store, "get_ref_descriptor", None)
        if not callable(desc_getter):
            continue
        try:
            descriptor = await desc_getter(session_id, host_ref) or {}
        except Exception:  # noqa: BLE001 — 单 ref 失败不拖垮快照
            continue
        revision = descriptor.get("content_revision")
        if isinstance(revision, (int, float)) and not isinstance(revision, bool):
            revisions[host_ref] = int(revision)
    return revisions


async def verify_pinned_data_revisions(
    session_id: str,
    data_revisions: Mapping[str, int],
    *,
    store: Any = None,
) -> Dict[str, Any]:
    """锚点快照 vs 当前 descriptor 逐 ref 对账（typed 结论，不猜）。

    全部一致 → ``{"pinned": True}``；任一漂移/缺失 →
    ``{"pinned": False, "drifted": [...], "missing": [...]}``（消费面转
    typed data_version_unavailable + 替代 —— 绝不静默换数据）。
    """
    if store is None:
        from app.services.session_data import session_data_manager as store

    desc_getter = getattr(store, "get_ref_descriptor", None)
    drifted: List[str] = []
    missing: List[str] = []
    for ref_id, revision in list(data_revisions.items())[:8]:
        if not callable(desc_getter):
            missing.append(ref_id)
            continue
        try:
            descriptor = await desc_getter(session_id, ref_id) or {}
        except Exception:  # noqa: BLE001 — 读失败 = 不可验证（fail-closed）
            missing.append(ref_id)
            continue
        current = descriptor.get("content_revision")
        if not isinstance(current, (int, float)) or isinstance(current, bool):
            missing.append(ref_id)
        elif int(current) != int(revision):
            drifted.append(ref_id)
    if drifted or missing:
        return {"pinned": False, "drifted": drifted, "missing": missing}
    return {"pinned": True}


async def save_view_anchor(
    session_id: str,
    *,
    label: str,
    epoch: Mapping[str, object],
    note: str = "",
    created_at_seq: int = 0,
    data_revisions: Optional[Mapping[str, int]] = None,
    store: Any = None,
) -> ViewAnchor:
    """持锁保存锚点（容量检查；超限 typed 拒绝）。

    ``data_revisions``：调用方传入的保存时刻数据集版本快照（服务端收集，
    ≤8 条；None = 不 pin 数据 —— 消费面 pinned 语义如实降级）。
    """
    if store is None:
        from app.services.session_data import session_data_manager as store
    from app.services.distributed_lock import session_lock_registry

    bounded_revisions = {
        str(ref)[:128]: int(rev)
        for ref, rev in list((data_revisions or {}).items())[:8]
        if isinstance(rev, (int, float)) and not isinstance(rev, bool)
    }
    anchor = ViewAnchor(
        anchor_id=mint_anchor_id(session_id),
        label=str(label or "").strip()[:64],
        note=str(note or "").strip()[:160],
        epoch=_epoch_snapshot(epoch),
        data_revisions=bounded_revisions,
        created_at_seq=int(created_at_seq or 0),
    )
    async with session_lock_registry.lock(session_id):
        entries = await load_view_anchors(session_id, store=store)
        if len(entries) >= MAX_VIEW_ANCHORS:
            raise ViewHistoryError(
                "view_anchor_limit",
                f"视图锚点已达上限 {MAX_VIEW_ANCHORS}（先删除不再需要的锚点）",
            )
        entries[anchor.anchor_id] = anchor
        await store.set_map_state(
            session_id, ANCHOR_REGISTRY_KEY,
            {eid: m.model_dump(mode="json") for eid, m in entries.items()},
        )
    return anchor


async def delete_view_anchor(
    session_id: str,
    anchor_id: str,
    *,
    store: Any = None,
) -> bool:
    """持锁删除锚点（只影响锚点本身，绝不触数据 artifact）；不存在 → False。"""
    if store is None:
        from app.services.session_data import session_data_manager as store
    from app.services.distributed_lock import session_lock_registry

    async with session_lock_registry.lock(session_id):
        entries = await load_view_anchors(session_id, store=store)
        if str(anchor_id) not in entries:
            return False
        entries.pop(str(anchor_id), None)
        await store.set_map_state(
            session_id, ANCHOR_REGISTRY_KEY,
            {eid: m.model_dump(mode="json") for eid, m in entries.items()},
        )
        return True


async def load_view_cursor(session_id: str, *, store: Any = None) -> Optional[ViewCursor]:
    if store is None:
        from app.services.session_data import session_data_manager as store
    raw = await store.get_state_field(session_id, CURSOR_REGISTRY_KEY)
    if not isinstance(raw, dict):
        return None
    try:
        return ViewCursor.model_validate(raw)
    except Exception:
        return None


async def save_view_cursor(
    session_id: str,
    epoch_seq: int,
    *,
    base_seq: int = 0,
    store: Any = None,
) -> ViewCursor:
    """持锁写入导航游标（restore 落定调用；单条覆盖）。

    ``base_seq`` = 恢复动作发生时的最新代（previous 的基准裁决依据）。
    """
    if store is None:
        from app.services.session_data import session_data_manager as store
    from app.services.distributed_lock import session_lock_registry

    cursor = ViewCursor(epoch_seq=int(epoch_seq), base_seq=int(base_seq))
    async with session_lock_registry.lock(session_id):
        await store.set_map_state(
            session_id, CURSOR_REGISTRY_KEY, cursor.model_dump(mode="json"))
    return cursor


# 有界论证（用户旅程 + 字节预算）：
# - 自动史 8 代 × ~400B ≈ 3.2KB 投影面 —— 覆盖「回到上一张/上两张」的真实
#   节奏；更早视图被环淘汰即如实消失（dropped/evicted 披露），不假装全量。
# - 锚点 12 × ≤1KB ≈ 12KB map_state 上限 —— 用户显式资产，容量超限 typed
#   拒绝（先删后存），不静默淘汰（与自动史的淘汰披露语义分级）。
# - 无 TTL（序号驱动 + 会话生命周期内有界）；不逐帧写库（投影纯读环）。
