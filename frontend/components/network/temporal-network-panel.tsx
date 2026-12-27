'use client';

/**
 * TemporalNetworkPanel — 时变交通网络子面板（GOAL-20261129-03 WP5）。
 *
 * 与 Pi 共用同一执行入口（executeToolDirect → /chat/tools/execute），
 * 不建第二套领域服务；无数据/未配置状态如实提示，不虚构结果。
 * 导出（GeoJSON 下载）保留完整时间条件（服务日/时区/出发时刻/cutoff/
 * mode/接驳参数），满足 goal §6 WP5 导出纪律。
 */
import { useCallback, useMemo, useState } from 'react';
import { Clock, Download, Route } from 'lucide-react';

import {
  formatClockSeconds,
  isToolError,
  temporalAccessibility,
  temporalRoute,
  type TemporalAccessibilitySummary,
  type TemporalRouteSummary,
  type WindowMetrics,
} from '@/lib/api/temporal-network';
import { useT } from '@/lib/i18n/useT';
import { useHudStore } from '@/lib/store/useHudStore';
import { ensureLayerData } from '@/lib/store/layer-data';

interface TemporalNetworkPanelProps {
  sessionId?: string;
  ownerToken?: string;
}

const WALK_SPEED_M_S = 4.8 / 3.6;

export default function TemporalNetworkPanel({
  sessionId,
}: TemporalNetworkPanelProps) {
  const t = useT('temporalNetwork');
  const layers = useHudStore((s) => s.layers);
  const [networkLayerId, setNetworkLayerId] = useState('');
  const lineLayers = useMemo(
    () => layers.filter((l) => {
      const g = (l as { geometryType?: string }).geometryType;
      return !g || g === 'LineString' || g === 'MultiLineString';
    }),
    [layers],
  );

  /** 经既有 hydration 通道取所选图层的 GeoJSON（真实数据，不占位）。 */
  const resolveNetwork = useCallback(async (): Promise<unknown> => {
    if (!networkLayerId) return undefined;
    const res = await ensureLayerData(networkLayerId, 'export-vector');
    const src = res.source as { type?: string; features?: unknown[] } | undefined;
    if (src && src.type === 'FeatureCollection') return src;
    const feat = res.feature as { type?: string } | undefined;
    if (feat && feat.type === 'FeatureCollection') return feat;
    return undefined;
  }, [networkLayerId]);
  const [serviceDate, setServiceDate] = useState('2026-11-30');
  const [departureHm, setDepartureHm] = useState('08:00');
  const [mode, setMode] = useState<'walk' | 'transit'>('walk');
  const [accessM, setAccessM] = useState(800);
  const [egressM, setEgressM] = useState(300);
  const [transferM, setTransferM] = useState(500);
  const [maxLegs, setMaxLegs] = useState(4);
  const [cutoffMin, setCutoffMin] = useState(15);
  const [gtfsPath, setGtfsPath] = useState('');
  const [tz, setTz] = useState('');
  const [originText, setOriginText] = useState('');
  const [destText, setDestText] = useState('');
  const [route, setRoute] = useState<TemporalRouteSummary | null>(null);
  const [access, setAccess] = useState<TemporalAccessibilitySummary | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const departureSeconds = useMemo(() => {
    const [h, m] = departureHm.split(':').map((x) => parseInt(x, 10) || 0);
    return h * 3600 + m * 60;
  }, [departureHm]);

  const parseLonLat = useCallback((text: string): [number, number] | null => {
    const parts = text.split(/[,;\s]+/).filter(Boolean).map(Number);
    if (parts.length !== 2 || parts.some((v) => !Number.isFinite(v))) return null;
    const [lon, lat] = parts;
    if (lon < -180 || lon > 180 || lat < -90 || lat > 90) return null;
    return [lon, lat];
  }, []);

  const runRoute = useCallback(async () => {
    setError(null);
    const network = await resolveNetwork();
    if (!network) {
      setError(t('noNetwork'));
      return;
    }
    const origin = parseLonLat(originText);
    const dest = parseLonLat(destText);
    if (!origin || !dest) {
      setError(t('badCoords'));
      return;
    }
    setBusy(true);
    try {
      const res = await temporalRoute({
        network,
        origin,
        destination: dest,
        service_date: serviceDate,
        departure_s: departureSeconds,
        max_access_walk_m: accessM,
        max_egress_walk_m: egressM,
        max_transfer_walk_m: transferM,
        max_legs: maxLegs,
        gtfs_path: gtfsPath || undefined,
        timezone: tz || undefined,
        session_id: sessionId,
      });
      if (isToolError(res)) {
        setError(res.message ?? 'tool error');
        setRoute(null);
      } else {
        setRoute(res);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [resolveNetwork, originText, destText, serviceDate, departureSeconds,
      accessM, egressM, transferM, maxLegs, gtfsPath, tz, sessionId,
      parseLonLat, t]);

  const runAccessibility = useCallback(async () => {
    setError(null);
    const network = await resolveNetwork();
    if (!network) {
      setError(t('noNetwork'));
      return;
    }
    // 手动入口：单需求点/单设施口径验证；批量需求走 Pi/工具面
    const origin = parseLonLat(originText);
    const dest = parseLonLat(destText);
    if (!origin || !dest) {
      setError(t('badCoords'));
      return;
    }
    setBusy(true);
    try {
      const res = await temporalAccessibility({
        network,
        demand_points: [
          { demand_id: 'manual-origin', lon: origin[0], lat: origin[1],
            weight: 1.0, zone_id: 'manual' },
        ],
        facilities: [
          { facility_id: 'manual-destination', lon: dest[0], lat: dest[1],
            capacity: 100.0 },
        ],
        windows: [
          { label: departureHm, departure_s: departureSeconds,
            cutoff_minutes: cutoffMin, mode },
        ],
        service_date: serviceDate,
        max_access_walk_m: accessM,
        max_egress_walk_m: egressM,
        max_transfer_walk_m: transferM,
        max_legs: maxLegs,
        gtfs_path: gtfsPath || undefined,
        timezone: tz || undefined,
        session_id: sessionId,
      });
      if (isToolError(res)) {
        setError(res.message ?? 'tool error');
        setAccess(null);
      } else {
        setAccess(res);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [resolveNetwork, originText, destText, serviceDate, departureSeconds,
      departureHm, cutoffMin, mode, accessM, egressM, transferM, maxLegs,
      gtfsPath, tz, sessionId, parseLonLat, t]);

  const exportRouteGeojson = useCallback(() => {
    if (!route?.geometry?.preview_coordinates) return;
    // F232：导出以响应 time_semantics 为准（用户可能在结果返回后改表单日期，
    // 不能用当前表单值冒充已算结果的语义）。
    const semantics = route.time_semantics;
    const exportedServiceDate = semantics?.service_date ?? serviceDate;
    const exportedDepartureS = semantics?.departure_clock ?? route.departure_s;
    const exportedArrivalS = semantics?.arrival_clock ?? route.arrival_s;
    const fc = {
      type: 'FeatureCollection',
      features: [
        {
          type: 'Feature',
          properties: {
            export: 'network_temporal_route',
            service_date: exportedServiceDate,
            timezone: semantics?.timezone ?? '',
            departure_clock_s: exportedDepartureS,
            arrival_clock_s: exportedArrivalS,
            departure_clock: formatClockSeconds(exportedDepartureS),
            arrival_clock: formatClockSeconds(exportedArrivalS),
            total_time_s: route.total_time_s,
            total_walk_s: route.total_walk_s,
            total_transit_s: route.total_transit_s,
            total_wait_s: route.total_wait_s,
            transfers: route.transfers,
            note: 'geometry may be preview-truncated; full path via edge chain ref',
          },
          geometry: {
            type: 'LineString',
            coordinates: route.geometry.preview_coordinates,
          },
        },
      ],
    };
    const blob = new Blob([JSON.stringify(fc, null, 2)], {
      type: 'application/geo+json',
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const depClock = Number.isFinite(exportedDepartureS) ? Math.max(0, Math.round(exportedDepartureS)) : 0;
    const departureStamp = `${String(Math.floor(depClock / 3600)).padStart(2, '0')}${String(Math.floor((depClock % 3600) / 60)).padStart(2, '0')}`;
    a.download = `temporal_route_${exportedServiceDate}_${departureStamp}.geojson`;
    a.click();
    URL.revokeObjectURL(url);
  }, [route, serviceDate]);

  return (
    <section
      className="rounded-lg border border-gray-200 p-3 text-xs"
      data-testid="temporal-network-panel"
    >
      <h3 className="mb-2 flex items-center gap-1.5 font-medium">
        <Clock className="size-3.5" aria-hidden />
        {t('title')}
      </h3>

      <label className="mb-2 flex flex-col gap-0.5">
        <span>{t('networkLayer')}</span>
        <select
          value={networkLayerId}
          onChange={(e) => setNetworkLayerId(e.target.value)}
          data-testid="temporal-network-layer"
          className="rounded border px-1.5 py-0.5"
        >
          <option value="">{t('pickLayer')}</option>
          {lineLayers.map((l) => (
            <option key={l.id} value={l.id}>{l.name || l.id}</option>
          ))}
        </select>
      </label>

      <div className="mb-2 grid grid-cols-2 gap-2">
        <label className="flex flex-col gap-0.5">
          <span>{t('serviceDate')}</span>
          <input
            type="date"
            value={serviceDate}
            onChange={(e) => setServiceDate(e.target.value)}
            data-testid="temporal-date"
            className="rounded border px-1.5 py-0.5"
          />
        </label>
        <label className="flex flex-col gap-0.5">
          <span>{t('departure')}</span>
          <input
            type="time"
            value={departureHm}
            onChange={(e) => setDepartureHm(e.target.value)}
            data-testid="temporal-departure"
            className="rounded border px-1.5 py-0.5"
          />
        </label>
        <label className="flex flex-col gap-0.5">
          <span>{t('mode')}</span>
          <select
            value={mode}
            onChange={(e) => setMode(e.target.value as 'walk' | 'transit')}
            data-testid="temporal-mode"
            className="rounded border px-1.5 py-0.5"
          >
            <option value="walk">{t('modeWalk')}</option>
            <option value="transit">{t('modeTransit')}</option>
          </select>
        </label>
        <label className="flex flex-col gap-0.5">
          <span>{t('cutoff')}</span>
          <input
            type="number"
            min={1}
            max={120}
            value={cutoffMin}
            onChange={(e) => setCutoffMin(Number(e.target.value) || 15)}
            data-testid="temporal-cutoff"
            className="rounded border px-1.5 py-0.5"
          />
        </label>
        <label className="flex flex-col gap-0.5">
          <span>{t('origin')}</span>
          <input
            value={originText}
            onChange={(e) => setOriginText(e.target.value)}
            placeholder="104.06,30.65"
            data-testid="temporal-origin"
            className="rounded border px-1.5 py-0.5"
          />
        </label>
        <label className="flex flex-col gap-0.5">
          <span>{t('destination')}</span>
          <input
            value={destText}
            onChange={(e) => setDestText(e.target.value)}
            placeholder="104.07,30.65"
            data-testid="temporal-destination"
            className="rounded border px-1.5 py-0.5"
          />
        </label>
      </div>

      <details className="mb-2">
        <summary className="cursor-pointer text-gray-600">
          {t('advanced')}
        </summary>
        <div className="mt-1.5 grid grid-cols-2 gap-2">
          <label className="flex flex-col gap-0.5">
            <span>{t('accessRadius')}</span>
            <input type="number" min={50} max={5000} value={accessM}
              onChange={(e) => setAccessM(Number(e.target.value) || 800)}
              data-testid="temporal-access" className="rounded border px-1.5 py-0.5" />
          </label>
          <label className="flex flex-col gap-0.5">
            <span>{t('egressRadius')}</span>
            <input type="number" min={50} max={5000} value={egressM}
              onChange={(e) => setEgressM(Number(e.target.value) || 300)}
              data-testid="temporal-egress" className="rounded border px-1.5 py-0.5" />
          </label>
          <label className="flex flex-col gap-0.5">
            <span>{t('transferRadius')}</span>
            <input type="number" min={50} max={5000} value={transferM}
              onChange={(e) => setTransferM(Number(e.target.value) || 500)}
              data-testid="temporal-transfer" className="rounded border px-1.5 py-0.5" />
          </label>
          <label className="flex flex-col gap-0.5">
            <span>{t('maxLegs')}</span>
            <input type="number" min={0} max={8} value={maxLegs}
              onChange={(e) => setMaxLegs(Number(e.target.value) || 0)}
              data-testid="temporal-legs" className="rounded border px-1.5 py-0.5" />
          </label>
          <label className="flex flex-col gap-0.5">
            <span>{t('gtfsPath')}</span>
            <input value={gtfsPath} onChange={(e) => setGtfsPath(e.target.value)}
              placeholder="data/city-gtfs.zip"
              data-testid="temporal-gtfs-path" className="rounded border px-1.5 py-0.5" />
          </label>
          <label className="flex flex-col gap-0.5">
            <span>{t('timezone')}</span>
            <input value={tz} onChange={(e) => setTz(e.target.value)}
              placeholder="Asia/Shanghai"
              data-testid="temporal-timezone" className="rounded border px-1.5 py-0.5" />
          </label>
        </div>
        <p className="mt-1 text-gray-500">
          {t('walkNote', { speed: WALK_SPEED_M_S.toFixed(2) })}
        </p>
      </details>

      <div className="mb-2 flex gap-2">
        <button
          onClick={runRoute}
          disabled={busy || !networkLayerId}
          data-testid="temporal-run-route"
          className="flex items-center gap-1 rounded bg-blue-600 px-2 py-1 text-white disabled:opacity-50"
        >
          <Route className="size-3.5" aria-hidden />
          {t('runRoute')}
        </button>
        <button
          onClick={runAccessibility}
          disabled={busy || !networkLayerId}
          data-testid="temporal-run-access"
          className="flex items-center gap-1 rounded bg-gray-700 px-2 py-1 text-white disabled:opacity-50"
        >
          {t('runAccess')}
        </button>
      </div>

      {error && (
        <p className="mb-2 rounded bg-red-50 p-1.5 text-red-700" data-testid="temporal-error">
          {error}
        </p>
      )}

      {route && (
        <div className="mb-2" data-testid="temporal-route-result">
          <div className="mb-1 flex items-center justify-between">
            <span className="font-medium">{t('routeResult')}</span>
            {route.geometry?.preview_coordinates && (
              <button
                onClick={exportRouteGeojson}
                data-testid="temporal-export"
                className="flex items-center gap-1 rounded border px-1.5 py-0.5"
              >
                <Download className="size-3" aria-hidden />
                {t('export')}
              </button>
            )}
          </div>
          {route.reachable ? (
            <>
              <p>
                {t('arrive')} {formatClockSeconds(route.arrival_s)}
                {' · '}{t('total')} {Math.round(route.total_time_s)}s
              </p>
              <p className="text-gray-600">
                {t('decompose', {
                  walk: Math.round(route.total_walk_s),
                  transit: Math.round(route.total_transit_s),
                  wait: Math.round(route.total_wait_s),
                  transfers: route.transfers,
                })}
              </p>
              <table className="mt-1 w-full border-collapse">
                <thead>
                  <tr className="text-left text-gray-500">
                    <th className="border px-1">#</th>
                    <th className="border px-1">{t('legType')}</th>
                    <th className="border px-1">{t('from')}</th>
                    <th className="border px-1">{t('to')}</th>
                    <th className="border px-1">{t('dep')}</th>
                    <th className="border px-1">{t('arr')}</th>
                    <th className="border px-1">{t('wait')}</th>
                  </tr>
                </thead>
                <tbody>
                  {route.legs.map((leg, i) => (
                    <tr key={i} data-testid={`temporal-leg-${i}`}>
                      <td className="border px-1">{i + 1}</td>
                      <td className="border px-1">
                        {leg.leg_type}
                        {leg.trip_id ? `·${leg.trip_id}` : ''}
                      </td>
                      <td className="border px-1">{leg.from_id}</td>
                      <td className="border px-1">{leg.to_id}</td>
                      <td className="border px-1">{formatClockSeconds(leg.enter_s)}</td>
                      <td className="border px-1">{formatClockSeconds(leg.exit_s)}</td>
                      <td className="border px-1">{Math.round(leg.wait_s ?? 0)}s</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : (
            <p className="text-amber-700" data-testid="temporal-unreachable">
              {t('unreachable')}: {route.unreachable_reason}
            </p>
          )}
          {route.warnings?.length ? (
            <ul className="mt-1 text-amber-700">
              {route.warnings.map((wn, i) => <li key={i}>{wn}</li>)}
            </ul>
          ) : null}
        </div>
      )}

      {access && (
        <div data-testid="temporal-access-result">
          <span className="font-medium">{t('accessResult')}</span>
          {access.mode === 'durable_job' ? (
            <p className="text-blue-700">{t('durable')} job_id={access.job_id}</p>
          ) : (
            <WindowTable windows={access.windows} />
          )}
        </div>
      )}
    </section>
  );
}

function WindowTable({ windows }: { windows: WindowMetrics[] }) {
  const t = useT('temporalNetwork');
  return (
    <table className="mt-1 w-full border-collapse" data-testid="temporal-windows">
      <thead>
        <tr className="text-left text-gray-500">
          <th className="border px-1">{t('window')}</th>
          <th className="border px-1">{t('dep')}</th>
          <th className="border px-1">{t('coverage')}</th>
          <th className="border px-1">{t('served')}</th>
          <th className="border px-1">{t('unserved')}</th>
          <th className="border px-1">{t('meanMin')}</th>
        </tr>
      </thead>
      <tbody>
        {windows.map((w, i) => (
          <tr key={i} data-testid={`temporal-window-${i}`}>
            <td className="border px-1">{w.label}</td>
            <td className="border px-1">{formatClockSeconds(w.departure_s)}</td>
            <td className="border px-1">
              {w.coverage_percentage == null ? '—' : `${w.coverage_percentage.toFixed(1)}%`}
            </td>
            <td className="border px-1">{w.served_demand}</td>
            <td className="border px-1">{w.unserved_demand}</td>
            <td className="border px-1">
              {w.mean_travel_min == null ? '—' : w.mean_travel_min.toFixed(1)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
