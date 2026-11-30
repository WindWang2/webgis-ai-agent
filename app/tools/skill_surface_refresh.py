"""Truthful skill-surface refresh (ADR-0100, /goal §11 skills; GOAL-20261130-01 D4).

Pi 的原生工具面（native schema dump）在子进程 spawn 时冻结 —— 这是
vendored runtime 的约束，不是本仓库可改的行为（不 fork Pi）。真相是两层的：

1. **注册表层可以热刷新**：``load_skills`` 重新扫描技能目录，新技能立即可
   经 ``webgis_execute`` 代理（长尾通道）调用 —— 不需要任何 respawn；
2. **原生 schema 面随代际换代**：``load_skills`` 现在会重算权威投影
   （registry generation，见 runtime_manifest.refresh_runtime_manifest_if_
   anchored），因此下一 turn 边界的既有代漂移回收（ADR-0286 D4，
   ``recycle_if_surface_stale``）会自动 stop+start worker，新 native schema
   对下一 turn 可见 —— 本工具如实报告该状态（mode），而不是永远宣称
   "frozen / 需 operator respawn"（那是 PI_SURFACE_HOT_RECYCLE 关闭时才
   成立的分支）。

本工具把两层真相**如实报告**给调用方（Agent/运维），绝不自动 respawn ——
respawn 会杀死该 worker 上的活跃回合，那是 turn 边界回收的职责（有在飞
turn 时延迟，绝不杀活 turn）。
"""
from __future__ import annotations

import logging
from typing import Optional

from pydantic import BaseModel, Field

from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)


class SkillSurfaceRefreshArgs(BaseModel):
    reason: Optional[str] = Field(
        default=None, max_length=200,
        description="Why the refresh is requested (audit trail).")


def _native_layer_mode(
    gen_before: str, gen_after: str, hot_recycle: bool
) -> str:
    """闭词表模式（= pi_capability_epoch 状态词，全域同词表；canonical
    计算见 ``pi_capability_epoch.refresh_evidence`` —— 两处逻辑必须
    保持一致，改动需同步）。

    unknown：任一侧无代际事实（PI_TOOL_ABI 关 / manifest 不可用）——
    不能宣称已换代，也不能宣称无需换代。
    """
    from app.services.chat.pi_capability_epoch import anchored_refresh_enabled

    if not gen_before or not gen_after:
        return "unknown"
    if not anchored_refresh_enabled():
        # F2（R1-B）：anchored refresh 关闭 → generation 不反映真相，
        # "无变化"不是"无需动作"的证据 —— 如实报 blocked。
        return "blocked"
    if gen_before == gen_after:
        return "up_to_date"
    return "pending" if hot_recycle else "blocked"


_NATIVE_LAYER_NOTES = {
    "up_to_date": (
        "registry generation unchanged (no tool-surface change detected); "
        "native schema layer needs nothing."
    ),
    "pending": (
        "registry generation changed; the worker serving the NEXT turn "
        "recycles at the turn boundary automatically "
        "(PI_SURFACE_HOT_RECYCLE on). New native schemas become "
        "model-visible then; an in-flight turn keeps its old surface "
        "until it settles."
    ),
    "blocked": (
        "capability epoch handling is not acting on generation drift — "
        "either PI_SURFACE_HOT_RECYCLE is off (no automatic recycle) or "
        "PI_CAPABILITY_EPOCH_REFRESH is off (generation frozen; the "
        "registry truth is not projected). Worker respawn (operator "
        "decision) is required for new native schemas; respawns terminate "
        "active turns on that worker."
    ),
    "unknown": (
        "no generation facts available (PI_TOOL_ABI off or manifest "
        "unavailable) — native schema visibility cannot be verified."
    ),
}


def register_skill_surface_refresh(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="refresh_skill_surface",
        capabilities=['meta_tool_surface'],
        description=(
            "重新扫描技能目录并刷新注册表工具面（注册表层）。新技能立即可经 "
            "webgis_execute 调用；原生 schema 面随 registry 代际在下一 turn "
            "边界自动换代（PI_SURFACE_HOT_RECYCLE 开启时），关闭时才需要 "
            "运维 respawn。返回的报告如实区分这两层与当前模式。"
            "本工具绝不自动 respawn（会终止活跃回合）。"
        ),
        tier=3,
        domains=["skills"],
        args_model=SkillSurfaceRefreshArgs,
        network=False,
        deterministic=False,
        latency_class="medium",
        memory_class="light",
        scale_class="small",
        tags=["技能", "刷新", "skill", "工具面", "热加载", "registry", "代际"],
        output_semantic_type="text",
        result_size_policy="inline_small",
    )
    async def refresh_skill_surface(reason: Optional[str] = None) -> dict:
        try:
            from app.services.chat.pi_tool_spec import current_registry_generation

            gen_before = current_registry_generation()
        except Exception:  # noqa: BLE001 — 观测面绝不阻断
            gen_before = ""
        try:
            import asyncio

            from app.tools.skills import load_skills

            before = set(registry.list_tools())
            # F1（R1-B）：目录扫描 + anchored 全量编译是同步 CPU 工作，
            # 本工具是 async 工具（registry 直接在 loop 上 await）—— 必须
            # 入线程，否则同进程所有并发请求/SSE 在编译期间冻结。
            await asyncio.to_thread(load_skills, registry)
            after = set(registry.list_tools())
            added = sorted(after - before)
        except Exception as e:  # noqa: BLE001 — 刷新失败如实报告
            logger.warning("[SkillSurface] refresh failed: %s", e, exc_info=True)
            return {
                "type": "error",
                "message": f"技能面刷新失败: {e}",
            }
        try:
            from app.services.chat.pi_tool_spec import current_registry_generation

            gen_after = current_registry_generation()
        except Exception:  # noqa: BLE001 — 观测面绝不阻断
            gen_after = ""
        try:
            from app.services.chat.pi_capability_epoch import hot_recycle_enabled

            hot_recycle = hot_recycle_enabled()
        except Exception:  # noqa: BLE001 — 观测面绝不阻断
            hot_recycle = True
        mode = _native_layer_mode(gen_before, gen_after, hot_recycle)
        native_layer = {
            # dump 在 spawn 冻结 —— 这个事实不变；"何时可见"由 mode 如实回答。
            "refreshed": False,
            "mode": mode,
            "generation_changed": bool(
                gen_before and gen_after and gen_before != gen_after
            ),
            "generation_after": (gen_after or "")[:16],
            "note": _NATIVE_LAYER_NOTES[mode],
        }
        if mode == "blocked":
            # 保留旧键（兼容），语义收窄到真实需要人工的分支。
            native_layer["requires"] = (
                "worker respawn (operator decision — respawns terminate "
                "active turns on that worker)"
            )
        return {
            "type": "success",
            "registry_tools_added": added[:32],
            "registry_tool_count": len(after),
            "layers": {
                # 立即生效：长尾代理通道无需任何换代。
                "registry_layer": {
                    "refreshed": True,
                    "reachable_via": "webgis_execute",
                    "new_skills_callable_now": True,
                },
                # 按代际事实如实回答"何时对模型可见"。
                "native_schema_layer": native_layer,
            },
            "capability_epoch": {
                "mode": mode,
                "hot_recycle_enabled": hot_recycle,
                "generation_changed": native_layer["generation_changed"],
            },
            "reason": reason or "",
        }
