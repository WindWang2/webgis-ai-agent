/**
 * ComparisonView · 分离宿主下的图例（Open-5 QA r2 回归）。
 *
 * 左窗格绑定历史来源（checkpoint）时 map-panel 卸载主图，它的图例 / 制图 chrome
 * 被对比覆盖层整体盖住 —— 卷帘两侧只剩色块、没有色带与分级刻度。覆盖层须自己
 * 补渲染两侧图层族的图例（左下 = 左窗格族，右下 = 右窗格族）；左窗格为主图
 * （current）时不重复渲染。
 *
 * House style 同 comparison-view.candidate.test.tsx：手写 react-map-gl mock + 真实
 * useHudStore + 真实 session-cursor。
 */
/* eslint-disable @typescript-eslint/no-require-imports -- vi.mock 工厂内 require（vitest hoist 模式） */
import { render, screen, within } from '@testing-library/react';
import type { MutableRefObject } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ComparisonView } from './comparison-view';
import { useHudStore } from '@/lib/store/useHudStore';
import { makeMockMaplibreMap, type MockMaplibreMapShape } from '../../../test/__mocks__/maplibre-map';
import { commitMapSpecDocument, setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import type { MapRef } from 'react-map-gl/maplibre';
import type { ExternalPaneState } from '@/lib/map-comparison/external-pane-source';
import type { Layer } from '@/lib/types/layer';

type MapMockProps = Record<string, unknown> & { id?: string };

const rmg = vi.hoisted(() => ({ map: null as MockMaplibreMapShape | null }));
const ext = vi.hoisted(() => ({ state: { status: 'idle' } as ExternalPaneState }));

vi.mock('react-map-gl/maplibre', () => {
  const React = require('react');
  const MapMock = React.forwardRef(function MapMock(props: MapMockProps, ref: React.Ref<{ getMap: () => typeof rmg.map }>) {
    React.useImperativeHandle(ref, () => ({ getMap: () => rmg.map }), []);
    return React.createElement('div', { 'data-testid': 'comparison-map-mock' });
  });
  return { default: MapMock };
});

vi.mock('@/lib/map-comparison/external-pane-source', () => ({
  ensureExternalPane: vi.fn(),
  getExternalPane: () => ext.state,
  resetExternalPaneCache: vi.fn(),
  subscribeExternalPanes: () => () => {},
}));

const STUB_STYLE = { version: 8 as const, sources: {}, layers: [] };

function layer(id: string, name: string): Layer {
  return {
    id, name, type: 'fill', visible: true,
    legend_spec: {
      type: 'graduated', field: 'value', breaks: [0, 4, 13, 30, 61, 98], palette: 'Viridis',
      palette_colors: ['#440154', '#3b528b', '#21918c', '#5ec962', '#fde725'],
      labels: ['0–4', '4–13', '13–30', '30–61', '61–98'], title: name,
    },
  } as unknown as Layer;
}

function scene(leftSource: { kind: string; map_revision?: number }) {
  useHudStore.getState().applyComparisonScene({
    kind: 'swipe',
    primaryLayerId: 'wb-2000',
    secondaryLayerId: 'wb-2021',
    panes: {
      left: {
        schema_version: 'map_comparison.pane_binding.v1', view_id: 'pv-0000000a', role: 'baseline',
        source: leftSource as never, time: { mode: 'linked' },
      },
      right: {
        schema_version: 'map_comparison.pane_binding.v1', view_id: 'pv-0000000b', role: 'comparee',
        source: { kind: 'current' }, time: { mode: 'linked' },
      },
    },
    sync: { pan: true, zoom: true, bearing: true, pitch: true, time: false },
  }, 'agent');
}

beforeEach(() => {
  vi.clearAllMocks();
  ext.state = { status: 'idle' } as ExternalPaneState;
  rmg.map = makeMockMaplibreMap();
  useHudStore.setState({
    comparison: undefined,
    mapLoaded: true,
    layers: [layer('wb-2000', '2000 可再生能源消费占比'), layer('wb-2021', '2021 可再生能源消费占比')],
  });
  setMapSpecSessionCursor('sess-wb', 2, 'token');
  commitMapSpecDocument({
    version: '1.0',
    sources: {
      'wb-2000': { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } },
      'wb-2021': { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } },
    },
    layers: [
      { id: 'wb-2000', source: 'wb-2000', type: 'fill' },
      { id: 'wb-2021', source: 'wb-2021', type: 'fill' },
    ],
  });
});

describe('ComparisonView · 分离宿主下的图例', () => {
  it('左窗格为历史快照：两侧图层族的图例都由覆盖层渲染（各带年份名与分级刻度）', () => {
    scene({ kind: 'checkpoint', map_revision: 1 });
    const primaryRef = { current: null } as unknown as MutableRefObject<MapRef | null>;
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-wb" />);

    const left = screen.getByTestId('comparison-legend-left');
    const right = screen.getByTestId('comparison-legend-right');
    expect(within(left).getByText('2000 可再生能源消费占比')).toBeInTheDocument();
    expect(within(right).getByText('2021 可再生能源消费占比')).toBeInTheDocument();
    // 同一分级刻度（两侧共用断点）在两张图例卡里都可见：首末刻度 + 各分级区间
    for (const legend of [left, right]) {
      expect(within(legend).getByText('0')).toBeInTheDocument();
      expect(within(legend).getByText('98')).toBeInTheDocument();
      expect(within(legend).getByLabelText('0 — 4')).toBeInTheDocument();
      expect(within(legend).getByLabelText('61 — 98')).toBeInTheDocument();
    }
    expect(within(left).queryByText('2021 可再生能源消费占比')).not.toBeInTheDocument();
  });

  it('左窗格为主图（current）：卷帘不重复渲染图例（沿用 map-panel 的图例栈）', () => {
    scene({ kind: 'current' });
    const primaryRef = { current: { getMap: () => makeMockMaplibreMap() } as unknown as MapRef };
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-wb" />);
    expect(screen.queryByTestId('comparison-legend-left')).not.toBeInTheDocument();
    expect(screen.queryByTestId('comparison-legend-right')).not.toBeInTheDocument();
  });
});
