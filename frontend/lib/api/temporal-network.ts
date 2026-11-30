/**
 * 时变网络 API 客户端（GOAL-20261129-03 WP5）。
 *
 * 与 Pi 共用同一执行入口（executeToolDirect → /chat/tools/execute）——
 * UI 与 Agent 的领域服务/校验/CAS 同源（goal §3 双入口纪律）。
 * 类型与后端 bounded_summary 契约逐字段对应
 * （app/services/network/temporal/contracts.py）。
 */
import { executeToolDirect } from './chat';

export interface TemporalLeg {
  leg_type: 'road' | 'walk' | 'transit';
  from_id: string;
  to_id: string;
  enter_s: number;
  exit_s: number;
  travel_time_s: number;
  wait_s?: number;
  trip_id?: string | null;
  route_id?: string | null;
}

export interface TemporalRouteSummary {
  origin_id: string;
  destination_id: string;
  departure_s: number;
  arrival_s: number | null;
  reachable: boolean;
  unreachable_reason?: string | null;
  leg_count?: number;
  legs: TemporalLeg[];
  total_time_s: number;
  total_walk_s: number;
  total_transit_s: number;
  total_road_s: number;
  total_wait_s: number;
  transfers: number;
  geometry_vertices_total?: number;
  geometry?: {
    present: boolean;
    type?: string;
    coordinate_count?: number;
    preview_coordinates?: number[][];
    preview_truncated?: boolean;
  };
  time_semantics?: {
    timezone: string;
    service_date: string;
    departure_clock: number;
    arrival_clock: number | null;
  };
  warnings?: string[];
  type?: 'error';
  message?: string;
}

export interface WindowMetrics {
  label: string;
  departure_s: number;
  cutoff_minutes: number;
  mode: string;
  total_demand: number;
  served_demand: number;
  unserved_demand: number;
  coverage_percentage: number | null;
  served_demand_count: number;
  mean_travel_min: number | null;
  median_travel_min: number | null;
  travel_sample_count: number;
  mean_opportunity: number;
  facility_pressure: Array<{
    facility_id: string;
    assigned_demand_weight: number;
    capacity_at_window: number;
    pressure_ratio: number | null;
    open: boolean;
  }>;
  zone_metrics: Array<{
    zone_id: string;
    demand_weight: number;
    served_weight: number;
    demand_count: number;
    served_count: number;
    coverage_percentage: number | null;
  }>;
}

export interface TemporalAccessibilitySummary {
  analysis_id: string;
  service_date: string;
  timezone: string;
  mode?: 'inline' | 'durable_job';
  job_id?: string;
  windows: WindowMetrics[];
  per_demand?: Array<Record<string, unknown>>;
  per_demand_row_count?: number;
  demand_count?: number;
  facility_count?: number;
  reachable_pair_count?: number;
  unreachable_pair_count?: number;
  metric_definitions?: Record<string, string>;
  warnings?: string[];
  note?: string;
  cache_semantics?: string;
  type?: 'error';
  message?: string;
}

export interface TemporalInspectSummary {
  success?: boolean;
  summary?: {
    walk_graph?: { node_count: number; edge_count: number };
    timetable?: {
      timezone: string;
      stop_count: number;
      route_count: number;
      trip_count: number;
      connection_count: number;
      service_calendar_rows: number;
      calendar_date_rows: number;
      cross_midnight_stop_times: number;
      wheelchair_unknown_stops: number;
      warnings: string[];
    } | null;
  };
  notes?: string[];
  type?: 'error';
  message?: string;
}

export interface TemporalRouteParams {
  network: unknown;
  origin: [number, number];
  destination: [number, number];
  service_date: string;
  departure_s: number;
  gtfs_path?: string;
  timezone?: string;
  max_access_walk_m?: number;
  max_egress_walk_m?: number;
  max_transfer_walk_m?: number;
  max_legs?: number;
  session_id?: string;
}

/** 时变最早到达路径（UI 与 Pi 同一工具入口）。 */
export function temporalRoute(
  params: TemporalRouteParams,
): Promise<TemporalRouteSummary> {
  return executeToolDirect('network_temporal_route', {
    ...params,
  }) as unknown as Promise<TemporalRouteSummary>;
}

export interface TemporalAccessibilityParams {
  network: unknown;
  demand_points: Array<Record<string, unknown>>;
  facilities: Array<Record<string, unknown>>;
  windows: Array<{
    label: string;
    departure_s: number;
    cutoff_minutes: number;
    mode: 'walk' | 'transit';
  }>;
  service_date: string;
  gtfs_path?: string;
  timezone?: string;
  max_access_walk_m?: number;
  max_egress_walk_m?: number;
  max_transfer_walk_m?: number;
  max_legs?: number;
  session_id?: string;
}

/** 多窗口可达性/供需（小输入内联；大输入返回 durable job 引用）。 */
export function temporalAccessibility(
  params: TemporalAccessibilityParams,
): Promise<TemporalAccessibilitySummary> {
  return executeToolDirect('network_temporal_accessibility', {
    ...params,
  }) as unknown as Promise<TemporalAccessibilitySummary>;
}

/** 时变网络体检（资格预览，不产生分析结果）。 */
export function inspectTemporalNetwork(params: {
  network: unknown;
  gtfs_path?: string;
  timezone?: string;
  session_id?: string;
}): Promise<TemporalInspectSummary> {
  return executeToolDirect('network_temporal_inspect', {
    ...params,
  }) as unknown as Promise<TemporalInspectSummary>;
}

/** 错判工具错误（typed error 信封）的统一判断。 */
export function isToolError<T extends { type?: string; message?: string }>(
  result: T,
): boolean {
  return result?.type === 'error';
}

/** 把钟面秒格式化为 HH:MM:SS（>=24h 保留跨午夜形式）。 */
export function formatClockSeconds(totalSeconds: number | null | undefined): string {
  if (totalSeconds == null || !Number.isFinite(totalSeconds)) return '—';
  const s = Math.max(0, Math.round(totalSeconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
}
