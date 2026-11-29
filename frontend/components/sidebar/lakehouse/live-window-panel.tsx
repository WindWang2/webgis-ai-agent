'use client';

/**
 * Cube live-window panel（GOAL-20261129-05 / ADR-0311）。
 *
 * 「数据湖 → 活窗口」子页签：以真实数据版本、地理视口与声明精度为
 * 权威的多维栅格活图层。UI 与 Pi 共享同一后端 /cube-window 契约。
 *
 * 纪律：
 * - 视口跟随订阅既有 ViewportContext（300ms 结算 + 指纹去重）——
 *   opt-in 显式开关，绝不静默跟随；
 * - 单调 seq / 防抖 / 同键合并 / 字节 LRU 全在 engine（cube-live-window.ts）；
 * - 色阶：自动域（本帧统计）或锁定域（跨时相比较不变）—— 锁定时
 *   显式标注；nodata 恒透明；
 * - 诚实披露：显示分辨率 vs 源分辨率、units 声明态、触达块/请求统计。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import { useToastStore } from '@/components/ui/toast';
import { useHudStore } from '@/lib/store/useHudStore';
import {
  subscribeViewportContext,
  getViewportContext,
} from '@/lib/selection/viewport-context';
import { subscribeMapClick } from '@/lib/raster-authoring/map-click';
import {
  createLiveWindowClient,
  type LiveWindowFrame,
  type LiveWindowStats,
} from '@/lib/map-kit/cube-live-window';
import {
  describeCubeViewport,
  asCubeWindowError,
  compareCubeTimes,
  fetchCubePointSeries,
  freezeCubeComparison,
  type CubeViewportDescribe,
  type CubeCompareReceipt,
  type CubeSeriesReceipt,
} from '@/lib/api/cube-window';
import type { ColorRampName } from '@/lib/map-kit/raster-canvas';
import dynamic from 'next/dynamic';

const RAMPS: ColorRampName[] = ['viridis', 'inferno', 'grayscale'];

/** recharts 只在此处经 next/dynamic 按需加载（bundle 常载面最小化）。 */
const SeriesChart = dynamic(() => import('./series-chart'), {
  ssr: false,
  loading: () => null,
});
const OUT_SIZE = 768;

interface CellReadout {
  value: number | null;
  col: number;
  row: number;
  masked: boolean;
}

export function LiveWindowPanel({ sessionId }: { sessionId?: string | null }) {
  const t = useT('lakehouse');
  const addToast = useToastStore((s) => s.addToast);
  const addLayer = useHudStore((s) => s.addLayer);

  const [refInput, setRefInput] = useState('');
  const [describe, setDescribe] = useState<CubeViewportDescribe | null>(null);
  const [phase, setPhase] = useState<'idle' | 'loading' | 'live' | 'error'>('idle');
  const [error, setError] = useState<{ code: string; message: string } | null>(null);
  const [followViewport, setFollowViewport] = useState(false);
  const [variable, setVariable] = useState<string | null>(null);
  const [timeIndex, setTimeIndex] = useState(0);
  const [ramp, setRamp] = useState<ColorRampName>('viridis');
  const [domainLocked, setDomainLocked] = useState<number[] | null>(null);
  const [frame, setFrame] = useState<LiveWindowFrame | null>(null);
  const [stats, setStats] = useState<LiveWindowStats | null>(null);
  const [readout, setReadout] = useState<CellReadout | null>(null);
  const [compareA, setCompareA] = useState(0);
  const [compareB, setCompareB] = useState(1);
  const [compareOp, setCompareOp] = useState<'difference' | 'relative_change' | 'ratio'>('difference');
  const [compare, setCompare] = useState<CubeCompareReceipt | null>(null);
  const [series, setSeries] = useState<CubeSeriesReceipt | null>(null);
  const [compareBusy, setCompareBusy] = useState(false);
  const [freezeBusy, setFreezeBusy] = useState(false);

  const clientRef = useRef<ReturnType<typeof createLiveWindowClient> | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const latestBBoxRef = useRef<[number, number, number, number] | null>(null);

  const timeLabels = useMemo(() => describe?.time_labels ?? [], [describe]);
  const variableNames = useMemo(
    () => (describe ? Object.keys(describe.variables) : []),
    [describe],
  );

  // ── 引擎生命周期 ──────────────────────────────────────────────────
  const destroyEngine = useCallback(() => {
    clientRef.current?.destroy();
    clientRef.current = null;
  }, []);

  useEffect(() => destroyEngine, [destroyEngine]);

  const startLive = useCallback(async () => {
    if (!sessionId || !refInput.trim()) return;
    setPhase('loading');
    setError(null);
    destroyEngine();
    try {
      const d = await describeCubeViewport(sessionId, refInput.trim());
      setDescribe(d);
      const firstVar = Object.keys(d.variables)[0] ?? null;
      setVariable(firstVar);
      setTimeIndex(0);
      const bounds = d.bounds_wgs84 ?? d.bounds_cube_crs;
      latestBBoxRef.current = bounds ? [...bounds] as [number, number, number, number] : null;
      if (!latestBBoxRef.current) {
        setPhase('error');
        setError({ code: 'CUBE_WINDOW_NO_CRS', message: t('live.error.noBounds') });
        return;
      }
      const client = createLiveWindowClient({
        sessionId,
        ref: refInput.trim(),
        debounceMs: 300,
        outSize: OUT_SIZE,
        onFrame: (f) => setFrame(f),
        onError: (e) => {
          setError(e);
          if (e.code !== 'CUBE_WINDOW_NO_INTERSECTION') setPhase('error');
        },
        onStats: (s) => setStats(s),
      });
      clientRef.current = client;
      setPhase('live');
      client.requestNow(latestBBoxRef.current, {
        timeLabels: d.time_labels.length > 0 ? [d.time_labels[0]] : null,
        variables: firstVar ? [firstVar] : null,
      });
    } catch (err) {
      const e = asCubeWindowError(err);
      setPhase('error');
      setError({ code: e.code, message: e.message });
    }
  }, [sessionId, refInput, destroyEngine, t]);

  // ── 视口跟随（opt-in）─────────────────────────────────────────────
  useEffect(() => {
    if (!followViewport || phase !== 'live' || !clientRef.current) return;
    const ctx = getViewportContext();
    if (ctx) {
      latestBBoxRef.current = [...ctx.bbox] as [number, number, number, number];
      clientRef.current.setViewport(latestBBoxRef.current, {
        timeLabels: timeLabels.length > 0 ? [timeLabels[timeIndex]] : null,
        variables: variable ? [variable] : null,
      });
    }
    const unsub = subscribeViewportContext(() => {
      const c = getViewportContext();
      if (!c || !clientRef.current) return;
      latestBBoxRef.current = [...c.bbox] as [number, number, number, number];
      clientRef.current.setViewport(latestBBoxRef.current, {
        timeLabels: timeLabels.length > 0 ? [timeLabels[timeIndex]] : null,
        variables: variable ? [variable] : null,
      });
    });
    return unsub;
  }, [followViewport, phase, timeIndex, variable, timeLabels]);

  // ── 渲染：帧 → canvas（锁域或自动域；nodata 恒透明）───────────────
  useEffect(() => {
    if (!frame || !canvasRef.current) return;
    let cancelled = false;
    import('@/lib/map-kit/raster-canvas')
      .then(({ gridToRgba, bandStats }) => {
        if (cancelled || !canvasRef.current) return;
        const grid = frame.grid;
        const nodata = variable
          ? (describe?.variables[variable]?.nodata ?? null)
          : null;
        const domain = domainLocked
          ? { min: domainLocked[0], max: domainLocked[1] }
          : bandStats(grid, nodata);
        const { pixels, width, height } = gridToRgba(grid, {
          nodata,
          domain,
          ramp,
        });
        canvasRef.current.width = width;
        canvasRef.current.height = height;
        const ctx = canvasRef.current.getContext('2d');
        // jsdom / 老浏览器 2d stub 缺 createImageData —— 优雅降级（同
        // timeline-player 纪律：无帧位图不抛错）。
        if (!ctx || typeof ctx.createImageData !== 'function'
            || typeof ctx.putImageData !== 'function') return;
        const image = ctx.createImageData(width, height);
        image.data.set(pixels);
        ctx.putImageData(image, 0, 0);
      })
      .catch(() => {
        if (!cancelled) setError({ code: 'RENDER_UNAVAILABLE', message: t('live.error.renderModule') });
      });
    return () => {
      cancelled = true;
    };
  }, [frame, ramp, domainLocked, variable, describe, t]);

  // ── 时相切换（显式动作 → 立即请求 + 邻近预取）─────────────────────
  const gotoTime = useCallback((idx: number) => {
    if (!clientRef.current || timeLabels.length === 0) return;
    const clamped = Math.max(0, Math.min(timeLabels.length - 1, idx));
    setTimeIndex(clamped);
    const bbox = latestBBoxRef.current;
    if (!bbox) return;
    clientRef.current.requestNow(bbox, {
      timeLabels: [timeLabels[clamped]],
      variables: variable ? [variable] : null,
    });
    for (const d of [1, -1]) {
      const neighbor = clamped + d;
      if (neighbor >= 0 && neighbor < timeLabels.length) {
        clientRef.current.prefetchTime(timeLabels[neighbor]);
      }
    }
  }, [timeLabels, variable]);

  // ── 变量切换（显式动作）───────────────────────────────────────────
  const gotoVariable = useCallback((name: string) => {
    setVariable(name);
    const bbox = latestBBoxRef.current;
    if (!clientRef.current || !bbox) return;
    clientRef.current.requestNow(bbox, {
      timeLabels: timeLabels.length > 0 ? [timeLabels[timeIndex]] : null,
      variables: [name],
    });
  }, [timeIndex, timeLabels]);

  // ── 地图点击 → 最近像元读数（客户端最近邻；诚实标注显示分辨率）─────
  useEffect(() => {
    if (!frame) return;
    return subscribeMapClick((coord: [number, number]) => {
      const lonlat = { lon: coord[0], lat: coord[1] };
      const [minx, miny, maxx, maxy] = frame.bbox;
      const h = frame.grid.length;
      const w = frame.grid[0]?.length ?? 0;
      if (w === 0 || lonlat.lon < minx || lonlat.lon > maxx || lonlat.lat < miny || lonlat.lat > maxy) {
        setReadout(null);
        return;
      }
      const col = Math.min(w - 1, Math.max(0, Math.floor(((lonlat.lon - minx) / (maxx - minx)) * w)));
      const row = Math.min(h - 1, Math.max(0, Math.floor(((maxy - lonlat.lat) / (maxy - miny)) * h)));
      const v = frame.grid[row]?.[col];
      const nodata = variable ? (describe?.variables[variable]?.nodata ?? null) : null;
      const masked = v === undefined || v === null
        || (nodata !== null && v === nodata) || !Number.isFinite(v);
      setReadout({ value: masked ? null : v, col, row, masked });
    });
  }, [frame, variable, describe]);

  // ── 跨时相定量比较（后端源分辨率；回执诚实披露）─────────────────────
  const runCompare = useCallback(async () => {
    const bbox = latestBBoxRef.current;
    if (!bbox || timeLabels.length < 2) return;
    setCompareBusy(true);
    setSeries(null);
    try {
      const receipt = await compareCubeTimes(
        sessionId ?? '', refInput.trim(),
        {
          time_a: timeLabels[Math.min(compareA, timeLabels.length - 1)],
          time_b: timeLabels[Math.min(compareB, timeLabels.length - 1)],
          bbox,
          variables: variable ? [variable] : undefined,
          operation: compareOp,
        },
      );
      setCompare(receipt);
    } catch (err) {
      const e = asCubeWindowError(err);
      setError({ code: e.code, message: e.message });
    } finally {
      setCompareBusy(false);
    }
  }, [sessionId, refInput, timeLabels, compareA, compareB, compareOp, variable]);

  // ── 锚点全时相序列（读数像元；缺步 null）────────────────────────────
  const loadSeries = useCallback(async () => {
    const bbox = latestBBoxRef.current;
    if (!bbox || !readout) return;
    const [minx, miny, maxx, maxy] = bbox;
    const h = frame?.grid.length ?? 0;
    const w = frame?.grid[0]?.length ?? 0;
    if (!w || !h) return;
    const lon = minx + ((readout.col + 0.5) / w) * (maxx - minx);
    const lat = maxy - ((readout.row + 0.5) / h) * (maxy - miny);
    try {
      const receipt = await fetchCubePointSeries(
        sessionId ?? '', refInput.trim(), { lon, lat },
      );
      setSeries(receipt);
    } catch (err) {
      const e = asCubeWindowError(err);
      setError({ code: e.code, message: e.message });
    }
  }, [frame, readout, sessionId, refInput]);

  // ── 上图（既有 HeatmapRasterSource 通道；同引擎帧 → 地图层）───────
  const mountToMap = useCallback(() => {
    if (!frame) return;
    import('@/lib/map-kit/raster-canvas')
      .then(({ gridToRasterSource, bandStats }) => {
        const nodata = variable ? (describe?.variables[variable]?.nodata ?? null) : null;
        const domain = domainLocked
          ? { min: domainLocked[0], max: domainLocked[1] }
          : bandStats(frame.grid, nodata);
        const source = gridToRasterSource(frame.grid, frame.bbox, { nodata, domain, ramp });
        if (!source) {
          addToast(t('live.error.rasterUnavailable'), 'error');
          return;
        }
        addLayer({
          id: `cube-live-${Date.now()}`,
          name: t('live.layerName', { ref: describe?.ref ?? '' }),
          type: 'heatmap',
          visible: true,
          opacity: 0.85,
          group: 'analysis',
          source,
          provenance: { result_ref: 'cube-live-window' },
        });
        addToast(t('live.toast.mounted'), 'success');
      })
      .catch(() => addToast(t('live.error.renderModule'), 'error'));
  }, [frame, variable, describe, domainLocked, ramp, addLayer, addToast, t]);

  // ── 锁域：以当前帧统计为固定域（跨时相比较不变；显式标注）─────────
  const toggleLockDomain = useCallback(() => {
    if (domainLocked || !frame) {
      setDomainLocked(null);
      return;
    }
    import('@/lib/map-kit/raster-canvas')
      .then(({ bandStats }) => {
        const nodata = variable ? (describe?.variables[variable]?.nodata ?? null) : null;
        const s = bandStats(frame.grid, nodata);
        setDomainLocked([s.min, s.max]);
      })
      .catch(() => undefined);
  }, [frame, variable, describe, domainLocked]);

  if (!sessionId) {
    return <p className="px-3 py-2 text-sm opacity-70">{t('live.needsSession')}</p>;
  }

  return (
    <div className="flex flex-col gap-3 px-3 py-2" data-testid="cube-live-window">
      {/* ref 输入 + 开始 */}
      <div className="flex gap-2">
        <input
          className="min-w-0 flex-1 rounded border px-2 py-1 text-xs"
          placeholder={t('live.refPlaceholder')}
          value={refInput}
          onChange={(e) => setRefInput(e.target.value)}
          aria-label={t('live.refLabel')}
        />
        <button
          type="button"
          className="rounded bg-blue-600 px-2 py-1 text-xs text-white disabled:opacity-40"
          disabled={phase === 'loading' || refInput.trim().length === 0}
          onClick={startLive}
        >
          {phase === 'live' ? t('live.restart') : t('live.start')}
        </button>
      </div>

      {error && (
        <div role="alert" className="rounded bg-red-50 px-2 py-1 text-xs text-red-700 dark:bg-red-950 dark:text-red-300">
          {error.code}: {error.message}
        </div>
      )}

      {describe && (
        <dl className="grid grid-cols-2 gap-x-2 gap-y-1 text-xs" aria-label={t('live.describeLabel')}>
          <dt className="opacity-60">{t('live.dims')}</dt>
          <dd>{describe.dims.join('×')} = {describe.shape.join('×')}</dd>
          <dt className="opacity-60">{t('live.crs')}</dt>
          <dd>{describe.crs ?? '—'}</dd>
          <dt className="opacity-60">{t('live.resolution')}</dt>
          <dd>
            {describe.resolution
              ? `${describe.resolution.x} × ${describe.resolution.y} ${describe.resolution.units}`
              : '—'}
            {frame?.receipt.grid.decimated && (
              <span className="ml-1 opacity-60">
                ({t('live.displayDecimated', { size: frame.receipt.grid.decimated.out_size })})
              </span>
            )}
          </dd>
        </dl>
      )}

      {phase === 'live' && describe && (
        <>
          {/* 变量选择 */}
          {variableNames.length > 1 && (
            <label className="flex items-center gap-2 text-xs">
              <span className="opacity-60">{t('live.variable')}</span>
              <select
                className="rounded border px-1 py-0.5"
                value={variable ?? ''}
                onChange={(e) => gotoVariable(e.target.value)}
              >
                {variableNames.map((name) => (
                  <option key={name} value={name}>
                    {name}
                    {describe.variables[name]?.units_declared
                      ? ` [${describe.variables[name].units}]` : ''}
                  </option>
                ))}
              </select>
            </label>
          )}

          {/* 时相滑条（键盘可达；aria-valuetext = 时相标签） */}
          {timeLabels.length > 1 && (
            <div className="flex items-center gap-2 text-xs">
              <button
                type="button"
                className="rounded border px-1"
                onClick={() => gotoTime(timeIndex - 1)}
                disabled={timeIndex === 0}
                aria-label={t('live.prevTime')}
              >
                ◀
              </button>
              <input
                type="range"
                className="flex-1"
                min={0}
                max={timeLabels.length - 1}
                value={timeIndex}
                onChange={(e) => gotoTime(Number(e.target.value))}
                aria-label={t('live.timeSlider')}
                aria-valuetext={timeLabels[timeIndex]}
              />
              <button
                type="button"
                className="rounded border px-1"
                onClick={() => gotoTime(timeIndex + 1)}
                disabled={timeIndex === timeLabels.length - 1}
                aria-label={t('live.nextTime')}
              >
                ▶
              </button>
              <span className="w-24 truncate opacity-70">{timeLabels[timeIndex]}</span>
            </div>
          )}

          {/* 色阶 + 锁域 */}
          <div className="flex items-center gap-2 text-xs">
            <label className="flex items-center gap-1">
              <span className="opacity-60">{t('live.ramp')}</span>
              <select
                className="rounded border px-1 py-0.5"
                value={ramp}
                onChange={(e) => setRamp(e.target.value as ColorRampName)}
                aria-label={t('live.ramp')}
              >
                {RAMPS.map((r) => <option key={r} value={r}>{r}</option>)}
              </select>
            </label>
            <button
              type="button"
              className={`rounded border px-2 py-0.5 ${domainLocked ? 'border-amber-500 text-amber-600' : ''}`}
              onClick={toggleLockDomain}
              aria-pressed={domainLocked !== null}
            >
              {domainLocked
                ? t('live.domainLocked', { min: domainLocked[0], max: domainLocked[1] })
                : t('live.lockDomain')}
            </button>
          </div>

          {/* 帧画布 */}
          <canvas
            ref={canvasRef}
            className="w-full rounded border"
            role="img"
            aria-label={t('live.frameAria', { time: timeLabels[timeIndex] ?? '' })}
            data-testid="live-frame-canvas"
          />

          {/* 点击读数 */}
          {readout && (
            <div className="rounded bg-neutral-100 px-2 py-1 text-xs dark:bg-neutral-900" data-testid="live-readout">
              {readout.masked
                ? t('live.readoutMasked', { col: readout.col, row: readout.row })
                : t('live.readout', {
                    value: readout.value ?? 0,
                    unit: (variable && describe.variables[variable]?.units_declared
                      ? describe.variables[variable].units : '') ?? '',
                    col: readout.col, row: readout.row,
                  })}
            </div>
          )}

          {/* 跨时相定量比较（源分辨率；回执披露） */}
          {timeLabels.length >= 2 && (
            <div className="rounded border px-2 py-2" data-testid="live-compare">
              <div className="mb-1 text-[11px] font-medium opacity-70">{t('live.compareTitle')}</div>
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <select
                  className="rounded border px-1 py-0.5"
                  value={compareA}
                  onChange={(e) => setCompareA(Number(e.target.value))}
                  aria-label={t('live.compareTimeA')}
                >
                  {timeLabels.map((lb, i) => <option key={lb} value={i}>{lb}</option>)}
                </select>
                <span className="opacity-50">→</span>
                <select
                  className="rounded border px-1 py-0.5"
                  value={compareB}
                  onChange={(e) => setCompareB(Number(e.target.value))}
                  aria-label={t('live.compareTimeB')}
                >
                  {timeLabels.map((lb, i) => <option key={lb} value={i}>{lb}</option>)}
                </select>
                <select
                  className="rounded border px-1 py-0.5"
                  value={compareOp}
                  onChange={(e) => setCompareOp(e.target.value as typeof compareOp)}
                  aria-label={t('live.compareOp')}
                >
                  <option value="difference">{t('live.opDifference')}</option>
                  <option value="relative_change">{t('live.opRelative')}</option>
                  <option value="ratio">{t('live.opRatio')}</option>
                </select>
                <button
                  type="button"
                  className="rounded bg-blue-600 px-2 py-0.5 text-white disabled:opacity-40"
                  disabled={compareBusy}
                  onClick={runCompare}
                >
                  {compareBusy ? t('live.comparing') : t('live.runCompare')}
                </button>
              </div>
              {compare && (
                <div className="mt-2" data-testid="compare-result">
                  <canvas
                    className="w-full rounded border"
                    role="img"
                    aria-label={t('live.compareCanvasAria')}
                    ref={(el) => {
                      // 差值画布：对称域 [−max, max]（difference）或数据域
                      if (!el) return;
                      import('@/lib/map-kit/raster-canvas').then(({ gridToRgba }) => {
                        const grid = compare.data[variable ?? Object.keys(compare.data)[0]];
                        if (!grid) return;
                        const flat = grid.flat();
                        const finite = flat.filter((v) => Number.isFinite(v));
                        const mag = Math.max(
                          Math.abs(Math.min(...(finite.length ? finite : [0]))),
                          Math.abs(Math.max(...(finite.length ? finite : [0]))),
                        );
                        const domain = compareOp === 'difference'
                          ? { min: -mag, max: mag }
                          : { min: Math.min(...(finite.length ? finite : [0])), max: Math.max(...(finite.length ? finite : [0])) };
                        const { pixels, width, height } = gridToRgba(grid, { domain, ramp });
                        // jsdom 降级纪律同主画布
                        const ctx = el.getContext('2d');
                        if (!ctx || typeof ctx.createImageData !== 'function'
                            || typeof ctx.putImageData !== 'function') return;
                        el.width = width;
                        el.height = height;
                        const image = ctx.createImageData(width, height);
                        image.data.set(pixels);
                        ctx.putImageData(image, 0, 0);
                      }).catch(() => undefined);
                    }}
                  />
                  <button
                    type="button"
                    className="mb-1 rounded bg-amber-600 px-2 py-0.5 text-xs text-white disabled:opacity-40"
                    disabled={freezeBusy}
                    onClick={async () => {
                      setFreezeBusy(true);
                      try {
                        const receipt = await freezeCubeComparison(
                          sessionId ?? '', refInput.trim(),
                          {
                            time_a: timeLabels[Math.min(compareA, timeLabels.length - 1)],
                            time_b: timeLabels[Math.min(compareB, timeLabels.length - 1)],
                            bbox: latestBBoxRef.current ?? compare.request.bbox,
                            variables: variable ? [variable] : undefined,
                            operation: compareOp,
                          },
                        );
                        addToast(t('live.freezeDone', {
                          layer: receipt.freeze.layer_id,
                        }), 'success');
                      } catch (err) {
                        const e = asCubeWindowError(err);
                        setError({ code: e.code, message: e.message });
                      } finally {
                        setFreezeBusy(false);
                      }
                    }}
                  >
                    {freezeBusy ? t('live.freezing') : t('live.freeze')}
                  </button>
                  <div className="mt-1 text-[11px] opacity-70">
                    {t('live.compareScaleNote')} · {t('live.compareStats', {
                      valid: Object.values(compare.variables)[0]?.valid_pixels ?? 0,
                      nan: Object.values(compare.variables)[0]?.nan_pixels ?? 0,
                      missing: Object.values(compare.variables)[0]?.missing_rate ?? 0,
                    })}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* 读数 → 全时相序列（recharts 折线；缺步 null 断线） */}
          {readout && (
            <button
              type="button"
              className="rounded border px-2 py-0.5 text-xs"
              onClick={loadSeries}
            >
              {t('live.loadSeries')}
            </button>
          )}
          {series && (
            <div data-testid="live-series" className="rounded border px-2 py-2">
              <div className="mb-1 text-[11px] opacity-70">
                {t('live.seriesTitle', {
                  row: series.cell.row, col: series.cell.col,
                  res: series.grid.resolution
                    ? `${series.grid.resolution.x}${series.grid.resolution.units}` : '—',
                })}
              </div>
              <SeriesChart series={series} variable={variable} />
            </div>
          )}

          {/* 视口跟随 + 上图 */}
          <div className="flex items-center gap-2 text-xs">
            <label className="flex items-center gap-1">
              <input
                type="checkbox"
                checked={followViewport}
                onChange={(e) => setFollowViewport(e.target.checked)}
              />
              <span>{t('live.followViewport')}</span>
            </label>
            <button
              type="button"
              className="ml-auto rounded bg-emerald-600 px-2 py-1 text-white disabled:opacity-40"
              disabled={!frame}
              onClick={mountToMap}
            >
              {t('live.mount')}
            </button>
          </div>

          {/* 诚实统计（请求/缓存/过期丢弃/缓存字节） */}
          {stats && (
            <div className="text-[11px] opacity-60" data-testid="live-stats">
              {t('live.stats', {
                requests: stats.requests,
                hits: stats.cacheHits,
                stale: stats.staleDrops,
                entries: stats.cachedEntries,
                kb: Math.round(stats.cachedBytes / 1024),
              })}
            </div>
          )}
        </>
      )}
    </div>
  );
}


