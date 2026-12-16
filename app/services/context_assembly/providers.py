"""Typed context providers (F04) — adapters over existing single-render builders.

Each provider projects ONE authority; none re-renders authority data:
- verdict/memory/knowledge/gis_memory/card → the same builders the legacy
  ``_build_cartography_turn_context`` orchestrates (single render source);
- plan/surface/active-tools/v6/evicted → the same helpers ``bind_turn_prompt``
  uses (imported, not copied);
- harness state → the canonical ``HarnessTurnContext`` (hk.ctx.v1) projection
  (ADR-0208 D2: prompt assembly finally consumes the kernel's typed turn
  context);
- environment → caller-injected (the situation compiler owns the
  forward-only snapshot advance; the pipeline must not re-derive it).

``collect_cartography_wave`` is shared by the typed assembly AND the legacy
byte-equivalent compat path — one implementation, two consumers.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import List, Tuple

from app.services.context_assembly.contract import (
    ContextDomain,
    ContextItem,
    ProviderReport,
    SharedTurnFacts,
    TurnContextRequest,
    SourceScopeUnavailable,
    bounded_item,
)
from app.services.context_assembly.flags import harness_state_block_enabled

logger = logging.getLogger(__name__)


class BaseProvider:
    """Fail-open collection wrapper: build() errors → ProviderReport.error."""

    provider_id: str = ""
    domain: ContextDomain = ContextDomain.ENVIRONMENT
    #: 产出控制面条目（never fenced/trimmed）的 provider：装配时用独立预算
    #: （flags.control_plane_latency_budget_s），不走可选资料的省略语义。
    carries_control_plane: bool = False

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return True

    async def collect(
        self, req: TurnContextRequest, facts: SharedTurnFacts
    ) -> ProviderReport:
        started = time.monotonic()
        if not self.enabled(req, facts):
            return ProviderReport(
                provider_id=self.provider_id, domain=self.domain,
                skipped_reason="disabled",
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        try:
            built = await self.build(req, facts)
            # G43：可选资料 provider 返回 (items, source_refs)；其余 provider
            # 保持纯 list 返回（零改动兼容）。
            if isinstance(built, tuple) and len(built) == 2:
                items, source_refs = built
            else:
                items, source_refs = built, []
            return ProviderReport(
                provider_id=self.provider_id, domain=self.domain,
                items=items,
                source_refs=[
                    {
                        "source_id": str(r.get("source_id", ""))[:80],
                        "kind": str(r.get("kind", ""))[:40],
                        "decision": str(r.get("decision", ""))[:32],
                        "version_token": str(r.get("version_token", ""))[:40],
                        "label": str(r.get("label", ""))[:64],
                    }
                    for r in source_refs
                    if isinstance(r, dict)
                ][:96],
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        except Exception as exc:  # noqa: BLE001 — provider 缺席绝不阻断 turn
            logger.debug("[ctx_provider] %s failed: %s", self.provider_id,
                         type(exc).__name__)
            return ProviderReport(
                provider_id=self.provider_id, domain=self.domain,
                skipped_reason=f"error:{type(exc).__name__}",
                error=type(exc).__name__,
                latency_ms=int((time.monotonic() - started) * 1000),
            )

    async def build(
        self, req: TurnContextRequest, facts: SharedTurnFacts
    ) -> List[ContextItem]:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Wave A providers
# ---------------------------------------------------------------------------


class CartographyVerdictProvider(BaseProvider):
    """Bounded harness verdict (read-only; agent queries status actively)."""

    provider_id = "cartography_verdict"
    domain = ContextDomain.CARTOGRAPHY_VERDICT

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        from app.lib.cartography.quality_loop import cartographic_fingerprint
        from app.lib.cartography.verdict_summary import (
            render_verdict_for_llm,
            should_inject_verdict,
        )

        state = facts.map_state if isinstance(facts.map_state, dict) else {}
        review = state.get("_cartographic_review")
        mapspec = facts.mapspec if isinstance(facts.mapspec, dict) else None
        current_fingerprint = (
            cartographic_fingerprint(mapspec) if mapspec is not None else None
        )
        if not should_inject_verdict(review, current_fingerprint):
            return []
        text = render_verdict_for_llm(review)
        if not text:
            return []
        return [bounded_item(
            item_id="carto:verdict", provider_id=self.provider_id,
            domain=self.domain, content=text,
            freshness=str(current_fingerprint or ""),
            evidence_ref="cartographic_fingerprint",
            scope_id=facts.source_session_id,
        )]


class CartographyMemoryProvider(BaseProvider):
    """ADR-0069 project prior block (active facts only; stale never injected).

    G43：策略在单一渲染源内实施（``cm:<fact_id>`` 排除/优先），并携带
    渲染时刻的事实去向 + 权威版本（``source_refs``）。
    """

    provider_id = "cartography_memory"
    domain = ContextDomain.CARTOGRAPHY_MEMORY

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.project_id)

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        from app.services.chat.context_assembler import _build_project_memory_block

        text = await asyncio.to_thread(
            _build_project_memory_block, req.project_id,
            user_id=req.user_id or None, org_id=req.org_id or None,
            source_policy=getattr(facts, "source_policy", None),
        )
        if not text:
            return []
        source_scope = getattr(text, "source_scope", None)
        if not source_scope:
            raise SourceScopeUnavailable("derived context is missing its source scope")
        item = bounded_item(
            item_id="carto:memory", provider_id=self.provider_id,
            domain=self.domain, content=text,
            **source_scope,
            evidence_ref="project_memory:active_facts",
        )
        return self._report_items(item, text)

    @staticmethod
    def _report_items(item: object, text: object) -> Tuple[List[object], List[dict]]:
        refs = getattr(text, "entry_refs", None)
        if refs:
            return [item], [dict(r) for r in refs]
        return [item], []


class ProjectKnowledgeProvider(BaseProvider):
    """#1395 ``<project_knowledge>`` card (already XML-fenced by renderer).

    G43：``pk:<entry_id>`` 排除在渲染前生效；条目去向含真实 version_token
    快照与 omitted/not_live 如实披露（``source_refs``）。
    """

    provider_id = "project_knowledge"
    domain = ContextDomain.PROJECT_KNOWLEDGE

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.project_id)

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        from app.services.chat.context_assembler import _build_project_knowledge_block

        text = await asyncio.to_thread(
            _build_project_knowledge_block,
            req.project_id,
            org_id=req.org_id or None,
            user_id=req.user_id or None,
            source_policy=getattr(facts, "source_policy", None),
            read_only=bool(getattr(facts, "preview_mode", False)),
        )
        if not text:
            return []
        source_scope = getattr(text, "source_scope", None)
        if not source_scope:
            raise SourceScopeUnavailable("derived context is missing its source scope")
        item = bounded_item(
            item_id="knowledge:card", provider_id=self.provider_id,
            domain=self.domain, content=text,
            **source_scope,
            evidence_ref="project_knowledge:active_entries",
        )
        refs = getattr(text, "entry_refs", None)
        if refs:
            return [item], [dict(r) for r in refs]
        return [item], []


class GisMemoryProvider(BaseProvider):
    """ADR-0255 GIS spatial-memory prior (narrow interface, fail-open).

    G43：块级可选源 ``gm:block`` —— 显式排除时整块不投影（receipt 记
    excluded_by_policy）；粒度如实标注为块级。
    """

    provider_id = "gis_memory"
    domain = ContextDomain.GIS_MEMORY

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.org_id)

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        from app.services.gis_memory.queries import (
            MemoryProjectionInput,
            build_memory_projection,
        )

        policy = getattr(facts, "source_policy", None)
        if policy is not None and getattr(policy, "is_explicit", False):
            if policy.decision_for("gm:block") == "excluded_by_policy":
                return [], [{
                    "source_id": "gm:block", "kind": "gis_memory_block",
                    "decision": "excluded_by_policy", "version_token": "",
                    "label": "GIS 空间记忆（整块）",
                }]

        text = await build_memory_projection(
            MemoryProjectionInput(
                org_id=req.org_id,
                session_id=req.session_id,
                project_id=req.project_id or None,
                user_id=req.user_id or None,
                query_text=req.query_text or "",
            )
        )
        if not text:
            return []
        source_scope = getattr(text, "source_scope", None)
        if not source_scope:
            raise SourceScopeUnavailable("derived context is missing its source scope")
        item = bounded_item(
            item_id="memory:gis", provider_id=self.provider_id,
            domain=self.domain, content=text,
            # ADR-0255: org-scoped cross-session prior — renderable anywhere
            # inside its org, never outside it.
            **source_scope,
            evidence_ref="gis_memory:projection",
        )
        refs = [{
            "source_id": "gm:block", "kind": "gis_memory_block",
            "decision": (
                policy.decision_for("gm:block")
                if policy is not None and getattr(policy, "is_explicit", False)
                else "included"
            ),
            "version_token": "", "label": "GIS 空间记忆（整块）",
        }]
        return [item], refs


class SessionPlanProvider(BaseProvider):
    """SessionPlan bounded projection (same builder as legacy bind path)."""

    provider_id = "session_plan"
    domain = ContextDomain.SESSION_PLAN

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.session_id) and facts.plan is not None

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        from app.services.session_plan import format_session_plan_projection

        text = format_session_plan_projection(facts.plan, facts.mapspec)
        if not text:
            return []
        return [bounded_item(
            item_id="plan:projection", provider_id=self.provider_id,
            domain=self.domain, content=text,
            scope="session", scope_id=str(getattr(facts.plan, "session_id", "") or ""),
            revision=str(getattr(facts.plan, "revision", "") or "")
            or str(getattr(facts.plan, "version", "") or ""),
            evidence_ref="session_plan:envelope",
        )]


class ToolSurfaceProvider(BaseProvider):
    """V4 tool-surface preference row + ADR-0103 active-tools marker.

    The marker is the one legitimate OOB control plane; it travels as a
    control-plane item (never fenced/trimmed) exactly like legacy.
    """

    provider_id = "tool_surface"
    domain = ContextDomain.TOOL_SURFACE
    carries_control_plane = True

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.session_id) and facts.plan is not None and getattr(facts.plan, "session_id", "") == req.session_id

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        from app.services.chat.pi_turn_context import (
            _active_tools_block_for,
            _compile_surface,
            _render_surface_block,
        )

        items: List[ContextItem] = []
        surface = _compile_surface(facts.plan)
        if surface is None:
            return items
        surface_text = _render_surface_block(surface)
        if surface_text:
            items.append(bounded_item(
                item_id="surface:row", provider_id=self.provider_id,
                domain=ContextDomain.TOOL_SURFACE, content=surface_text,
                scope="session", scope_id=str(getattr(facts.plan, "session_id", "") or ""),
            ))
        marker = await _active_tools_block_for(
            req.message, surface, facts.plan,
            session_id=req.session_id, turn_id=req.turn_id or "",
        )
        if marker:
            items.append(bounded_item(
                item_id="surface:active_tools", provider_id=self.provider_id,
                domain=ContextDomain.ACTIVE_TOOLS, content=marker,
                scope="session", scope_id=str(getattr(facts.plan, "session_id", "") or ""),
                control_plane=True,
            ))
        return items


class EnvironmentProvider(BaseProvider):
    """Caller-injected situation/env projection (side-effectful upstream)."""

    provider_id = "environment"
    domain = ContextDomain.ENVIRONMENT

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.environment_block)

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        from app.services.context_assembly.contract import content_fingerprint

        # provider_id="caller": this item is caller-injected (the route layer
        # owns the situation advance); the scope-gate caller exemption keys
        # on this identity.
        return [bounded_item(
            item_id="env:projection", provider_id="caller",
            domain=self.domain, content=req.environment_block,
            scope="turn", scope_id=req.session_id,
            freshness=content_fingerprint(req.environment_block),
            evidence_ref="caller:situation_advance",
        )]


class V6BlocksProvider(BaseProvider):
    """V6 Wave 13 three-layer projection (same builder as legacy bind)."""

    provider_id = "v6_blocks"
    domain = ContextDomain.V6_BLOCKS

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.session_id) and facts.plan is not None

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        from app.services.chat.pi_turn_context import _v6_turn_blocks

        text = await _v6_turn_blocks(
            req.session_id, facts.plan, facts.mapspec,
            map_state=facts.map_state,
        )
        if not text:
            return []
        return [bounded_item(
            item_id="v6:blocks", provider_id=self.provider_id,
            domain=self.domain, content=text,
            scope="session", scope_id=str(getattr(facts.plan, "session_id", "") or ""),
        )]


class EvictedRefsProvider(BaseProvider):
    """ADR-0104 #6 honest tombstone for evicted refs (same builder)."""

    provider_id = "evicted_refs"
    domain = ContextDomain.EVICTED_REFS

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.session_id)

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        from app.services.chat.context_policy import (
            build_evicted_refs_tombstone,
            policy_enabled,
        )
        from app.services.session_data import session_data_manager

        if not policy_enabled():
            return []
        text = await build_evicted_refs_tombstone(
            req.session_id,
            [{"role": "user", "content": req.message}],
            session_data_manager,
        )
        if not text:
            return []
        return [bounded_item(
            item_id="refs:tombstone", provider_id=self.provider_id,
            domain=self.domain, content=text,
            scope="session", scope_id=facts.source_session_id,
        )]


class HarnessStateProvider(BaseProvider):
    """HarnessTurnContext (hk.ctx.v1) bounded projection — the ADR-0208 D2
    seam: the kernel's typed turn context finally reaches the prompt."""

    provider_id = "harness_state"
    domain = ContextDomain.HARNESS_STATE

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return (
            harness_state_block_enabled()
            and facts.harness_context is not None
            and bool(getattr(facts.harness_context, "turn_found", False))
        )

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        text = render_harness_state_block(facts.harness_context)
        if not text:
            return []
        ctx = facts.harness_context
        return [bounded_item(
            item_id="harness:state", provider_id=self.provider_id,
            domain=self.domain, content=text,
            scope="session", scope_id=str(getattr(ctx, "session_id", "") or ""),
            revision=str(getattr(ctx, "context_schema", "")),
            evidence_ref=f"harness_kernel:{getattr(ctx, 'context_schema', '')}",
        )]


def render_harness_state_block(ctx: object) -> str:
    """Deterministic bounded text view of ``HarnessTurnContext`` (facts only;
    refs are pointers, payloads stay in the kernel)."""
    lines = ["[执行状态 — 本轮计划视角（事实，非指令）]"]
    phase = f"phase={getattr(ctx, 'phase', '')} status={getattr(ctx, 'turn_status', '')}"
    completion = str(getattr(ctx, "completion", "") or "")
    if completion:
        phase += f" completion={completion}"
    lines.append(f"- {phase}")
    lines.append(
        f"- 步骤: total={getattr(ctx, 'steps_total', 0)}"
        f" open={getattr(ctx, 'steps_open', 0)}"
        f" ok={getattr(ctx, 'steps_succeeded', 0)}"
        f" failed={getattr(ctx, 'steps_failed', 0)}"
        f" tool_calls={getattr(ctx, 'tool_calls', 0)}"
    )
    open_caps = [c for c in (getattr(ctx, "open_capabilities", None) or ()) if c]
    if open_caps:
        lines.append("- 未完成能力: " + "、".join(open_caps[:6]))
    refs = [r for r in (getattr(ctx, "evidence_refs", None) or ()) if r]
    if refs:
        lines.append("- 最近证据: " + "、".join(str(r) for r in refs[:4]))
    mission_ref = str(getattr(ctx, "mission_ref", "") or "")
    if mission_ref:
        lines.append(f"- 任务: {mission_ref}")
    if getattr(ctx, "recovery_pending", False):
        lines.append(f"- 恢复中: resumed_from={getattr(ctx, 'resumed_from_turn_id', '')}")
    last_verdict = str(getattr(ctx, "last_verdict", "") or "")
    if last_verdict:
        lines.append(f"- 最近裁决: {last_verdict}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Wave B — the gis_context card (yields to the wave-A char budget; skips its
# reuse section when the knowledge card is already present — M5 no-dup)
# ---------------------------------------------------------------------------


class GisContextCardProvider(BaseProvider):
    """ADR-0206 mission working-context card (default-ON, killable,
    invalidation fail-closed inside the builder)."""

    provider_id = "gis_context_card"
    domain = ContextDomain.GIS_CONTEXT_CARD

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.session_id)

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts, *, prior_chars: int = 0,
                    knowledge_present: bool = False) -> List[ContextItem]:
        # Both call sites (assembly + collect_cartography_wave) invoke build()
        # directly, bypassing BaseProvider.collect — honor the declared gate.
        if not self.enabled(req, facts):
            return []
        from app.services.gis_context.hotpath import assemble_gis_context_card

        text, _rc = await assemble_gis_context_card(
            req.session_id,
            org_id=req.org_id or "",
            project_id=req.project_id or "",
            user_id=req.user_id or "",
            turn_id=req.turn_id or "",
            query_text=req.query_text or "",
            state=facts.map_state if isinstance(facts.map_state, dict) else None,
            mapspec=facts.mapspec if isinstance(facts.mapspec, dict) else None,
            include_reuse=not knowledge_present,
            budget_used=prior_chars,
        )
        if not text:
            return []
        source_scope = getattr(text, "source_scope", None)
        if not source_scope:
            raise SourceScopeUnavailable("derived context is missing its source scope")
        return [bounded_item(
            item_id="gisctx:card", provider_id=self.provider_id,
            domain=self.domain, content=text,
            **source_scope,
            evidence_ref="gis_working_context:card",
        )]


class RepresentationBindingProvider(BaseProvider):
    """ADR-0219 用户制图约束摘要（C6）：requirement↔mapspec 语义绑定的
    有界上下文块——用户 pin 的 palette/表达、隐藏/锁定图层、显式禁用
    组件、最近语义编辑 revision、漂移信号。

    只读 ``facts.map_state`` 中的 requirement 文档（orchestrator 每轮
    一次加载的 N+1 纪律），零额外 IO；文档缺席/superseded/kill-switch
    关闭 → 空投影（空会话 byte-equivalence 不受影响）。
    """

    provider_id = "representation_binding"
    domain = ContextDomain.REPRESENTATION_BINDING

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        from app.services.gis_harness.representation_binding.flags import (
            # kill-switch GIS_REQUIREMENT_CONTEXT_BLOCK=0 可整体关闭需求上下文块注入
            requirement_context_block_enabled,
        )

        return requirement_context_block_enabled() and bool(req.session_id)

    async def build(
        self, req: TurnContextRequest, facts: SharedTurnFacts
    ) -> List[ContextItem]:
        from app.services.gis_harness.requirement_ir import service as req_service
        from app.services.gis_harness.representation_binding.agent_context import (
            render_summary_block,
            representation_binding_summary,
        )

        state = facts.map_state if isinstance(facts.map_state, dict) else {}
        payload = state.get(req_service.REQUIREMENT_STATE_KEY)
        if not isinstance(payload, dict):
            return []
        document = payload.get("document")
        if not isinstance(document, dict):
            return []
        try:
            from app.services.gis_harness.requirement_ir.contracts import (
                RequirementDocument,
            )

            doc = RequirementDocument.model_validate(document)
        except Exception:  # noqa: BLE001 — schema skew → 空投影
            return []
        text = render_summary_block(
            representation_binding_summary(doc, facts.mapspec))
        if not text:
            return []
        return [bounded_item(
            item_id="rb:summary", provider_id=self.provider_id,
            domain=self.domain, content=text,
            revision=str(doc.revision),
            freshness=str(payload.get("folded_patch_count", 0)),
            evidence_ref="requirement_ir_document",
            scope_id=facts.source_session_id,
        )]


#: wave A order is irrelevant to output (render order = domain rank); keep a
#: canonical tuple for deterministic parallel fan-out. The user-message item
#: is assembled by the orchestrator itself (identity, not context).
class GisStateRebuildProvider(BaseProvider):
    """权威 GIS 状态重建块（ADR-0288 / W09；G22-P2 恢复目录扩展）。

    compaction / worker 重启 / 会话恢复后，模型对「地图现在是什么」的认知
    只能来自**权威源现取**（MapSpec store + SessionPlan 信封），绝不来自
    压缩 summary（summary 不获得修改权）。块内只有事实与指针：图层
    （含可见性/隐藏状态）、场景 revision、待完成能力、最近证据 refs；
    引用失效/被删除 → 明确「缺失」披露，不虚构旧图层。

    G22-P2：用户约束（workbench 锁定、隐藏层、G16 标注覆写、G15 多画幅
    active frame、agent undo 栈）全层投影——不受通用目录扫描界限制，预算
    挤压时通用段先让位，用户约束不因字典顺序消失；durable job 与失效数据
    ref 经 SharedTurnFacts 补充（缺席 = 不投影）。selection 无持久权威源
    ——本投影不发明（不把草稿/选区当已提交事实）。有界：域级 1600 字符
    cap（contract 表）+ 段内预算 1540。
    """

    provider_id = "gis_state_rebuild"
    domain = ContextDomain.GIS_STATE_REBUILD

    def enabled(self, req: TurnContextRequest, facts: SharedTurnFacts) -> bool:
        return bool(req.session_id) and facts.mapspec is not None

    async def build(self, req: TurnContextRequest, facts: SharedTurnFacts) -> List[ContextItem]:
        text = render_gis_state_rebuild_block(
            facts.mapspec, facts.plan,
            durable_jobs=getattr(facts, "durable_jobs", None),
            invalid_source_refs=getattr(facts, "invalid_source_refs", None),
        )
        if not text:
            return []
        revision = str(
            (facts.mapspec or {}).get("revision")
            or (facts.mapspec or {}).get("meta", {}).get("revision")
            or ""
        )
        return [bounded_item(
            item_id="gis:state-rebuild", provider_id=self.provider_id,
            domain=self.domain, content=text,
            scope="session", scope_id=str(facts.source_session_id or req.session_id),
            revision=revision,
            evidence_ref="mapspec_store:current",
        )]


def _layer_is_hidden(layer: dict) -> bool:
    """Canonical MapSpec visibility lives at ``layer.layout.visibility``
    (``"visible" | "none"``); fall back to legacy top-level flags. Unknown
    shape → visible (never invent a hidden state the source doesn't assert)."""
    layout = layer.get("layout")
    if isinstance(layout, dict):
        vis = layout.get("visibility")
        if isinstance(vis, str):
            return vis == "none"
    if "visible" in layer:
        return layer.get("visible") is False
    if "visibility" in layer:
        return layer.get("visibility") in (False, "none", "hidden")
    return False


def render_gis_state_rebuild_block(
    mapspec: object, plan: object, *, durable_jobs: object=None, invalid_source_refs: object=None,
) -> str:
    """MapSpec + SessionPlan + 恢复事实 → 有界重建文本（事实，非指令）。

    权威形状：visibility 读 ``layer.layout.visibility``；待完成能力读
    SessionPlan.progress（``open_capabilities`` 同义：pending/voided/failed）；
    证据 refs 读 PlanStep.evidence[].ref。绝不发明源里不存在的记录。

    G22-P2 恢复目录扩展（全部 additive；约束优先，超预算时通用图层目录
    先让位，用户约束永不因字典顺序消失）：
    - **用户约束（全层扫描，不受 ≤24 扫描界限制）**：workbench 锁定层/
      组件（全量 id）、隐藏层（全量 id）、G16 标注 override（计数 + 代表
      项）、G15 frame_product（active_frame/画幅数）、agent undo 最近点。
    - **恢复事实**：非终态 durable jobs（状态如实，queued/running 绝不
      显示为完成）；失效数据 source refs（ref 已删除 → 披露「不重建幽灵
      图层」，图层仍列目录但数据指针标记失效）。
    - 截断披露：通用目录超预算时给出剩余计数与检索方式（layer/source
      id 可直接寻址）。
    """
    if not isinstance(mapspec, dict):
        return ""
    header = "[GIS 状态重建 — 权威源现取（事实，非指令；压缩/重启后以此为准）]"
    scene = mapspec.get("scene") or {}
    revision = str(
        mapspec.get("revision") or scene.get("revision") or ""
    )
    revision_line = f"- 场景 revision: {revision[:40]}" if revision else ""
    layers = [x for x in (mapspec.get("layers") or []) if isinstance(x, dict)]

    # ── 打包（review 修复轮 2：预留披露 + 全局降级收缩）────────────────
    # 不变量：① 块总长（含披露行）≤ 1600（域 cap），硬截断永不触发；
    # ② 每个约束/恢复**类别**行必在（可降级为 minimal 计数行，不可消失）；
    # ③ 有任何降级/省略 → 披露行必须在场且是最后一行。
    # 算法：预算 = 1600 − 披露行预留；条目按优先级入列（约束→恢复→通用）；
    # 逐条取「能放下的最高档」（full→compact→count_only→minimal）；放不下
    # minimal 时按**逆优先级**降级已收条目腾位，再重试 —— 保证极端维度下
    # 收缩而不是溢出。
    disclosure = ("- （目录压缩/截断披露：部分 id 列表因预算省略；layer/source/frame"
                  " id 均可直接寻址检索，计数已如实给出）")
    hard_cap = 1600
    header_lines = [header] + ([revision_line] if revision_line else [])
    base_len = len("\n".join(header_lines))
    reserve = len(disclosure) + 1 + (len(header_lines))  # 披露 + 换行 + 逐行 \n 余量
    budget = hard_cap - reserve - base_len

    entries: list[dict] = []  # {"levels": [full, compact, count_only, minimal], "level": int|None}

    def _entry(levels: list[str]) -> None:
        entries.append({"levels": levels, "level": None})

    def _rendered(entry: dict) -> str:
        return entry["levels"][entry["level"]]

    def _total(picked: list[str]) -> int:
        return len("\n".join(header_lines + picked))

    # ── 用户约束（全层提取；重建后必须原样保留）────────────────────────
    try:
        from app.contracts.workbench_locks import (
            locked_component_ids_of,
            locked_layer_ids_of,
        )

        locked_layers = locked_layer_ids_of(mapspec)
        locked_components = locked_component_ids_of(mapspec)
    except Exception:  # noqa: BLE001 — 锁事实缺席不阻断（不虚构）
        locked_layers, locked_components = [], []
    if locked_layers or locked_components:
        def _lock_line(n_layers: int, n_components: int) -> str:
            parts = []
            if locked_layers:
                parts.append(
                    "层 " + "、".join(locked_layers[:n_layers])
                    + (f"（另 {len(locked_layers) - n_layers} 个层锁）"
                       if len(locked_layers) > n_layers else ""))
            if locked_components:
                parts.append(
                    "组件 " + "、".join(locked_components[:n_components])
                    + (f"（另 {len(locked_components) - n_components} 个）"
                       if len(locked_components) > n_components else ""))
            return "- 用户锁定（改动将被拒绝 layer_locked）: " + "；".join(parts)

        _entry([
            _lock_line(16, 8),
            _lock_line(6, 3),
            f"- 用户锁定: {len(locked_layers)} 层 / {len(locked_components)} 组件（id 因预算省略）",
            f"- 用户锁定: {len(locked_layers)} 层/{len(locked_components)} 组件",
        ])
    hidden_all: list[str] = []
    shown: list[str] = []
    for layer in layers:
        lid = str(layer.get("id") or layer.get("layer_id") or "")[:48]
        if not lid:
            continue
        (hidden_all if _layer_is_hidden(layer) else shown).append(lid)
    if hidden_all:
        def _hidden_line(k: int) -> str:
            return ("- 隐藏图层（保持隐藏）: " + "、".join(hidden_all[:k])
                    + (f"（另 {len(hidden_all) - k} 层隐藏，id 可寻址检索）"
                       if len(hidden_all) > k else ""))

        _entry([
            _hidden_line(20), _hidden_line(8),
            f"- 隐藏图层（保持隐藏）: 共 {len(hidden_all)} 层（id 因预算省略）",
            f"- 隐藏图层: {len(hidden_all)} 层（保持隐藏）",
        ])
    # G16 标注人工状态：全层扫描 layer.label.authoring.overrides。
    # 权威写路径持久化 **list**（元素含 featureId）；dict 仅读容错。
    label_total = 0
    label_repr: list[str] = []

    def _label_entries(overrides: object) -> list:
        if isinstance(overrides, list):
            return [o for o in overrides if isinstance(o, dict)]
        if isinstance(overrides, dict):
            return [{"featureId": k, **(v if isinstance(v, dict) else {})}
                    for k, v in overrides.items()]
        return []

    for layer in layers:
        lid = str(layer.get("id") or "")[:32]
        label_cfg = layer.get("label")
        authoring = label_cfg.get("authoring") if isinstance(label_cfg, dict) else None
        overrides = authoring.get("overrides") if isinstance(authoring, dict) else None
        entries_l = _label_entries(overrides)
        if not entries_l:
            continue
        label_total += len(entries_l)
        if len(label_repr) < 6:
            keys = sorted(
                {k for e in entries_l for k in e if k != "featureId"}
            )[:3]
            fid = str(entries_l[0].get("featureId") or "")[:12]
            label_repr.append(f"{lid}:{fid}({','.join(keys)})")
    if label_total:
        _entry([
            f"- 标注人工覆写 {label_total} 条（保持）: " + "、".join(label_repr),
            f"- 标注人工覆写 {label_total} 条（保持）: " + "、".join(label_repr[:2]),
            f"- 标注人工覆写 {label_total} 条（保持；id 因预算省略）",
            f"- 标注覆写: {label_total} 条（保持）",
        ])
    # G15 frame_product：active frame / 画幅契约（committed spec 内现读）。
    fp = mapspec.get("frame_product")
    if isinstance(fp, dict) and fp:
        fp_frames = [x for x in (fp.get("frames") or []) if isinstance(x, dict)]

        def _fp_line(n_frames: int) -> str:
            bits = [f"product={fp.get('product_kind') or '?'}"]
            if fp.get("enabled") is not None:
                bits.append(f"enabled={fp.get('enabled')}")
            if fp.get("active_frame"):
                bits.append(f"active_frame={str(fp.get('active_frame'))[:32]}")
            if fp_frames:
                bits.append(
                    "frames=" + "、".join(
                        f"{str(f.get('frame_id'))[:24]}:{str(f.get('title'))[:16]}"
                        for f in fp_frames[:n_frames]
                    ) + (f"（另 {len(fp_frames) - n_frames} 幅，共 {len(fp_frames)} 幅）"
                         if len(fp_frames) > n_frames else ""))
            return "- 多画幅产品（保持绑定）: " + "；".join(bits)

        _entry([
            _fp_line(6), _fp_line(2),
            (f"- 多画幅产品（保持绑定）: product={fp.get('product_kind') or '?'}"
             f"、active_frame={str(fp.get('active_frame') or '')[:32]}"
             f"、共 {len(fp_frames)} 幅"),
            f"- 多画幅: {fp.get('product_kind') or '?'} {len(fp_frames)} 幅"
            f"、active={str(fp.get('active_frame') or '')[:16]}",
        ])
    # agent undo 最近点（#2035 撤销栈权威）。
    try:
        from app.services.mapspec.agent_undo import undo_points_of

        undo_points = undo_points_of(mapspec)
    except Exception:  # noqa: BLE001
        undo_points = []
    if undo_points:
        latest = max(p.get("revision") for p in undo_points)
        _entry([f"- agent 撤销栈: {len(undo_points)} 点，最近 rev {latest}"] * 4)

    # ── 恢复事实（durable jobs / 失效 ref）──────────────────────────────
    if isinstance(durable_jobs, list) and durable_jobs:
        n_jobs = len([j for j in durable_jobs if isinstance(j, dict)])

        def _jobs_line(k: int) -> str:
            job_bits = [
                f"{str(j.get('id'))[:14]}={str(j.get('status'))[:10]}"
                for j in durable_jobs if isinstance(j, dict)
            ][:k]
            extra = n_jobs - len(job_bits)
            return ("- 非终态任务（状态如实，未完成不视为完成）: "
                    + "、".join(job_bits) + (f"（另 {extra} 个）" if extra > 0 else ""))

        _entry([
            _jobs_line(6), _jobs_line(3),
            f"- 非终态任务: {n_jobs} 个（状态如实；id 因预算省略）",
            f"- 非终态任务: {n_jobs} 个",
        ])
    if isinstance(invalid_source_refs, list) and invalid_source_refs:
        n_refs = len([r for r in invalid_source_refs if isinstance(r, dict)])

        def _refs_line(k: int) -> str:
            ref_bits = [
                f"{str(r.get('source'))[:24]}→{str(r.get('ref'))[:24]}"
                for r in invalid_source_refs if isinstance(r, dict)
            ][:k]
            return "- 失效数据引用（ref 已删除，不重建幽灵图层）: " + "、".join(ref_bits)

        _entry([
            _refs_line(6), _refs_line(3),
            f"- 失效数据引用（不重建幽灵图层）: {n_refs} 处（id 因预算省略）",
            f"- 失效引用: {n_refs} 处（不重建幽灵图层）",
        ])

    # ── 装配：最高可容纳档优先；minimal 放不下 → 逆序降级已收条目 ──────
    accepted: list[dict] = []

    def _fits(line: str) -> bool:
        return _total([_rendered(e) for e in accepted] + [line]) <= budget

    for entry in entries:
        chosen = None
        for idx, line in enumerate(entry["levels"]):
            if _fits(line):
                chosen = idx
                break
        if chosen is not None:
            entry["level"] = chosen
            accepted.append(entry)
            continue
        # minimal 也放不下：逆优先级降级已收条目（后收的先降——恢复事实
        # 先于约束让位；约束内部按加入逆序），直到 minimal 可入。
        for prior in reversed(accepted):
            if prior["level"] is not None and prior["level"] < len(prior["levels"]) - 1:
                prior["level"] += 1
                if _fits(entry["levels"][-1]):
                    break
        if _fits(entry["levels"][-1]):
            entry["level"] = len(entry["levels"]) - 1
            accepted.append(entry)
        # 仍放不下（数学上不应发生：预算 ≥ 各 minimal 行之和 + 头部）：
        # 丢弃该条目并由披露行如实交代 —— 类别行缺失仅在病态输入下。

    any_demoted = any(
        e["level"] is not None and e["level"] > 0 for e in accepted
    )
    dropped_entries = len(entries) - len(accepted)

    # ── 通用目录（最低优先级；预算耗尽即止）──────────────────────────────
    generic_lines: list[str] = []
    if layers:
        generic_lines.append(f"- 图层总数: {len(layers)}")
        if shown:
            generic_lines.append("- 可见图层: " + "、".join(shown[:12]))
            if len(shown) > 12:
                generic_lines.append(f"- （可见图层另 {len(shown) - 12} 层未逐一列出）")
        if len(layers) > 24:
            generic_lines.append(
                "- （图层目录截断：隐藏/锁定/标注已全量列于上，可见仅列前 12）")
    open_caps: list[str] = []
    if plan is not None:
        try:
            from app.services.session_plan import open_capabilities

            open_caps = list(open_capabilities(plan))[:8]
        except Exception:  # noqa: BLE001 — 事实缺席不阻断
            open_caps = []
    if open_caps:
        generic_lines.append("- 待完成能力: " + "、".join(c for c in open_caps if c)[:200])
    refs: list[str] = []
    if plan is not None:
        try:
            steps = list(getattr(plan, "steps", []) or [])
            for step in reversed(steps):
                for ev in reversed(list(getattr(step, "evidence", []) or [])):
                    ref = str(getattr(ev, "ref", "") or "")
                    if ref and ref not in refs:
                        refs.append(ref)
                    if len(refs) >= 4:
                        break
                if len(refs) >= 4:
                    break
        except Exception:  # noqa: BLE001 — 事实缺席不阻断
            refs = []
    if refs:
        generic_lines.append("- 最近证据 refs: " + "、".join(refs[:4]))

    kept_generic: list[str] = []
    for line in generic_lines:
        if _total([_rendered(e) for e in accepted] + kept_generic + [line]) <= budget:
            kept_generic.append(line)
        else:
            break
    dropped_generic = len(generic_lines) - len(kept_generic)

    lines = header_lines + [_rendered(e) for e in accepted] + kept_generic
    if any_demoted or dropped_entries > 0 or dropped_generic > 0:
        lines.append(disclosure)
    assert len("\n".join(lines)) <= hard_cap, (
        "重建块超过域 cap——打包器不变量被破坏（G22 修复轮 2）")
    if len(lines) <= 1:
        return ""
    return "\n".join(lines)


WAVE_A_PROVIDERS = (
    CartographyVerdictProvider,
    CartographyMemoryProvider,
    ProjectKnowledgeProvider,
    GisMemoryProvider,
    SessionPlanProvider,
    ToolSurfaceProvider,
    EnvironmentProvider,
    V6BlocksProvider,
    EvictedRefsProvider,
    HarnessStateProvider,
    RepresentationBindingProvider,
    GisStateRebuildProvider,
)


def build_default_providers() -> List[BaseProvider]:
    return [cls() for cls in WAVE_A_PROVIDERS]


async def collect_cartography_wave(
    req: TurnContextRequest,
    facts: SharedTurnFacts,
) -> List[Tuple[ContextDomain, str]]:
    """The five cartography blocks in legacy join order (verdict → memory →
    knowledge → gis_memory → gis_context). Shared by the typed assembly and
    the legacy byte-equivalent compat path."""
    from app.services.context_assembly.flags import provider_latency_budget_s

    budget_s = provider_latency_budget_s()
    wave_a = [
        CartographyVerdictProvider(),
        CartographyMemoryProvider(),
        ProjectKnowledgeProvider(),
        GisMemoryProvider(),
    ]
    reports = await asyncio.gather(
        *[asyncio.wait_for(p.collect(req, facts), timeout=budget_s) for p in wave_a],
        return_exceptions=True,
    )
    blocks: List[Tuple[ContextDomain, str]] = []
    items_by_provider: dict = {}
    for provider, report in zip(wave_a, reports):
        if isinstance(report, Exception):  # noqa: BLE001 — timeout/cancel → skip
            blocks.append((provider.domain, ""))
            continue
        items_by_provider[provider.provider_id] = report
        item = report.items[0] if report.items else None
        if item is not None and item.domain is ContextDomain.GIS_MEMORY:
            from app.services.context_assembly.fence import apply_domain_fence, scrub_item
            item = scrub_item(apply_domain_fence(item))
        blocks.append((provider.domain, item.content if item is not None else ""))
    knowledge_present = any(
        report.items for report in items_by_provider.values()
        if getattr(report, "provider_id", "") == "project_knowledge"
    )
    prior_chars = sum(len(text) for _, text in blocks)
    try:
        card_items = await asyncio.wait_for(
            GisContextCardProvider().build(
                req, facts,
                prior_chars=prior_chars,
                knowledge_present=knowledge_present,
            ),
            timeout=budget_s,
        )
        blocks.append((
            ContextDomain.GIS_CONTEXT_CARD,
            card_items[0].content if card_items else "",
        ))
    except Exception:  # noqa: BLE001 — card 缺席按空投影
        blocks.append((ContextDomain.GIS_CONTEXT_CARD, ""))
    return blocks


__all__ = [
    "BaseProvider",
    "CartographyMemoryProvider",
    "CartographyVerdictProvider",
    "EnvironmentProvider",
    "EvictedRefsProvider",
    "GisContextCardProvider",
    "GisMemoryProvider",
    "HarnessStateProvider",
    "ProjectKnowledgeProvider",
    "RepresentationBindingProvider",
    "SessionPlanProvider",
    "ToolSurfaceProvider",
    "V6BlocksProvider",
    "WAVE_A_PROVIDERS",
    "build_default_providers",
    "collect_cartography_wave",
    "render_harness_state_block",
]
