"""Turn-loop adapter seam + deterministic mock loop for the prototype.

In production this is where Pi sits: ``PiTurnLoopAdapter`` would drive
``pi --mode rpc`` (or the existing Python ``PiRpcClient``) and normalize its
events into ``EventDraft``s. The harness owns session/turn/permission/event
state; the adapter only produces events and may request permission via
``yield EventDraft("permission.requested", ...)`` and receive the decision as
the value sent back into the generator (``agen.asend(decision)``).
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Protocol

from .models import AgentSession, EventDraft, new_id


class TurnCancelled(Exception):
    """Raised by ``TurnContext.sleep`` when the user cancels the turn."""


class PermissionGateBypass(RuntimeError):
    """F380：适配器未经审批就请求执行有副作用的工具（Harness 集中权限闸 fail-closed）。"""


# ── F380：原型工具副作用元数据（单一事实源；Mock / Pi 两条路径与 Harness 共用）──
# 只有**声明为只读**的工具可以不经审批直接执行；未登记的工具名一律按有副作用处理
# （fail-closed）。此前 pi_extension.mjs 用 4 个名字的写工具黑名单，漏掉
# webgis_data_inspect / webgis_review / webgis_query / webgis_python；Mock 的面板动作
# 场景与数据查看步骤则根本不发 permission.requested，plan 模式照样改地图。
READ_ONLY_TOOLS: frozenset[str] = frozenset({"webgis_map_status"})

#: 一次审批同时覆盖的后续工具：缓冲区获批后，把结果图层显示出来属于同一次授权。
PERMISSION_COVERS: dict[str, tuple[str, ...]] = {
    "webgis_buffer": ("webgis_buffer", "webgis_layer_upsert"),
}


def tool_requires_permission(tool: str) -> bool:
    """未声明只读的工具都需要审批（未知工具名同样需要）。"""
    return str(tool or "") not in READ_ONLY_TOOLS


def permission_covers(tool: str) -> tuple[str, ...]:
    """审批 ``tool`` 之后放行的工具名集合（缺省只覆盖自身）。"""
    name = str(tool or "")
    return PERMISSION_COVERS.get(name, (name,))


@dataclass(slots=True)
class _ToolPermission:
    """一次工具调用的审批请求 + 被拒结果（F380：Mock 场景统一走 permission.requested）。"""

    tool: str
    tool_id: str
    request: EventDraft
    denied_result: EventDraft

    @classmethod
    def create(
        cls, ctx: TurnContext, tool: str, args: dict[str, Any], reason: str
    ) -> _ToolPermission:
        tool_id = ctx.new_id("tool")
        return cls(
            tool=tool,
            tool_id=tool_id,
            request=EventDraft(
                "permission.requested",
                {
                    "id": ctx.new_id("perm"),
                    "tool": tool,
                    "args": args,
                    "risk": "medium" if tool_requires_permission(tool) else "low",
                    "reason": reason,
                },
            ),
            denied_result=EventDraft(
                "tool.result",
                {
                    "id": tool_id,
                    "name": tool,
                    "status": "denied",
                    "summary": "未执行（用户拒绝）",
                    "error": "permission_denied",
                },
            ),
        )

    def approved(self, decision: str | None) -> bool:
        return decision == "approved"


def _cancel_pending_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """被拒后 plan/todo 的收尾：已完成保持 done，其余一律 cancelled。"""
    return [
        {**step, "status": "done" if step.get("status") == "done" else "cancelled"}
        for step in steps
    ]


def _distance_value(distance: float) -> float | int:
    """F381：整数值保持 int（事件载荷逐字节兼容），小数保留浮点不截断。"""
    number = float(distance)
    return int(number) if number.is_integer() else number


@dataclass(slots=True)
class TurnContext:
    session: AgentSession
    turn_id: str
    user_input: str
    cancel_event: asyncio.Event
    model: str
    permission_mode: str
    map_layers: list[dict[str, Any]] = field(default_factory=list)
    recent_messages: list[dict[str, Any]] = field(default_factory=list)

    def new_id(self, prefix: str) -> str:
        return new_id(prefix)

    async def sleep(self, seconds: float) -> None:
        if self.cancel_event.is_set():
            raise TurnCancelled()
        if seconds <= 0:
            await asyncio.sleep(0)
            if self.cancel_event.is_set():
                raise TurnCancelled()
            return
        try:
            await asyncio.wait_for(self.cancel_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            return
        raise TurnCancelled()


class TurnLoopAdapter(Protocol):
    def run_turn(self, ctx: TurnContext) -> AsyncGenerator[EventDraft, str | None]:
        ...


def _plan_steps(
    *,
    understand: str = "done",
    inspect: str = "pending",
    analyze: str = "pending",
    review: str = "pending",
    deliver: str = "pending",
) -> list[dict[str, Any]]:
    return [
        {"id": "understand", "title": "理解你的想法", "status": understand},
        {"id": "inspect", "title": "确认点位与坐标系", "status": inspect},
        {"id": "analyze", "title": "计算缓冲区范围", "status": analyze},
        {"id": "review", "title": "检查叠加后的效果", "status": review},
        {"id": "deliver", "title": "整理图层与结果", "status": deliver},
    ]


def _todo_items(
    *,
    inspect: str = "pending",
    analyze: str = "pending",
    review: str = "pending",
    deliver: str = "pending",
) -> list[dict[str, Any]]:
    return [
        {"id": "inspect", "text": "确认数据源与坐标系", "status": inspect},
        {"id": "analyze", "text": "运行空间分析工具", "status": analyze},
        {"id": "review", "text": "子代理制图复核", "status": review},
        {"id": "deliver", "text": "登记产物与地图图层", "status": deliver},
    ]


def _fmt_m(value: float | int) -> str:
    number = float(value)
    return str(int(number)) if number.is_integer() else str(number)


def _extract_distance_m(text: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(km|公里|千米|米|m)", text, flags=re.IGNORECASE)
    if not m:
        return None
    value = float(m.group(1))
    unit = m.group(2).lower()
    if unit in {"km", "公里", "千米"}:
        value *= 1000
    return max(1.0, min(50000.0, value))


class MockTurnLoop:
    """Deterministic conversational loop for the prototype.

    Speaks in natural dialogue (no internal tool/mock jargon in assistant text),
    keeps context from previous turns (e.g. follow-up distance adjustments), and
    drives the same plan/tool/permission/subagent/artifact/map events as Pi would.
    """

    def __init__(self, *, step_delay: float = 0.12) -> None:
        self.step_delay = step_delay

    @staticmethod
    def _previous_buffer(ctx: TurnContext) -> dict[str, Any] | None:
        for layer in ctx.map_layers:
            if layer.get("kind") == "buffers" or layer.get("id") == "buffer_300m":
                return layer
        return None

    async def run_turn(
        self, ctx: TurnContext
    ) -> AsyncGenerator[EventDraft, str | None]:
        text = ctx.user_input.strip()
        lower = text.lower()
        prev_buf = self._previous_buffer(ctx)
        distance = _extract_distance_m(text)
        adjust_words = any(k in text for k in ("改成", "调大", "调小", "扩大", "缩小", "调整为", "变成", "换成", "调整为"))

        panel_action = self._resolve_panel_action(text, lower)
        if prev_buf and (distance is not None or adjust_words):
            scenario = self._buffer_update_scenario(
                ctx, prev_buf, distance or float(prev_buf.get("distance_m") or 300)
            )
        elif any(k in lower for k in ("buffer", "缓冲区", "缓冲")):
            scenario = self._gis_buffer_scenario(ctx, distance or 300.0)
        elif panel_action is not None:
            scenario = self._panel_action_scenario(ctx, panel_action)
        elif self._is_distribution_request(text, lower):
            scenario = self._distribution_scenario(ctx)
        else:
            scenario = self._general_scenario(ctx)

        # Explicit asend loop so permission decisions reach the scenario generator.
        send_value: str | None = None
        while True:
            try:
                draft = await scenario.asend(send_value)
            except StopAsyncIteration:
                return
            send_value = yield draft

    async def _gis_buffer_scenario(
        self, ctx: TurnContext, distance: float
    ) -> AsyncGenerator[EventDraft, str | None]:
        d = _fmt_m(distance)
        yield EventDraft("assistant.delta", {
            "channel": "reasoning",
            "text": f"想把成都小学 POI 做 {d}m 缓冲区。先确认这批点位和坐标系，再画缓冲区，顺便检查叠到地图后的可读性。",
        })
        await ctx.sleep(self.step_delay)
        yield EventDraft("plan.updated", {"steps": _plan_steps(inspect="active")})
        yield EventDraft("todo.updated", {"items": _todo_items(inspect="active")})
        yield EventDraft("assistant.delta", {
            "channel": "text",
            "text": f"我先确认一下这批学校 POI 的坐标系和位置，然后给你画 {d} 米的缓冲区。\n",
        })
        await ctx.sleep(self.step_delay)

        # F380：数据查看会往地图加点位图层并登记产物——与缓冲区一样必须过权限闸
        # （plan 模式自动拒绝后不得再上图）。
        inspect = _ToolPermission.create(
            ctx, "webgis_data_inspect", {"query": "成都小学 POI", "limit": 5},
            "在地图上叠加成都小学 POI 点位图层并登记分布产物（不会改动原始数据）",
        )
        decision = yield inspect.request
        if not inspect.approved(decision):
            yield inspect.denied_result
            yield EventDraft("plan.updated", {"steps": _plan_steps(
                inspect="cancelled", analyze="cancelled", review="cancelled", deliver="cancelled"
            )})
            yield EventDraft("todo.updated", {"items": _todo_items(
                inspect="cancelled", analyze="cancelled", review="cancelled", deliver="cancelled"
            )})
            yield EventDraft("assistant.delta", {
                "channel": "text",
                "text": "好的，先不动地图，也不加点位。想看分布、改距离或换个范围，随时告诉我。",
            })
            yield EventDraft("usage.updated", {
                "model": ctx.model,
                "input_tokens": 640,
                "output_tokens": 120,
                "total_tokens": 760,
                "cost_usd": 0.0008,
            })
            yield EventDraft("context.updated", {
                "used_tokens": 760,
                "max_tokens": 128000,
                "percent": 0.6,
            })
            return

        tool_data = inspect.tool_id
        yield EventDraft("tool.call", {
            "id": tool_data,
            "name": "webgis_data_inspect",
            "args": {"query": "成都小学 POI", "limit": 5},
            "risk": "low",
        })
        await ctx.sleep(self.step_delay)
        yield EventDraft("tool.result", {
            "id": tool_data,
            "name": "webgis_data_inspect",
            "status": "completed",
            "summary": "982 个点位，坐标系 WGS84（EPSG:4326）",
            "data": {"feature_count": 982, "crs": "EPSG:4326"},
        })
        yield EventDraft("map.layer.updated", {
            "id": "chengdu_schools",
            "name": "成都小学 POI",
            "kind": "points",
            "visible": True,
            "color": "#0f6cbd",
            "center": [104.065, 30.67],
            "count": 982,
        })
        yield EventDraft("assistant.delta", {
            "channel": "text",
            "text": f"点位已经在地图上了，一共 982 个。接下来要在上面叠加一层 {d} 米的缓冲区。",
        })
        yield EventDraft("plan.updated", {"steps": _plan_steps(inspect="done", analyze="active")})
        yield EventDraft("todo.updated", {"items": _todo_items(inspect="done", analyze="active")})
        await ctx.sleep(self.step_delay)

        permission_id = ctx.new_id("perm")
        tool_buffer = ctx.new_id("tool")
        decision = yield EventDraft("permission.requested", {
            "id": permission_id,
            "tool": "webgis_buffer",
            "args": {"layer": "成都小学 POI", "distance_m": _distance_value(distance)},
            "risk": "medium",
            "reason": f"在地图上叠加一层 {d}m 缓冲区（不会改动原始 POI）",
        })
        if decision != "approved":
            yield EventDraft("tool.result", {
                "id": tool_buffer,
                "name": "webgis_buffer",
                "status": "denied",
                "summary": "未执行缓冲区叠加",
                "error": "permission_denied",
            })
            yield EventDraft("plan.updated", {"steps": _plan_steps(
                inspect="done", analyze="cancelled", review="cancelled", deliver="cancelled"
            )})
            yield EventDraft("todo.updated", {"items": _todo_items(
                inspect="done", analyze="cancelled", review="cancelled", deliver="cancelled"
            )})
            yield EventDraft("assistant.delta", {
                "channel": "text",
                "text": "好的，那先不动地图，只保留这些点位。想换距离或换个范围，随时告诉我。",
            })
            yield EventDraft("usage.updated", {
                "model": ctx.model,
                "input_tokens": 860,
                "output_tokens": 180,
                "total_tokens": 1040,
                "cost_usd": 0.0012,
            })
            yield EventDraft("context.updated", {
                "used_tokens": 1040,
                "max_tokens": 128000,
                "percent": 0.8,
            })
            return

        yield EventDraft("tool.call", {
            "id": tool_buffer,
            "name": "webgis_buffer",
            "args": {"layer": "成都小学 POI", "distance_m": _distance_value(distance)},
            "risk": "medium",
        })
        await ctx.sleep(self.step_delay)
        yield EventDraft("tool.result", {
            "id": tool_buffer,
            "name": "webgis_buffer",
            "status": "completed",
            "summary": f"{d}m 缓冲区已生成（982 个点位）",
            "data": {"features": 982, "distance_m": _distance_value(distance), "crs": "EPSG:4326"},
        })
        yield EventDraft("map.layer.updated", {
            "id": "buffer_300m",
            "name": f"{d}m 缓冲区",
            "kind": "buffers",
            "visible": True,
            "color": "#107c10",
            "center": [104.065, 30.67],
            "count": 982,
            "distance_m": _distance_value(distance),
        })
        yield EventDraft("plan.updated", {"steps": _plan_steps(inspect="done", analyze="done", review="active")})
        yield EventDraft("todo.updated", {"items": _todo_items(inspect="done", analyze="done", review="active")})
        await ctx.sleep(self.step_delay)

        subagent_id = ctx.new_id("sub")
        child_session_id = ctx.new_id("sess")
        yield EventDraft("subagent.started", {
            "id": subagent_id,
            "role": "cartography_reviewer",
            "task": f"看一眼 {d}m 缓冲区和点位叠加后的可读性",
            "child_session_id": child_session_id,
        })
        await ctx.sleep(self.step_delay)
        yield EventDraft("subagent.completed", {
            "id": subagent_id,
            "role": "cartography_reviewer",
            "child_session_id": child_session_id,
            "status": "completed",
            "summary": f"图层能看清，对比度够用；建议在图例里标一下 {d}m。",
        })

        tool_layer = ctx.new_id("tool")
        yield EventDraft("tool.call", {
            "id": tool_layer,
            "name": "webgis_layer_upsert",
            "args": {"layer_id": "buffer_300m", "source_ref": "ref:geojson-buffer300", "visible": True},
            "risk": "low",
        })
        await ctx.sleep(self.step_delay)
        yield EventDraft("tool.result", {
            "id": tool_layer,
            "name": "webgis_layer_upsert",
            "status": "completed",
            "summary": f"{d}m 缓冲区已显示在地图上",
            "data": {"layer_id": "buffer_300m"},
        })
        yield EventDraft("artifact.created", {
            "id": ctx.new_id("art"),
            "name": f"buffer_{d}m.geojson",
            "kind": "geojson",
            "ref": f"ref:geojson-buffer-{d}",
            "size": 184320,
            "description": f"{d}m 缓冲区结果（982 个要素）",
        })
        yield EventDraft("artifact.created", {
            "id": ctx.new_id("art"),
            "name": "map_preview.png",
            "kind": "image",
            "ref": "ref:export-preview300",
            "size": 42180,
            "description": f"当前地图预览快照（{d}m 缓冲区）",
        })
        yield EventDraft("plan.updated", {"steps": _plan_steps(
            inspect="done", analyze="done", review="done", deliver="active"
        )})
        yield EventDraft("todo.updated", {"items": _todo_items(
            inspect="done", analyze="done", review="done", deliver="active"
        )})
        await ctx.sleep(self.step_delay)
        yield EventDraft("assistant.delta", {
            "channel": "text",
            "text": (
                f"{d}m 的缓冲区已经画在上面地图里了，和原始点位叠在一起方便对照。"
                "你可以直接缩放或点选点位看位置；想改距离、换颜色，或者保留这版再叠一版，直接跟我说就行。"
            ),
        })
        yield EventDraft("plan.updated", {"steps": _plan_steps(
            inspect="done", analyze="done", review="done", deliver="done"
        )})
        yield EventDraft("todo.updated", {"items": _todo_items(
            inspect="done", analyze="done", review="done", deliver="done"
        )})
        yield EventDraft("usage.updated", {
            "model": ctx.model,
            "input_tokens": 1280,
            "output_tokens": 420,
            "total_tokens": 1700,
            "cost_usd": 0.0021,
        })
        yield EventDraft("context.updated", {
            "used_tokens": 1700,
            "max_tokens": 128000,
            "percent": 1.3,
        })

    async def _buffer_update_scenario(
        self, ctx: TurnContext, prev_buf: dict[str, Any], distance: float
    ) -> AsyncGenerator[EventDraft, str | None]:
        old_d = _fmt_m(prev_buf.get("distance_m") or 300)
        new_d = _fmt_m(distance)
        if _fmt_m(distance) == old_d and "重新" not in ctx.user_input:
            yield EventDraft("assistant.delta", {
                "channel": "text",
                "text": f"现在地图上已经是 {old_d}m 的缓冲区了，不用重新算。想换成别的距离直接说个数就行。",
            })
            yield EventDraft("usage.updated", {
                "model": ctx.model, "input_tokens": 240, "output_tokens": 40,
                "total_tokens": 280, "cost_usd": 0.0003,
            })
            return

        yield EventDraft("assistant.delta", {
            "channel": "reasoning",
            "text": f"沿用刚才的 POI 上下文，把已有缓冲区从 {old_d}m 改为 {new_d}m，不必重新探查数据。",
        })
        yield EventDraft("assistant.delta", {
            "channel": "text",
            "text": f"可以，沿用刚才那批点位，把地图上的缓冲区从 {old_d}m 改成 {new_d}m。\n",
        })
        permission_id = ctx.new_id("perm")
        tool_buffer = ctx.new_id("tool")
        decision = yield EventDraft("permission.requested", {
            "id": permission_id,
            "tool": "webgis_buffer",
            "args": {"layer": "成都小学 POI", "distance_m": _distance_value(distance), "replace_existing": True},
            "risk": "medium",
            "reason": f"把地图上的缓冲区从 {old_d}m 更新为 {new_d}m（保留原始点位图层）",
        })
        if decision != "approved":
            yield EventDraft("assistant.delta", {
                "channel": "text",
                "text": f"没问题，先保留原来的 {old_d}m 缓冲区，地图不动。",
            })
            yield EventDraft("usage.updated", {
                "model": ctx.model, "input_tokens": 300, "output_tokens": 45,
                "total_tokens": 345, "cost_usd": 0.0004,
            })
            return

        yield EventDraft("tool.call", {
            "id": tool_buffer,
            "name": "webgis_buffer",
            "args": {"layer": "成都小学 POI", "distance_m": _distance_value(distance), "replace_existing": True},
            "risk": "medium",
        })
        await ctx.sleep(self.step_delay)
        yield EventDraft("tool.result", {
            "id": tool_buffer,
            "name": "webgis_buffer",
            "status": "completed",
            "summary": f"已更新为 {new_d}m 缓冲区",
            "data": {"features": 982, "distance_m": _distance_value(distance)},
        })
        yield EventDraft("map.layer.updated", {
            "id": "buffer_300m",
            "name": f"{new_d}m 缓冲区",
            "kind": "buffers",
            "visible": True,
            "color": "#107c10",
            "center": [104.065, 30.67],
            "count": 982,
            "distance_m": _distance_value(distance),
        })
        yield EventDraft("artifact.created", {
            "id": ctx.new_id("art"),
            "name": f"buffer_{new_d}m.geojson",
            "kind": "geojson",
            "ref": f"ref:geojson-buffer-{new_d}",
            "size": 186120,
            "description": f"更新后的 {new_d}m 缓冲区（982 个要素）",
        })
        yield EventDraft("assistant.delta", {
            "channel": "text",
            "text": (
                f"换好了，现在地图上是 {new_d}m 的缓冲区，原始点位还在。"
                "如果后面想两版一起对比，我也可以保留这版、另存一个新图层。"
            ),
        })
        yield EventDraft("usage.updated", {
            "model": ctx.model, "input_tokens": 520, "output_tokens": 120,
            "total_tokens": 640, "cost_usd": 0.0008,
        })
        yield EventDraft("context.updated", {
            "used_tokens": 2340, "max_tokens": 128000, "percent": 1.8,
        })

    @staticmethod
    def _resolve_panel_action(text: str, lower: str) -> dict[str, Any] | None:
        """Map panel-originated prompts to deterministic demo workflows.

        The migrated Workbench panels call into the conversation for actions like
        "叠加到地图", "运行模型", "复核" and "查询". Each action produces real
        event-stream work (plan/tool/result/map/artifact) instead of falling back
        to the map-status reply, so the prototype visibly "runs" from every panel.
        """
        match = re.search(r"「([^」]+)」", text)
        quoted = match.group(1).strip() if match else ""

        if any(k in text for k in ("叠加到地图", "叠加", "加载到地图", "添加到地图")):
            name = quoted or ("成都小学 POI" if ("小学" in text or "学校" in text) else "空间数据")
            if "小学" in name or "school" in lower:
                layer = {
                    "id": "chengdu_schools", "name": "成都小学 POI", "kind": "points",
                    "visible": True, "color": "#0f6cbd", "center": [104.065, 30.67], "count": 982,
                }
                artifact_name = "成都小学_POI.geojson"
            else:
                suffix = sum(ord(ch) for ch in name) % 100000
                layer = {
                    "id": f"overlay_{suffix}", "name": name, "kind": "points",
                    "visible": True, "color": "#7c3aed", "center": [104.065, 30.67], "count": 240,
                }
                artifact_name = f"{name}.geojson"
            return {
                "reasoning": f"用户想把「{name}」叠加到当前地图。先确认数据范围，再生成地图图层。",
                "title": "加载数据并生成图层",
                "tool": "webgis_overlay",
                "args": {"name": name, "layer_id": layer["id"]},
                "summary": f"已把「{name}」叠加到地图",
                "layer": layer,
                "artifact": {
                    "name": artifact_name, "kind": "geojson",
                    "ref": f"ref:overlay-{layer['id']}", "size": 128640,
                    "description": f"叠加到地图的「{name}」数据图层",
                },
                "reply": f"已经把「{name}」叠加到地图上了，图例里可以直接开关它。想调整颜色、透明度或继续做分析，直接告诉我。",
            }

        if any(k in text for k in ("运行模型", "模型")):
            name = quoted or "空间分析模型"
            return {
                "reasoning": f"用户想运行模型「{name}」。按节点顺序执行，并把输出结果叠加到地图。",
                "title": "运行模型并生成输出",
                "tool": "webgis_model_run",
                "args": {"model": name},
                "summary": f"模型「{name}」运行完成",
                "layer": {
                    "id": "model_output", "name": f"模型输出 · {name}", "kind": "points",
                    "visible": True, "color": "#7c3aed", "center": [104.065, 30.67], "count": 240,
                },
                "artifact": {
                    "name": f"{name}_output.geojson", "kind": "geojson",
                    "ref": "ref:model-output", "size": 96240,
                    "description": f"模型「{name}」的输出结果",
                },
                "reply": f"模型「{name}」已经跑完，输出图层和结果文件都放到地图与产物里了。需要我解释指标或换个参数再跑一版吗？",
            }

        if any(k in text for k in ("复核", "核查", "抽样")):
            name = quoted or "精度核查"
            return {
                "reasoning": f"用户想复核「{name}」的抽样结果。汇总已核查样本并标出误差较大的区域。",
                "title": "复核抽样结果",
                "tool": "webgis_review",
                "args": {"task": name},
                "summary": "抽样复核完成，准确率 92.4%",
                "layer": None,
                "artifact": {
                    "name": "精度核查报告.md", "kind": "report",
                    "ref": "ref:survey-report", "size": 18420,
                    "description": f"「{name}」抽样复核报告",
                },
                "reply": "复核完成：当前抽样准确率 92.4%，误差主要集中在中心城区边缘的缓冲区重叠区域。我把明细整理成了核查报告，可以继续抽样或在地图上定位问题区域。",
            }

        if any(k in text for k in ("查询", "SQL", "sql")):
            return {
                "reasoning": "用户想执行数据湖查询。先解析表名与条件，再返回结果预览。",
                "title": "执行数据湖查询",
                "tool": "webgis_query",
                "args": {"engine": "DuckDB", "limit": 10},
                "summary": "查询完成，返回 3 行（演示）",
                "layer": None,
                "artifact": {
                    "name": "query_result.csv", "kind": "table",
                    "ref": "ref:query-result", "size": 8420,
                    "description": "数据湖 SQL 查询结果预览",
                },
                "reply": "查询执行完成，返回了 3 行结果预览，包含名称、类别、经纬度字段。需要我把结果转成地图图层或继续按区县汇总吗？",
            }

        if "python" in lower or "代码" in text:
            return {
                "reasoning": "用户发来一段 Python 代码，先检查数据读取与几何处理步骤，再说明输出。",
                "title": "检查 Python 代码",
                "tool": "webgis_python",
                "args": {"cells": 2},
                "summary": "代码检查完成：读取 982 条学校数据并生成 buffer_300 列",
                "layer": None,
                "artifact": {
                    "name": "python_review.md", "kind": "report",
                    "ref": "ref:python-review", "size": 6420,
                    "description": "Python 单元代码检查说明",
                },
                "reply": "看过了：这段代码用 GeoPandas 读取 schools.geojson（982 条，EPSG:4326），再给每个点位生成 300m 缓冲区列。输出和当前地图数据一致；如果要在工作台里真实执行，需要接入 Python 内核。",
            }

        if any(k in text for k in ("热点", "分区统计", "统计", "空间连接", "连接", "等时圈", "克里金", "可达性")):
            tools = [
                ("热点", "热点分析", "analysis_hotspot", "热点分析结果", 128, "#dc2626"),
                ("分区统计", "分区统计", "analysis_zonal", "分区统计结果", 96, "#d97706"),
                ("统计", "分区统计", "analysis_zonal", "分区统计结果", 96, "#d97706"),
                ("空间连接", "空间连接", "analysis_join", "空间连接结果", 982, "#2563eb"),
                ("连接", "空间连接", "analysis_join", "空间连接结果", 982, "#2563eb"),
                ("等时圈", "等时圈分析", "analysis_isochrone", "等时圈结果", 180, "#0891b2"),
                ("克里金", "克里金插值", "analysis_kriging", "克里金插值结果", 160, "#9333ea"),
                ("可达性", "可达性分析", "analysis_accessibility", "可达性分析结果", 220, "#0f766e"),
            ]
            tool_name, plan_title, layer_id, layer_name, count, color = next(
                row for row in tools if row[0] in text
            )
            return {
                "reasoning": f"用户想运行{plan_title}。准备参数并在当前点位数据上执行空间分析。",
                "title": plan_title,
                "tool": "webgis_analysis",
                "args": {"analysis": tool_name, "layer": "成都小学 POI"},
                "summary": f"{plan_title}完成，生成 {count} 个结果要素",
                "layer": {
                    "id": layer_id, "name": layer_name, "kind": "points",
                    "visible": True, "color": color, "center": [104.065, 30.67], "count": count,
                },
                "artifact": {
                    "name": f"{layer_id}.geojson", "kind": "geojson",
                    "ref": f"ref:{layer_id}", "size": 146280,
                    "description": f"{plan_title}结果（{count} 个要素）",
                },
                "reply": f"{plan_title}已经跑完，结果图层「{layer_name}」已经叠加到地图上，同时登记了结果文件。你可以打开图层面板调整透明度，或者让我继续解释结果。",
            }

        return None

    async def _panel_action_scenario(
        self, ctx: TurnContext, action: dict[str, Any]
    ) -> AsyncGenerator[EventDraft, str | None]:
        yield EventDraft("assistant.delta", {
            "channel": "reasoning",
            "text": action["reasoning"],
        })
        await ctx.sleep(self.step_delay)
        steps = [
            {"id": "understand", "title": "理解你的想法", "status": "done"},
            {"id": "prepare", "title": "准备数据与参数", "status": "active"},
            {"id": "run", "title": action["title"], "status": "pending"},
            {"id": "deliver", "title": "整理图层与结果", "status": "pending"},
        ]
        yield EventDraft("plan.updated", {"steps": steps})
        yield EventDraft("todo.updated", {"items": [
            {"id": "prepare", "text": "确认输入数据与参数", "status": "active"},
            {"id": "run", "text": action["title"], "status": "pending"},
            {"id": "deliver", "text": "登记结果与图层", "status": "pending"},
        ]})
        await ctx.sleep(self.step_delay)

        # F380：面板动作（叠加/模型/复核/查询/代码/分析）都会改地图或登记产物，
        # 必须与缓冲区一样先发 permission.requested——此前直接发 tool.call 绕过审批，
        # plan 模式下照样上图、登记产物。
        gate = _ToolPermission.create(
            ctx, action["tool"], action["args"], f"执行「{action['title']}」并更新地图或产物"
        )
        decision = yield gate.request
        if not gate.approved(decision):
            yield gate.denied_result
            yield EventDraft("plan.updated", {"steps": _cancel_pending_steps(steps)})
            yield EventDraft("todo.updated", {"items": _cancel_pending_steps([
                {"id": "prepare", "text": "确认输入数据与参数", "status": "active"},
                {"id": "run", "text": action["title"], "status": "pending"},
                {"id": "deliver", "text": "登记结果与图层", "status": "pending"},
            ])})
            yield EventDraft("assistant.delta", {
                "channel": "text",
                "text": f"好的，这次不执行「{action['title']}」，地图和产物保持不变。需要的时候再告诉我。",
            })
            yield EventDraft("usage.updated", {
                "model": ctx.model,
                "input_tokens": 420,
                "output_tokens": 96,
                "total_tokens": 516,
                "cost_usd": 0.0006,
            })
            yield EventDraft("context.updated", {
                "used_tokens": 1336,
                "max_tokens": 128000,
                "percent": 1.0,
            })
            return

        tool_id = gate.tool_id
        yield EventDraft("tool.call", {
            "id": tool_id,
            "name": action["tool"],
            "args": action["args"],
            "risk": "medium",
        })
        await ctx.sleep(self.step_delay)
        yield EventDraft("tool.result", {
            "id": tool_id,
            "name": action["tool"],
            "status": "completed",
            "summary": action["summary"],
            "data": {"ok": True},
        })
        if action.get("layer"):
            yield EventDraft("map.layer.updated", action["layer"])
        if action.get("artifact"):
            yield EventDraft("artifact.created", {
                "id": ctx.new_id("art"),
                **action["artifact"],
            })
        yield EventDraft("plan.updated", {"steps": [
            {**step, "status": "done"} for step in steps
        ]})
        yield EventDraft("todo.updated", {"items": [
            {"id": "prepare", "text": "确认输入数据与参数", "status": "done"},
            {"id": "run", "text": action["title"], "status": "done"},
            {"id": "deliver", "text": "登记结果与图层", "status": "done"},
        ]})
        yield EventDraft("assistant.delta", {
            "channel": "text",
            "text": action["reply"],
        })
        yield EventDraft("usage.updated", {
            "model": ctx.model,
            "input_tokens": 640,
            "output_tokens": 180,
            "total_tokens": 820,
            "cost_usd": 0.001,
        })
        yield EventDraft("context.updated", {
            "used_tokens": 1640,
            "max_tokens": 128000,
            "percent": 1.3,
        })

    @staticmethod
    def _is_distribution_request(text: str, lower: str) -> bool:
        if any(k in text for k in ("分布", "点位", "空间格局")):
            return True
        mentions_school = any(k in text for k in ("小学", "学校")) or "poi" in lower
        asks_view = any(k in text for k in ("看看", "查看", "显示", "展示", "地图", "成都", "在哪", "空间"))
        return mentions_school and asks_view

    async def _distribution_scenario(
        self, ctx: TurnContext
    ) -> AsyncGenerator[EventDraft, str | None]:
        """Read-only showcase scenario: put the Chengdu primary schools on the map."""
        yield EventDraft("assistant.delta", {
            "channel": "reasoning",
            "text": "用户想看成都小学的空间分布。先确认这批学校 POI 的字段和坐标系，再把点位投到地图上，顺便检查分布是否合理。",
        })
        await ctx.sleep(self.step_delay)
        steps = [
            {"id": "understand", "title": "理解你的想法", "status": "done"},
            {"id": "inspect", "title": "读取学校 POI 数据", "status": "active"},
            {"id": "map", "title": "生成点位分布图层", "status": "pending"},
            {"id": "deliver", "title": "整理图层与结果", "status": "pending"},
        ]
        yield EventDraft("plan.updated", {"steps": steps})
        yield EventDraft("todo.updated", {"items": [
            {"id": "inspect", "text": "确认学校 POI 数据与坐标系", "status": "active"},
            {"id": "map", "text": "把小学点位投到地图", "status": "pending"},
            {"id": "deliver", "text": "登记分布结果", "status": "pending"},
        ]})
        yield EventDraft("assistant.delta", {
            "channel": "text",
            "text": "我先看一下成都小学这批点位的数据，再把它们的空间分布投到地图上。\n",
        })
        await ctx.sleep(self.step_delay)

        # F380：展示点位同样会改地图（新增图层）并登记产物，需先过权限闸。
        inspect = _ToolPermission.create(
            ctx, "webgis_data_inspect", {"query": "成都小学 POI", "limit": 5},
            "在地图上叠加成都小学 POI 点位图层并登记分布产物（不会改动原始数据）",
        )
        decision = yield inspect.request
        if not inspect.approved(decision):
            yield inspect.denied_result
            yield EventDraft("plan.updated", {"steps": _cancel_pending_steps(steps)})
            yield EventDraft("todo.updated", {"items": _cancel_pending_steps([
                {"id": "inspect", "text": "确认学校 POI 数据与坐标系", "status": "active"},
                {"id": "map", "text": "把小学点位投到地图", "status": "pending"},
                {"id": "deliver", "text": "登记分布结果", "status": "pending"},
            ])})
            yield EventDraft("assistant.delta", {
                "channel": "text",
                "text": "好的，先不在地图上加点位。想看分布或换个范围，随时告诉我。",
            })
            yield EventDraft("usage.updated", {
                "model": ctx.model,
                "input_tokens": 540,
                "output_tokens": 110,
                "total_tokens": 650,
                "cost_usd": 0.0007,
            })
            yield EventDraft("context.updated", {
                "used_tokens": 650,
                "max_tokens": 128000,
                "percent": 0.5,
            })
            return

        tool_data = inspect.tool_id
        yield EventDraft("tool.call", {
            "id": tool_data,
            "name": "webgis_data_inspect",
            "args": {"query": "成都小学 POI", "limit": 5},
            "risk": "low",
        })
        await ctx.sleep(self.step_delay)
        yield EventDraft("tool.result", {
            "id": tool_data,
            "name": "webgis_data_inspect",
            "status": "completed",
            "summary": "982 个点位，坐标系 WGS84（EPSG:4326）",
            "data": {"feature_count": 982, "crs": "EPSG:4326"},
        })
        yield EventDraft("map.layer.updated", {
            "id": "chengdu_schools",
            "name": "成都小学 POI",
            "kind": "points",
            "visible": True,
            "color": "#0f6cbd",
            "center": [104.065, 30.67],
            "count": 982,
        })
        yield EventDraft("plan.updated", {"steps": [
            {**step, "status": "done"} for step in steps
        ]})
        yield EventDraft("todo.updated", {"items": [
            {"id": "inspect", "text": "确认学校 POI 数据与坐标系", "status": "done"},
            {"id": "map", "text": "把小学点位投到地图", "status": "done"},
            {"id": "deliver", "text": "登记分布结果", "status": "done"},
        ]})
        yield EventDraft("artifact.created", {
            "id": ctx.new_id("art"),
            "name": "成都小学分布.geojson",
            "kind": "geojson",
            "ref": "ref:geojson-schools",
            "size": 176420,
            "description": "成都小学点位分布（982 个要素）",
        })
        yield EventDraft("assistant.delta", {
            "channel": "text",
            "text": (
                "成都小学一共 982 所，我把点位分布投到地图上了：整体集中在中部城区，"
                "外围点位相对稀疏。可以缩放或点选学校看具体位置；"
                "接下来想看热点、按区县统计，还是叠加 300m 缓冲区？"
            ),
        })
        yield EventDraft("usage.updated", {
            "model": ctx.model,
            "input_tokens": 720,
            "output_tokens": 240,
            "total_tokens": 960,
            "cost_usd": 0.0011,
        })
        yield EventDraft("context.updated", {
            "used_tokens": 960,
            "max_tokens": 128000,
            "percent": 0.8,
        })

    async def _general_scenario(
        self, ctx: TurnContext
    ) -> AsyncGenerator[EventDraft, str | None]:
        tool_id = ctx.new_id("tool")
        yield EventDraft("tool.call", {
            "id": tool_id,
            "name": "webgis_map_status",
            "args": {},
            "risk": "low",
        })
        await ctx.sleep(self.step_delay)
        layer_count = len(ctx.map_layers) or 1
        yield EventDraft("tool.result", {
            "id": tool_id,
            "name": "webgis_map_status",
            "status": "completed",
            "summary": f"地图视角在成都，当前有 {layer_count} 个图层" if ctx.map_layers else "地图视角在成都，暂无业务图层",
            "data": {"layers": layer_count, "ready": True},
        })
        if ctx.map_layers:
            parts = []
            for layer in ctx.map_layers:
                label = str(layer.get("name") or layer.get("id") or "图层")
                count = layer.get("count")
                parts.append(f"{label}（{count} 个点位/要素）" if count else label)
            reply = (
                "现在地图上放着：" + "、".join(parts) + "。"
                "你可以点选点位看详情，也可以直接跟我说下一步——比如改缓冲区距离、调整颜色，或者换个范围继续分析。"
            )
        else:
            reply = (
                "我在呢，地图已经停在成都视角。你可以直接把想法说给我——比如想看哪类数据、在哪个范围叠加一层分析，或者先随便聊聊思路都行。"
            )
        yield EventDraft("assistant.delta", {
            "channel": "text",
            "text": reply,
        })
        yield EventDraft("usage.updated", {
            "model": ctx.model,
            "input_tokens": 320,
            "output_tokens": 96,
            "total_tokens": 416,
            "cost_usd": 0.0005,
        })
        yield EventDraft("context.updated", {
            "used_tokens": 416,
            "max_tokens": 128000,
            "percent": 0.3,
        })
