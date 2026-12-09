'use client';

import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import { useAuthUser } from '@/lib/auth/use-auth-user';
import { useHudStore } from '@/lib/store/useHudStore';
import { useMapAction } from '@/lib/contexts/map-action-context';
import { getSessionIdentity } from '@/lib/store/session-identity';
import { Lock } from 'lucide-react';
import {
  previewAtlasCorridor,
  previewAtlasGrid,
  submitAtlasJob,
  type AtlasCorridorSheetingRequest,
  type AtlasGridEditOp,
  type AtlasGridPreviewResponse,
  type AtlasGridSheetingRequest,
  type AtlasJobSubmitResponse,
} from '@/lib/api/atlas-jobs';
import { describeApiError } from '@/lib/api/transport';
import { useToastStore } from '@/components/ui/toast';
import { GridSheetsResult } from './grid-sheets-result';
import { AtlasTemplatePanel } from './atlas-template-panel';
import { AtlasJobExtrasPanel } from './atlas-job-extras-panel';
import {
  applyGridEdit,
  editableNeighbors,
  editableSheetsFromPreview,
  gridBboxIssue,
  gridEditIssue,
  type EditableSheet,
  type GridEditIssueCode,
} from './grid-sheet-model';
import {
  buildGridPreviewGeoJSON,
  gridOverlayAddAction,
  gridOverlayRemoveAction,
} from './grid-preview-layer';
import {
  buildCropDraftGeoJSON,
  cropPreviewAddAction,
  cropPreviewRemoveAction,
  isPolygonReady,
  polygonEnvelope,
  round6 as round6Num,
  type LngLat,
} from './polygon-draft';
import { PreflightPanel } from './preflight-panel';
import {
  runAtlasPreflight,
  type AtlasPreflightResponse,
} from '@/lib/api/atlas-jobs';
import { subscribeMapClick } from '@/lib/raster-authoring/map-click';
import { registerEscapeHandler } from '@/lib/utils/escape-stack';
import type { LabelOverrideMap } from './grid-sheets-result';

/** 页面尺寸枚举 → mm（横/纵 A4/A3；与印刷 PAGE_PROFILES 同值域）。 */
const PAGE_SIZES: Record<string, { width: number; height: number }> = {
  A4L: { width: 297, height: 210 },
  A4P: { width: 210, height: 297 },
  A3L: { width: 420, height: 297 },
  A3P: { width: 297, height: 420 },
};

/** 目标比例尺枚举（常用地形图比例尺分母）。 */
const SCALE_OPTIONS = [1_000_000, 500_000, 250_000, 100_000, 50_000, 25_000, 10_000];

/** 后端原因码 → i18n 文案键（静态映射；不使用动态键拼接，i18n 棘轮友好）。 */
const ERROR_KEYS: Record<string, string> = {
  grid_crosses_antimeridian: 'errors.grid_crosses_antimeridian',
  grid_polar_unsupported: 'errors.grid_polar_unsupported',
  grid_extent_invalid: 'errors.grid_extent_invalid',
  grid_too_many_sheets: 'errors.grid_too_many_sheets',
  grid_sheeting_invalid: 'errors.grid_sheeting_invalid',
  atlas_spec_missing: 'errors.atlas_spec_missing',
  atlas_owner_required: 'errors.atlas_owner_required',
  atlas_grid_conflicts_print_layout: 'errors.atlas_grid_conflicts_print_layout',
  atlas_policy_invalid: 'errors.atlas_policy_invalid',
  grid_edits_invalid: 'errors.grid_edits_invalid',
  grid_edits_requires_grid: 'errors.grid_edits_requires_grid',
  grid_edit_invalid: 'errors.grid_edit_invalid',
  grid_edit_non_adjacent: 'errors.grid_edit_non_adjacent',
  grid_edit_disabled_overlap: 'errors.grid_edit_disabled_overlap',
  atlas_sheeting_conflict: 'errors.atlas_sheeting_conflict',
  corridor_invalid_line: 'errors.corridor_invalid_line',
  corridor_too_short: 'errors.corridor_too_short',
  corridor_too_many_sheets: 'errors.corridor_too_many_sheets',
  corridor_width_exceeds_page: 'errors.corridor_width_exceeds_page',
  corridor_sheeting_invalid: 'errors.corridor_sheeting_invalid',
  atlas_index_map_source_missing: 'errors.atlas_index_map_source_missing',
  atlas_index_map_fmt_invalid: 'errors.atlas_index_map_fmt_invalid',
};

/** 编辑拒绝码 → i18n 文案键（与 ERROR_KEYS 同款静态映射）。 */
const EDIT_ISSUE_KEYS: Record<Exclude<GridEditIssueCode, null>, string> = {
  grid_edit_invalid: 'errors.grid_edit_invalid',
  grid_edit_non_adjacent: 'errors.grid_edit_non_adjacent',
  grid_edit_disabled_overlap: 'errors.grid_edit_disabled_overlap',
};

/** 原因码提取（review P1-1：生产统一信封把 dict detail 放 `data`
 *（app/core/exception.py `envelope["data"]`；transport 不发 legacy
 * `x-error-envelope: detail` 头）—— `data.code` 为主读，`detail.code`
 * 仅作 legacy 信封兜底）。 */
function gridErrorCode(err: unknown): string | null {
  if (err && typeof err === 'object' && 'body' in err) {
    const body = (err as { body?: { data?: unknown; detail?: unknown } }).body;
    const detail = body?.data ?? body?.detail;
    if (detail && typeof detail === 'object' && 'code' in detail) {
      const code = (detail as { code?: unknown }).code;
      if (typeof code === 'string') return code;
    }
  }
  return null;
}

/**
 * 图集网格分幅工作台表单（ADR-0327 / GOAL-20261205-P3 WP2）。
 *
 * 范围（手填 bbox / 取当前视图）+ 目标比例尺 + 页面尺寸 + 边距 + 重叠率 →
 * 防抖只读预览（rows/cols/图幅数，后端纯函数同词表拒绝）→ 可选 GeoJSON
 * 网格叠加（既有 add_layer 通道）→ 提交 durable job → 结果面板列出图幅。
 */
export function GridSheetingForm() {
  const t = useT('atlasGrid');
  const authUser = useAuthUser();
  const { dispatchAction } = useMapAction();
  const viewportBounds = useHudStore((s) => s.viewport.bounds);

  const [west, setWest] = useState('');
  const [south, setSouth] = useState('');
  const [east, setEast] = useState('');
  const [north, setNorth] = useState('');
  const [scale, setScale] = useState(50_000);
  const [pageSize, setPageSize] = useState<keyof typeof PAGE_SIZES>('A4L');
  const [marginMm, setMarginMm] = useState('10');
  const [overlapPct, setOverlapPct] = useState('5');
  const [overlayOn, setOverlayOn] = useState(false);
  const [preview, setPreview] = useState<AtlasGridPreviewResponse | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  // 最近一次提交的 atlas 请求块（WP1「存为模板」的快照来源；ADR-0336）。
  const [lastAtlasRequest, setLastAtlasRequest] = useState<Parameters<typeof submitAtlasJob>[0]['atlas'] | null>(null);
  const [errorText, setErrorText] = useState('');
  const [result, setResult] = useState<AtlasJobSubmitResponse | null>(null);
  // ── ADR-0330 编辑器 / 走廊 / 索引页 ──────────────────────────────
  const [corridorMode, setCorridorMode] = useState(false);
  const [widthM, setWidthM] = useState('2000');
  const [includeIndex, setIncludeIndex] = useState(false);
  const [editedSheets, setEditedSheets] = useState<EditableSheet[] | null>(null);
  const [editOps, setEditOps] = useState<AtlasGridEditOp[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [focusedId, setFocusedId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState('');
  const [editIssue, setEditIssue] = useState('');
  // ── ADR-0333：绘制多边形 / 标注覆写 / 出版预检 ──────────────────────
  const [draftVerts, setDraftVerts] = useState<LngLat[]>([]);
  const [drawing, setDrawing] = useState(false);
  const [labelOverrides, setLabelOverrides] = useState<LabelOverrideMap>({});
  const [preflight, setPreflight] = useState<AtlasPreflightResponse | null>(null);
  const [preflightRunning, setPreflightRunning] = useState(false);
  const [preflightError, setPreflightError] = useState('');
  const draftVertsRef = useRef<LngLat[]>([]);
  draftVertsRef.current = draftVerts;

  const wId = useId();
  const sId = useId();
  const eId = useId();
  const nId = useId();
  const scaleId = useId();
  const pageSizeId = useId();
  const marginId = useId();
  const overlapId = useId();
  const bboxErrorId = useId();

  const nums = useMemo(() => ({
    w: Number.parseFloat(west),
    s: Number.parseFloat(south),
    e: Number.parseFloat(east),
    n: Number.parseFloat(north),
    margin: Number.parseFloat(marginMm),
    overlap: Number.parseFloat(overlapPct),
    width: Number.parseFloat(widthM),
  }), [west, south, east, north, marginMm, overlapPct, widthM]);

  const bboxReady = [west, south, east, north].every((v) => v.trim() !== '');
  const bboxIssue = bboxReady
    ? gridBboxIssue(nums.w, nums.s, nums.e, nums.n)
    : 'grid_extent_invalid';
  const inputReady = bboxIssue === null
    && Number.isFinite(nums.margin) && nums.margin >= 0 && nums.margin <= 60
    && Number.isFinite(nums.overlap) && nums.overlap >= 0 && nums.overlap <= 20;

  const polygonReady = isPolygonReady(draftVerts);
  const request = useMemo<AtlasGridSheetingRequest | null>(() => {
    if (!inputReady) return null;
    const page = PAGE_SIZES[pageSize];
    const base: AtlasGridSheetingRequest = {
      bbox_wgs84: [nums.w, nums.s, nums.e, nums.n],
      target_scale: scale,
      page_width_mm: page.width,
      page_height_mm: page.height,
      margin_mm: nums.margin,
      overlap_ratio: nums.overlap / 100,
    };
    // ADR-0333：多边形在场 → 附顶点（bbox 已由「完成绘制」回填为包络，
    // 满足后端 bbox == 多边形包络契约；顶点不足 3 个的草稿不附）。
    return polygonReady
      ? { ...base, polygon_wgs84: draftVerts.map(([lng, lat]) => [lng, lat]) }
      : base;
  }, [inputReady, nums, pageSize, scale, polygonReady, draftVerts]);

  // 走廊请求：bbox 东西向中线（W→E @ 纬度中点）+ 走廊宽（米）。
  const corridorRequest = useMemo<AtlasCorridorSheetingRequest | null>(() => {
    if (!inputReady || !Number.isFinite(nums.width)) return null;
    if (nums.width <= 0) return null;
    const page = PAGE_SIZES[pageSize];
    return {
      centerline: [
        [nums.w, (nums.s + nums.n) / 2],
        [nums.e, (nums.s + nums.n) / 2],
      ],
      width_m: nums.width,
      target_scale: scale,
      page_width_mm: page.width,
      page_height_mm: page.height,
      margin_mm: nums.margin,
      overlap_ratio: nums.overlap / 100,
    };
  }, [inputReady, nums, pageSize, scale]);

  // 防抖只读预览（后端纯函数 = 与提交同一词表；前端零投影镜像）。
  // ADR-0330：模式分派（grid / corridor 同构响应）；预览变化即重置编辑态
  //（编辑语义绑定计划 —— 换参重规划后旧编辑失效，诚实重置而非带病续编）。
  const abortRef = useRef<AbortController | null>(null);
  useEffect(() => {
    const active = corridorMode ? corridorRequest : request;
    if (!active) {
      setPreview(null);
      setPreviewing(false);
      return;
    }
    setPreviewing(true);
    const timer = setTimeout(() => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const pending = corridorMode
        ? previewAtlasCorridor(active as AtlasCorridorSheetingRequest,
            { signal: controller.signal })
        : previewAtlasGrid(active as AtlasGridSheetingRequest,
            { signal: controller.signal });
      pending
        .then((resp) => {
          if (controller.signal.aborted) return;
          setPreview(resp);
          setErrorText('');
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted) return;
          setPreview(null);
          const code = gridErrorCode(err);
          setErrorText(code && ERROR_KEYS[code]
            ? t(ERROR_KEYS[code])
            : describeApiError(err, t('errors.fallback')));
        })
        .finally(() => {
          if (!controller.signal.aborted) setPreviewing(false);
        });
    }, 300);
    return () => {
      clearTimeout(timer);
      abortRef.current?.abort();
    };
  }, [corridorMode, corridorRequest, request, t]);

  useEffect(() => {
    setEditedSheets(null);
    setEditOps([]);
    setSelectedIds([]);
    setFocusedId(null);
    setEditIssue('');
    setRenameDraft('');
  }, [preview]);

  // 网格叠加：预览在场且开关打开 → 经既有 add_layer 通道挂线图层；
  // 关闭/预览变化/卸载 → remove_layer 对称清理（本 run 未挂载则不派发）。
  useEffect(() => {
    if (!overlayOn || !preview || preview.sheets.length === 0) {
      return;
    }
    dispatchAction(gridOverlayAddAction(buildGridPreviewGeoJSON(preview.sheets)));
    return () => {
      dispatchAction(gridOverlayRemoveAction());
    };
  }, [overlayOn, preview, dispatchAction]);

  // ── ADR-0333 绘制多边形：面板专用地图工具（draw_atlas_polygon）激活
  // 期间订阅既有地图点击总线（GeoreferencingWorkbenchPanel 同款门控写法
  // —— map-panel 在点击链顶端无条件广播，早退列表已含本工具 id）。
  // Escape 取消草稿并退出工具；「完成」闭合成多边形并把包络回填 bbox
  // 输入（后端契约 bbox == 多边形包络）；「清除」重绘。
  useEffect(() => {
    if (!drawing) return;
    return subscribeMapClick(([lng, lat]) => {
      const lon = round6Num(Number(lng));
      const la = round6Num(Number(lat));
      setDraftVerts((prev) => {
        const last = prev[prev.length - 1];
        // 相邻重复点击去重（面板侧拿不到 map.project，坐标相等即弃）。
        if (last && last[0] === lon && last[1] === la) return prev;
        return [...prev, [lon, la]];
      });
    });
  }, [drawing]);

  useEffect(() => {
    if (!drawing) return;
    return registerEscapeHandler(40, () => {
      setDrawing(false);
      setDraftVerts([]);
      useHudStore.getState().setActiveMapTool(null);
      return true;
    });
  }, [drawing]);

  useEffect(() => {
    if (draftVerts.length === 0) {
      return;
    }
    for (const action of cropPreviewAddAction(buildCropDraftGeoJSON(draftVerts))) {
      dispatchAction(action);
    }
    return () => {
      for (const action of cropPreviewRemoveAction()) dispatchAction(action);
    };
  }, [draftVerts, dispatchAction]);

  const finishDrawing = () => {
    if (!isPolygonReady(draftVerts)) return;
    const [w, s, e, n] = polygonEnvelope(draftVerts);
    setWest(String(round6Num(w)));
    setSouth(String(round6Num(s)));
    setEast(String(round6Num(e)));
    setNorth(String(round6Num(n)));
    setDrawing(false);
    useHudStore.getState().setActiveMapTool(null);
    setPreflight(null);
    setPreflightError('');
  };

  const clearPolygon = () => {
    setDraftVerts([]);
    setDrawing(false);
    useHudStore.getState().setActiveMapTool(null);
    setPreflight(null);
    setPreflightError('');
  };

  const startDrawing = () => {
    setDraftVerts([]);
    setDrawing(true);
    useHudStore.getState().setActiveMapTool('draw_atlas_polygon');
    setPreflight(null);
    setPreflightError('');
  };

  const takeCurrentView = () => {
    if (!viewportBounds) return;
    const [w, s, e, n] = viewportBounds;
    setWest(round6(w));
    setSouth(round6(s));
    setEast(round6(e));
    setNorth(round6(n));
  };

  // 出版预检（ADR-0333 WP4）：显式运行 —— 网络失败 fail-open（只显示
  // 错误行），提交按钮仅在「已有明确阻断结论（ok=false）」时 disabled。
  const runPreflight = async () => {
    const active = corridorMode ? corridorRequest : request;
    if (!active || preflightRunning) return;
    const { sessionId, ownerToken } = getSessionIdentity();
    if (!sessionId) {
      useToastStore.getState().addToast(t('errors.noSession'), 'error');
      return;
    }
    setPreflightRunning(true);
    setPreflightError('');
    try {
      const resp = await runAtlasPreflight({
        session_id: sessionId,
        atlas: {
          driver: 'frames',
          includeCover: true,
          pageBudget: 20,
          includeIndex,
          ...(corridorMode
            ? { corridor_sheeting: active as AtlasCorridorSheetingRequest }
            : { grid_sheeting: active as AtlasGridSheetingRequest,
                ...(editOps.length > 0 ? { grid_edits: editOps } : {}) }),
          ...(Object.keys(labelOverrides).length > 0
            ? { label_overrides: labelOverrides }
            : {}),
        },
        classification_scope: 'shared',
        target_dpi: 300,
      }, { ownerToken });
      setPreflight(resp);
    } catch (err) {
      setPreflight(null);
      setPreflightError(describeApiError(err, t('preflight.failed')));
    } finally {
      setPreflightRunning(false);
    }
  };

  const preflightBlocked = preflight !== null && preflight.ok === false;

  const handleSubmit = async () => {
    if (submitting) return;
    const active = corridorMode ? corridorRequest : request;
    if (!active) return;
    const { sessionId, ownerToken } = getSessionIdentity();
    if (!sessionId) {
      useToastStore.getState().addToast(t('errors.noSession'), 'error');
      return;
    }
    setSubmitting(true);
    setErrorText('');
    try {
      // ADR-0330：提交编辑后的计划 = grid_edits ops 序列（服务端依序重放，
      // 纯函数确定性 —— 前端镜像只服务 UI 即时反馈）。
      const atlas: Parameters<typeof submitAtlasJob>[0]['atlas'] = {
        driver: 'frames',
        includeCover: true,
        pageBudget: 20,
        includeIndex,
      };
      if (corridorMode) {
        atlas.corridor_sheeting = active as AtlasCorridorSheetingRequest;
      } else {
        atlas.grid_sheeting = active as AtlasGridSheetingRequest;
        if (editOps.length > 0) atlas.grid_edits = editOps;
      }
      // ADR-0333：非空覆写条目才入 payload（清空输入即清除覆写）。
      const nonEmptyOverrides = Object.fromEntries(
        Object.entries(labelOverrides).filter(([, v]) =>
          Boolean(v.title?.trim() || v.subtitle?.trim() || v.note?.trim())),
      );
      if (Object.keys(nonEmptyOverrides).length > 0) {
        atlas.label_overrides = nonEmptyOverrides;
      }
      // WP1：快照当前提交配置（模板面板「存为模板」消费；纯客户端状态）。
      setLastAtlasRequest(atlas);
      const resp = await submitAtlasJob({
        session_id: sessionId,
        atlas,
        classification_scope: 'shared',
        target_dpi: 300,
      }, { ownerToken });
      setResult(resp);
      useToastStore.getState().addToast(
        t('result.toast', { count: resp.grid_summary?.sheet_count ?? 0 }),
        'success',
      );
    } catch (err) {
      const code = gridErrorCode(err);
      setErrorText(code && ERROR_KEYS[code]
        ? t(ERROR_KEYS[code])
        : describeApiError(err, t('errors.fallback')));
    } finally {
      setSubmitting(false);
    }
  };

  // ── 编辑器（ADR-0330 WP2.3；仅网格模式 —— 编辑语义绑定网格计划）────
  const currentSheets: EditableSheet[] = editedSheets
    ?? (preview && !corridorMode ? editableSheetsFromPreview(preview.sheets) : []);
  const gridCols = Math.max(...currentSheets.flatMap(
    (s) => s.cells.map((c) => c.col + 1)), 0);
  const gridRows = Math.max(...currentSheets.flatMap(
    (s) => s.cells.map((c) => c.row + 1)), 0);
  const neighborMap = editableNeighbors(currentSheets);

  const toggleSelected = (id: string) => {
    setSelectedIds((prev) => (
      prev.includes(id) ? prev.filter((v) => v !== id) : [...prev, id]
    ));
    setFocusedId(id);
    setEditIssue('');
  };

  const runEdit = (op: AtlasGridEditOp) => {
    if (!editedSheets && preview && !corridorMode) {
      setEditedSheets(editableSheetsFromPreview(preview.sheets));
    }
    const base = editedSheets
      ?? (preview && !corridorMode
        ? editableSheetsFromPreview(preview.sheets) : []);
    const issue = gridEditIssue(base, op);
    if (issue !== null) {
      setEditIssue(t(EDIT_ISSUE_KEYS[issue]));
      return;
    }
    setEditedSheets(applyGridEdit(base, op));
    setEditOps((prev) => [...prev, op]);
    setEditIssue('');
    if (op.kind === 'merge_cells') setSelectedIds([]);
    if (op.kind === 'split_cell' || op.kind === 'rename_sheet') setSelectedIds([]);
    if (op.kind === 'rename_sheet') setRenameDraft('');
  };

  const handleCellKeyDown = (event: React.KeyboardEvent, sheetId: string) => {
    const order = displayOrder(currentSheets);
    const idx = order.indexOf(sheetId);
    const colsSpan = Math.max(...currentSheets.flatMap(
      (s) => s.cells.map((c) => c.col + 1)), 1);
    let nextId: string | null = null;
    if (event.key === 'ArrowRight' && idx >= 0) nextId = order[(idx + 1) % order.length];
    if (event.key === 'ArrowLeft' && idx >= 0) {
      nextId = order[(idx - 1 + order.length) % order.length];
    }
    if (event.key === 'ArrowDown' && idx >= 0) {
      nextId = order[(idx + colsSpan) % order.length];
    }
    if (event.key === 'ArrowUp' && idx >= 0) {
      nextId = order[(idx - colsSpan + order.length) % order.length];
    }
    if (nextId) {
      event.preventDefault();
      const grid = event.currentTarget.closest('[role="listbox"]');
      const nextEl = grid?.querySelector<HTMLElement>(
        `[data-sheet-id="${nextId}"]`,
      );
      nextEl?.focus();
      setFocusedId(nextId);
      return;
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      toggleSelected(sheetId);
      return;
    }
    // 快捷键（与工具栏按钮等价；焦点在格上时生效）
    if (event.key === 'm' || event.key === 'M') {
      if (selectedIds.includes(sheetId) && selectedIds.length >= 2) {
        event.preventDefault();
        runEdit({ kind: 'merge_cells', ids: [...selectedIds] });
      }
    }
    if (event.key === 'd' || event.key === 'D') {
      event.preventDefault();
      runEdit({ kind: 'disable_cell', id: sheetId });
    }
  };

  const previewLabel = preview
    ? t('form.previewReady', {
        rows: preview.rows, cols: preview.cols, count: preview.sheet_count,
      })
    : previewing
      ? t('form.previewPending')
      : t('form.previewEmpty');

  // 即时本地原因码（bbox 镜像校验）优先于服务端错误文案（服务端错误清空
  // 预览后仍可见；两者互斥场景由 preview/errorText 状态自然覆盖）。
  const localIssueText = bboxReady && bboxIssue
    ? t(ERROR_KEYS[bboxIssue] ?? 'errors.fallback')
    : '';
  const shownError = errorText || localIssueText;

  return (
    <div className="space-y-3" data-testid="grid-sheeting-form">
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <span className="text-meta font-medium text-ink-secondary">{t('form.bboxLabel')}</span>
          <button
            type="button"
            data-testid="grid-use-view"
            onClick={takeCurrentView}
            disabled={!viewportBounds}
            className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
          >
            {t('form.useCurrentView')}
          </button>

      {/* ADR-0333 绘制分幅范围：三按钮（开始[aria-pressed]/完成/清除）+
        aria-live 顶点通报；Escape 取消草稿。 */}
      <div className="flex flex-wrap items-center gap-1.5" data-testid="atlas-draw-polygon">
        <button
          type="button"
          data-testid="atlas-draw-start"
          aria-pressed={drawing}
          onClick={startDrawing}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised aria-pressed:border-[color:var(--agent-accent)] aria-pressed:text-[color:var(--agent-accent)]"
        >
          {drawing ? t('form.drawing') : t('form.drawStart')}
        </button>
        <button
          type="button"
          data-testid="atlas-draw-finish"
          onClick={finishDrawing}
          disabled={!drawing || !isPolygonReady(draftVerts)}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t('form.drawFinish')}
        </button>
        <button
          type="button"
          data-testid="atlas-draw-clear"
          onClick={clearPolygon}
          disabled={draftVerts.length === 0 && !drawing}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t('form.drawClear')}
        </button>
        <p aria-live="polite" data-testid="atlas-draw-status" className="w-full text-caption text-ink-muted">
          {drawing
            ? t('form.drawHint', { count: draftVerts.length })
            : (isPolygonReady(draftVerts)
              ? t('form.drawDone', { count: draftVerts.length })
              : t('form.drawIdle'))}
        </p>
      </div>

        </div>
        <div className="grid grid-cols-2 gap-2">
          <div>
            <label htmlFor={wId} className="mb-1 block text-caption text-ink-muted">{t('form.west')}</label>
            <input
              id={wId} type="text" inputMode="decimal" value={west}
              onChange={(e) => setWest(e.target.value)}
              aria-describedby={bboxIssue !== null && bboxReady ? bboxErrorId : undefined}
              data-testid="grid-bbox-w"
              className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            />
          </div>
          <div>
            <label htmlFor={sId} className="mb-1 block text-caption text-ink-muted">{t('form.south')}</label>
            <input
              id={sId} type="text" inputMode="decimal" value={south}
              onChange={(e) => setSouth(e.target.value)}
              aria-describedby={bboxIssue !== null && bboxReady ? bboxErrorId : undefined}
              data-testid="grid-bbox-s"
              className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            />
          </div>
          <div>
            <label htmlFor={eId} className="mb-1 block text-caption text-ink-muted">{t('form.east')}</label>
            <input
              id={eId} type="text" inputMode="decimal" value={east}
              onChange={(e) => setEast(e.target.value)}
              aria-describedby={bboxIssue !== null && bboxReady ? bboxErrorId : undefined}
              data-testid="grid-bbox-e"
              className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            />
          </div>
          <div>
            <label htmlFor={nId} className="mb-1 block text-caption text-ink-muted">{t('form.north')}</label>
            <input
              id={nId} type="text" inputMode="decimal" value={north}
              onChange={(e) => setNorth(e.target.value)}
              aria-describedby={bboxIssue !== null && bboxReady ? bboxErrorId : undefined}
              data-testid="grid-bbox-n"
              className="w-full rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            />
          </div>
        </div>
      </div>

      <div className="flex items-center justify-between gap-4">
        <label htmlFor={scaleId} className="text-ink-muted">{t('form.targetScale')}</label>
        <select
          id={scaleId} value={scale} data-testid="grid-scale-select"
          onChange={(e) => setScale(Number(e.target.value))}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        >
          {SCALE_OPTIONS.map((s) => (
            <option key={s} value={s}>{`1:${s.toLocaleString('en-US')}`}</option>
          ))}
        </select>
      </div>

      <div className="flex items-center justify-between gap-4">
        <label htmlFor={pageSizeId} className="text-ink-muted">{t('form.pageSize')}</label>
        <select
          id={pageSizeId} value={pageSize} data-testid="grid-page-size"
          onChange={(e) => setPageSize(e.target.value as keyof typeof PAGE_SIZES)}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        >
          {/* 字面量键（i18n 静态扫描可验证；不拼模板串） */}
          <option value="A4L">{t('form.pageSize_A4L')}</option>
          <option value="A4P">{t('form.pageSize_A4P')}</option>
          <option value="A3L">{t('form.pageSize_A3L')}</option>
          <option value="A3P">{t('form.pageSize_A3P')}</option>
        </select>
      </div>

      <div className="flex items-center justify-between gap-4">
        <label htmlFor={marginId} className="text-ink-muted">{t('form.margin')}</label>
        <input
          id={marginId} type="text" inputMode="decimal" value={marginMm}
          onChange={(e) => setMarginMm(e.target.value)}
          data-testid="grid-margin"
          className="w-24 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        />
      </div>

      <div className="flex items-center justify-between gap-4">
        <label htmlFor={overlapId} className="text-ink-muted">{t('form.overlap')}</label>
        <input
          id={overlapId} type="text" inputMode="decimal" value={overlapPct}
          onChange={(e) => setOverlapPct(e.target.value)}
          data-testid="grid-overlap"
          className="w-24 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        />
      </div>

      {/* ── ADR-0330：分幅模式（网格 / 走廊）+ 索引页放行 ────────────── */}
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          data-testid="grid-corridor-toggle"
          aria-pressed={corridorMode}
          onClick={() => setCorridorMode((v) => !v)}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised aria-pressed:border-[color:var(--agent-accent)] aria-pressed:text-[color:var(--agent-accent)]"
        >
          {corridorMode ? t('form.corridorOn') : t('form.corridorOff')}
        </button>
        <label className="flex items-center gap-1.5 text-caption text-ink-muted">
          <input
            type="checkbox"
            data-testid="grid-include-index"
            checked={includeIndex}
            onChange={(e) => setIncludeIndex(e.target.checked)}
            className="accent-[color:var(--agent-accent)]"
          />
          {t('form.includeIndex')}
        </label>
      </div>
      {corridorMode && (
        <div className="flex items-center justify-between gap-4">
          <label htmlFor={`${overlapId}-width`} className="text-ink-muted">
            {t('form.corridorWidth')}
          </label>
          <input
            id={`${overlapId}-width`} type="text" inputMode="decimal" value={widthM}
            onChange={(e) => setWidthM(e.target.value)}
            data-testid="grid-corridor-width"
            className="w-24 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1.5 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
          />
        </div>
      )}

      {/* ── ADR-0330 WP2.3：网格预览编辑器（选中/合并/拆分/重命名/禁用；
          键盘可达：方向键移动焦点、Enter/Space 选中、m/d 快捷键）──────── */}
      {preview && !corridorMode && gridRows > 0 && (
        <div className="space-y-2 rounded-md border border-edge-subtle bg-surface-sunken p-2.5" data-testid="grid-editor">
          <div
            role="listbox"
            aria-multiselectable="true"
            aria-label={t('editor.gridAria')}
            data-testid="grid-editor-cells"
            className="grid gap-1"
            style={{ gridTemplateColumns: `repeat(${gridCols}, minmax(0, 1fr))` }}
          >
            {displayOrder(currentSheets).map((id) => {
              const sheet = currentSheets.find((s) => s.sheet_id === id);
              if (!sheet) return null;
              const rectCells = sheet.cells;
              const minRow = Math.min(...rectCells.map((c) => c.row));
              const minCol = Math.min(...rectCells.map((c) => c.col));
              const spanR = Math.max(...rectCells.map((c) => c.row)) - minRow + 1;
              const spanC = Math.max(...rectCells.map((c) => c.col)) - minCol + 1;
              const focused = focusedId === id;
              const selected = selectedIds.includes(id);
              const disabled = sheet.disabled;
              const nb = neighborMap.get(id);
              const neighborTitle = [
                nb?.n ? `N:${nb.n}` : null,
                nb?.s ? `S:${nb.s}` : null,
                nb?.e ? `E:${nb.e}` : null,
                nb?.w ? `W:${nb.w}` : null,
              ].filter(Boolean).join(' · ') || t('result.noNeighbors');
              return (
                <button
                  key={id}
                  type="button"
                  role="option"
                  data-testid="grid-editor-cell"
                  data-sheet-id={id}
                  aria-selected={selected}
                  aria-disabled={disabled || undefined}
                  tabIndex={focused || (!focusedId && id === displayOrder(currentSheets)[0]) ? 0 : -1}
                  onClick={() => toggleSelected(id)}
                  onKeyDown={(e) => handleCellKeyDown(e, id)}
                  title={neighborTitle}
                  style={{
                    gridColumn: `${minCol + 1} / span ${spanC}`,
                    gridRow: `${gridRows - minRow - spanR + 1} / span ${spanR}`,
                  }}
                  className={`rounded-sm border px-1 py-1.5 text-caption font-mono font-semibold transition-colors focus:outline-none focus:ring-2 focus:ring-[color:var(--agent-accent)] ${
                    disabled
                      ? 'border-edge-subtle bg-surface-overlay text-ink-muted line-through'
                      : selected
                        ? 'border-[color:var(--agent-accent)] bg-[color:var(--agent-accent-soft,var(--surface-raised))] text-ink'
                        : 'border-edge-subtle bg-surface-overlay text-ink hover:bg-surface-raised'
                  }`}
                >
                  {id}
                </button>
              );
            })}
          </div>
          <div className="flex flex-wrap items-center gap-1.5" data-testid="grid-editor-toolbar">
            <button
              type="button"
              data-testid="grid-edit-merge"
              aria-label={t('editor.mergeAria')}
              disabled={selectedIds.length < 2}
              onClick={() => runEdit({ kind: 'merge_cells', ids: [...selectedIds] })}
              className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t('editor.merge')}
            </button>
            <button
              type="button"
              data-testid="grid-edit-split-x"
              aria-label={t('editor.splitXAria')}
              disabled={selectedIds.length !== 1}
              onClick={() => runEdit({ kind: 'split_cell', id: selectedIds[0], direction: 'x' })}
              className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t('editor.splitX')}
            </button>
            <button
              type="button"
              data-testid="grid-edit-split-y"
              aria-label={t('editor.splitYAria')}
              disabled={selectedIds.length !== 1}
              onClick={() => runEdit({ kind: 'split_cell', id: selectedIds[0], direction: 'y' })}
              className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t('editor.splitY')}
            </button>
            <button
              type="button"
              data-testid="grid-edit-disable"
              aria-label={t('editor.disableAria')}
              disabled={selectedIds.length !== 1}
              onClick={() => runEdit({ kind: 'disable_cell', id: selectedIds[0] })}
              className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t('editor.disable')}
            </button>
            <input
              type="text"
              value={renameDraft}
              onChange={(e) => setRenameDraft(e.target.value)}
              placeholder={t('editor.renamePlaceholder')}
              aria-label={t('editor.renameAria')}
              data-testid="grid-edit-rename-input"
              className="w-24 rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
            />
            <button
              type="button"
              data-testid="grid-edit-rename"
              aria-label={t('editor.renameAria')}
              disabled={selectedIds.length !== 1 || renameDraft.trim().length < 2}
              onClick={() => runEdit({
                kind: 'rename_sheet', id: selectedIds[0], new_id: renameDraft.trim(),
              })}
              className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t('editor.rename')}
            </button>
          </div>
          <p aria-live="polite" data-testid="grid-edit-issue"
            className={editIssue ? 'text-caption font-medium text-[color:var(--critical)]' : 'text-caption text-ink-muted'}>
            {editIssue || t('editor.hint')}
          </p>
        </div>
      )}

      {shownError && (
        <p id={bboxErrorId} role="alert" data-testid="grid-error" className="text-caption font-medium text-[color:var(--critical)]">
          {shownError}
        </p>
      )}

      <div className="flex items-center justify-between gap-2">
        <span
          data-testid="grid-preview-summary"
          aria-live="polite"
          className="text-meta font-medium text-ink-secondary"
        >
          {previewLabel}
        </span>
        <button
          type="button"
          data-testid="grid-overlay-toggle"
          aria-pressed={overlayOn}
          onClick={() => setOverlayOn((v) => !v)}
          disabled={!preview}
          className="rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-caption font-medium text-ink hover:bg-surface-raised disabled:cursor-not-allowed disabled:opacity-40 aria-pressed:border-[color:var(--agent-accent)] aria-pressed:text-[color:var(--agent-accent)]"
        >
          {overlayOn ? t('form.overlayOn') : t('form.overlayOff')}
        </button>
      </div>

      <PreflightPanel
        result={preflight}
        running={preflightRunning}
        errorText={preflightError}
        onRun={() => void runPreflight()}
        disabled={!request}
      />

      <button
        type="button"
        data-testid="grid-submit"
        onClick={() => void handleSubmit()}
        disabled={!authUser || !request || submitting || preflightBlocked}
        title={authUser ? undefined : t('errors.loginRequired')}
        className="w-full rounded-md py-1.5 text-body font-semibold text-ink-on-accent transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
        style={{
          background: 'linear-gradient(135deg, var(--agent-accent), color-mix(in srgb, var(--agent-accent) 87%, transparent))',
        }}
      >
        {submitting ? t('form.submitting') : t('form.submit')}
      </button>
      {!authUser && (
        <p className="flex items-center justify-center gap-1 text-caption text-ink-muted">
          <Lock size={12} aria-hidden />
          {t('errors.loginRequired')}
        </p>
      )}

      {result && (
        <GridSheetsResult
          response={result}
          editedSheets={editedSheets}
          previewSheets={preview?.sheets}
          labelOverrides={labelOverrides}
          onOverrideChange={(sheetId, field, value) => {
            setLabelOverrides((prev) => {
              const next = { ...prev, [sheetId]: { ...prev[sheetId], [field]: value } };
              // 全空条目清除键（提交 payload 只带非空覆写）。
              const entry = next[sheetId];
              if (!entry.title?.trim() && !entry.subtitle?.trim() && !entry.note?.trim()) {
                delete next[sheetId];
              }
              return next;
            });
          }}
        />
      )}

      {/* ADR-0336：v4 工具面板（模板库 / 交互索引图 / QA 报告 / 版本对比）
          —— 提交后可用，面板自治（jobId 无则只保留模板面）。 */}
      <AtlasTemplatePanel currentAtlas={lastAtlasRequest} />
      <AtlasJobExtrasPanel jobId={result?.job_id ?? null} />
    </div>
  );
}

function round6(v: number): string {
  return String(Math.round(v * 1e6) / 1e6);
}

/** 编辑器显示序：北→南（row 0 = 最北 → 行号升序）、带内西→东（与后端口径一致）。 */
function displayOrder(sheets: ReadonlyArray<EditableSheet>): string[] {
  return [...sheets]
    .sort((a, b) => {
      const ra = Math.min(...a.cells.map((c) => c.row));
      const rb = Math.min(...b.cells.map((c) => c.row));
      if (ra !== rb) return ra - rb;
      const ca = Math.min(...a.cells.map((c) => c.col));
      const cb = Math.min(...b.cells.map((c) => c.col));
      return ca - cb;
    })
    .map((s) => s.sheet_id);
}
