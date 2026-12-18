"""元工具：让 LLM 在缺少合适工具时主动发现工具子集之外的工具。

`list_available_tools` 是 tier 1（始终可见），LLM 任何时候都能调用它来
「自救」——查询某个领域下当前未推送到 schema 子集里的工具（含 tier 3）。
"""
import logging
from typing import Optional, Type

from pydantic import BaseModel, Field, create_model

from app.tools.registry import ToolRegistry, tool, ToolExecutionPolicy

logger = logging.getLogger(__name__)


def _registry_domains_sorted(registry: ToolRegistry) -> list[str]:
    """Derive the domain vocabulary from the live registry — the single source
    of truth. The previous static description listed domains that don't exist
    in the registry (``core`` / ``report`` have zero tools, a dead end) while
    omitting real ones, so the LLM's discovery vocabulary drifted from reality
    (#556). Contract: every domain this tool advertises must return ≥1 tool.
    """
    return sorted(
        {
            d
            for meta in registry.all_metadata().values()
            for d in meta.get("domains", [])
        }
    )


def _build_list_available_tools_args_model(registry: ToolRegistry) -> Type[BaseModel]:
    """Args model for list_available_tools, generated from the live registry
    domains so the advertised vocabulary can never drift from reality again."""
    domains = _registry_domains_sorted(registry)
    return create_model(
        "ListAvailableToolsArgs",
        domain=(
            str,
            Field(
                ...,
                # ADR-0339 WP4（L6）：合法取值由下方 enum 权威携带（此前描述
                # 里逐字重复同一份 / 分隔列表，~230 chars × 每轮恒发）。
                description="要查询的领域（合法取值见本字段的枚举表）",
                # audit4 #983: schema 层枚举 —— 此前拼错域名静默返回 count=0
                # 死胡同，LLM 无从纠正。
                json_schema_extra={"enum": domains},
            ),
        ),
        # 运行时注入（registry 从 dispatch 上下文补入，schema 面剔除）：只为
        # 把会话计划的下一步随发现结果带回，LLM 不需要也不应填写。
        session_id=(Optional[str], Field(default=None, description="会话 id（运行时注入）")),
    )


async def _session_plan_next_action(session_id: Optional[str]) -> Optional[dict]:
    """会话计划的下一调用（无计划 / 读失败 → None；绝不阻断发现）。"""
    try:
        from app.services.gis_harness.tool_map_intent import (
            session_plan_next_action,
        )

        return await session_plan_next_action(session_id)
    except Exception as exc:  # noqa: BLE001 — 引导是加法：缺席不影响发现语义
        logger.debug("[list_available_tools] plan next action skipped: %s", exc)
        return None


def register_meta_tools(registry: ToolRegistry) -> None:
    """注册元工具。"""

    @tool(
        registry,
        name="list_available_tools",
        capabilities=['meta_tool_surface'],
        description=(
            "列出某个领域下当前所有可用工具的名称与描述。"
            "✅ 用于：当你判断需要某类能力、但本轮工具列表里没有合适工具时，"
            "调用本工具发现该领域的全部工具（包括默认未推送的重型工具）。"
        ),
        args_model=_build_list_available_tools_args_model(registry),
        tier=1,
        execution_policy=ToolExecutionPolicy.INLINE,
        side_effect="pure",
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=["工具发现", "工具列表", "list tools", "领域", "discovery", "元工具"],
        output_semantic_type="list",
        result_size_policy="bounded",
        failure_modes=["invalid_args"],
        summary="按领域列出当前注册表中全部可用工具（含默认未推送的 tier-2/tier-3 重型工具），用于 schema 子集外的工具自救发现。",
        examples=["列出 network 域下有哪些工具", "查一下 chinese 域的全部可用工具"],
    )
    async def list_available_tools(domain: str, session_id: Optional[str] = None) -> dict:
        # audit4 #983: 运行时兜底 —— json_schema_extra 的 enum 只是文档层提示，
        # 拼错域名时返回 available_domains 纠错信息而非静默 count=0 死胡同。
        # 保持非错误形状（success≠False）：#556 契约测试在部分注册表场景下
        # 派发任意域且要求不落入错误分支。
        valid = _registry_domains_sorted(registry)
        if domain not in valid:
            return {
                "domain": domain,
                "count": 0,
                "tools": [],
                "available_domains": valid,
                "message": (
                    f"未知领域 {domain!r}"
                    + (f"；可用领域：{' / '.join(valid)}" if valid else "（当前注册表未注册任何域工具）")
                ),
            }
        descriptions: dict[str, str] = {}
        for schema in registry.get_schemas():
            fn = schema.get("function", {})
            descriptions[fn.get("name", "")] = fn.get("description", "")
        # G13 / WP10：可用性投影（同代缓存；任何失败 → 整段缺席，不影响
        # 发现语义）。为什么选它 / 为何暂不可执行对 LLM 可见 —— 与 selector
        # 抑制面、dispatch 拒绝面同一词表（capability-availability/v1）。
        # 冷缓存重建是全量对账（秒级）—— 经 to_thread 执行，不阻塞循环。
        availability_by_tool: dict = {}
        try:
            import asyncio

            from app.lib.gis.capability_availability_cache import (
                get_availability_snapshot,
            )

            snap = await asyncio.to_thread(
                get_availability_snapshot, registry=registry)
            availability_by_tool = {
                r.tool_id: r for r in snap.records if r.tool_id}
        except Exception:  # noqa: BLE001 — 投影缺席 = 不披露，不阻断发现
            availability_by_tool = {}
        matched = []
        hidden_tier3 = 0
        unavailable_count = 0
        for name, meta in registry.all_metadata().items():
            if domain not in set(meta.get("domains", [])):
                continue
            # Pi 兼容审查：tier>=3 在两条 agent 路径都不可派发（registry 的
            # tier3_confirmed 门 + Pi 桥接的硬拒）—— 列出来只会诱导一轮注定
            # 失败的调用。如实过滤并披露数量（管理员通道不经本工具发现）。
            if int(meta.get("tier", 1)) >= 3:
                hidden_tier3 += 1
                continue
            row = {
                "name": name,
                "description": descriptions.get(name, ""),
                "tier": meta.get("tier", 1),
            }
            rec = availability_by_tool.get(name)
            if rec is not None:
                row["availability"] = rec.availability_status
                if rec.availability_status in (
                        "declared_only", "temporarily_unavailable"):
                    unavailable_count += 1
                    row["unavailable_reasons"] = list(
                        rec.unverified_reasons[:2])
            matched.append(row)
        out: dict = {"domain": domain, "count": len(matched)}
        # D09：后端 catalog 可见不等于 Pi 本轮 schema 已激活。发现面必须
        # 显式给出可执行恢复路径；否则模型会把注册工具错误塞进 webgis_execute
        # （被客户端拒）或 codemode（绕过 activation 且消耗组合预算）。
        out["pi_activation"] = {
            "catalog_visibility": "backend_catalog_only",
            "direct_call_requires": "active Pi tool schema",
            "how_to_activate": (
                "In Pi, call tool_search with the exact tool name or a focused "
                "capability query. After tool_search reports the tool as loaded, "
                "call that tool directly by name. Do not wrap registered tools in "
                "webgis_execute; codemode is not the activation path."
            ),
        }
        # 计划里的下一步随发现结果一起返回，且放在工具清单之前：发现是为了
        # 执行计划，不是替代它（视觉闭环 QA Case 9 r7：next_action 已给出
        # 上传入口，模型仍连做 7 次发现后空手结束回合）；大清单会被截断，
        # 放在尾部等于没给。
        steer = await _session_plan_next_action(session_id)
        if steer:
            out["next_action"] = steer
        out["tools"] = matched
        if unavailable_count:
            out["unavailable_count"] = unavailable_count
            note = (
                f"{unavailable_count} 个工具当前结构不可用（停用/缺 provider/"
                "声明态）")
            try:
                from app.services.chat.pi_availability_adapter import (
                    dispatch_recheck_enabled,
                )
                if dispatch_recheck_enabled():
                    note += "；调用会得到 CAPABILITY_UNAVAILABLE 拒绝与替代建议"
                else:
                    note += "；执行前复核已关闭，调用将由执行面如实报错"
            except Exception:  # noqa: BLE001 — 文案面不阻断
                pass
            out["unavailable_note"] = note + "。"
        if hidden_tier3:
            out["hidden_tier3"] = hidden_tier3
            out["message"] = (
                f"另有 {hidden_tier3} 个 tier-3 管理员工具未列出"
                "（需管理员确认通道，agent 不可执行）。"
            )
        return out


def refresh_list_available_tools_args(registry: ToolRegistry) -> None:
    """Rebuild list_available_tools' domain vocabulary after ALL tool modules
    have registered (#556).

    meta_tools registers early in init_tools (before network_tools /
    temporal_tools / data_fabric_tools), so the args model built at
    registration time derived its domain list from an incomplete registry
    (missing temporal / data_fabric / spatial_catalog / dataset). Called once
    at the end of init_tools so the published schema always matches the final
    registry — the single source of truth.
    """
    registry.update_args_model(
        "list_available_tools", _build_list_available_tools_args_model(registry)
    )
