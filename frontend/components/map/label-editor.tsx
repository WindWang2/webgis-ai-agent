'use client';
/**
 * G16（v2.1）：要素级标注编辑器（edit_labels 工具的画布手势面）。
 *
 * 交互纪律（与 sketch-editor 同款）：
 * - 只在工具激活时捕获手势（mousedown on `${id}-label` / `-label-pinned`
 *   子层）；正常 pan/select 不被抢占；
 * - 拖动本地轻量预览（pointermove 只更新本组件状态），pointerup 才提交
 *   一笔 revision（绝不每 move 一次服务端提交）；
 * - 方向键微调（±0.25em，Shift ×4），Enter/失焦提交，Esc 取消零写入；
 * - 全部决定经 commitLabelAuthoring 走权威 MapSpec（CAS + 撤销栈 +
 *   user-wins），刷新后保留、Agent 修改回流同步（spec reconcile）。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { MapRef } from 'react-map-gl/maplibre';
import { useHudStore } from '@/lib/store/useHudStore';
import { useT } from '@/lib/i18n/useT';
import { commitLabelAuthoring } from '@/lib/mapspec/user-mutation';
import { recordCommand } from '@/lib/workbench/undo';
import { resolveFeatureIdentity } from '@/lib/mapspec-runtime/label-authoring';
import { getCommittedMapSpec } from '@/lib/mapspec/session-cursor';
import { registerEscapeHandler } from '@/lib/utils/escape-stack';
import { useToastStore } from '@/components/ui/toast';

/** 编辑中的目标（一个标签）。 */
interface EditTarget {
  layerId: string;
  specLayerId: string;
  featureId: string;
  idKey: string | null;
  /** 当前覆写（可无）。 */
  override: Record<string, unknown> | null;
  /** 拖动中的暂存 em 偏移（未提交）。 */
  pendingOffset: [number, number] | null;
  /** px→em 换算基准（layer.label.size，与 runtime 同源）。 */
  fontPx: number;
}

const LABEL_FONT_PX_FALLBACK = 12;
const NUDGE_EM = 0.25;

export function LabelEditor({ mapRef }: { mapRef: React.RefObject<MapRef | null> }) {
  const t = useT('map');
  const activeTool = useHudStore((s) => s.activeMapTool);
  const active = activeTool === 'edit_labels';
  const [target, setTarget] = useState<EditTarget | null>(null);
  const [textDraft, setTextDraft] = useState<string | null>(null);
  const [committing, setCommitting] = useState(false);
  const dragState = useRef<{
    startPx: [number, number] | null;
    originOffset: [number, number];
    moved: boolean;
    wasDragging: boolean;
    /** Esc 取消：mouseup 不得再提交（零写入纪律）。 */
    cancelled: boolean;
  }>({ startPx: null, originOffset: [0, 0], moved: false, wasDragging: false, cancelled: false });
  const targetRef = useRef<EditTarget | null>(null);
  targetRef.current = target;

  const labelLayerIds = useCallback((): string[] => {
    const map = mapRef.current;
    if (!map) return [];
    const style = map.getStyle?.();
    const layers: Array<{ id?: string }> = style?.layers ?? [];
    return layers
      .map((l) => String(l.id ?? ''))
      .filter((id) => id.endsWith('-label') || id.endsWith('-label-pinned'));
  }, [mapRef]);

  /** 提交一组 ops（一笔 revision；原子拒绝 → toast）。
   *
   *  F366：撤销项只在服务端 mutation **成功之后**入栈 —— 此前先 recordCommand
   *  再提交、提交失败被吞掉，撤销栈里留着一条"未生效"的命令，用户随后的
   *  撤销会把该要素**既有的**文字/固定位置/隐藏状态一并 reset(all) 清空。
   *  撤销反向也改为按提交前的真实值逐字段回写（见 inverseLabelOps），不再
   *  一刀切 reset(scope=all)。 */
  const commit = useCallback(
    async (specLayerId: string, ops: Array<Record<string, unknown>>, undoLabel: string) => {
      if (ops.length === 0) return;
      // 提交前快照各目标的既有覆写（inverse 的数据源；必须在 await 之前读 ——
      // commitLabelAuthoring resolve 时 committed spec 已被替换）。
      const before = new Map<string, Record<string, unknown> | null>();
      for (const op of ops) {
        const fid = String(op.featureId ?? '');
        if (fid && !before.has(fid)) before.set(fid, readOverride(specLayerId, fid));
      }
      const inverse = inverseLabelOps(ops, (fid) => before.get(fid) ?? null);
      setCommitting(true);
      try {
        await commitLabelAuthoring(specLayerId, ops);
        // 只有服务端已生效（且确有可恢复的旧值）的命令才进撤销栈。
        if (inverse.length > 0) {
          // 撤销面：按提交前的真实值逐字段回写（CAS 保护并发）；redo 重放同 ops。
          // 均为 fire-and-forget 写路径。
          recordCommand({
            label: undoLabel,
            kind: 'label_authoring',
            actor: 'user',
            layerIds: [specLayerId],
            undo: () => {
              void commitLabelAuthoring(specLayerId, inverse);
            },
            redo: () => {
              void commitLabelAuthoring(specLayerId, ops);
            },
          } as never);
        }
        // 提交后刷新 override 基准：否则 target.override 停留提交前的旧值，
        // 后续 Enter 以陈旧 offset 计算并覆盖，刚提交的拖动/微调结果被静默
        // 回退（commitLabelAuthoring resolve 时 committed spec 已同步）。
        setTarget((prev) => (prev && prev.specLayerId === specLayerId
          ? { ...prev, override: readOverride(prev.specLayerId, prev.featureId) }
          : prev));
      } catch {
        /* toast 已由 mutation 客户端发出（原子拒绝/网络）；未生效 → 不入撤销栈 */
      } finally {
        setCommitting(false);
      }
    },
    [],
  );

  /** 命中标签/要素 → 编辑目标（返回值供同 handler 内拖动初始化 ——
   * targetRef 同步更新，不等 re-render）。 */
  const pickTarget = useCallback(
    (e: { point: { x: number; y: number }; lngLat: { lng: number; lat: number } }): EditTarget | null => {
      const map = mapRef.current;
      if (!map) return null;
      const hits = (map as any).queryRenderedFeatures?.(e.point, {
        layers: labelLayerIds(),
      }) as Array<{
        layer?: { id?: string };
        properties?: Record<string, unknown> | null;
        id?: unknown;
        geometry?: { type?: string; coordinates?: unknown };
      }> | undefined;
      const hit = hits?.[0];
      if (!hit?.layer?.id) {
        useToastStore.getState().addToast(t('labelEditor.noSelection'), 'info');
        return null;
      }
      // 层 id 形如 `${specLayerId}-label[-pinned]`。
      const rawLayerId = hit.layer.id.replace(/-label(-pinned)?$/, '');
      const { featureId, idKey } = resolveFeatureIdentity({
        id: (hit as { id?: unknown }).id,
        properties: hit.properties ?? null,
      });
      if (!featureId) {
        useToastStore
          .getState()
          .addToast(`${t('labelEditor.noSelection')}（无稳定要素 id）`, 'warning');
        return null;
      }
      // 当前覆写 + 字号（committed spec 是权威 —— 与 runtime baseSize 同源）。
      const spec = getCommittedMapSpec() as {
        layers?: Array<{ id?: string; label?: { size?: unknown; authoring?: { overrides?: unknown[] } } }>;
      } | null;
      const specLayer = (spec?.layers ?? []).find((l) => l.id === rawLayerId);
      const existing = readOverride(rawLayerId, featureId);
      const fontPx = Number(specLayer?.label?.size ?? 12) || LABEL_FONT_PX_FALLBACK;
      const next: EditTarget = {
        layerId: rawLayerId,
        specLayerId: rawLayerId,
        featureId,
        idKey,
        override: existing,
        pendingOffset: null,
        fontPx,
      };
      targetRef.current = next;
      setTarget(next);
      setTextDraft(typeof existing?.text === 'string' ? existing.text : null);
      return next;
    },
    [labelLayerIds, mapRef, t],
  );

  // 手势注册：工具激活才挂（capture 语义不抢 pan/select —— 只在标签层
  // 的 mousedown 上启动拖动）。
  useEffect(() => {
    if (!active) return;
    const map = mapRef.current;
    if (!map) return;
    const mapAny = map as any;

    const onMouseDown = (e: { point: { x: number; y: number }; features?: unknown[] }) => {
      const tgt = pickTarget(e as never);
      if (!tgt) return;
      dragState.current = {
        startPx: [e.point.x, e.point.y],
        originOffset: baseOffset(tgt),
        moved: false,
        wasDragging: true,
        cancelled: false,
      };
      try {
        mapAny.dragPan.disable();
      } catch { /* mock */ }
    };
    const onMouseMove = (e: { point: { x: number; y: number } }) => {
      const ds = dragState.current;
      const tgt = targetRef.current;
      if (!ds.startPx || !tgt) return;
      const dxPx = e.point.x - ds.startPx[0];
      const dyPx = e.point.y - ds.startPx[1];
      if (dxPx === 0 && dyPx === 0) return;
      ds.moved = true;
      setTarget({
        ...tgt,
        pendingOffset: [
          ds.originOffset[0] + dxPx / tgt.fontPx,
          ds.originOffset[1] + dyPx / tgt.fontPx,
        ],
      });
    };
    const onMouseUp = async () => {
      const ds = dragState.current;
      const tgt = targetRef.current;
      const cancelled = ds.cancelled;
      dragState.current = { ...ds, startPx: null, cancelled: false };
      try {
        mapAny.dragPan.enable();
      } catch { /* mock */ }
      if (cancelled || !ds.moved || !tgt) return;
      const offset = tgt.pendingOffset ?? ds.originOffset;
      // 提交一笔：pin + offset（拖动即「固定在这里」）。
      setTarget({ ...tgt, pendingOffset: null });
      await commit(tgt.specLayerId, [
        {
          featureId: tgt.featureId,
          op: 'set',
          set: { pinned: true, offset: { dx: round2(offset[0]), dy: round2(offset[1]) } },
        },
      ], `固定标注 ${tgt.featureId}`);
    };

    mapAny.on('mousedown', labelLayerIds(), onMouseDown as never);
    mapAny.on('mousemove', onMouseMove as never);
    mapAny.on('mouseup', onMouseUp as never);
    return () => {
      mapAny.off?.('mousedown', labelLayerIds(), onMouseDown as never);
      mapAny.off?.('mousemove', onMouseMove as never);
      mapAny.off?.('mouseup', onMouseUp as never);
    };
  }, [active, labelLayerIds, mapRef, pickTarget, commit]);

  // Esc：取消未提交的拖动/草稿（零写入）。
  useEffect(() => {
    if (!active || !target?.pendingOffset) return;
    return registerEscapeHandler(40, () => {
      // 取消 = 丢弃预览 + 标记拖动中止（mouseup 零提交）+ 清 startPx
      // （后续 move 不再复活预览）。
      dragState.current.cancelled = true;
      dragState.current.startPx = null;
      setTarget((prev) => (prev ? { ...prev, pendingOffset: null } : null));
      return true;
    });
  }, [active, target?.pendingOffset]);

  // 键盘微调（工具激活 + 有目标）：方向键 ±0.25em（Shift ×4）→ Enter 提交。
  // nudged 用 ref：target 变更（预览更新）会重挂本 effect，闭包内变量
  // 会清零 —— 累计步距必须跨重挂存活。
  const nudgeRef = useRef<[number, number] | null>(null);
  useEffect(() => {
    if (!active || !target) {
      nudgeRef.current = null;
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      // 文字输入面内不劫键：方向键归光标移动，Enter 归输入框自己的文字
      // 提交 —— 否则窗口微调与文字提交双发（光标不动 + 偏移被覆盖）。
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return;
      const nudged = nudgeRef.current;
      if (e.key === 'Enter' && nudged) {
        e.preventDefault();
        // R1-P2：基准 = 已提交 offset（不含 pendingOffset —— 它已含本组
        // 微调，再加 nudged 会双计）。
        const base = baseOffset(target);
        const next: [number, number] = [
          round2(base[0] + (nudged?.[0] ?? 0)),
          round2(base[1] + (nudged?.[1] ?? 0)),
        ];
        nudgeRef.current = null;
        void commit(target.specLayerId, [
          {
            featureId: target.featureId,
            op: 'set',
            set: { pinned: true, offset: { dx: next[0], dy: next[1] } },
          },
        ], '微调标注位置');
        return;
      }
      if (e.key === 'Escape' && nudged) {
        nudgeRef.current = null;
        setTarget((prev) => (prev ? { ...prev, pendingOffset: null } : null));
        return;
      }
      const step = NUDGE_EM * (e.shiftKey ? 4 : 1);
      const dirs: Record<string, [number, number]> = {
        ArrowLeft: [-step, 0], ArrowRight: [step, 0],
        ArrowUp: [0, -step], ArrowDown: [0, step],
      };
      const d = dirs[e.key];
      if (!d) return;
      e.preventDefault();
      const base = nudgeRef.current ?? [0, 0];
      nudgeRef.current = [base[0] + d[0], base[1] + d[1]];
      setTarget((prev) => (prev ? {
        ...prev,
        pendingOffset: [
          round2(baseOffset(prev)[0] + nudgeRef.current![0]),
          round2(baseOffset(prev)[1] + nudgeRef.current![1]),
        ],
      } : null));
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [active, target, commit]);

  if (!active) return null;

  const ops = (set: Record<string, unknown>) =>
    target ? [{ featureId: target.featureId, op: 'set', set }] : [];
  const reset = (scope: string) =>
    target ? [{ featureId: target.featureId, op: 'reset', scope }] : [];

  return (
    <div
      className="pointer-events-auto absolute top-24 right-16 z-20 w-60 rounded-lg border border-edge-subtle bg-surface-raised p-3 shadow-lg"
      data-testid="label-editor-panel"
      role="group"
      aria-label={t('labelEditor.title')}
    >
      <div className="mb-2 text-xs font-medium">{t('labelEditor.title')}</div>
      {!target ? (
        <p className="text-xs text-text-muted">{t('labelEditor.hint')}</p>
      ) : (
        <div className="flex flex-col gap-2 text-xs">
          <div className="rounded bg-surface-subtle px-2 py-1 font-mono text-[11px]">
            {target.featureId}
            {target.pendingOffset
              ? ` → (${target.pendingOffset[0]}, ${target.pendingOffset[1]})em`
              : ''}
          </div>
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              className="rounded border border-edge-subtle px-2 py-1 hover:bg-surface-subtle"
              disabled={committing}
              data-testid="label-editor-hide"
              onClick={() => commit(target.specLayerId, ops({ hidden: true }), '隐藏标注')}
            >
              {t('labelEditor.hide')}
            </button>
            <button
              type="button"
              className="rounded border border-edge-subtle px-2 py-1 hover:bg-surface-subtle"
              disabled={committing}
              onClick={() => commit(target.specLayerId, ops({ pinned: true, callout: true }), '固定标注')}
            >
              {t('labelEditor.pin')}
            </button>
            <button
              type="button"
              className="rounded border border-edge-subtle px-2 py-1 hover:bg-surface-subtle"
              disabled={committing}
              onClick={() => commit(target.specLayerId, ops({ pinned: null, offset: null, callout: null }), '解除固定')}
            >
              {t('labelEditor.unpin')}
            </button>
          </div>
          <label className="flex flex-col gap-1">
            <span className="text-[11px] text-text-muted">
              {t('labelEditor.text')}
              <em className="ml-1 not-italic opacity-70">({t('labelEditor.textHint')})</em>
            </span>
            <div className="flex gap-1">
              <input
                className="min-w-0 flex-1 rounded border border-edge-subtle bg-surface px-2 py-1 text-xs"
                value={textDraft ?? ''}
                placeholder={t('labelEditor.text')}
                onChange={(e) => setTextDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && textDraft && textDraft.trim()) {
                    void commit(target.specLayerId, ops({ text: textDraft.trim() }), '改标注文字');
                  }
                }}
                data-testid="label-editor-text-input"
              />
              <button
                type="button"
                className="rounded border border-edge-subtle px-2 py-1 disabled:opacity-50"
                disabled={!textDraft?.trim() || committing}
                onClick={() => textDraft?.trim()
                  && commit(target.specLayerId, ops({ text: textDraft.trim() }), '改标注文字')}
              >
                ✓
              </button>
            </div>
          </label>
          <div className="flex flex-wrap gap-1 border-t border-edge-subtle pt-2">
            <button
              type="button"
              className="rounded px-2 py-1 text-text-muted hover:bg-surface-subtle"
              disabled={committing}
              data-testid="label-editor-reset-position"
              onClick={() => commit(target.specLayerId, reset('position'), '恢复自动位置')}
            >
              {t('labelEditor.resetPosition')}
            </button>
            <button
              type="button"
              className="rounded px-2 py-1 text-text-muted hover:bg-surface-subtle"
              disabled={committing}
              data-testid="label-editor-reset-text"
              onClick={() => commit(target.specLayerId, reset('text'), '恢复字段文字')}
            >
              {t('labelEditor.resetText')}
            </button>
            <button
              type="button"
              className="rounded px-2 py-1 text-text-muted hover:bg-surface-subtle"
              disabled={committing}
              data-testid="label-editor-reset-visibility"
              onClick={() => commit(target.specLayerId, reset('visibility'), '解除隐藏')}
            >
              {t('labelEditor.resetVisibility')}
            </button>
            <button
              type="button"
              className="rounded px-2 py-1 text-text-muted hover:bg-surface-subtle"
              disabled={committing}
              data-testid="label-editor-reset-all"
              onClick={() => commit(target.specLayerId, reset('all'), '清除全部覆写')}
            >
              {t('labelEditor.resetAll')}
            </button>
          </div>
          <p className="text-[10px] leading-4 text-text-muted">{t('labelEditor.keyboardHint')}</p>
        </div>
      )}
    </div>
  );
}

function round2(v: number): number {
  return Math.round(v * 100) / 100;
}

/** 已提交基准（不含拖动/微调预览 —— Enter 计算用，防双计）。 */
function baseOffset(tgt: EditTarget): [number, number] {
  const off = tgt.override?.offset as { dx?: number; dy?: number } | undefined;
  if (off && typeof off.dx === 'number' && typeof off.dy === 'number') {
    return [off.dx, off.dy];
  }
  return [0, 0];
}

/** 当前覆写（committed spec 是权威 —— 与 runtime baseSize 同源）。 */
function readOverride(specLayerId: string, featureId: string): Record<string, unknown> | null {
  const spec = getCommittedMapSpec() as {
    layers?: Array<{ id?: string; label?: { authoring?: { overrides?: unknown[] } } }>;
  } | null;
  const specLayer = (spec?.layers ?? []).find((l) => l.id === specLayerId);
  return ((specLayer?.label?.authoring?.overrides ?? []) as Array<Record<string, unknown>>)
    .find((o) => o.featureId === featureId) ?? null;
}


/** reset 作用域 → 覆写字段（与后端 label_authoring._SCOPE_FIELDS 同源镜像）。 */
const RESET_SCOPE_FIELDS: Record<string, string[]> = {
  visibility: ['hidden'],
  position: ['pinned', 'offset', 'callout'],
  text: ['text'],
  all: ['hidden', 'pinned', 'offset', 'text', 'callout', 'priority'],
};

/**
 * 撤销反向（F366）：按提交前的真实覆写值逐字段回写，而不是 reset(all)。
 * - set{...} → set{同字段: 旧值}（旧值缺席 → 显式 null = 清除该字段，与后端
 *   merge_override_patch 的"显式 None = 清除"语义一致）；
 * - reset(scope) → set{scope 内原有非空字段: 旧值}。
 * 没有任何可恢复旧值时返回空数组（该命令没有可撤销的内容，不入栈）。
 */
function inverseLabelOps(
  ops: Array<Record<string, unknown>>,
  readBefore: (featureId: string) => Record<string, unknown> | null,
): Array<Record<string, unknown>> {
  const out: Array<Record<string, unknown>> = [];
  for (const op of ops) {
    const featureId = String(op.featureId ?? '');
    if (!featureId) continue;
    const prev = readBefore(featureId);
    let fields: string[] = [];
    if (op.op === 'set') {
      fields = Object.keys((op.set ?? {}) as Record<string, unknown>);
    } else if (op.op === 'reset') {
      const scope = String(op.scope ?? 'all');
      fields = RESET_SCOPE_FIELDS[scope] ?? RESET_SCOPE_FIELDS.all;
    }
    const restore: Record<string, unknown> = {};
    for (const key of fields) {
      if (key === 'featureId' || key === 'idKey' || key === 'origin' || key === 'sourceRevision' || key === 'frameId') continue;
      const oldValue = prev ? prev[key] : undefined;
      if (oldValue !== undefined && oldValue !== null) restore[key] = oldValue;
      else if (op.op === 'set') restore[key] = null; // 提交前该字段缺席 → 撤销即清除
    }
    if (Object.keys(restore).length > 0) out.push({ featureId, op: 'set', set: restore });
  }
  return out;
}
