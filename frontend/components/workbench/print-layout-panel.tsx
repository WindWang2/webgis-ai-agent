'use client';

/**
 * G34 专业纸面版式与图册编排工作台（WP09）+ 直接交互工作台（GOAL-20261130-04 WP2）。
 *
 * 单一真相 = committed MapSpec.layout.print_layout（后端 REST 读取，随
 * map-state 恢复；绝不建 localStorage 作者文档）。所有写经 /print-layout/apply
 * → 后端 service → apply_gis_mutation(SetLayoutIntent) 一次 CAS，与 Pi 工具
 * 同一服务/锁/撤销栈。
 *
 * 直接交互分层（WP1/WP2）：
 * * 手势（拖动/缩放/框选/nudge）只改本地 draft + 渲染 ghost（reducer
 *   gesture-* 事务，pointercancel/Esc 零写入）；提交 = diffPlans 得出的
 *   **最小 operation 集**（无法表达时退回 replace_plan），仍走
 *   propose→apply 单 CAS；后端锁/约束是权威。
 * * 草稿变更 500ms 防抖 propose 一次（只读校验回执展示 typed issues，
 *   不提交）；真实 SVG 预览仍由显式「预览」按钮触发（渲染 committed）。
 * * 外部提交（agent/他端）经 session-cursor revision 对账：不覆盖本地
 *   草稿，标记 externalDrift + 提供「以新版本为基线重套我的改动」。
 *
 * 四态可见：committed / draft / font_unavailable / export_unavailable。
 * 页面切换递增 generation，旧缩略图/字体请求返回即丢弃。
 * 预览缩放只改屏幕比例，不改持久毫米坐标；编辑文本时快捷键不触发地图手势。
 */
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';
import { useT } from '@/lib/i18n/useT';
import { useToastStore } from '@/components/ui/toast';
import {
  getMapSpecSessionCursor, getMapSpecLiveGeneration, setMapSpecRevision,
  subscribeMapSpecLive,
} from '@/lib/mapspec/session-cursor';
import {
  applyPageOverrides, defaultPrintLayout, draftFieldErrors, isDraftDirty,
  initialPrintLayoutState, reducePrintLayout,
  type FrameMm, type PrintComponent, type PrintLayoutV1,
} from '@/lib/print-layout/contracts';
import { previewScale } from '@/lib/print-layout/units';
import { diffPlanChanges, MAX_DIFF_OPERATIONS, mergePageOverrideDeltas } from '@/lib/print-layout/plan-diff';
import { isComponentLocked } from '@/lib/map-kit/constraint-layout-apply';
import {
  alignFrames, clamp, distributeFrames,
} from '@/lib/print-layout/paper-geometry';
import { PrintLayoutOverlay } from '@/components/workbench/print-layout-overlay';
import { sanitizeSvgForInnerHTML } from '@/lib/mapspec-compiler/sanitize-svg';
import {
  asPrintLayoutError, fetchCapabilities, fetchInspect, fetchPages,
  postApply, postAuthorContext, deleteAuthorContext, postPreview, postPropose, postExport, postTemplate,
  type Capabilities, type PagesResult, type PrintLayoutApiContext, type TypographyDiagnostic,
} from '@/lib/print-layout/api';

type Props = { onClose?: () => void };

// 跨面板实例共享的单调高水位：同毫秒重开/时钟回拨也不会重复 sequence。
let lastAuthorSequence = 0;
function nextAuthorSequence(): number {
  lastAuthorSequence = Math.max(lastAuthorSequence + 1, Date.now() * 1000);
  return lastAuthorSequence;
}

function ctxOf(): PrintLayoutApiContext | null {
  const c = getMapSpecSessionCursor();
  if (!c.sessionId) return null;
  return { sessionId: c.sessionId, ownerToken: c.ownerToken };
}

/** 编辑控件：阻止键盘事件冒泡到地图手势（验收场景 WP09）。 */
function stopMapKeys(e: ReactKeyboardEvent) {
  e.stopPropagation();
}

/** 数值输入：空串/非法值返回 null（NaN 经 JSON 序列化成 null 会静默损坏版式）。 */
function numberInput(raw: string): number | null {
  if (raw.trim() === '') return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

/** 订阅 session-cursor live generation（useSyncExternalStore 等效范式）。 */
function useSyncExternalGeneration(): number {
  const [gen, setGen] = useState(() => getMapSpecLiveGeneration());
  useEffect(() => subscribeMapSpecLive(() => setGen(getMapSpecLiveGeneration())), []);
  return gen;
}

export function PrintLayoutPanel({ onClose }: Props) {
  const t = useT();
  const [state, dispatch] = useReducer(reducePrintLayout, undefined, initialPrintLayoutState);
  const [caps, setCaps] = useState<Capabilities | null>(null);
  const [pages, setPages] = useState<PagesResult | null>(null);
  const [validation, setValidation] = useState<string[]>([]);
  const [typographyDiagnostics, setTypographyDiagnostics] = useState<TypographyDiagnostic[]>([]);
  const [snapEnabled, setSnapEnabled] = useState(true);
  const [authorLocks, setAuthorLocks] = useState<string[]>([]);
  const lockedIdSet = useMemo(() => new Set(authorLocks), [authorLocks]);
  const genRef = useRef(0);
  const requestEpochRef = useRef(0);
  const authorSequenceRef = useRef(0);
  const sessionRef = useRef('');
  const ownerTokenRef = useRef<string | null>('');
  const currentDraftRef = useRef<PrintLayoutV1 | null>(null);
  currentDraftRef.current = state.draft;
  const abortRef = useRef<AbortController | null>(null);
  const toast = useToastStore((s) => s.addToast);

  // 外部 revision 对账：SSE/他端提交 → cursor revision 变化。草稿在手时
  // 只标记 drift，不覆盖本地编辑（用户改动优先，任务 WP3 纪律）。
  const liveGen = useSyncExternalGeneration();
  useEffect(() => {
    if (liveGen === 0) return;
    const cursor = getMapSpecSessionCursor();
    if (sessionRef.current && cursor.sessionId !== sessionRef.current) {
      // 会话身份变化：绝不复用旧草稿/revision/owner token。
      const oldSession = sessionRef.current;
      sessionRef.current = '';
      requestEpochRef.current += 1;
      genRef.current += 1;
      abortRef.current?.abort();
      abortRef.current = new AbortController();
      deleteAuthorContext({ sessionId: oldSession, ownerToken: ownerTokenRef.current },
        authorSequenceRef.current);
      dispatch({ type: 'load-failed', generation: genRef.current, error: 'session_changed' });
      onClose?.();
      return;
    }
    if (!cursor.sessionId || !state.committed) return;
    if (cursor.revision > state.revision) {
      dispatch({ type: 'external-drift', drift: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveGen, onClose]);

  const reload = useCallback(async () => {
    const ctx = ctxOf();
    if (!ctx) {
      dispatch({ type: 'load-failed', generation: state.generation,
        error: 'no_session' });
      return;
    }
    const generation = genRef.current + 1;
    genRef.current = generation;
    requestEpochRef.current += 1;
    sessionRef.current = ctx.sessionId;
    ownerTokenRef.current = ctx.ownerToken;
    dispatch({ type: 'load-start', generation });
    try {
      const [inspect, capabilities, pageList] = await Promise.all([
        fetchInspect({ ...ctx, signal: abortRef.current?.signal }, true),
        fetchCapabilities({ ...ctx, signal: abortRef.current?.signal }),
        fetchPages({ ...ctx, signal: abortRef.current?.signal }).catch(() => null),
      ]);
      if (generation !== genRef.current) return;
      setCaps(capabilities);
      setPages(pageList);
      setTypographyDiagnostics(inspect.typography ?? []);
      setAuthorLocks(inspect.locks ?? []);
      // 默认选中第一个真实页：所见页即作用域，不隐式写基础版式。
      const firstPage = String(pageList?.pages?.[0]?.page_id ?? '');
      dispatch({
        type: 'load-ok',
        generation,
        pageId: firstPage,
        plan: inspect.plan ?? null,
        revision: inspect.mapspec_revision,
      });
    } catch (err) {
      if (generation !== genRef.current) return;
      dispatch({ type: 'load-failed', generation,
        error: asPrintLayoutError(err).code });
    }
  }, [state.generation]);

  useEffect(() => {
    abortRef.current = new AbortController();
    void reload();
    return () => {
      abortRef.current?.abort();
      if (sessionRef.current) {
        deleteAuthorContext(
          { sessionId: sessionRef.current, ownerToken: ownerTokenRef.current },
          authorSequenceRef.current);
      }
    };
    // 只在挂载时加载一次；后续由显式刷新按钮触发。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const fieldErrors = useMemo(() => draftFieldErrors(state.draft), [state.draft]);
  const typographyIssues = useMemo(() => typographyDiagnostics.flatMap((item) => {
    const issues: string[] = [];
    if (item.text.missing_glyphs.length) {
      issues.push(`${item.component_id}: ${t('workbench.printLayout.missingGlyphs')} ${item.text.missing_glyphs.join(' ')}`);
    }
    if (item.font.issues.length) {
      issues.push(`${item.component_id}: ${t('workbench.printLayout.fontIssues')} ${item.font.issues.join(', ')}`);
    }
    if (item.text.truncated) {
      issues.push(`${item.component_id}: ${t('workbench.printLayout.textTruncated')}`);
    }
    if (item.legend && item.legend.complete === false) {
      issues.push(`${item.component_id}: ${t('workbench.printLayout.legendIncomplete')}`);
    }
    return issues;
  }), [typographyDiagnostics, t]);
  const dirty = useMemo(
    () => isDraftDirty(state.committed, state.draft), [state.committed, state.draft]);
  const fontList = caps?.fonts ?? [];
  const fontsUnavailable = fontList.length > 0 && fontList.every((f) => !f.available);
  // 草稿尚未提交时禁止导出，避免「预览草稿、导出旧 committed」静默错配。
  const exportUnavailable = dirty || state.phase === 'font_unavailable' || fontsUnavailable
    || !state.committed || fieldErrors.length > 0;

  // ── 交互提交的最小 operation 集（WP1 diffPlans；不可表达退 replace_plan）──
  const buildOperations = useCallback((draft: PrintLayoutV1): Array<Record<string, unknown>> => {
    const diff = diffPlanChanges(state.committed, draft, MAX_DIFF_OPERATIONS, authorLocks);
    if (diff.fallbackReplace) {
      return [{ op: 'replace_plan', plan: diff.replacementPlan ?? draft }];
    }
    return diff.operations;
  }, [state.committed, authorLocks]);

  // WP3：把编辑现场（页/选中/草稿存在性）显式发布给后端（Agent 只读投影）。
  // 400ms 防抖；发布失败静默（缺席 = 未发布，是诚实语义）。
  useEffect(() => {
    if (!state.committed || !sessionRef.current) return;
    const timer = window.setTimeout(() => {
      const cursor = getMapSpecSessionCursor();
      if (cursor.sessionId !== sessionRef.current) return;
      const ctx = ctxOf();
      if (!ctx) return;
      postAuthorContext({ ...ctx, signal: abortRef.current?.signal }, {
        pageId: state.pageId,
        selectedIds: state.selectedIds,
        revisionSeen: state.revision,
        draftDirty: dirty,
        sequence: authorSequenceRef.current = nextAuthorSequence(),
      });
    }, 400);
    return () => window.clearTimeout(timer);
  }, [state.pageId, state.selectedIds, state.revision, dirty, state.committed]);

  // 草稿防抖 propose（只读校验；不提交、不改后端）。手势连续 move 不触发
  // （只依赖 draft 的最终状态）；propose 失败展示 typed issues。
  useEffect(() => {
    if (!dirty || !state.draft || fieldErrors.length > 0) return;
    const ctx = ctxOf();
    if (!ctx) return;
    const draftAtSchedule = state.draft;
    const timer = window.setTimeout(async () => {
      if (currentDraftRef.current !== draftAtSchedule) return;
      try {
        const operations = buildOperations(draftAtSchedule);
        const dry = await postPropose({ ...ctx, signal: abortRef.current?.signal }, {
          operations, initialize: false, dpi: state.dpi,
        });
        if (currentDraftRef.current !== draftAtSchedule) return;  // 草稿已变，旧回执丢弃
        if (!dry.success) {
          setValidation((dry.issues ?? []).map((e) => String(e.code)));
        } else {
          setValidation([]);
        }
      } catch { /* 校验通道失败不阻塞编辑；apply 时仍会权威复核 */ }
    }, 500);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.draft, dirty, fieldErrors.length]);

  const runPreview = useCallback(async () => {
    const ctx = ctxOf();
    if (!ctx || !state.draft) return;
    const generation = state.generation;
    const epoch = ++requestEpochRef.current;
    const submittedDraft = state.draft;
    dispatch({ type: 'preview-start' });
    // WP3：草稿在手时显式预览**草稿**（服务端只读编译、plan_source=draft），
    // 绝不拿旧 committed SVG 冒充新草稿已经渲染；干净草稿预览 committed。
    const previewingDraft = dirty;
    try {
      const out = await postPreview({ ...ctx, signal: abortRef.current?.signal }, {
        page_id: state.pageId, dpi: state.dpi, include_svg: true,
        ...(previewingDraft && state.draft ? { plan: state.draft } : {}),
      });
      if (generation !== genRef.current || epoch !== requestEpochRef.current
        || sessionRef.current !== ctx.sessionId) return;
      if (currentDraftRef.current !== submittedDraft) {
        dispatch({ type: 'preview-stale', generation });
        return;
      }
      if (!out.success || !out.svg) {
        dispatch({ type: 'preview-failed', generation: state.generation,
          error: out.code ?? 'preview_failed',
          fontUnavailable: out.code === 'FONT_RESOURCE_UNAVAILABLE' });
        return;
      }
      dispatch({ type: 'preview-ok', generation: state.generation,
        svg: out.svg, receipt: { ...(out.receipt ?? {}), plan_source: out.plan_source },
        fingerprint: out.svg_sha256 ?? '' });
    } catch (err) {
      if (generation !== genRef.current || epoch !== requestEpochRef.current
        || sessionRef.current !== ctx.sessionId) return;
      if (currentDraftRef.current !== submittedDraft) {
        dispatch({ type: 'preview-stale', generation });
        return;
      }
      dispatch({ type: 'preview-failed', generation: state.generation,
        error: asPrintLayoutError(err).code });
    }
  }, [state.draft, state.dpi, state.generation, state.pageId, dirty]);

  const runApply = useCallback(async () => {
    const ctx = ctxOf();
    if (!ctx || !state.draft) return;
    if (fieldErrors.length > 0) {
      setValidation(fieldErrors);
      return;
    }
    // CAS 基线用 **inspect 回来的 state.revision**，不是全局 session cursor：
    // cursor 可能比本面板的草稿基线旧（误报 SUPERSEDED）或更新（覆盖他人写入）。
    // 交互改动走最小 op；不可表达（模板/页册/组件增删）退回整份 replace_plan。
    const operations = buildOperations(state.draft);
    const submittedDraft = state.draft;
    const submittedRevision = state.revision;
    const epoch = ++requestEpochRef.current;
    dispatch({ type: 'apply-start' });
    try {
      const dry = await postPropose({ ...ctx, signal: abortRef.current?.signal }, {
        operations, initialize: !state.committed, dpi: state.dpi,
      }).catch(() => null);
      if (epoch !== requestEpochRef.current || sessionRef.current !== ctx.sessionId) return;
      if (dry && !dry.success) {
        dispatch({ type: 'apply-failed', error: dry.code ?? 'propose_failed' });
        setValidation((dry.issues ?? []).map((e) => String(e.code)));
        return;
      }
      const out = await postApply({ ...ctx, signal: abortRef.current?.signal }, {
        operations,
        initialize: !state.committed,
        expected_revision: state.revision,
        dpi: state.dpi,
      });
      if (epoch !== requestEpochRef.current || sessionRef.current !== ctx.sessionId) return;
      if (!out.success || !out.committed) {
        dispatch({ type: 'apply-failed', error: out.code ?? 'apply_failed' });
        setValidation((out.validation?.errors ?? []).map((e) => String(e.code)));
        return;
      }
      if (typeof out.mutation_revision === 'number') {
        setMapSpecRevision(out.mutation_revision);
      }
      if (currentDraftRef.current === submittedDraft) {
        dispatch({ type: 'apply-ok', plan: submittedDraft,
          revision: out.mutation_revision ?? submittedRevision });
      } else {
        // 提交期间用户继续编辑：只推进 committed 基线，保留较新的草稿。
        dispatch({ type: 'apply-ok-preserve-draft', plan: submittedDraft,
          revision: out.mutation_revision ?? submittedRevision });
      }
      setValidation([]);
      try {
        const fresh = await fetchInspect({ ...ctx, signal: abortRef.current?.signal }, false);
        if (epoch === requestEpochRef.current && sessionRef.current === ctx.sessionId) {
          setTypographyDiagnostics(fresh.typography ?? []);
        }
      } catch {
        // Keep the last authoritative diagnostics if the refresh fails.
      }
      toast(t('workbench.printLayout.applied'), 'success');
    } catch (err) {
      if (epoch !== requestEpochRef.current || sessionRef.current !== ctx.sessionId) return;
      dispatch({ type: 'apply-failed', error: asPrintLayoutError(err).code });
    }
  }, [state.draft, state.committed, state.dpi, state.revision, fieldErrors, toast, t, buildOperations]);

  const runExport = useCallback(async (format: 'pdf' | 'svg' | 'png') => {
    const ctx = ctxOf();
    if (!ctx) return;
    const epoch = ++requestEpochRef.current;
    dispatch({ type: 'export-start' });
    try {
      const out = await postExport({ ...ctx, signal: abortRef.current?.signal },
        { format, dpi: state.dpi, page_id: state.pageId });
      if (epoch !== requestEpochRef.current || sessionRef.current !== ctx.sessionId) return;
      if (!out.success) {
        dispatch({ type: 'export-failed', error: out.code ?? 'export_failed' });
        return;
      }
      dispatch({ type: 'export-ok', refs: {
        download_url: out.download_url, manifest_url: out.manifest_url, format,
      } });
      toast(t('workbench.printLayout.exported'), 'success');
    } catch (err) {
      if (epoch !== requestEpochRef.current || sessionRef.current !== ctx.sessionId) return;
      dispatch({ type: 'export-failed', error: asPrintLayoutError(err).code });
    }
  }, [state.dpi, state.pageId, toast, t]);

  const patchComponent = useCallback((id: string, patch: Partial<PrintComponent>) => {
    if (state.pageId) {
      dispatch({ type: 'patch-component-page', id, patch, pageId: state.pageId });
    } else {
      dispatch({ type: 'patch-component', id, patch });
    }
  }, [state.pageId]);

  /** 把一组帧集（绝对目标）作为一次原子手势提交进 draft（含 undo 记录）。
   *  pageId 非空 = 页作用域（写该页 overrides，不误改其他页/基础版式）。 */
  const commitFrameSet = useCallback((frames: Record<string, FrameMm>) => {
    dispatch({ type: 'gesture-begin' });
    dispatch({ type: 'gesture-commit', frames, pageId: state.pageId });
  }, [state.pageId]);

  const handleGestureCommit = useCallback((frames: Record<string, FrameMm>) => {
    commitFrameSet(frames);
  }, [commitFrameSet]);

  /** 键盘 nudge：与拖动同一事务语义（一次原子帧集提交 + undo 记录）。
   *  读写基于**页生效帧**（基础+override），作用域跟随当前页。 */
  const handleNudge = useCallback((ids: string[], dxMm: number, dyMm: number) => {
    const draft = state.draft;
    if (!draft) return;
    const page = draft.atlas.pages.find((p) => p.page_id === state.pageId);
    const effective = applyPageOverrides(draft.components, page);
    const profile = page?.paper_profile ? caps?.paper_profiles[page.paper_profile] : undefined;
    const paper = profile ?? draft.paper;
    const frames: Record<string, FrameMm> = {};
    const targets = effective.filter((c) => ids.includes(c.id)
      && !c.locked && !isComponentLocked(c.id, lockedIdSet));
    if (targets.length === 0) return;
    const minDx = Math.min(...targets.map((c) => -c.frame.x));
    const maxDx = Math.min(...targets.map((c) => paper.width_mm - c.frame.x - c.frame.width));
    const minDy = Math.min(...targets.map((c) => -c.frame.y));
    const maxDy = Math.min(...targets.map((c) => paper.height_mm - c.frame.y - c.frame.height));
    const sharedDx = clamp(dxMm, minDx, maxDx);
    const sharedDy = clamp(dyMm, minDy, maxDy);
    for (const c of targets) {
      frames[c.id] = {
        x: Math.round((c.frame.x + sharedDx) * 1000) / 1000,
        y: Math.round((c.frame.y + sharedDy) * 1000) / 1000,
        width: c.frame.width,
        height: c.frame.height,
      };
    }
    if (Object.keys(frames).length > 0) commitFrameSet(frames);
  }, [state.draft, state.pageId, caps, commitFrameSet, lockedIdSet]);

  /** 对齐/等距：后端 op 语义的前端镜像（paper-geometry），本地先预览。 */
  const applyFrameTransform = useCallback((ids: string[], transform:
    (frames: FrameMm[]) => FrameMm[]) => {
    const draft = state.draft;
    if (!draft) return;
    const page = draft.atlas.pages.find((p) => p.page_id === state.pageId);
    const effective = applyPageOverrides(draft.components, page);
    const targets = effective.filter((c) => ids.includes(c.id) && !c.locked);
    if (targets.length === 0) return;
    const next = transform(targets.map((c) => ({ ...c.frame })));
    const frames: Record<string, FrameMm> = {};
    targets.forEach((c, i) => { frames[c.id] = next[i]; });
    commitFrameSet(frames);
  }, [state.draft, state.pageId, commitFrameSet]);

  const alignSelected = useCallback((edge: string) => {
    if (!state.draft || state.selectedIds.length < 2) return;
    const map: Record<string, { axis: 'x' | 'y'; mode: 'min' | 'max' | 'center' }> = {
      left: { axis: 'x', mode: 'min' }, top: { axis: 'y', mode: 'min' },
      right: { axis: 'x', mode: 'max' }, bottom: { axis: 'y', mode: 'max' },
      'center-x': { axis: 'x', mode: 'center' }, 'center-y': { axis: 'y', mode: 'center' },
    };
    const m = map[edge];
    if (!m) return;
    applyFrameTransform(state.selectedIds, (fs) => alignFrames(fs, m.axis, m.mode));
  }, [state.draft, state.selectedIds, applyFrameTransform]);

  const distributeSelected = useCallback((axis: 'x' | 'y') => {
    if (!state.draft || state.selectedIds.length < 3) return;
    applyFrameTransform(state.selectedIds, (fs) => distributeFrames(fs, axis));
  }, [state.draft, state.selectedIds, applyFrameTransform]);

  /** z-order（仅显式按钮；reorder op 语义 = 全组件 0..n-1 归一化）。 */
  const reorderSelected = useCallback((to: 'front' | 'back') => {
    const draft = state.draft;
    if (!draft || state.selectedIds.length === 0) return;
    const selected = new Set(state.selectedIds);
    const next = structuredClone(draft);
    const rest = next.components.filter((c) => !selected.has(c.id) || c.locked);
    const movable = next.components.filter((c) => selected.has(c.id) && !c.locked);
    if (movable.length === 0) return;
    const ordered = to === 'front'
      ? [...rest, ...movable]
      : [...movable, ...rest];
    // 锁组件的 z 是受保护字段：不得参与归一化。保留其原 z，其他组件
    // 使用剩余 z 值；若无法表达，diff 会诚实退 replace_plan（锁字段未变）。
    const lockedZ = new Map(next.components.filter((c) => c.locked || lockedIdSet.has(c.id))
      .map((c) => [c.id, c.z]));
    let cursor = 0;
    for (const c of ordered) {
      if (lockedZ.has(c.id)) { c.z = lockedZ.get(c.id)!; continue; }
      while ([...lockedZ.values()].includes(cursor)) cursor += 1;
      c.z = cursor;
      cursor += 1;
    }
    dispatch({ type: 'patch-plan', patch: { components: next.components } });
  }, [state.draft, state.selectedIds, lockedIdSet]);

  const initializePlan = useCallback(() => {
    // R2 #2182：draft 为 null 时 patch-plan 会被 reducer 丢弃 —— 初始化
    // 必须走 init-draft 建立首份草稿。
    dispatch({ type: 'init-draft', plan: defaultPrintLayout() });
    dispatch({ type: 'select', ids: [] });
  }, []);

  /** 外部提交后的重提案：三方合并本地 delta，再相对 fresh 生成最小操作。 */
  const rebaseDraft = useCallback(async () => {
    const ctx = ctxOf();
    if (!ctx || !state.draft || !state.committed || sessionRef.current !== ctx.sessionId) return;
    const submittedDraft = state.draft;
    const draftSnapshot = structuredClone(submittedDraft);
    const base = state.committed;
    const epoch = ++requestEpochRef.current;
    dispatch({ type: 'apply-start' });
    const requireManual = () => {
      dispatch({ type: 'apply-failed', error: 'rebase_requires_manual' });
      setValidation(['rebase_requires_manual']);
    };
    try {
      const inspect = await fetchInspect({ ...ctx, signal: abortRef.current?.signal }, true);
      if (epoch !== requestEpochRef.current || sessionRef.current !== ctx.sessionId) return;
      const fresh = inspect.plan ?? null;
      if (!fresh) {
        requireManual();
        return;
      }
      const merged = mergePageOverrideDeltas(base, draftSnapshot, fresh);
      if (!merged) {
        requireManual();
        return;
      }
      const diff = diffPlanChanges(fresh, merged.plan, MAX_DIFF_OPERATIONS, authorLocks);
      if (diff.fallbackReplace || diff.operations.length > MAX_DIFF_OPERATIONS) {
        requireManual();
        return;
      }
      if (diff.operations.length > 0) {
        const out = await postApply({ ...ctx, signal: abortRef.current?.signal }, {
          operations: diff.operations,
          initialize: false,
          expected_revision: inspect.mapspec_revision, dpi: state.dpi,
        });
        if (epoch !== requestEpochRef.current || sessionRef.current !== ctx.sessionId) return;
        if (!out.success || !out.committed) {
          dispatch({ type: 'apply-failed', error: out.code ?? 'apply_failed' });
          setValidation((out.validation?.errors ?? []).map((e) => String(e.code)));
          return;
        }
        if (typeof out.mutation_revision === 'number') setMapSpecRevision(out.mutation_revision);
      }
      // 回读 canonical 计划；若重提案期间用户继续编辑，只推进 committed
      // 基线，较新的草稿与局部撤销栈必须保留。
      const committed = await fetchInspect({ ...ctx, signal: abortRef.current?.signal }, true);
      if (epoch !== requestEpochRef.current || sessionRef.current !== ctx.sessionId) return;
      const canonical = committed.plan ?? merged.plan;
      setAuthorLocks(committed.locks ?? []);
      if (currentDraftRef.current === submittedDraft) {
        dispatch({ type: 'apply-ok', plan: canonical, revision: committed.mapspec_revision });
      } else {
        dispatch({ type: 'apply-ok-preserve-draft', plan: canonical,
          revision: committed.mapspec_revision });
      }
      toast(t('workbench.printLayout.rebased'), 'success');
    } catch (err) {
      if (epoch !== requestEpochRef.current || sessionRef.current !== ctx.sessionId) return;
      dispatch({ type: 'apply-failed', error: asPrintLayoutError(err).code });
    }
  }, [state.draft, state.committed, state.dpi, toast, t, authorLocks]);

  const saveTemplate = useCallback(async () => {
    const ctx = ctxOf();
    if (!ctx || !state.draft) return;
    try {
      await postTemplate(ctx, {
        action: 'save', template_id: `tpl:g34-${Date.now().toString(36)}`,
        name: t('workbench.printLayout.templateDefaultName'),
        paper_profile: state.draft.paper.profile,
        components: state.draft.components,
        expected_revision: state.revision,
        initialize: false,
      });
      toast(t('workbench.printLayout.templateSaved'), 'success');
    } catch (err) {
      toast(asPrintLayoutError(err).code, 'error');
    }
  }, [state.draft, state.revision, toast, t]);

  const resetOverrides = useCallback(async () => {
    const ctx = ctxOf();
    if (!ctx) return;
    try {
      await postTemplate(ctx, {
        action: 'reset', page_id: state.pageId,
        expected_revision: state.revision, initialize: false,
      });
      toast(t('workbench.printLayout.resetDone'), 'success');
      void reload();
    } catch (err) {
      toast(asPrintLayoutError(err).code, 'error');
    }
  }, [state.pageId, state.revision, toast, t, reload]);

  // 面板级键盘：Ctrl+Z/Ctrl+Shift+Z 只作用于**未提交草稿**（局部撤回）；
  // 输入控件聚焦时跳过。提交后的撤销走系统 undo/checkpoint，不建第二栈。
  const onKeyDownPanel = useCallback((e: ReactKeyboardEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    if (target.tagName === 'INPUT' || target.tagName === 'SELECT' || target.tagName === 'TEXTAREA') return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
      e.preventDefault();
      dispatch({ type: e.shiftKey ? 'redo-draft' : 'undo-draft' });
    }
  }, []);

  const statusLabel = useMemo(() => {
    if (state.phase === 'font_unavailable') return 'font_unavailable';
    if (state.phase === 'cancelled') return 'cancelled';
    if (state.phase === 'blocked' || state.phase === 'failed') return 'blocked';
    if (state.phase === 'exporting') return 'exporting';
    if (state.phase === 'draft') return 'draft';
    if (state.phase === 'committed') return 'committed';
    return 'idle';
  }, [state.phase]);

  const currentPage = state.draft?.atlas.pages.find((p) => p.page_id === state.pageId);
  const pagePaperProfile = currentPage?.paper_profile
    ? caps?.paper_profiles[currentPage.paper_profile] : undefined;
  const paper = pagePaperProfile
    ? { ...state.draft!.paper, ...pagePaperProfile,
        orientation: pagePaperProfile.height_mm > pagePaperProfile.width_mm ? 'portrait' as const : 'landscape' as const }
    : state.draft?.paper ?? { width_mm: 297, height_mm: 210, orientation: 'landscape' as const };
  const scale = previewScale(state.zoom);
  // 预览 SVG 跨越网络边界，即使生产编译器可信也按不可信标记做纵深消毒；
  // memo 只在预览内容换代时重跑，避免拖动/键入路径重复 parse。
  const sanitizedPreviewSvg = useMemo(
    () => (state.previewSvg ? sanitizeSvgForInnerHTML(state.previewSvg) : null),
    [state.previewSvg],
  );
  // 页生效组件（基础+override）：overlay/inspector/手势读写都走这里；
  // 基础版式编辑只在「主计划页」（pageId=''）发生。
  const effectiveComponents = useMemo(
    () => applyPageOverrides(
      state.draft?.components ?? [],
      currentPage).map((c) => ({ ...c, locked: c.locked || isComponentLocked(c.id, lockedIdSet) })),
    [state.draft, currentPage, lockedIdSet]);
  const primaryId = state.selectedIds[state.selectedIds.length - 1] ?? '';
  const primary = effectiveComponents.find((c) => c.id === primaryId) ?? null;

  const overlayLabels = useMemo(() => ({
    lockedHint: t('workbench.printLayout.locked'),
    snapOn: t('workbench.printLayout.snapOn'),
    snapOff: t('workbench.printLayout.snapOff'),
    selectFrame: (id: string, kind: string, frame: FrameMm) =>
      `${id} (${kind}) — ${t('workbench.printLayout.frameAt')}: ${frame.x},${frame.y} ${frame.width}×${frame.height} mm`,
    dimensions: (frame: FrameMm) =>
      `${Math.round(frame.x * 10) / 10},${Math.round(frame.y * 10) / 10} · ${Math.round(frame.width * 10) / 10}×${Math.round(frame.height * 10) / 10} mm`,
    marqueeHint: t('workbench.printLayout.overlayHint'),
  }), [t]);

  return (
    <div className="flex h-full min-h-0 flex-col gap-3 p-3 text-body"
         data-testid="print-layout-panel"
         onKeyDown={onKeyDownPanel}>
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-subtitle font-semibold text-ink">
            {t('workbench.printLayout.title')}
          </h2>
          <p className="text-meta text-ink-muted">
            {t('workbench.printLayout.subtitle')}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded border border-edge-subtle px-2 py-0.5 text-meta"
                data-testid="print-layout-status" data-status={statusLabel}>
            {t(`workbench.printLayout.status.${statusLabel}`)}
          </span>
          {onClose && (
            <button type="button" className="btn btn-ghost text-meta" onClick={onClose}>
              {t('common.close')}
            </button>
          )}
        </div>
      </header>

      {state.externalDrift && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-amber-400/60 bg-amber-400/10 p-2 text-meta"
             data-testid="print-layout-drift-banner">
          <span>{t('workbench.printLayout.driftBanner')}</span>
          <button type="button" className="btn btn-ghost text-meta"
                  data-testid="print-layout-rebase"
                  disabled={!dirty || state.busy}
                  onClick={() => void rebaseDraft()}>
            {t('workbench.printLayout.rebase')}
          </button>
          <button type="button" className="btn btn-ghost text-meta"
                  onClick={() => void reload()}>
            {t('workbench.printLayout.reload')}
          </button>
        </div>
      )}

      {/* 纸张 / 模板 / DPI / 缩放 */}
      <section className="flex flex-wrap items-center gap-2 rounded-md border border-edge-subtle bg-surface-sunken p-2"
               aria-label={t('workbench.printLayout.paperSection')}>
        <label className="flex items-center gap-1 text-meta">
          {t('workbench.printLayout.paper')}
          <select className="input input-sm" value={state.draft?.paper.profile ?? 'a4_landscape'}
                  disabled={!state.draft}
                  onKeyDown={stopMapKeys}
                  onChange={(e) => {
                    const capsEntry = caps?.paper_profiles[e.target.value];
                    if (!capsEntry) return;
                    dispatch({ type: 'patch-plan', patch: {
                      paper: {
                        profile: e.target.value,
                        width_mm: capsEntry.width_mm,
                        height_mm: capsEntry.height_mm,
                        orientation: capsEntry.height_mm > capsEntry.width_mm
                          ? 'portrait' : 'landscape',
                      },
                    } });
                  }}>
            {Object.keys(caps?.paper_profiles ?? { a4_landscape: { width_mm: 297, height_mm: 210 } })
              .map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1 text-meta">
          DPI
          <select className="input input-sm" value={state.dpi}
                  onKeyDown={stopMapKeys}
                  onChange={(e) => dispatch({ type: 'dpi', dpi: Number(e.target.value) })}>
            {[96, 150, 300].map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1 text-meta">
          {t('workbench.printLayout.zoom')}
          <input className="input input-sm w-16" type="number" min={0.25} max={4}
                 step={0.25} value={state.zoom} onKeyDown={stopMapKeys}
                 onChange={(e) => {
                   const zoom = numberInput(e.target.value);
                   if (zoom == null) return;
                   dispatch({ type: 'zoom', zoom });
                 }} />
        </label>
        <button type="button" className="btn btn-ghost text-meta" onClick={saveTemplate}
                disabled={!state.draft || state.busy}>
          {t('workbench.printLayout.saveTemplate')}
        </button>
        <button type="button" className="btn btn-ghost text-meta" onClick={resetOverrides}
                disabled={state.busy}>
          {t('workbench.printLayout.resetOverrides')}
        </button>
      </section>

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 lg:grid-cols-[260px_1fr_280px]">
        {/* 页清单 */}
        <section className="min-h-0 overflow-auto rounded-md border border-edge-subtle p-2"
                 aria-label={t('workbench.printLayout.pagesSection')}>
          <h3 className="mb-2 text-meta font-semibold text-ink">
            {t('workbench.printLayout.pageList')} · {pages?.page_count ?? 1}/{pages?.page_budget ?? 20}
          </h3>
          {(pages?.pages ?? [{ page_id: 'main', title: '', page_number: 1 }]).map((p) => {
            const pid = String(p.page_id ?? 'main');
            return (
              <button key={pid} type="button"
                      className={`mb-1 w-full rounded border px-2 py-1 text-left text-meta ${
                        state.pageId === pid ? 'border-accent bg-surface-raised' : 'border-edge-subtle'
                      }`}
                      data-testid={`print-layout-page-${pid}`}
                      onClick={() => {
                        dispatch({ type: 'page-switch', pageId: pid });
                        genRef.current += 1;
                      }}>
                {String(p.page_number ?? 1)}. {String(p.title ?? pid) || pid}
                <span className="ml-1 text-ink-muted">({pid})</span>
              </button>
            );
          })}
          {pages?.exceeds_budget && (
            <p className="mt-2 text-meta text-danger">
              {t('workbench.printLayout.pageBudgetExceeded')}
            </p>
          )}
        </section>

        {/* 可缩放纸面预览：纸边 / 安全区 / 交互 overlay / 真实 SVG */}
        <section className="min-h-0 overflow-auto rounded-md border border-edge-subtle bg-surface-sunken p-2"
                 aria-label={t('workbench.printLayout.previewSection')}>
          <div className="mb-2 flex items-center justify-between text-meta">
            <span>{paper.width_mm} × {paper.height_mm} mm</span>
            <span className="flex items-center gap-2">
              {state.previewSvg && (
                <span className="rounded border border-edge-subtle px-1"
                      data-testid="print-layout-preview-source"
                      data-source={String(
                        (state.previewReceipt as Record<string, unknown> | null)
                          ?.plan_source ?? 'committed')}>
                  {String((state.previewReceipt as Record<string, unknown> | null)
                    ?.plan_source ?? 'committed') === 'draft'
                    ? t('workbench.printLayout.previewDraft')
                    : t('workbench.printLayout.previewCommitted')}
                </span>
              )}
              <span>{t('workbench.printLayout.previewHint')}</span>
            </span>
          </div>
          <div className="relative mx-auto border border-edge bg-white shadow-sm"
               data-testid="print-layout-paper"
               style={{
                 width: paper.width_mm * scale, height: paper.height_mm * scale,
                 minWidth: 80, minHeight: 60,
               }}>
            {/* 安全区（只显示，不影响持久坐标） */}
            {state.draft && (
              <div className="pointer-events-none absolute border border-dashed border-amber-400/70"
                   style={{
                     left: state.draft.safe_area.left * scale,
                     top: state.draft.safe_area.top * scale,
                     right: state.draft.safe_area.right * scale,
                     bottom: state.draft.safe_area.bottom * scale,
                   }} />
            )}
            {/* 真实 SVG（同一作者决定，来自生产编译器；渲染 committed——
                草稿形状由 overlay ghost 独立表达，二者不冒充彼此） */}
            {sanitizedPreviewSvg && (
              <div className="absolute inset-0 [&>svg]:h-full [&>svg]:w-full"
                   data-testid="print-layout-svg"
                   data-fingerprint={state.previewFingerprint ?? ''}
                   // 注入前必经 sanitizeSvgForInnerHTML：后端编译器可信边界之外的纵深防线。
                   dangerouslySetInnerHTML={{ __html: sanitizedPreviewSvg }} />
            )}
            {/* 直接交互 overlay（拖动/缩放/框选/吸附/键盘 nudge） */}
            {state.draft && (
              <PrintLayoutOverlay
                components={effectiveComponents}
                ghostFrames={state.ghostFrames}
                selectedIds={state.selectedIds}
                scale={scale}
                paperW={paper.width_mm}
                paperH={paper.height_mm}
                safeArea={state.draft.safe_area}
                snapEnabled={snapEnabled}
                lockedIds={lockedIdSet}
                labels={overlayLabels}
                onSelect={(ids) => dispatch({ type: 'select', ids })}
                onGestureBegin={() => dispatch({ type: 'gesture-begin' })}
                onGestureGhost={(frames) => dispatch({ type: 'gesture-ghost', frames })}
                onGestureCommit={handleGestureCommit}
                onGestureCancel={() => dispatch({ type: 'gesture-cancel' })}
                onNudge={handleNudge}
                onSnapToggle={() => setSnapEnabled((s) => !s)}
              />
            )}
          </div>
        </section>

        {/* 组件表 + 数值属性 + 选中组件 inspector + 验证提示 */}
        <section className="min-h-0 overflow-auto rounded-md border border-edge-subtle p-2"
                 aria-label={t('workbench.printLayout.componentsSection')}>
          <h3 className="mb-2 text-meta font-semibold text-ink">
            {t('workbench.printLayout.components')} · {state.draft?.components.length ?? 0}/32
          </h3>
          {!state.draft && (
            <button type="button" className="btn btn-primary w-full text-meta"
                    onClick={initializePlan}>
              {t('workbench.printLayout.initialize')}
            </button>
          )}
          {effectiveComponents.map((c) => (
            <div key={c.id} className="mb-2 rounded border border-edge-subtle p-1.5 text-meta">
              <div className="mb-1 flex items-center justify-between">
                <button type="button" className="font-medium text-ink"
                        data-testid={`print-layout-list-${c.id}`}
                        onClick={() => dispatch({ type: 'select', ids: [c.id] })}>
                  {c.id} <span className="text-ink-muted">({c.kind})</span>
                </button>
                {c.locked && <span className="text-meta">🔒 {t('workbench.printLayout.locked')}</span>}
              </div>
              <div className="grid grid-cols-4 gap-1">
                {(['x', 'y', 'width', 'height'] as const).map((k) => (
                  <label key={k} className="flex flex-col text-[10px] text-ink-muted">
                    {k} (mm)
                    <input className="input input-sm w-full px-1 py-0.5 text-[11px]"
                           type="number" step={0.5} disabled={c.locked}
                           value={c.frame[k]} onKeyDown={stopMapKeys}
                           aria-label={`${c.id}-${k}`}
                           onChange={(e) => {
                             const value = numberInput(e.target.value);
                             if (value == null) return;
                             patchComponent(c.id, {
                               frame: { ...c.frame, [k]: value },
                             });
                           }} />
                  </label>
                ))}
              </div>
              {c.typography && (
                <div className="mt-1 grid grid-cols-2 gap-1">
                  <label className="flex flex-col text-[10px] text-ink-muted">
                    {t('workbench.printLayout.font')}
                    <select className="input input-sm px-1 py-0.5 text-[11px]"
                            value={c.typography.font_id} onKeyDown={stopMapKeys}
                            onChange={(e) => patchComponent(c.id, {
                              typography: { ...c.typography!, font_id: e.target.value as never },
                            })}>
                      {(caps?.fonts ?? []).map((f) => (
                        <option key={f.font_id} value={f.font_id} disabled={!f.available}>
                          {f.family}{f.available ? '' : ' (N/A)'}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col text-[10px] text-ink-muted">
                    {t('workbench.printLayout.fontSize')} (pt)
                    <input className="input input-sm px-1 py-0.5 text-[11px]"
                           type="number" min={4} max={96} step={0.5}
                           value={c.typography.size_pt} onKeyDown={stopMapKeys}
                           onChange={(e) => patchComponent(c.id, {
                             typography: { ...c.typography!, size_pt: Number(e.target.value) },
                           })} />
                  </label>
                </div>
              )}
              {c.legend && (
                <label className="mt-1 flex items-center gap-1 text-[10px] text-ink-muted">
                  {t('workbench.printLayout.legendColumns')}
                  <input className="input input-sm w-14 px-1 py-0.5 text-[11px]"
                         type="number" min={1} max={4} value={c.legend.columns}
                         onKeyDown={stopMapKeys}
                         onChange={(e) => patchComponent(c.id, {
                           legend: { ...c.legend!, columns: Number(e.target.value) },
                         })} />
                </label>
              )}
            </div>
          ))}

          {/* 选中组件的扩展 inspector（能力裁剪：按组件实际字段渲染） */}
          {primary && (
            <div className="mt-2 rounded border border-accent/50 bg-surface-raised p-1.5 text-meta"
                 data-testid="print-layout-inspector">
              <div className="mb-1 flex items-center justify-between">
                <span className="font-medium text-ink">
                  {t('workbench.printLayout.inspector')}: {primary.id}
                </span>
                <label className="flex items-center gap-1 text-[10px] text-ink-muted">
                  <input type="checkbox" disabled={primary.locked}
                         checked={primary.visible}
                         data-testid="print-layout-inspector-visible"
                         onChange={(e) => patchComponent(primary.id, { visible: e.target.checked })} />
                  {t('workbench.printLayout.visible')}
                </label>
              </div>
              {primary.text && (
                <label className="mt-1 flex flex-col text-[10px] text-ink-muted">
                  {primary.text.mode === 'binding'
                    ? t('workbench.printLayout.bindingText')
                    : t('workbench.printLayout.literalText')}
                  {primary.text.mode === 'literal' ? (
                    <textarea className="input input-sm mt-0.5 text-[11px]" rows={2}
                              maxLength={2048} disabled={primary.locked}
                              value={primary.text.value} onKeyDown={stopMapKeys}
                              data-testid="print-layout-inspector-text"
                              onChange={(e) => patchComponent(primary.id, {
                                text: { ...primary.text!, value: e.target.value },
                              })} />
                  ) : (
                    <span className="text-[11px] text-ink">
                      {primary.text.binding} · {primary.text.format}
                    </span>
                  )}
                </label>
              )}
              {primary.typography && (
                <div className="mt-1 grid grid-cols-3 gap-1">
                  <label className="flex flex-col text-[10px] text-ink-muted">
                    {t('workbench.printLayout.lineHeight')}
                    <input className="input input-sm px-1 py-0.5 text-[11px]"
                           type="number" min={1} max={3} step={0.05}
                           disabled={primary.locked}
                           value={primary.typography.line_height} onKeyDown={stopMapKeys}
                           onChange={(e) => {
                             const v = numberInput(e.target.value);
                             if (v == null) return;
                             patchComponent(primary.id, {
                               typography: { ...primary.typography!, line_height: v },
                             });
                           }} />
                  </label>
                  <label className="flex flex-col text-[10px] text-ink-muted">
                    {t('workbench.printLayout.alignText')}
                    <select className="input input-sm px-1 py-0.5 text-[11px]"
                            disabled={primary.locked}
                            value={primary.typography.align} onKeyDown={stopMapKeys}
                            onChange={(e) => patchComponent(primary.id, {
                              typography: { ...primary.typography!, align: e.target.value as never },
                            })}>
                      {(['left', 'center', 'right'] as const).map((a) => (
                        <option key={a} value={a}>{a}</option>
                      ))}
                    </select>
                  </label>
                  <label className="flex flex-col text-[10px] text-ink-muted">
                    {t('workbench.printLayout.weight')}
                    <select className="input input-sm px-1 py-0.5 text-[11px]"
                            disabled={primary.locked}
                            value={primary.typography.weight} onKeyDown={stopMapKeys}
                            onChange={(e) => patchComponent(primary.id, {
                              typography: { ...primary.typography!, weight: e.target.value as never },
                            })}>
                      {(['normal', 'bold'] as const).map((w) => (
                        <option key={w} value={w}>{w}</option>
                      ))}
                    </select>
                  </label>
                </div>
              )}
              {primary.map_slot && (
                <label className="mt-1 flex items-center gap-1 text-[10px] text-ink-muted">
                  {t('workbench.printLayout.mapFit')}
                  <select className="input input-sm px-1 py-0.5 text-[11px]"
                          disabled={primary.locked}
                          value={primary.map_slot.fit} onKeyDown={stopMapKeys}
                          onChange={(e) => patchComponent(primary.id, {
                            map_slot: { ...primary.map_slot!, fit: e.target.value as never },
                          })}>
                    {(['contain', 'crop'] as const).map((f) => (
                      <option key={f} value={f}>{f}</option>
                    ))}
                  </select>
                </label>
              )}
              {/* 对齐/等距/层次：语义与后端 align/distribute/reorder op 一致 */}
              <div className="mt-1.5 flex flex-wrap gap-1">
                {(['left', 'right', 'top', 'bottom', 'center-x', 'center-y'] as const).map((edge) => (
                  <button key={edge} type="button"
                          className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                          data-testid={`print-layout-align-${edge}`}
                          disabled={state.selectedIds.length < 2}
                          onClick={() => alignSelected(edge)}>
                    {t(`workbench.printLayout.align.${edge}`)}
                  </button>
                ))}
                {(['x', 'y'] as const).map((axis) => (
                  <button key={`dist-${axis}`} type="button"
                          className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                          data-testid={`print-layout-distribute-${axis}`}
                          disabled={state.selectedIds.length < 3}
                          onClick={() => distributeSelected(axis)}>
                    {t(`workbench.printLayout.distribute.${axis}`)}
                  </button>
                ))}
                {(['front', 'back'] as const).map((to) => (
                  <button key={`z-${to}`} type="button"
                          className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                          data-testid={`print-layout-z-${to}`}
                          disabled={state.selectedIds.length === 0 || state.selectedIds.some(
                            (id) => lockedIdSet.has(id))}
                          onClick={() => reorderSelected(to)}>
                    {t(`workbench.printLayout.zOrder.${to}`)}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="mt-2 flex flex-wrap gap-1">
            <button type="button" className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                    data-testid="print-layout-undo-draft"
                    disabled={state.draftUndo.length === 0}
                    onClick={() => dispatch({ type: 'undo-draft' })}>
              {t('workbench.printLayout.undoDraft')}
            </button>
            <button type="button" className="btn btn-ghost px-1.5 py-0.5 text-[10px]"
                    data-testid="print-layout-redo-draft"
                    disabled={state.draftRedo.length === 0}
                    onClick={() => dispatch({ type: 'redo-draft' })}>
              {t('workbench.printLayout.redoDraft')}
            </button>
          </div>

          {typographyIssues.length > 0 && (
            <div className="mt-2 rounded border border-status-warning-border bg-status-warning-soft p-1.5 text-[10px] text-status-warning"
                 data-testid="print-layout-typography-diagnostics">
              <div className="font-medium">{t('workbench.printLayout.typographyDiagnostics')}</div>
              <ul className="mt-0.5">
                {typographyIssues.slice(0, 8).map((issue, index) => (
                  <li key={`${issue}-${index}`}>{issue}</li>
                ))}
              </ul>
            </div>
          )}

          {(fieldErrors.length > 0 || validation.length > 0 || state.errors.length > 0) && (
            <ul className="mt-2 rounded border border-danger/40 bg-danger/5 p-1.5 text-[10px] text-danger"
                data-testid="print-layout-validation">
              {[...fieldErrors, ...validation, ...state.errors].slice(0, 8).map((e, i) => (
                <li key={`${e}-${i}`}>{e}</li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <footer className="flex flex-wrap items-center gap-2 border-t border-edge-subtle pt-2">
        <button type="button" className="btn btn-ghost text-meta" onClick={() => void reload()}>
          {t('workbench.printLayout.reload')}
        </button>
        <button type="button" className="btn btn-ghost text-meta"
                disabled={!dirty} onClick={() => dispatch({ type: 'restore-committed' })}>
          {t('workbench.printLayout.cancel')}
        </button>
        <button type="button" className="btn btn-ghost text-meta"
                data-testid="print-layout-preview"
                disabled={!state.draft || state.busy} onClick={() => void runPreview()}>
          {t('workbench.printLayout.preview')}
        </button>
        <button type="button" className="btn btn-primary text-meta"
                data-testid="print-layout-apply"
                disabled={!dirty || state.busy || fieldErrors.length > 0}
                onClick={() => void runApply()}>
          {t('workbench.printLayout.apply')}
        </button>
        <button type="button" className="btn btn-ghost text-meta" onClick={() => {
          abortRef.current?.abort();
          abortRef.current = new AbortController();
          // R2 #2182：同步递增 genRef —— reducer 的 cancel 也 +1 generation，
          // 在途回包（未随 abort 中止的）到达时与双 guard 不匹配即丢弃。
          genRef.current += 1;
          requestEpochRef.current += 1;
          dispatch({ type: 'cancel' });
        }}>
          {t('workbench.printLayout.cancelOperation')}
        </button>
        <span className="flex-1" />
        {(['pdf', 'svg', 'png'] as const).map((fmt) => (
          <button key={fmt} type="button" className="btn btn-ghost text-meta"
                  disabled={exportUnavailable || state.busy}
                  data-testid={`print-layout-export-${fmt}`}
                  onClick={() => void runExport(fmt)}>
            {fmt.toUpperCase()}
          </button>
        ))}
        {state.exportRefs?.download_url && (
          <a className="text-meta text-accent underline"
             href={state.exportRefs.download_url} target="_blank" rel="noreferrer"
             data-testid="print-layout-download">
            {t('workbench.printLayout.download')}
          </a>
        )}
      </footer>
    </div>
  );
}
