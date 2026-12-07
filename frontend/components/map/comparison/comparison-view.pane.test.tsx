/**
 * ComparisonView · 窗格 pane 化测试（GOAL-20261201-06 WP03/WP05）。
 *
 * House style 同 comparison-view.test.tsx：手写 react-map-gl mock + 真实
 * useHudStore + 真实 session-cursor（MapSpecRuntime 真跑）。
 *
 * 锁定：
 * - 时间过滤 parity：副图必须带上主图同款有效帧过滤（缺陷回归：此前副图
 *   显示全时段数据）；
 * - 独立时相：右窗格绑定帧 → 只该窗格带该帧过滤；帧不存在 → 不挂业务层
 *   并给出 typed unavailable；
 * - 相机同步按维度：bearing/pitch 可独立关闭。
 */
/* eslint-disable @typescript-eslint/no-require-imports -- vi.mock 工厂内 require（vitest hoist 模式） */
import { render, screen, act, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { ComparisonView } from './comparison-view';
import { useHudStore } from '@/lib/store/useHudStore';
import {
  makeMockMaplibreMap,
  type MockLayerDef,
  type MockMaplibreMapShape,
} from '../../../test/__mocks__/maplibre-map';
import { commitMapSpecDocument, setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import type { MapRef } from 'react-map-gl/maplibre';

/** MapMock 透传的 props 面：测试只消费 onLoad/onMove 两个入口。 */
type MapMockProps = Record<string, unknown> & {
  onLoad?: () => void;
  onMove?: (e: { viewState: Record<string, unknown> }) => void;
};

const rmg = vi.hoisted(() => {
  return {
    lastProps: null as MapMockProps | null,
    map: null as MockMaplibreMapShape | null,
  };
});

vi.mock('react-map-gl/maplibre', () => {
  const React = require('react');
  const MapMock = React.forwardRef(function MapMock(props: MapMockProps, ref: React.Ref<{ getMap: () => typeof rmg.map }>) {
    React.useImperativeHandle(ref, () => ({ getMap: () => rmg.map }), []);
    rmg.lastProps = props;
    return React.createElement('div', { 'data-testid': 'comparison-map-mock' });
  });
  return { default: MapMock };
});

const STUB_STYLE = { version: 8 as const, sources: {}, layers: [] };
const EMPTY_COMPARISON = {
  active: false,
  kind: 'swipe' as const,
  primaryLayerId: null,
  secondaryLayerId: null,
  syncPan: true,
  syncZoom: true,
  position: 0.5,
};

const FRAME_2020 = { id: 'f-2020', label: '2020', start: '2020-01-01T00:00:00Z', end: '2021-01-01T00:00:00Z' };
const FRAME_2025 = { id: 'f-2025', label: '2025', start: '2025-01-01T00:00:00Z', end: '2026-01-01T00:00:00Z' };

function temporalSpec(cursor: string, extra: Record<string, unknown> = {}) {
  return {
    version: '1.0',
    sources: {
      A: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } },
      B: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } },
    },
    layers: [
      { id: 'A__fill', source: 'A', type: 'fill' },
      { id: 'B__pts', source: 'B', type: 'circle' },
    ],
    temporal: {
      enabled: true,
      layers: [{ layer_id: 'B__pts', source_ref: 'ref:schools' }],
      time_field: 'year',
      time_semantics: 'event',
      time_representation: 'year_int',
      granularity: 'year',
      extent: ['2020-01-01T00:00:00Z', '2026-01-01T00:00:00Z'],
      frames: [FRAME_2020, FRAME_2025],
      cursor_frame: cursor,
      source_ref: 'ref:schools',
      ...extra,
    },
  };
}

function harness(overrides: { primary?: MockMaplibreMapShape; secondary?: MockMaplibreMapShape } = {}) {
  const primary = overrides.primary ?? makeMockMaplibreMap();
  const secondary = overrides.secondary ?? makeMockMaplibreMap();
  rmg.map = secondary;
  const primaryRef = { current: { getMap: () => primary } as unknown as MapRef };
  return { primary, secondary, primaryRef };
}

/** 副图上某层「当前生效」的 filter（setFilter 快路径与 addLayer 定义两处取最后写入者）。 */
function appliedFilter(map: MockMaplibreMapShape, layerId: string): unknown {
  const fromLayer = map._layers.find((l) => l.id === layerId)?.filter;
  const setCalls = map._calls.setFilter.filter((c) => c.layerId === layerId);
  return setCalls.length > 0 ? setCalls[setCalls.length - 1].filter : fromLayer;
}

async function settleSecondary() {
  await act(async () => {
    rmg.lastProps?.onLoad?.();
  });
  await waitFor(() => {
    expect(rmg.lastProps).not.toBeNull();
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  useHudStore.setState({ comparison: { ...EMPTY_COMPARISON }, mapLoaded: true });
  setMapSpecSessionCursor(undefined);
});

describe('ComparisonView · 时间过滤 parity（WP05）', () => {
  it('副图带上 committed temporal 的当前帧窗口（此前副图显示全时段数据）', async () => {
    commitMapSpecDocument(temporalSpec('f-2025'));
    const secondary = makeMockMaplibreMap();
    const { primaryRef } = harness({ secondary });
    useHudStore.getState().enterComparison({ primaryLayerId: 'A', secondaryLayerId: 'B' });
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} />);
    await settleSecondary();
    await waitFor(() => {
      expect(secondary._calls.addLayer.some((c) => c.def.id === 'B__pts')).toBe(true);
    });
    expect(appliedFilter(secondary, 'B__pts')).toEqual([
      'all', ['>=', ['get', 'year'], 2025], ['<', ['get', 'year'], 2026],
    ]);
  });

  it('右窗格独立绑定 2020 帧 → 副图带 2020 窗口；主图不被触碰（零 jumpTo 以外的写入）', async () => {
    commitMapSpecDocument(temporalSpec('f-2025'));
    const secondary = makeMockMaplibreMap();
    const primary = makeMockMaplibreMap();
    const { primaryRef } = harness({ primary, secondary });
    useHudStore.getState().enterComparison({ primaryLayerId: 'A', secondaryLayerId: 'B' });
    useHudStore.getState().bindComparisonPane('right', {
      schema_version: 'map_comparison.pane_binding.v1',
      view_id: 'pv-00000001',
      role: 'comparee',
      source: { kind: 'current' },
      time: { mode: 'independent', frame_id: 'f-2020' },
    });
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} />);
    await settleSecondary();
    await waitFor(() => {
      expect(appliedFilter(secondary, 'B__pts')).toEqual([
        'all', ['>=', ['get', 'year'], 2020], ['<', ['get', 'year'], 2021],
      ]);
    });
    // 独立时相是审阅用显示覆写：绝不写回 committed MapSpec / 图层过滤。
    expect(primary._calls.setFilter).toHaveLength(0);
    expect((useHudStore.getState() as any).layers ?? []).toHaveLength(0);
  });

  it('独立时相指向不存在的帧 → 不挂业务层并给出 typed unavailable（不以最近帧冒充）', async () => {
    commitMapSpecDocument(temporalSpec('f-2025'));
    const secondary = makeMockMaplibreMap();
    const { primaryRef } = harness({ secondary });
    useHudStore.getState().enterComparison({ primaryLayerId: 'A', secondaryLayerId: 'B' });
    useHudStore.getState().bindComparisonPane('right', {
      schema_version: 'map_comparison.pane_binding.v1',
      view_id: 'pv-00000002',
      role: 'comparee',
      source: { kind: 'current' },
      time: { mode: 'independent', frame_id: 'f-1999' },
    });
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} />);
    await settleSecondary();
    await waitFor(() => {
      expect(screen.getByTestId('comparison-pane-status-right').getAttribute('data-status')).toBe('unavailable');
    });
    expect(screen.getByTestId('comparison-pane-status-right').getAttribute('data-code')).toBe('frame_unavailable');
    expect(secondary._calls.addLayer.some((c) => c.def.id === 'B__pts')).toBe(false);
  });
});

describe('ComparisonView · 同步维度（WP03）', () => {
  it('syncBearing=false：副图 move 只把 center/zoom 写给主图，bearing 不随动', () => {
    const primary = makeMockMaplibreMap({ center: [116.4, 39.9], zoom: 4, bearing: 0 });
    const secondary = makeMockMaplibreMap({ center: [121.47, 31.23], zoom: 10, bearing: 45 });
    const { primaryRef } = harness({ primary, secondary });
    useHudStore.getState().enterComparison({ primaryLayerId: 'A', secondaryLayerId: 'B', syncBearing: false });
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} />);
    act(() => {
      rmg.lastProps?.onMove?.({
        viewState: { longitude: 121.47, latitude: 31.23, zoom: 10, bearing: 45, pitch: 0 },
      });
    });
    expect(primary.jumpTo).toHaveBeenCalledWith({ center: [121.47, 31.23], zoom: 10 });
  });

  it('syncPan=false + syncPitch=true（独立维度）：主图 pitch 变化仍同步给副图，center 不随动', () => {
    const primary = makeMockMaplibreMap({ center: [116.4, 39.9], zoom: 8, pitch: 30 });
    const secondary = makeMockMaplibreMap({ center: [121.47, 31.23], zoom: 8, pitch: 0 });
    const { primaryRef } = harness({ primary, secondary });
    useHudStore.getState().enterComparison({
      primaryLayerId: 'A', secondaryLayerId: 'B', syncPan: false, syncPitch: true, syncZoom: true,
    });
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} />);
    act(() => {
      primary._fire('move');
    });
    expect(secondary.jumpTo).toHaveBeenCalledWith({ pitch: 30 });
  });
});
