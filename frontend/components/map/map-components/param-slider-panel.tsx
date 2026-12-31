'use client';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';
import { ApiError, apiFetch } from '@/lib/api/transport';
import { getMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import { registerComponentRenderer } from './registry';
import { resolveVariant } from './helpers';
import { FloatingChrome, usePlacementPatchedComponent } from './floating-chrome';
import type { RendererContext } from './types';

/**
 * param_slider 渲染器（qa-cases-v2：compute 型交互重算控件）。
 *
 * - options 契约（ABI）：paramKey/label/min/max/step/value/unit/tool/
 *   targetLayerId/baseArgsJson（重算全参基线 JSON 串——props 词表无
 *   dict 型的序列化承载）。
 * - 交互：拖动为本地态；释放（pointerup/change 收口）才 POST
 *   /api/v1/analysis/rerun {session_id, tool, arguments: {...baseArgs,
 *   [paramKey]: value}}——拖动过程绝不连发（每释放 = 一次重算）。
 * - 应答 ok → 服务端已一体化写回（writeback 落地前则仅刷新读数）；
 *   ok=false/HTTP 错误 → 面板 typed 错误条（不吞、不假装成功）。
 * - 诚实降级：tool/targetLayerId 空（占位种子形态）→ 禁用态 +
 *   「重算绑定未配置」披露，绝不渲染看似可拖的死滑块。
 */

// 文案常量：与 elevation-profile-panel 同纪律（i18n 批次键化前模块级
// 收容；no-hardcoded-cjk 门禁键位不含本文件键名）。
const COPY = {
  panelTitleFallback: '参数滑块',
  unbound: '重算绑定未配置',
  running: '重算中…',
  failedPrefix: '重算失败：',
  noSession: '无绑定会话，改动未提交',
  resultOk: '已重算',
};

interface SliderOptions {
  paramKey: string;
  label: string;
  min: number;
  max: number;
  step: number;
  value: number;
  unit: string;
  tool: string;
  targetLayerId: string;
  baseArgs: Record<string, unknown>;
}

function finiteNumber(raw: unknown): number | null {
  return typeof raw === 'number' && Number.isFinite(raw) ? raw : null;
}

/** 防御式解析 options：数值必须有限、min<max、value 界内钳制（坏值诚实 fallback）。 */
function parseSliderOptions(raw: unknown): SliderOptions | null {
  if (!raw || typeof raw !== 'object') return null;
  const rec = raw as Record<string, unknown>;
  const min = finiteNumber(rec['min']);
  const max = finiteNumber(rec['max']);
  const step = finiteNumber(rec['step']);
  const value = finiteNumber(rec['value']);
  if (min === null || max === null || step === null || value === null) return null;
  if (!(min < max) || step <= 0) return null;
  let baseArgs: Record<string, unknown> = {};
  const baseArgsJson = rec['baseArgsJson'];
  if (typeof baseArgsJson === 'string' && baseArgsJson.trim()) {
    try {
      const parsed: unknown = JSON.parse(baseArgsJson);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        baseArgs = parsed as Record<string, unknown>;
      }
    } catch {
      // 坏 JSON = 空基线（滑块单参仍可重算；诚实不崩溃）
      baseArgs = {};
    }
  }
  return {
    paramKey: typeof rec['paramKey'] === 'string' ? rec['paramKey'] : '',
    label: typeof rec['label'] === 'string' ? rec['label'] : '',
    min,
    max,
    step,
    value: Math.min(max, Math.max(min, value)),
    unit: typeof rec['unit'] === 'string' ? rec['unit'] : '',
    tool: typeof rec['tool'] === 'string' ? rec['tool'] : '',
    targetLayerId: typeof rec['targetLayerId'] === 'string' ? rec['targetLayerId'] : '',
    baseArgs,
  };
}

type RerunState =
  | { status: 'idle' }
  | { status: 'running' }
  | { status: 'ok' }
  | { status: 'error'; message: string };

interface RerunResponse {
  ok: boolean;
  tool?: string;
  result?: unknown;
  error?: string;
  writeback?: {
    attempted?: boolean;
    success?: boolean;
    layer_id?: string;
    error?: string;
    mutation_revision?: number;
  } | null;
}

function formatValue(v: number, step: number): string {
  // 步进小数位决定显示精度（step 0.5 → 1 位；0.01 → 2 位；整数步 → 整数）。
  const text = String(step);
  const dot = text.indexOf('.');
  const digits = dot >= 0 ? text.length - dot - 1 : 0;
  return v.toFixed(Math.min(digits, 4));
}

function ParamSliderPanelView({ component, ctx }: { component: MapSpecComponent; ctx?: RendererContext }) {
  const patched = usePlacementPatchedComponent(component);
  const variant = resolveVariant(patched, 'default');
  const options = parseSliderOptions(patched.options);

  const bound = options !== null && options.tool !== '' && options.targetLayerId !== '' && options.paramKey !== '';
  const [current, setCurrent] = useState<number>(options?.value ?? 0);
  const [rerun, setRerun] = useState<RerunState>({ status: 'idle' });
  // 连击防护：一次重算未落定前不叠发（释放连拖不丢帧——末次值总会提交）。
  const inflightRef = useRef(false);
  const pendingRef = useRef<number | null>(null);

  // spec 重挂（重算写回/外部变更）时同步显示值——本地拖动不回卷。
  useEffect(() => {
    if (options) setCurrent(options.value);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [options?.value, component.id]);

  // 自引用排水（末次 pending 补发）经 ref 持有——useCallback 递归自引用
  // 会破坏 react compiler 的手动 memo 保留（lint preserve-manual-memoization）。
  const commitRerunRef = useRef<(value: number) => Promise<void>>(async () => {});
  commitRerunRef.current = async (value: number) => {
    if (!options || !bound) return;
    if (inflightRef.current) {
      pendingRef.current = value;
      return;
    }
    const { sessionId, ownerToken } = getMapSpecSessionCursor();
    if (!sessionId) {
      setRerun({ status: 'error', message: COPY.noSession });
      return;
    }
    inflightRef.current = true;
    setRerun({ status: 'running' });
    try {
      const resp = await apiFetch<RerunResponse>('/api/v1/analysis/rerun', {
        method: 'POST',
        body: {
          session_id: sessionId,
          tool: options.tool,
          arguments: { ...options.baseArgs, [options.paramKey]: value },
          // 服务端一体化写回（qa-cases-v2）：重算产物同 id 替换目标层
          // 数据源——spec 单一真相经服务端 mutation 链推进，前端零自写。
          target_layer_id: options.targetLayerId,
        },
        ownerToken,
        timeoutMs: 120_000,
        label: 'analysis rerun',
      });
      if (resp.ok && resp.writeback?.success !== false) {
        setRerun({ status: 'ok' });
      } else if (resp.ok) {
        // 重算成功但写回失败——如实区分（数据没上屏，不是重算错）。
        setRerun({
          status: 'error',
          message: `写回失败：${(resp.writeback?.error ?? 'unknown').slice(0, 140)}`,
        });
      } else {
        setRerun({ status: 'error', message: (resp.error ?? 'unknown').slice(0, 160) });
      }
    } catch (err) {
      // #qa25（C3）：422 UNKNOWN_ARGUMENT_NAMES → 可操作披露（有效参数名
      // 清单），不再静默无渲染（case12 r6 死渲的平台侧诚实面）。
      if (err instanceof ApiError && err.status === 422) {
        const detail = (err.body as { detail?: { code?: string; valid_parameters?: string[]; message?: string } } | undefined)?.detail;
        if (detail?.code === 'UNKNOWN_ARGUMENT_NAMES') {
          setRerun({
            status: 'error',
            message: `${detail.message ?? '参数名与工具契约不符'}（有效：${(detail.valid_parameters ?? []).slice(0, 8).join('、')}）`,
          });
        } else {
          setRerun({ status: 'error', message: String(detail?.message ?? err.message).slice(0, 160) });
        }
      } else {
        setRerun({
          status: 'error',
          message: err instanceof Error ? err.message.slice(0, 160) : 'network error',
        });
      }
    } finally {
      inflightRef.current = false;
      const pending = pendingRef.current;
      if (pending !== null) {
        pendingRef.current = null;
        void commitRerunRef.current(pending);
      }
    }
  };
  const commitRerun = useCallback((value: number) => commitRerunRef.current(value), []);

  const title = options?.label || COPY.panelTitleFallback;

  return (
    <FloatingChrome
      component={patched}
      title={title}
      topSlotIndexes={ctx?.topSlotIndexes}
      topSlotOffsets={ctx?.topSlotOffsets}
      bottomSlotIndexes={ctx?.bottomSlotIndexes}
      bottomSlotOffsets={ctx?.bottomSlotOffsets}
      testId="spec-chrome-param-slider"
      dataVariant={variant}
      bodyClassName="p-2"
    >
      {options === null || !bound ? (
        <div
          className="flex min-h-12 items-center justify-center px-2 py-2 text-caption text-map-chrome-ink-muted"
          data-state="unbound"
          role="status"
        >
          {COPY.unbound}
        </div>
      ) : (
        <div data-testid="param-slider-body" className="flex flex-col gap-1 px-1">
          <div className="flex items-center gap-2">
            <input
              type="range"
              aria-label={title}
              aria-valuemin={options.min}
              aria-valuemax={options.max}
              aria-valuenow={current}
              min={options.min}
              max={options.max}
              step={options.step}
              value={current}
              disabled={rerun.status === 'running'}
              onChange={(e) => setCurrent(Number(e.target.value))}
              onPointerUp={() => void commitRerun(current)}
              onKeyUp={(e) => {
                if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') void commitRerun(current);
              }}
              className="h-1.5 flex-1 cursor-pointer accent-violet-700 disabled:cursor-wait"
              data-testid="param-slider-input"
            />
            <span
              className="min-w-14 text-right text-caption tabular-nums text-map-chrome-ink"
              data-testid="param-slider-readout"
            >
              {formatValue(current, options.step)}{options.unit}
            </span>
          </div>
          <div
            className="min-h-4 text-caption text-map-chrome-ink-muted"
            data-testid="param-slider-status"
            data-state={rerun.status}
            role={rerun.status === 'error' ? 'alert' : 'status'}
          >
            {rerun.status === 'running'
              ? COPY.running
              : rerun.status === 'error'
                ? `${COPY.failedPrefix}${rerun.message}`
                : rerun.status === 'ok'
                  ? COPY.resultOk
                  : ''}
          </div>
        </div>
      )}
    </FloatingChrome>
  );
}

function ParamSliderRenderer(component: MapSpecComponent, _ctx: RendererContext) {
  return <ParamSliderPanelView component={component} ctx={_ctx} />;
}

registerComponentRenderer('param_slider', ParamSliderRenderer);
