"""View History 投影/解析单测（GOAL-20261128-04 WP1）。

纪律对齐：与生产共用 ``apply_event``（摄入）+ ``project_view_history``
（投影）—— 非平行实现；乱序/重复/掉线 property test 以 server_seq 为
oracle；确定性（无 wall-clock/随机）双跑逐位一致。
"""
from __future__ import annotations

import json
import random
from copy import deepcopy
from pathlib import Path

import pytest

from app.services.gis_harness.interaction_ir.contracts import (
    LedgerState,
    normalize_payload,
)
from app.services.gis_harness.interaction_ir.ingest import apply_event
from app.services.gis_situation.view_history import (
    MAX_VIEW_EPOCHS,
    VIEW_REF_REASON_ANCHOR_AMBIGUOUS,
    VIEW_REF_REASON_EMPTY_HISTORY,
    VIEW_REF_REASON_EPOCH_UNAVAILABLE,
    VIEW_REF_REASON_NO_CURSOR,
    VIEW_REF_REASON_NO_NEWER_VIEW,
    VIEW_REF_REASON_NO_OLDER_VIEW,
    VIEW_REF_REASON_UNKNOWN_ANCHOR,
    VIEW_REF_REASON_UNKNOWN_REF,
    ViewAnchor,
    ViewCursor,
    project_view_history,
    resolve_view_ref,
)

# ── 工具 ──────────────────────────────────────────────────────────────────


def _viewport(seq_event: int, *, center, zoom, bounds=None, origin=None,
             revision=None, bearing=None, pitch=None) -> dict:
    payload = {"center": center, "zoom": zoom}
    if bounds is not None:
        payload["bounds"] = bounds
    if origin is not None:
        payload["origin"] = origin
    if revision is not None:
        payload["map_revision"] = revision
    if bearing is not None:
        payload["bearing"] = bearing
    if pitch is not None:
        payload["pitch"] = pitch
    return {
        "event_id": f"vh-{seq_event:04d}",
        "client_instance_id": "tab-vh0001",
        "client_seq": seq_event,
        "kind": "viewport_settled",
        "payload": payload,
    }


def _select(seq_event: int, ids: list[str]) -> dict:
    return {
        "event_id": f"sel-{seq_event:04d}",
        "client_instance_id": "tab-vh0001",
        "client_seq": seq_event,
        "kind": "feature_selected",
        "payload": {"layer_id": "schools", "selected_ids": ids,
                    "matched_count": len(ids)},
    }


def _deselect_all(seq_event: int) -> dict:
    return {
        "event_id": f"des-{seq_event:04d}",
        "client_instance_id": "tab-vh0001",
        "client_seq": seq_event,
        "kind": "feature_deselected",
        "payload": {},
    }


def _fold(events: list[dict]) -> LedgerState:
    state = LedgerState()
    for raw in events:
        apply_event(state, dict(raw))
    return state


CHENGDU = [104.065, 30.659]
WUHOU = [104.043, 30.642]
JINJIANG = [104.083, 30.664]
CHENGDU_BOUNDS = [103.85, 30.55, 104.25, 30.85]
WUHOU_BOUNDS = [103.95, 30.55, 104.08, 30.72]
JINJIANG_BOUNDS = [104.02, 30.58, 104.18, 30.75]


# ── 投影：显著性合并 / provenance / 有界 ─────────────────────────────────


def test_significant_moves_open_epochs_and_micro_moves_merge():
    events = [
        _viewport(1, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS),
        # 微动（同一手势多次 flush）：位移 << 25% span，zoom 同档 → 原地更新
        _viewport(2, center=[104.070, 30.662], zoom=10.1, bounds=CHENGDU_BOUNDS),
        _viewport(3, center=[104.072, 30.663], zoom=10.2, bounds=CHENGDU_BOUNDS),
        # 显著移动：武侯区（中心位移 > 25% span）→ 开新代
        _viewport(4, center=WUHOU, zoom=12.0, bounds=WUHOU_BOUNDS),
    ]
    result = project_view_history([r for r in _fold(events).events])
    assert result["skipped_malformed"] == 0
    assert result["restore_settlements"] == 0
    assert len(result["epochs"]) == 2
    newest, oldest = result["epochs"]
    # 新 → 旧输出；最新代相机是最后一次微动的终态
    assert newest["epoch_seq"] == 4
    assert newest["camera"]["center"] == WUHOU
    assert oldest["epoch_seq"] == 1
    # 微动合并进开代：相机更新为最新终态、epoch_seq 保持开代序号
    assert oldest["camera"]["center"] == [104.072, 30.663]
    assert oldest["camera"]["zoom"] == pytest.approx(10.2)


def test_restore_settlement_never_opens_or_mutates_epochs():
    events = [
        _viewport(1, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS),
        _viewport(2, center=WUHOU, zoom=12.0, bounds=WUHOU_BOUNDS),
        # 历史恢复导航落定：不开新代，也不更新当前代相机
        _viewport(3, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS,
                  origin="restore"),
        _viewport(4, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS,
                  origin="restore"),
    ]
    result = project_view_history(_fold(events).events)
    assert result["restore_settlements"] == 2
    assert len(result["epochs"]) == 2
    assert result["epochs"][0]["epoch_seq"] == 2
    assert result["epochs"][0]["camera"]["center"] == WUHOU


def test_agent_origin_recorded_and_legacy_events_default_user():
    events = [
        _viewport(1, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS),
        # Agent 相机命令落定（程序性移动显式申报）→ 显著移动开新代
        _viewport(2, center=JINJIANG, zoom=13.0, bounds=JINJIANG_BOUNDS,
                  origin="agent"),
    ]
    epochs = project_view_history(_fold(events).events)["epochs"]
    assert [e["origin"] for e in epochs] == ["agent", "user"]
    # 旧事件（无 origin 键）缺席 = user（摄入层已收敛缺席 → 投影默认）
    bare = {
        "event_id": "vh-legacy", "client_instance_id": "t", "client_seq": 1,
        "kind": "viewport_settled",
        "payload": {"center": CHENGDU, "zoom": 8.0},
    }
    assert project_view_history([bare])["epochs"][0]["origin"] == "user"


def test_malformed_viewport_skipped_with_disclosure():
    events = [
        _viewport(1, center=CHENGDU, zoom=10.0),
        # center 非 2 元 → 跳过
        {"event_id": "vh-0002", "client_instance_id": "t", "client_seq": 2,
         "kind": "viewport_settled", "payload": {"center": [104.0], "zoom": 10.0}},
        # zoom 非数值 → 跳过
        {"event_id": "vh-0003", "client_instance_id": "t", "client_seq": 3,
         "kind": "viewport_settled", "payload": {"center": CHENGDU, "zoom": "12"}},
    ]
    result = project_view_history(events)
    assert result["skipped_malformed"] == 2
    assert len(result["epochs"]) == 1


def test_bounded_eviction_disclosed():
    events = []
    for i in range(1, MAX_VIEW_EPOCHS + 4):  # 11 次显著移动 → 淘汰 3 代
        events.append(_viewport(
            i, center=[104.0 + i * 0.5, 30.6], zoom=10.0 + i,
            bounds=[104.0 + i * 0.5, 30.5, 104.3 + i * 0.5, 30.8]))
    result = project_view_history(_fold(events).events)
    assert result["evicted"] == 3
    assert len(result["epochs"]) == MAX_VIEW_EPOCHS
    seqs = [e["epoch_seq"] for e in result["epochs"]]
    assert seqs == sorted(seqs, reverse=True)
    assert min(seqs) == 4  # 最旧 3 代被淘汰


def test_selection_epoch_reference_tracked_and_cleared():
    events = [
        _select(1, ["s1", "s2"]),
        _viewport(2, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS),
        _viewport(3, center=WUHOU, zoom=12.0, bounds=WUHOU_BOUNDS),
        _deselect_all(4),
        _viewport(5, center=JINJIANG, zoom=13.0, bounds=JINJIANG_BOUNDS),
    ]
    epochs = project_view_history(_fold(events).events)["epochs"]
    by_seq = {e["epoch_seq"]: e for e in epochs}
    assert by_seq[2]["selection_epoch_seq"] == 1
    assert by_seq[3]["selection_epoch_seq"] == 1
    assert by_seq[5]["selection_epoch_seq"] is None  # 清除后如实 None


def test_antimeridian_and_extreme_camera_disclosed_degraded():
    events = [
        # 跨反子午线框（w>e）
        _viewport(1, center=[179.5, 30.0], zoom=10.0,
                  bounds=[179.0, 29.0, -179.5, 31.0]),
        # 极端 zoom out
        _viewport(2, center=[0.0, 0.0], zoom=1.0, bounds=[-170, -80, 170, 80]),
    ]
    epochs = project_view_history(events)["epochs"]
    assert epochs[1]["crosses_antimeridian"] is True
    assert epochs[1]["camera_quality"] == "degraded"
    assert epochs[0]["camera_quality"] == "degraded"  # zoom=1 < CAMERA_ZOOM_MIN


# ── property test：乱序/重复/掉线 ≡ server_seq oracle ────────────────────


def test_projection_order_duplicate_gap_oracle():
    base = [
        _viewport(1, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS),
        _select(2, ["a", "b"]),
        _viewport(3, center=WUHOU, zoom=12.0, bounds=WUHOU_BOUNDS),
        _viewport(4, center=[104.045, 30.644], zoom=12.05, bounds=WUHOU_BOUNDS),
        _viewport(5, center=JINJIANG, zoom=13.0, bounds=JINJIANG_BOUNDS,
                  origin="agent"),
        _viewport(6, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS,
                  origin="restore"),
        _viewport(7, center=[110.0, 32.0], zoom=9.0, bounds=[108, 30, 112, 34]),
    ]
    canonical = project_view_history(_fold(deepcopy(base)).events)

    rng = random.Random(20261128)
    # 乱序：先按规范序 fold 铸造 server_seq（摄入顺序即真相），再打乱环内
    # 记录 —— 投影层按 server_seq 排序收敛同一投影（oracle：server_seq）。
    folded_records = list(_fold(deepcopy(base)).events)
    for _ in range(20):
        noisy = deepcopy(folded_records)
        rng.shuffle(noisy)
        assert project_view_history(noisy) == canonical
        # 重复记录：同一条视口事实重复出现不改变**代列表**（真实环已由
        # 摄入去重；计数器如实反映输入，不在 oracle 域内）
        dup = deepcopy(noisy)
        dup.insert(rng.randrange(len(dup) + 1), deepcopy(noisy[0]))
        assert project_view_history(dup)["epochs"] == canonical["epochs"]

    for _ in range(10):
        # 掉线（删除一条中间事件）：投影必须良构 —— 诚实缺席、不崩、单调
        gapped_records = deepcopy(folded_records)
        gapped_records.pop(rng.randrange(2, len(gapped_records)))
        result = project_view_history(gapped_records)
        seqs = [e["epoch_seq"] for e in result["epochs"]]
        assert seqs == sorted(seqs, reverse=True)
        assert len(result["epochs"]) <= len(canonical["epochs"])


def test_projection_deterministic_double_run():
    events = [
        _viewport(1, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS),
        _viewport(2, center=WUHOU, zoom=12.0, bounds=WUHOU_BOUNDS),
        _viewport(3, center=CHENGDU, zoom=10.0, origin="restore"),
    ]
    assert (project_view_history(events) == project_view_history(events))


# ── 摄入词表：origin 枚举收敛 / map_revision 有界 ─────────────────────────


def test_normalize_viewport_origin_enum_and_revision_bounds():
    ok = normalize_payload("viewport_settled", {
        "center": CHENGDU, "zoom": 10.0, "origin": "agent", "map_revision": 7,
    })
    assert ok is not None
    assert ok["origin"] == "agent"
    assert ok["map_revision"] == 7
    # 词表外 origin → 丢键（缺席=user 兼容），不猜写
    bad = normalize_payload("viewport_settled", {
        "center": CHENGDU, "zoom": 10.0, "origin": "system",
    })
    assert bad is not None and "origin" not in bad
    # 越域/负数 revision → 丢键
    for rev in (-1, 10_000_001, "x", True):
        dropped = normalize_payload("viewport_settled", {
            "center": CHENGDU, "zoom": 10.0, "map_revision": rev,
        })
        assert dropped is not None and "map_revision" not in dropped, rev


# ── 解析器 ────────────────────────────────────────────────────────────────


def _epoch(seq: int, origin: str = "user") -> dict:
    return {
        "epoch_seq": seq, "origin": origin,
        "camera": {"center": [104.0 + seq, 30.6], "zoom": 10.0},
        "bounds": [104.0 + seq, 30.5, 104.2 + seq, 30.8],
        "crosses_antimeridian": False, "map_revision": 5,
        "selection_epoch_seq": None, "camera_quality": "ok",
    }


def _anchor(aid: str, label: str, seq: int) -> ViewAnchor:
    return ViewAnchor(
        anchor_id=aid, label=label,
        epoch={
            "epoch_seq": seq, "origin": "user",
            "camera": {"center": [104.0, 30.6], "zoom": 10.0},
            "bounds": [104.0, 30.5, 104.2, 30.8],
            "crosses_antimeridian": False, "map_revision": 5,
            "camera_quality": "ok",
        },
        created_at_seq=seq,
    )


class TestResolveViewRef:
    EPOCHS = [_epoch(3), _epoch(7), _epoch(11)]  # 新 → 旧

    def test_empty_history(self):
        r = resolve_view_ref([], "previous")
        assert r["status"] == "unresolvable"
        assert r["reason"] == VIEW_REF_REASON_EMPTY_HISTORY

    def test_previous_from_newest(self):
        r = resolve_view_ref(self.EPOCHS, "previous")
        assert r["status"] == "ok" and r["epoch"]["epoch_seq"] == 7

    def test_previous_after_restore_walks_monotonically_older(self):
        # 恢复到代 7（恢复时点基准 = 最新代 11）：无新活动时相对游标向旧走
        cursor = ViewCursor(epoch_seq=7, base_seq=11)
        r = resolve_view_ref(self.EPOCHS, "previous", cursor=cursor)
        assert r["status"] == "ok" and r["epoch"]["epoch_seq"] == 3
        # 走到最旧后如实不可解析（不绕环、不随机挑）
        cursor_top = ViewCursor(epoch_seq=3, base_seq=11)
        r2 = resolve_view_ref(self.EPOCHS, "previous", cursor=cursor_top)
        assert r2["status"] == "unresolvable"
        assert r2["reason"] == VIEW_REF_REASON_NO_OLDER_VIEW

    def test_previous_user_activity_supersedes_stale_cursor(self):
        # 恢复（到 7，基准 11）后首次手动导航出代 13：用户刚离开的正是
        # 恢复目标视图 →「上一张」= 恢复目标（非列表相邻代 11）。
        epochs = self.EPOCHS + [_epoch(13)]
        r = resolve_view_ref(
            epochs, "previous", cursor=ViewCursor(epoch_seq=7, base_seq=11))
        assert r["status"] == "ok" and r["epoch"]["epoch_seq"] == 7
        # 恢复后第二次导航（17）：常规列表相邻更旧代（13）。
        epochs2 = epochs + [_epoch(17)]
        r2 = resolve_view_ref(
            epochs2, "previous", cursor=ViewCursor(epoch_seq=7, base_seq=11))
        assert r2["status"] == "ok" and r2["epoch"]["epoch_seq"] == 13

    def test_oldest_previous_unresolvable(self):
        epochs = [_epoch(3)]
        r = resolve_view_ref(epochs, "previous")
        assert r["reason"] == VIEW_REF_REASON_NO_OLDER_VIEW

    def test_next_requires_cursor(self):
        r = resolve_view_ref(self.EPOCHS, "next")
        assert r["reason"] == VIEW_REF_REASON_NO_CURSOR

    def test_next_walks_toward_present(self):
        r = resolve_view_ref(
            self.EPOCHS, "next", cursor=ViewCursor(epoch_seq=3, base_seq=11))
        assert r["status"] == "ok" and r["epoch"]["epoch_seq"] == 7
        r_top = resolve_view_ref(
            self.EPOCHS, "next", cursor=ViewCursor(epoch_seq=11, base_seq=11))
        assert r_top["reason"] == VIEW_REF_REASON_NO_NEWER_VIEW

    def test_epoch_seq_exact_and_unavailable(self):
        assert resolve_view_ref(self.EPOCHS, "7")["epoch"]["epoch_seq"] == 7
        assert resolve_view_ref(self.EPOCHS, "99")["reason"] == VIEW_REF_REASON_EPOCH_UNAVAILABLE

    def test_unknown_ref(self):
        assert resolve_view_ref(self.EPOCHS, "nonsense")["reason"] == VIEW_REF_REASON_UNKNOWN_REF

    def test_anchor_resolution(self):
        anchors = {"a1": _anchor("a1", "武侯学区", 7)}
        r = resolve_view_ref(self.EPOCHS, "anchor:武侯学区", anchors=anchors)
        assert r["status"] == "ok" and r["epoch"]["epoch_seq"] == 7
        assert r["anchor_id"] == "a1"

    def test_anchor_unknown_and_ambiguous(self):
        anchors = {"a1": _anchor("a1", "我的视图", 3), "a2": _anchor("a2", "我的视图", 7)}
        r = resolve_view_ref(self.EPOCHS, "anchor:我的视图", anchors=anchors)
        assert r["reason"] == VIEW_REF_REASON_ANCHOR_AMBIGUOUS
        assert [c["anchor_id"] for c in r["candidates"]] == ["a1", "a2"]
        assert resolve_view_ref(
            self.EPOCHS, "anchor:不存在", anchors=anchors
        )["reason"] == VIEW_REF_REASON_UNKNOWN_ANCHOR

    def test_anchor_evicted_uses_frozen_snapshot(self):
        anchors = {"a1": _anchor("a1", "旧视图", 100)}  # 自动史中无 seq=100
        r = resolve_view_ref(self.EPOCHS, "anchor:旧视图", anchors=anchors)
        assert r["status"] == "ok"
        assert r["epoch"]["epoch_seq"] == 100  # 冻结快照（诚实：selection 引用缺失）
        assert r["epoch"]["selection_epoch_seq"] is None


# ── 回放语料（与生产摄入共用 apply_event）────────────────────────────────

VH_CORPUS_DIR = (
    Path(__file__).resolve().parent / "view_history_corpus"
)
VH_SCENARIOS = sorted(VH_CORPUS_DIR.glob("*.json"))


def _partial_match(actual, expected, path=""):
    if isinstance(expected, dict):
        assert isinstance(actual, dict), f"{path}: expect dict"
        for key, value in expected.items():
            assert key in actual, f"{path}: missing key {key!r}"
            _partial_match(actual[key], value, f"{path}.{key}")
        return
    if isinstance(expected, list):
        assert isinstance(actual, list), f"{path}: expect list"
        assert len(actual) == len(expected), f"{path}: len mismatch"
        for i, (a, e) in enumerate(zip(actual, expected)):
            _partial_match(a, e, f"{path}[{i}]")
        return
    assert actual == expected, f"{path}: {actual!r} != {expected!r}"


@pytest.mark.parametrize("scenario_path", VH_SCENARIOS, ids=lambda p: p.stem)
def test_view_history_corpus(scenario_path: Path):
    scenario = json.loads(scenario_path.read_text(encoding="utf-8"))
    state = LedgerState()
    for event in scenario.get("events") or []:
        apply_event(state, dict(event))
    result = project_view_history(state.events)
    expect = scenario.get("expect", {})
    _partial_match(
        {k: result[k] for k in ("epochs", "evicted", "skipped_malformed",
                                "restore_settlements")},
        expect, scenario_path.stem,
    )
    # 双跑逐位一致（确定性）
    state2 = LedgerState()
    for event in scenario.get("events") or []:
        apply_event(state2, dict(event))
    assert project_view_history(state2.events) == result


def test_view_history_corpus_present():
    assert len(VH_SCENARIOS) >= 3


def test_slow_incremental_drift_opens_epoch():
    """P2-2 回归：显著性基线 = 开代相机 —— 增量式缓慢平移（每步 ~8% span）
    累计跨越超过 25% 后必须开新代（基线不随微动推进）。"""
    events = []
    # span = 1.0 度（bounds [0,0,1,1]），每步位移 0.08（8% < 25%）
    for i in range(1, 8):
        center = [0.5 + i * 0.08, 0.5]
        events.append(_viewport(i, center=center, zoom=10.0, bounds=[0.0, 0.0, 1.0, 1.0]))
    result = project_view_history(events)
    # 开代基线固定在 (0.58, 0.5)（第 1 步）：第 4 步累计位移 0.32 > 25% 开新代
    seqs = [e["epoch_seq"] for e in result["epochs"]]
    assert len(seqs) >= 2, f"slow drift must open a new epoch, got {seqs}"
    assert result["epochs"][0]["camera"]["center"][0] == pytest.approx(0.5 + 7 * 0.08)


def test_next_invalidated_by_manual_forward_navigation():
    """P2-1 回归：恢复后用户又手动前进（出现比 base 更新的代）→ next 如实
    不可解析（不绕回旧代假装前进）。"""
    epochs = [_epoch(3), _epoch(7), _epoch(11), _epoch(13)]
    r = resolve_view_ref(epochs, "next", cursor=ViewCursor(epoch_seq=7, base_seq=11))
    assert r["status"] == "unresolvable"
    assert r["reason"] == VIEW_REF_REASON_NO_NEWER_VIEW


def test_selection_dwell_backfill_to_newest_epoch():
    """P2-4 回归：开代之后的框选属于当前代停留期（回填到最新代）。"""
    events = [
        _viewport(1, center=CHENGDU, zoom=10.0, bounds=CHENGDU_BOUNDS),
        _select(2, ["s1", "s2"]),
    ]
    epochs = project_view_history(_fold(events).events)["epochs"]
    assert epochs[0]["epoch_seq"] == 1
    assert epochs[0]["selection_epoch_seq"] == 2  # 停留期内的选择归属当前代


def test_south_north_bounds_normalized():
    """P3 回归：s>n 视为坐标序抖动，规范化交换（不丢弃合法范围）。"""
    events = [_viewport(1, center=CHENGDU, zoom=10.0, bounds=[103.85, 30.85, 104.25, 30.55])]
    epochs = project_view_history(events)["epochs"]
    assert epochs[0]["bounds"] == [103.85, 30.55, 104.25, 30.85]
    assert epochs[0]["camera_quality"] == "ok"
