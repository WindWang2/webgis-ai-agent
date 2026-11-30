/**
 * 时变网络客户端单测（GOAL-20261129-03 WP5）。
 * mock transport（同 chat.test.ts 纪律）——验证工具名/参数透传与错误信封。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const executeToolDirect = vi.fn();
vi.mock('./chat', () => ({ executeToolDirect: (...a: unknown[]) => executeToolDirect(...a) }));

import {
  formatClockSeconds,
  inspectTemporalNetwork,
  isToolError,
  temporalAccessibility,
  temporalRoute,
} from './temporal-network';

beforeEach(() => {
  executeToolDirect.mockReset();
});

describe('temporalRoute', () => {
  it('calls network_temporal_route with passthrough args', async () => {
    executeToolDirect.mockResolvedValue({ reachable: true, legs: [] });
    const params = {
      network: { type: 'FeatureCollection', features: [] },
      origin: [104.06, 30.65] as [number, number],
      destination: [104.07, 30.65] as [number, number],
      service_date: '2026-11-30',
      departure_s: 28800,
    };
    const res = await temporalRoute(params);
    expect(res.reachable).toBe(true);
    expect(executeToolDirect).toHaveBeenCalledWith(
      'network_temporal_route',
      params,
    );
  });
});

describe('temporalAccessibility', () => {
  it('calls network_temporal_accessibility', async () => {
    executeToolDirect.mockResolvedValue({ windows: [], mode: 'inline' });
    const res = await temporalAccessibility({
      network: { type: 'FeatureCollection', features: [] },
      demand_points: [{ demand_id: 'D1', lon: 104, lat: 30 }],
      facilities: [{ facility_id: 'F1', lon: 104.01, lat: 30 }],
      windows: [{ label: 'am', departure_s: 28800, cutoff_minutes: 15, mode: 'walk' }],
      service_date: '2026-11-30',
    });
    expect(res.mode).toBe('inline');
    expect(executeToolDirect.mock.calls[0][0]).toBe('network_temporal_accessibility');
  });
});

describe('inspectTemporalNetwork', () => {
  it('calls network_temporal_inspect', async () => {
    executeToolDirect.mockResolvedValue({ success: true, summary: {} });
    await inspectTemporalNetwork({ network: {} });
    expect(executeToolDirect.mock.calls[0][0]).toBe('network_temporal_inspect');
  });
});

describe('isToolError', () => {
  it('detects typed error envelope', () => {
    expect(isToolError({ type: 'error', message: 'x' })).toBe(true);
    expect(isToolError({ type: undefined, message: undefined })).toBe(false);
  });
});

describe('formatClockSeconds', () => {
  it('formats clock seconds incl. cross-midnight', () => {
    expect(formatClockSeconds(0)).toBe('00:00:00');
    expect(formatClockSeconds(28800)).toBe('08:00:00');
    expect(formatClockSeconds(92590)).toBe('25:43:10');
    expect(formatClockSeconds(null)).toBe('—');
  });
});
