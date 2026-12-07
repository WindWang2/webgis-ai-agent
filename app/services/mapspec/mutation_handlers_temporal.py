"""Temporal / frame-product mutation handlers（GOAL-20261206-P1 WP7e 拆分）。

从 mutation_handlers.py 按域拆出：SetTime / SetTemporalView / SetFrameProduct
三个 handler 与两个 terminal-error helper。mutation_registry 经
``mutation_handlers`` 的 re-export 继续以 ``_h._handle_*`` 访问，注册表与
测试零改动。
"""
from __future__ import annotations

from typing import Union

from app.services.mapspec.mutation_contracts import (
    MapSpecResult,
    MutationContext,
    MutationPlan,
)

#: handler 正常产出 candidate 计划；终局拒绝直接返回 MapSpecResult。
HandlerOut = Union[MutationPlan, MapSpecResult]


async def _handle_settime(ctx: MutationContext) -> HandlerOut:
    """SetTimeIntent 分支体（逐字迁移，见模块 docstring 的适配清单）。"""
    loaded = ctx.loaded
    intent = ctx.intent

    # V3 COW: time-only mutation, shallow copy + copy touched branch
    mapspec = {**loaded} if loaded else {}
    time_cfg = dict(
        mapspec.get(
            "time",
            {
                "enabled": True,
                "field": "timestamp",
                "type": "continuous",
                "extent": [],
                "current": None,
                "step": 1.0,
                "speed": 1.0,
            },
        )
    )
    if intent.enabled is not None:
        time_cfg["enabled"] = intent.enabled
    if intent.field is not None:
        time_cfg["field"] = intent.field
    if intent.type is not None:
        time_cfg["type"] = intent.type
    if intent.extent is not None:
        time_cfg["extent"] = intent.extent
    if intent.current is not None:
        time_cfg["current"] = intent.current
    if intent.window is not None:
        time_cfg["window"] = intent.window
    if intent.playback is not None:
        # 回归（深度评审）：time_cfg 只是 time 分支的一层浅拷，playback
        # 子 dict 仍与 loaded["time"]["playback"] 共享引用 ——
        # setdefault().update() 会就地污染权威载入（连带污染 rollback
        # 快照，被拒变更经回滚落盘为 last-known-good）。新建 dict 合并。
        time_cfg["playback"] = {
            **(time_cfg.get("playback") or {}),
            **intent.playback,
        }
    if intent.step is not None:
        time_cfg["step"] = intent.step
    if intent.speed is not None:
        time_cfg["speed"] = intent.speed
    mapspec["time"] = time_cfg
    return MutationPlan(mapspec=mapspec)


def _temporal_terminal_error(ctx: MutationContext, msg: str, hint: str = "") -> MapSpecResult:
    return MapSpecResult(
        is_error=True,
        origin=ctx.origin,
        error_msg=msg,
        correction_hint=hint or "temporal 视图变更被拒绝；请先 temporal_view_bind 建立契约。",
    )


async def _handle_settemporalview(ctx: MutationContext) -> HandlerOut:
    """SetTemporalViewIntent 分支体（GOAL 03 时态控制层）。

    写入面 mapspec["temporal"]（v1.8 TemporalViewContract.v1）；与幽灵
    ``time`` 分支互不触碰（temporal 是唯一被消费的时态真相）。COW：顶层
    浅拷 + temporal 分支整体新建（不与 loaded 共享子结构）。config/patch
    均经 MapSpecTemporalConfig 复验 —— 坏契约终局拒绝（is_error），绝不
    落盘半合法文档。
    """
    from pydantic import ValidationError

    from app.lib.cartography.mapspec_schema import MapSpecTemporalConfig

    loaded = ctx.loaded
    intent = ctx.intent
    mapspec = {**loaded} if loaded else {}

    if intent.remove:
        if "temporal" not in mapspec:
            return MapSpecResult(
                is_error=False, origin=ctx.origin,
                warnings=["temporal 未绑定，remove 为 no-op"],
            )
        mapspec.pop("temporal", None)
        return MutationPlan(mapspec=mapspec)

    if intent.config is not None:
        try:
            cfg = MapSpecTemporalConfig.model_validate(intent.config)
        except ValidationError as exc:
            return _temporal_terminal_error(
                ctx, f"temporal 契约不合法：{exc.errors()[0].get('msg', 'invalid')}"
            )
        mapspec["temporal"] = cfg.model_dump(mode="json")
        return MutationPlan(mapspec=mapspec)

    if intent.patch is not None:
        existing = mapspec.get("temporal")
        if not isinstance(existing, dict) or not existing:
            return _temporal_terminal_error(ctx, "temporal 未绑定，无法增量控制")
        merged = {**existing}
        # P0 修正（user-wins 生产路径）：REST 用户面（origin=user）的光标类
        # patch（seek/step/play/pause/rate）在此统一置 user_pinned=True ——
        # 用户手动操作即固定，后续 agent 光标控制被 service 守卫拒绝。
        # 显式 user_pinned 键（如用户 unpin）不在此覆盖。
        if ctx.origin == "user" and "user_pinned" not in intent.patch:
            _moves_cursor = any(k in intent.patch for k in
                                ("cursor_frame", "playback"))
            if _moves_cursor:
                merged["user_pinned"] = True
        playback_patch = intent.patch.get("playback")
        if isinstance(playback_patch, dict) and isinstance(merged.get("playback"), dict):
            merged["playback"] = {**merged["playback"], **playback_patch}
        elif playback_patch is not None:
            merged["playback"] = playback_patch
        for key, value in intent.patch.items():
            if key == "playback":
                continue
            merged[key] = value
        try:
            cfg = MapSpecTemporalConfig.model_validate(merged)
        except ValidationError as exc:
            return _temporal_terminal_error(
                ctx, f"temporal 增量控制后契约不合法：{exc.errors()[0].get('msg', 'invalid')}"
            )
        mapspec["temporal"] = cfg.model_dump(mode="json")
        return MutationPlan(mapspec=mapspec)

    return _temporal_terminal_error(
        ctx, "SetTemporalViewIntent 需要 config/patch/remove 之一"
    )


def _frame_product_terminal_error(ctx: MutationContext, msg: str, hint: str = "") -> MapSpecResult:
    return MapSpecResult(
        is_error=True,
        origin=ctx.origin,
        error_msg=msg,
        correction_hint=hint or "frame_product 变更被拒绝；请先 frame_product_bind 建立产品契约。",
    )


async def _handle_setframeproduct(ctx: MutationContext) -> HandlerOut:
    """SetFrameProductIntent 分支体（G15 多画幅产品层）。

    写入面 mapspec["frame_product"]（v2.0 FrameProductContract.v1）。COW：
    顶层浅拷 + frame_product 分支整体新建。config/patch 均经
    FrameProductConfig 复验；patch 的跨分支一致性（frame_id →
    layout.frames[].id 存在性）在 schema 不可见处由本 handler 锁内复核 ——
    悬空引用终局拒绝（D2：画幅身份单一事实 = layout.frames）。
    remove 只删产品语义，绝不动 layout.frames（画幅登记保留）。
    """
    from pydantic import ValidationError

    from app.lib.cartography.mapspec_schema import FrameProductConfig

    loaded = ctx.loaded
    intent = ctx.intent
    mapspec = {**loaded} if loaded else {}

    def _dangling_frame_ids(cfg_dict: dict) -> list:
        layout_raw = mapspec.get("layout")
        layout = layout_raw if isinstance(layout_raw, dict) else {}
        frames_raw = layout.get("frames")
        known = {
            str(f.get("id"))
            for f in (frames_raw if isinstance(frames_raw, list) else [])
            if isinstance(f, dict) and f.get("id")
        }
        return [
            str(f.get("frame_id"))
            for f in (cfg_dict.get("frames") or [])
            if isinstance(f, dict) and str(f.get("frame_id")) not in known
        ]

    if intent.remove:
        if "frame_product" not in mapspec:
            return MapSpecResult(
                is_error=False, origin=ctx.origin,
                warnings=["frame_product 未绑定，remove 为 no-op"],
            )
        mapspec.pop("frame_product", None)
        return MutationPlan(mapspec=mapspec)

    if intent.config is not None:
        try:
            cfg = FrameProductConfig.model_validate(intent.config)
        except ValidationError as exc:
            return _frame_product_terminal_error(
                ctx, f"frame_product 契约不合法：{exc.errors()[0].get('msg', 'invalid')}"
            )
        dangling = _dangling_frame_ids(intent.config)
        if dangling:
            return _frame_product_terminal_error(
                ctx,
                "frame_product.frames 引用了不存在的画幅身份："
                + ", ".join(dangling[:5]),
                "画幅身份登记在 layout.frames[].id —— 先创建对应 MapSpecFrame，"
                "再绑定产品画幅（frame_product_bind 会一并处理）。",
            )
        mapspec["frame_product"] = cfg.model_dump(mode="json")
        return MutationPlan(mapspec=mapspec)

    if intent.patch is not None:
        existing = mapspec.get("frame_product")
        if not isinstance(existing, dict) or not existing:
            return _frame_product_terminal_error(ctx, "frame_product 未绑定，无法增量控制")
        merged = {**existing}
        for key, value in intent.patch.items():
            merged[key] = value
        try:
            cfg = FrameProductConfig.model_validate(merged)
        except ValidationError as exc:
            return _frame_product_terminal_error(
                ctx, f"frame_product 增量控制后契约不合法：{exc.errors()[0].get('msg', 'invalid')}"
            )
        dangling = _dangling_frame_ids(merged)
        if dangling:
            return _frame_product_terminal_error(
                ctx,
                "patch 后 frame_product.frames 悬空引用："
                + ", ".join(dangling[:5]),
                "先在 layout.frames 建立画幅身份，或从产品中移除该画幅。",
            )
        mapspec["frame_product"] = cfg.model_dump(mode="json")
        return MutationPlan(mapspec=mapspec)

    return _frame_product_terminal_error(
        ctx, "SetFrameProductIntent 需要 config/patch/remove 之一"
    )
