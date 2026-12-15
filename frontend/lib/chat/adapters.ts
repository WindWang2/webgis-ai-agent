/**
 * Chat SSE 事件 typed adapters（H03 / #1554）。
 *
 * use-sse-stream 的 onEvent if/else 链吸收了大量领域逻辑（step_result
 * 巨分支 ~230 行、map_finalization 披露、plan 载荷规范化、错误分类）。
 * 本模块把各事件域的处理拆为**纯决策函数**：`(payload, ctx) => Decision`
 * —— 不触 store/window/fetch；hook 作为薄 orchestration 外壳执行决策
 * （store 写、fetch 派发、dispatchAction）。决策函数可独立做决策表测试。
 *
 * 与 message-reducer.ts 的分工：reducer 只做消息数组变换；adapter 做事件
 * 载荷 → 领域动作的翻译（含 HUD/工作台/地图 mutation 决策）。
 */
import type { StepResultPayload } from '@/lib/api/chat';
import type { StepResultEvent } from '@/lib/results/types';
import type { ToolCallEntry, PlanProposalPayload } from '@/lib/store/hud-types';
import type { AgentPlanState } from '@/lib/types/agent-plan';
import type { MapActionPayload } from '@/lib/types';
import type { ChatStreamMessage, ToolCallStatus } from '@/lib/chat/message-reducer';
import { buildMvtTileUrl } from '@/lib/map-kit/tile-url';

// ── token adapter ──────────────────────────────────────────────────────

export interface TokenDecision {
  chunk: string;
  isReasoning: boolean;
}

/** token/content → TokenBatcher 入参；非 token 类事件返回 null。 */
export function tokenDecision(event: { event: string; data: unknown }): TokenDecision | null {
  if (event.event !== 'token' && event.event !== 'content') return null;
  const data = event.data as { content?: string; is_reasoning?: boolean; type?: string };
  return {
    chunk: data?.content || '',
    isReasoning: !!(data?.is_reasoning || data?.type === 'reasoning'),
  };
}

// ── plan events adapter（plan_ready / plan_step_done / plan_finalized）──

/** plan_ready 载荷 → AgentPlanState（#615 恢复计划的 done → status）。 */
export function planReadyDecision(
  data: Record<string, unknown>,
): AgentPlanState | null {
  try {
    const steps = (data.steps ?? []) as Array<Record<string, unknown>>;
    return {
      intent: data.intent as string,
      domains: (data.domains as string[]) ?? [],
      steps: steps.map((s) => ({
        n: s.n as number,
        goal: s.goal as string,
        // 后端缺席时回退 "core"（与 legacy plan_ready 发射同源语义）
        tool_family: (s.tool_family as string) ?? 'core',
        // #615: restored plans carry done:bool per step — map to the
        // status PlanCard renders, don't hardcode pending.
        status: s.done ? ('done' as const) : ('pending' as const),
      })),
      finalized: false,
    };
  } catch {
    return null;
  }
}

// ── map_finalization adapter（ADR-0081 完成态披露）────────────────────

export interface MapFinalizationContext {
  /** 当前会话 id（INV-2 跨会话守卫）。 */
  sessionId: string | undefined;
  /** 同会话同状态去重状态（review H-6；hook 持有，adapter 保持纯）。 */
  lastNotice: { sessionId: string; status: string; notice: string } | null;
}

export interface MapFinalizationDecision {
  /** 携带 bbox 才有可执行的视口动作（review D-6 幂等门）。 */
  command: MapActionPayload | null;
  /** 需要用户可见 toast 的异常披露（完成态零噪声）。 */
  notice: { text: string } | null;
  /** 去重状态的新值（调用方回写；null 表示不变）。 */
  nextLastNotice: MapFinalizationContext['lastNotice'];
}

export function mapFinalizationDecision(
  data: unknown,
  ctx: MapFinalizationContext,
  /** finalizationUserNotice 注入（避免 adapters→finalizer 反向耦合测试）。 */
  noticeOf: (payload: unknown) => string | null,
): MapFinalizationDecision {
  const payload = (data ?? {}) as {
    status?: string;
    result_bbox?: number[];
    session_id?: string;
  };
  // INV-2 同款跨会话守卫：旧会话迟到的 finalization 不得把新会话的相机 fit 走。
  if (
    typeof payload.session_id === 'string'
    && payload.session_id
    && payload.session_id !== ctx.sessionId
  ) {
    return { command: null, notice: null, nextLastNotice: null };
  }
  let command: MapActionPayload | null = null;
  if (Array.isArray(payload.result_bbox)) {
    command = {
      command: 'MAP_FINALIZATION',
      params: {
        status: String(payload.status ?? 'pending'),
        bbox: payload.result_bbox as [number, number, number, number],
      },
    };
  }
  const noticeText = noticeOf(payload);
  let notice: { text: string } | null = null;
  let nextLastNotice = ctx.lastNotice;
  if (noticeText) {
    const currentStatus = String(payload.status ?? '');
    const dupes = ctx.lastNotice
      && ctx.lastNotice.sessionId === (ctx.sessionId ?? '')
      && ctx.lastNotice.status === currentStatus
      && ctx.lastNotice.notice === noticeText;
    if (!dupes) {
      notice = { text: noticeText };
      nextLastNotice = { sessionId: ctx.sessionId ?? '', status: currentStatus, notice: noticeText };
    }
  }
  return { command, notice, nextLastNotice };
}

// ── error events adapter（error / step_error / task_error）─────────────

export interface ErrorEventDecision {
  /** step_error：终态对应工具行（V7 两段式匹配键）。 */
  toolStatus: { tool: string; error?: string; stepId?: string } | null;
  /** 流级死亡：清空 turn-scoped pending args（#466）。 */
  resetPendingToolArgs: boolean;
  /** 流级死亡：兜底终结全部 running 行（#608）。 */
  finalizeAllRunning: boolean;
  /** 用户可见 detail（B-P2-13：保留已流式内容，只追加 detail）。 */
  detail: string;
}

// ── clarification adapter（方向 3 / ADR-0222） ─────────────────────────

/**
 * `clarification` 事件载荷 → 卡片初始状态。
 *
 * 有界校验（fail-closed，不渲染半张卡）：request_id/revision 必在、
 * questions 1..2、每问 context_key 必在、options ≤4、字符串长度粗界。
 * 通过 → status='open' 的 ClarificationCardState；否则 null。
 */
export function clarificationDecision(
  payload: unknown,
): import('@/lib/types/clarification').ClarificationCardState | null {
  const data = (payload ?? {}) as Record<string, unknown>;
  const requestId = typeof data.request_id === 'string' ? data.request_id : '';
  const revision = typeof data.requirement_revision === 'number' ? data.requirement_revision : 0;
  if (!requestId || requestId.length > 64 || !Number.isInteger(revision) || revision < 1) {
    return null;
  }
  const rawQuestions = Array.isArray(data.questions) ? data.questions : [];
  if (rawQuestions.length < 1 || rawQuestions.length > 2) return null;
  const boundedStr = (v: unknown, max: number): string =>
    typeof v === 'string' ? v.slice(0, max) : '';
  const questions: import('@/lib/types/clarification').ClarificationQuestion[] = [];
  for (const raw of rawQuestions) {
    const q = (raw ?? {}) as Record<string, unknown>;
    const contextKey = boundedStr(q.context_key, 64);
    if (!contextKey) return null;
    const options = (Array.isArray(q.options) ? q.options : []).slice(0, 4)
      .map((o) => (o ?? {}) as Record<string, unknown>)
      .filter((o) => typeof o.value === 'string' && o.value.length > 0)
      .map((o) => ({
        value: String(o.value).slice(0, 128),
        label_zh: boundedStr(o.label_zh, 200),
        label_en: boundedStr(o.label_en, 200),
        is_default: o.is_default === true,
      }));
    questions.push({
      code: boundedStr(q.code, 64),
      context_key: contextKey,
      path: boundedStr(q.path, 128),
      question_zh: boundedStr(q.question_zh, 200),
      question_en: boundedStr(q.question_en, 200),
      options,
      allow_free_text: q.allow_free_text === true,
      can_waive: q.can_waive === true,
      default_value: boundedStr(q.default_value, 128),
      default_rationale: boundedStr(q.default_rationale, 200),
      reason_summary: boundedStr(q.reason_summary, 200),
    });
  }
  const envelope: import('@/lib/types/clarification').ClarificationEnvelope = {
    schema_version: boundedStr(data.schema_version, 64),
    request_id: requestId,
    session_id: boundedStr(data.session_id, 64),
    document_id: boundedStr(data.document_id, 64),
    requirement_revision: revision,
    raised_turn_id: boundedStr(data.raised_turn_id, 64),
    questions,
    defaultable: data.defaultable === true,
  };
  return { envelope, status: 'open' };
}

export function errorEventDecision(event: { event: string; data: unknown }): ErrorEventDecision {
  const data = (event.data ?? {}) as { error?: unknown; tool?: unknown; step_id?: unknown };
  const isStep = event.event === 'step_error';
  const isStreamLevel = event.event === 'error' || event.event === 'task_error';
  const raw = data?.error;
  const detail =
    typeof raw === 'string' && raw.trim()
      ? raw
      : isStep
        ? '工具执行失败。'
        : '请求失败，请重试。';
  return {
    toolStatus: isStep && typeof data?.tool === 'string' && data.tool
      ? {
          tool: data.tool,
          error: typeof raw === 'string' ? raw : undefined,
          stepId: typeof data?.step_id === 'string' ? data.step_id : undefined,
        }
      : null,
    resetPendingToolArgs: isStreamLevel,
    finalizeAllRunning: isStreamLevel,
    detail,
  };
}

// ── step_result adapter（最大巨分支）────────────────────────────────────

export interface StepResultAdapterContext {
  sessionId: string | undefined;
  accentColor: string;
  /** 时间注入（adapter 保持可测确定性；图层 id 兜底与 mapspec 代戳）。 */
  now: number;
  /** i18n 注入（图层语义名：搜索结果/热力分析/分析结果）。 */
  labelFor: (tool: string, name?: string) => string;
}

export interface LayerMountDecision {
  layerId: string;
  /** addLayer 的完整入参（字段与旧 wire 计算逐一同源）。 */
  addLayerArg: Record<string, unknown>;
  /** runtimePatch + ref 存在时的镜像更新（幂等，见 hook 注释）。 */
  updateLayerArg: { id: string; arg: Record<string, unknown> } | null;
  /** agent 声明 visible → 标记当前轮并收起旧轮可见层（turn-focus）。 */
  agentDisplayed: boolean;
  /** layer_meta.title → HUD cartography 标题。 */
  cartographyTitle: string | null;
  /** V3 Performance：GeoJSON vs MVT 拉取决策（fetch 派发仍归 hook）。 */
  shouldFetchFullFC: boolean;
}

export interface StepResultDecision {
  /** Result Workbench 记录（captureStepResult 入参）。 */
  workbenchCapture: StepResultEvent | null;
  /** ToolCallChain 终态（completed）。 */
  toolStatus: { tool: string; stepId?: string; extra?: Partial<ToolCallEntry> } | null;
  /** propose_plan 结果 → 消息 plan 挂载。 */
  planProposal: PlanProposalPayload | null;
  /** /goal 03：vector_feature_edit_preview 结果 → 消息编辑提案卡挂载。 */
  featureEditProposal: import('@/lib/types/feature-edit').FeatureEditProposalState | null;
  /** /goal 03：commit 工具自动提交回执（数据刷新 + 卡片推进）。 */
  featureEditCommit: { plan_id: string; ref_id: string; content_revision_after?: number; receipt?: Record<string, unknown> } | null;
  /** deep_explore explorer_task → 独立进度流（#518）。 */
  explorerTaskId: string | null;
  /** 图层挂载决策。 */
  layerMount: LayerMountDecision | null;
  /** chart 数据（generate_chart）。 */
  chart: unknown;
  /** 挂载 chip + workbench 深链（消息 reducer 入参）。 */
  chip: { layerName: string; resultId: string | undefined } | null;
}

// 大要素 ref 图层内联 GeoJSON 的阈值（V3 Performance，与 hook 旧值一致）。
export const VECTOR_TILE_THRESHOLD = 5000;

type CompiledSpecLayer = { type?: unknown; paint?: unknown };

/**
 * 已编译结果（`is_compiled` + `mapspec`）里绑定到**本**结果的 MapSpec 层。
 * 优先 `runtime_patch.layer_id`（同一份 mapspec 累积了此前各步的层，不能取
 * 首层），回退到 `provenance.result_ref` 等于本结果 ref 的那一层。
 */
export function compiledSpecLayerFor(
  result: unknown,
  layerId: unknown,
  resultRef: unknown,
): CompiledSpecLayer | null {
  const mapspec = (result as { mapspec?: unknown } | null)?.mapspec;
  if (!mapspec || typeof mapspec !== 'object') return null;
  const layers = (mapspec as { layers?: unknown }).layers;
  if (!Array.isArray(layers)) return null;
  const candidates = layers.filter(
    (layer): layer is CompiledSpecLayer => !!layer && typeof layer === 'object',
  );
  const byId = typeof layerId === 'string'
    ? candidates.find((layer) => (layer as { id?: unknown }).id === layerId)
    : undefined;
  const byRef = byId ?? (typeof resultRef === 'string'
    ? candidates.find(
        (layer) =>
          (layer as { provenance?: { result_ref?: unknown } }).provenance?.result_ref === resultRef,
      )
    : undefined);
  return byRef ?? null;
}

/**
 * MapSpec 层型 → HUD 挂载行的呈现开关。HUD 的 vector 行按几何混排补子层
 * （面几何 → 填充 + 描边），而 MapSpec 层型才是权威呈现：`line` = 仅描边
 * （行政区边界不得被补成半透明填充）、`circle` 半径取 Spec。颜色仍走
 * runtime_patch.style（服务端审核过的呈现），不在此覆盖。
 */
export function compiledSpecStyle(
  type: string | null,
  paint: Record<string, unknown> | null | undefined,
): Record<string, unknown> {
  const style: Record<string, unknown> = {};
  const finite = (value: unknown): value is number =>
    typeof value === 'number' && Number.isFinite(value);
  if (type === 'line') {
    style.fill = false;
    if (finite(paint?.width)) style.strokeWidth = paint.width;
    if (typeof paint?.color === 'string') style.strokeColor = paint.color;
  } else if (type === 'circle' && finite(paint?.radius)) {
    style.pointSize = paint.radius;
  }
  return style;
}

export function stepResultDecision(
  data: StepResultPayload,
  ctx: StepResultAdapterContext,
): StepResultDecision {
  const result = data.result;
  // Result Workbench：capture 在图层处理前，保证无图层挂载也可检视。
  const workbenchCapture = data as unknown as StepResultEvent;

  // FE-P3-3: 终态迁移（V7 step_id 优先；#608 hasGeojson 附加）。
  const tool = String(data.tool ?? '');
  const stepId = typeof data.step_id === 'string' ? data.step_id : undefined;
  const toolStatus = tool
    ? {
        tool,
        stepId,
        extra: {
          ...(data.geojson_ref ? { hasGeojson: true, layerId: String(data.geojson_ref) } : {}),
          result: data.result,
        } as Partial<ToolCallEntry>,
      }
    : null;

  // Plan Mode：propose_plan 摘要。
  let planProposal: PlanProposalPayload | null = null;
  if (tool === 'propose_plan' && result?.success && result?.plan_id) {
    const planResult = result as {
      plan_id: string; title: string; summary?: string;
      step_count?: number; destructive_steps?: string[];
      steps_preview?: PlanProposalPayload['steps_preview'];
    };
    planProposal = {
      plan_id: planResult.plan_id,
      title: planResult.title,
      summary: planResult.summary,
      step_count: planResult.step_count ?? 0,
      destructive_steps: planResult.destructive_steps ?? [],
      steps_preview: planResult.steps_preview ?? [],
      status: 'pending',
    };
  }

  // /goal 03：要素编辑预览 → 提案卡（plan_id 存在即挂载；非 committable 的
  // 预览不会带 plan_id，模型按 findings 原文转述）。
  let featureEditProposal: import('@/lib/types/feature-edit').FeatureEditProposalState | null = null;
  if (tool === 'vector_feature_edit_preview' && result?.success && typeof result?.plan_id === 'string') {
    const r = result as {
      plan_id: string; ref_id: string; safe?: boolean; n_targets?: number;
      ops?: import('@/lib/types/feature-edit').FeatureEditOpSummary[];
      schema_ops?: Array<{ from?: string; to?: string }>;
      preview?: import('@/lib/types/feature-edit').FeatureEditPreviewItem[];
      expected_content_revision?: number; expires_in_s?: number;
      // ADR-0304 共享拓扑编辑：plan summary 的 additive 投影（仅共享 op 出现）。
      impact_summary?: import('@/lib/types/feature-edit').FeatureEditImpactSummary;
      topology_context?: import('@/lib/types/feature-edit').FeatureEditTopologyContext;
    };
    featureEditProposal = {
      plan_id: r.plan_id,
      ref_id: r.ref_id,
      status: 'pending',
      safe: r.safe === true,
      n_targets: r.n_targets ?? 0,
      ops: r.ops ?? [],
      schema_ops: r.schema_ops ?? [],
      preview: r.preview ?? [],
      validation: [],
      expected_content_revision: r.expected_content_revision ?? 0,
      expires_in_s: r.expires_in_s,
      ...(r.impact_summary ? { impact_summary: r.impact_summary } : {}),
      ...(r.topology_context ? { topology_context: r.topology_context } : {}),
    };
  }

  // /goal 03 R1 P1-3：Agent 自动提交回执 → 数据刷新 + 卡片终态推进。
  let featureEditCommit: {
    plan_id: string;
    ref_id: string;
    content_revision_after?: number;
    receipt?: Record<string, unknown>;
  } | null = null;
  if (tool === 'vector_feature_edit_commit' && result?.success && typeof result?.plan_id === 'string') {
    featureEditCommit = {
      plan_id: result.plan_id as string,
      ref_id: String(result.ref_id ?? ''),
      content_revision_after:
        typeof result.content_revision_after === 'number' ? result.content_revision_after : undefined,
      receipt: result as Record<string, unknown>,
    };
  }

  // #518: deep_explore 后台任务。
  const explorerTaskId =
    result?.type === 'explorer_task' && typeof result?.task_id === 'string' && result.task_id
      ? result.task_id
      : null;

  // 图层挂载（hidden by default；AI 调 display_layer 展示最终结果）。
  let layerMount: LayerMountDecision | null = null;
  let chip: StepResultDecision['chip'] = null;
  if (data.geojson_ref || result?.image) {
    const layerId = data.geojson_ref ?? (stepId ? `layer-${ctx.now}-${stepId}` : `layer-${ctx.now}`);
    const layerName = ctx.labelFor(tool, typeof data.name === 'string' ? data.name : undefined);
    const accentColor = ctx.accentColor;
    const legendSpec = result?.legend_spec ?? undefined;
    const runtimePatch = result?.runtime_patch;
    const patchVisible = typeof runtimePatch?.visible === 'boolean' ? runtimePatch.visible : true;
    const patchOpacity =
      typeof runtimePatch?.opacity === 'number' && Number.isFinite(runtimePatch.opacity)
        ? runtimePatch.opacity
        : 1;
    const patchLegend = runtimePatch?.legend_spec ?? legendSpec;
    // 已编译结果不再携带 command / metadata 提示，runtime_patch.style 也只有
    // 审核过的颜色/半径：呈现以绑定到本结果的 MapSpec 层为准 —— 否则原生
    // 热力被当普通矢量层画成点、"line" 层被补成半透明填充。
    const compiledLayer = compiledSpecLayerFor(result, runtimePatch?.layer_id, data.geojson_ref);
    const compiledType = typeof compiledLayer?.type === 'string' ? compiledLayer.type : null;
    const compiledPaint = (compiledLayer?.paint ?? null) as Record<string, unknown> | null;
    const patchStyle: Record<string, unknown> = {
      ...(runtimePatch?.style && typeof runtimePatch.style === 'object'
        ? runtimePatch.style
        : { color: accentColor }),
      ...compiledSpecStyle(compiledType, compiledPaint),
    };
    const layerMetaTitle: string | null = result?.layer_meta?.title ?? null;
    const isNativeHeatmap =
      (tool === 'heatmap_data'
        && (result?.command === 'add_native_heatmap' || result?.metadata?.render_type === 'native'))
      || compiledType === 'heatmap';
    const descriptor = data.ref_descriptor;

    const addLayerArg = {
      id: layerId,
      name: layerName,
      type: result?.image ? 'heatmap' : isNativeHeatmap ? 'heatmap' : 'vector',
      visible: patchVisible,
      opacity: patchOpacity,
      group: 'analysis',
      source: data.geojson_ref
        ? { type: 'FeatureCollection', features: [], metadata: { ref_id: data.geojson_ref } }
        : result,
      style: patchStyle,
      _refId: data.geojson_ref ?? runtimePatch?.image_ref,
      _tileUrl: data.geojson_ref
        ? buildMvtTileUrl(data.geojson_ref, ctx.sessionId, descriptor?.content_revision)
        : undefined,
      _descriptor: descriptor,
      legend_spec: patchLegend,
      _mapspecFingerprint: runtimePatch?.mapspec_fingerprint,
      _mapspecLayerId: runtimePatch?.layer_id,
      _mapspecGenerationAt: runtimePatch ? ctx.now : undefined,
      _mapspecProjectionFingerprint: runtimePatch?.projection_fingerprint,
      _cartographicRepairs: Array.isArray(runtimePatch?.repair_attempts)
        ? runtimePatch!.repair_attempts.slice(0, 2)
        : undefined,
    };
    // 已存在的 ref 图层走镜像更新而不是重复 add（命名不得回退）。
    const updateLayerArg = runtimePatch && data.geojson_ref
      ? {
          id: layerId,
          arg: {
            name: layerMetaTitle || layerName,
            visible: patchVisible,
            opacity: patchOpacity,
            style: patchStyle,
            legend_spec: patchLegend,
            _refId: data.geojson_ref,
            _descriptor: descriptor,
            _mapspecFingerprint: runtimePatch.mapspec_fingerprint,
            _mapspecLayerId: runtimePatch.layer_id,
            _mapspecGenerationAt: ctx.now,
            _mapspecProjectionFingerprint: runtimePatch.projection_fingerprint,
            _cartographicRepairs: Array.isArray(runtimePatch.repair_attempts)
              ? runtimePatch.repair_attempts.slice(0, 2)
              : undefined,
          },
        }
      : null;

    const shouldFetchFullFC =
      !descriptor
      || !descriptor.mvt_capable
      || descriptor.feature_count <= VECTOR_TILE_THRESHOLD;

    layerMount = {
      layerId,
      addLayerArg: addLayerArg as Record<string, unknown>,
      updateLayerArg: updateLayerArg as { id: string; arg: Record<string, unknown> } | null,
      agentDisplayed: patchVisible,
      cartographyTitle: layerMetaTitle,
      shouldFetchFullFC,
    };
    chip = { layerName, resultId: undefined /* hook 注入 workbench id */ };
  }

  const chart = result?.chart ?? null;

  return { workbenchCapture, toolStatus, planProposal, featureEditProposal, featureEditCommit, explorerTaskId, layerMount, chart, chip };
}

// ── 消息副作用汇总（hook 执行面用）────────────────────────────────────

export type MessageOp =
  | { kind: 'appendToolCall'; toolCall: { tool: string; arguments?: string; stepId?: string; startedAt: number } }
  | { kind: 'markToolCallsStatus'; tool: string; status: ToolCallStatus; error?: string; stepId?: string; extra?: Partial<ToolCallEntry> }
  | { kind: 'attachPlanProposal'; plan: PlanProposalPayload }
  | { kind: 'attachLayerChip'; layerName: string; resultId?: string }
  | { kind: 'attachChart'; chart: unknown };

/** ChatStreamMessage 的图层 chip 应用（供 hook 侧类型引用）。 */
export type ChatMessageOf = ChatStreamMessage;

// ── runtime interaction adapter（G29 / 原生 ctx.ui 运行中交互） ─────────

/**
 * `pi_interaction` 事件载荷 → 卡片初始状态（fail-closed 有界校验）。
 *
 * 与 clarification（收口期 RequirementIR）不同：这是当前 run 正阻塞的
 * 原生 dialog 投影；回答走 runtime-interactions REST 面，不经 LLM。
 */
export function runtimeInteractionCard(
  payload: unknown,
): import('@/lib/types/runtime-interaction').RuntimeInteractionCardState | null {
  const data = (payload ?? {}) as Record<string, unknown>;
  const bounded = (v: unknown, max: number): string =>
    typeof v === 'string' ? v.slice(0, max) : '';
  const interactionId = bounded(data.interaction_id, 40);
  const method = bounded(data.method, 16);
  if (!interactionId.startsWith('iax-')) return null;
  if (!['select', 'confirm', 'input', 'editor'].includes(method)) return null;
  const state = bounded(data.state, 24) || 'pending';
  if (state !== 'pending') return null; // 非 pending 走 update 通道
  const source = (data.source ?? {}) as Record<string, unknown>;
  const card: import('@/lib/types/runtime-interaction').RuntimeInteractionCardState = {
    interactionId,
    sessionId: bounded(data.session_id, 64),
    turnId: bounded(data.turn_id, 40),
    method: method as import('@/lib/types/runtime-interaction').RuntimeInteractionMethod,
    title: bounded(data.title, 200),
    message: bounded(data.message, 2000) || undefined,
    options:
      method === 'select' && Array.isArray(data.options)
        ? (data.options as unknown[]).filter((o): o is string => typeof o === 'string').slice(0, 12)
        : undefined,
    placeholder: bounded(data.placeholder, 400) || undefined,
    prefill: bounded(data.prefill, 4000) || undefined,
    deadlineAt: typeof data.deadline_at === 'string' ? data.deadline_at : null,
    sourceTool: bounded(source.tool, 80) || undefined,
    sourceToolCallId: bounded(source.tool_call_id, 80) || undefined,
    envelopeId: bounded(source.envelope_id, 40) || undefined,
    businessTarget: bounded((source.business as Record<string, unknown> | undefined)?.target, 40) || undefined,
    status: 'open',
  };
  if (card.method === 'select' && (!card.options || card.options.length === 0)) return null;
  return card;
}

/**
 * `pi_interaction_update` 载荷 → 终态/中间态补丁（null = 无效载荷忽略）。
 */
export function runtimeInteractionUpdate(
  payload: unknown,
): { interactionId: string; state: string; answerDisplay?: string; answerKind?: string; evidence?: string } | null {
  const data = (payload ?? {}) as Record<string, unknown>;
  const bounded = (v: unknown, max: number): string =>
    typeof v === 'string' ? v.slice(0, max) : '';
  const interactionId = bounded(data.interaction_id, 40);
  const state = bounded(data.state, 24);
  if (!interactionId.startsWith('iax-') || !state) return null;
  return {
    interactionId,
    state,
    answerDisplay: bounded(data.answer_display, 200) || undefined,
    answerKind: bounded(data.answer_kind, 16) || undefined,
    evidence: bounded(data.resolve_evidence, 120) || undefined,
  };
}

/**
 * `pi_ui` fire-and-forget 投影（bounded；合并语义在服务端）。
 */
export function runtimeUiFire(
  payload: unknown,
): { kind: string; message?: string; notifyType?: string; key?: string; text?: string; lines?: string[]; title?: string } | null {
  const data = (payload ?? {}) as Record<string, unknown>;
  const bounded = (v: unknown, max: number): string =>
    typeof v === 'string' ? v.slice(0, max) : '';
  const kind = bounded(data.kind, 24);
  if (!['notify', 'status', 'widget', 'title', 'editor_suggestion'].includes(kind)) return null;
  return {
    kind,
    message: bounded(data.message, 400) || undefined,
    notifyType: bounded(data.notify_type, 16) || undefined,
    key: bounded(data.key, 64) || undefined,
    text: bounded(data.text, 400) || undefined,
    lines: Array.isArray(data.lines)
      ? (data.lines as unknown[]).filter((l): l is string => typeof l === 'string').slice(0, 24)
      : undefined,
    title: bounded(data.title, 200) || undefined,
  };
}
