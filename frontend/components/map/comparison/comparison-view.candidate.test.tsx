/**
 * ComparisonView 候选窗格集成测试（GOAL-20261201-06 WP06）。
 *
 * 来源缓存已由 external-pane-source.test.ts 真实覆盖；此处 mock 该 IO 边界，
 * 验证组件接线：候选 spec 经 MapSpecRuntime 真挂载、父会话 committed spec 不变、
 * 候选状态/审阅边界可见、失败时摘掉上一候选残留层。
 */
/* eslint-disable @typescript-eslint/no-require-imports -- vi.mock 工厂内 require（vitest hoist） */
import { render, screen, act, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ComparisonView } from './comparison-view';
import { useHudStore } from '@/lib/store/useHudStore';
import {
  makeMockMaplibreMap,
  type MockLayerDef,
  type MockOpenRecord,
  type MockMaplibreMapShape,
} from '../../../test/__mocks__/maplibre-map';
import {
  commitMapSpecDocument,
  getCommittedMapSpec,
  setMapSpecSessionCursor,
} from '@/lib/mapspec/session-cursor';
import type { MapRef } from 'react-map-gl/maplibre';
import type { ExternalPaneState } from '@/lib/map-comparison/external-pane-source';
import { getComparisonExport } from '@/lib/map/comparison-export-registry';

/** MapMock 透传的 props 面：测试只消费 onLoad 入口。 */
type MapMockProps = Record<string, unknown> & {
  id?: string;
  onLoad?: () => void;
};

const rmg = vi.hoisted(() => {
  return {
    lastProps: null as MapMockProps | null,
    propsById: new Map<string, MapMockProps>(),
    map: null as MockMaplibreMapShape | null,
  };
});
const ext = vi.hoisted(() => ({
  state: { status: 'idle' } as ExternalPaneState,
  listeners: new Set<() => void>(),
}));

vi.mock('react-map-gl/maplibre', () => {
  const React = require('react');
  const MapMock = React.forwardRef(function MapMock(props: MapMockProps, ref: React.Ref<{ getMap: () => typeof rmg.map }>) {
    React.useImperativeHandle(ref, () => ({ getMap: () => rmg.map }), []);
    rmg.lastProps = props;
    if (props.id !== undefined) rmg.propsById.set(props.id, props);
    return React.createElement('div', { 'data-testid': 'comparison-map-mock' });
  });
  return { default: MapMock };
});

vi.mock('@/lib/map-comparison/external-pane-source', () => ({
  ensureExternalPane: vi.fn(),
  getExternalPane: () => ext.state,
  resetExternalPaneCache: vi.fn(),
  subscribeExternalPanes: (listener: () => void) => {
    ext.listeners.add(listener);
    return () => { ext.listeners.delete(listener); };
  },
}));

const STUB_STYLE = { version: 8 as const, sources: {}, layers: [] };
const EMPTY_COMPARISON = {
  active: false, kind: 'swipe' as const, primaryLayerId: null, secondaryLayerId: null,
  syncPan: true, syncZoom: true, position: 0.5,
};

function candidateState(overrides: Partial<ExternalPaneState> = {}): ExternalPaneState {
  return {
    status: 'ready',
    spec: {
      version: '1.0',
      sources: { schools: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } } },
      layers: [{ id: 'schools__pts', source: 'schools', type: 'circle', paint: { 'circle-color': '#f00' } }],
    },
    candidate: {
      candidate_id: 'scn-1', title: 'B 方案', hypothesis: '', state: 'comparable',
      baseline_id: 'sb-1', fork_revision: 2, branch_session_id: 'sess-1__wif_scc1',
      delta: [], applied_seqs: [], blocked_seqs: [], created_by: 'agent', adoption_id: '',
      stale_reasons: [], compare_digest: '',
    },
    impact: { level: 'current', reasons: [] },
    staleReasons: [], revision: 3, fingerprint: 'candfp', reviewOnly: true,
    ...overrides,
  };
}

function setExternal(state: ExternalPaneState): void {
  ext.state = state;
  for (const listener of ext.listeners) listener();
}

function harness() {
  const primary = makeMockMaplibreMap();
  const secondary = makeMockMaplibreMap();
  rmg.map = secondary;
  const primaryRef = { current: { getMap: () => primary } as unknown as MapRef };
  return { primary, secondary, primaryRef };
}

async function loadSecondary(): Promise<void> {
  await act(async () => { rmg.lastProps?.onLoad?.(); });
}

beforeEach(() => {
  vi.clearAllMocks();
  ext.listeners.clear();
  rmg.propsById.clear();
  ext.state = { status: 'idle' } as ExternalPaneState;
  useHudStore.setState({ comparison: { ...EMPTY_COMPARISON }, mapLoaded: true });
  setMapSpecSessionCursor('sess-1', 1, 'token');
  commitMapSpecDocument({
    version: '1.0',
    sources: { schools: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } } },
    layers: [{ id: 'schools__pts', source: 'schools', type: 'circle', paint: { 'circle-color': '#00f' } }],
  });
  useHudStore.getState().enterComparison({ primaryLayerId: 'schools', secondaryLayerId: 'schools' });
  useHudStore.getState().bindComparisonPane('right', {
    schema_version: 'map_comparison.pane_binding.v1',
    view_id: 'pv-0000000c', role: 'comparee',
    source: { kind: 'candidate', candidate_id: 'scn-1' }, time: { mode: 'linked' },
  });
});

describe('ComparisonView · 候选 pane', () => {
  it('候选 spec 真挂载；父会话 committed spec 不被候选改写', async () => {
    setExternal(candidateState());
    const parentBefore = getCommittedMapSpec();
    const { secondary, primaryRef } = harness();
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-1" ownerToken="token" />);
    await loadSecondary();
    await waitFor(() => {
      const layer = secondary._layers.find((l) => l.id === 'schools__pts');
      expect(layer?.paint?.['circle-color']).toBe('#f00');
    });
    expect(getCommittedMapSpec()).toBe(parentBefore);
    expect((parentBefore as any).layers[0].paint['circle-color']).toBe('#00f');
    expect(screen.getByTestId('comparison-candidate-status')).toHaveAttribute('data-candidate-state', 'comparable');
    expect(screen.getByTestId('comparison-candidate-status')).toHaveAttribute('data-impact', 'current');
    expect(screen.getByText(/不发布不导出/)).toBeInTheDocument();
  });

  it('候选 stale/recompute_required 与原因可见；审阅仍可显示', async () => {
    setExternal(candidateState({
      candidate: candidateState().candidate ? { ...candidateState().candidate!, state: 'stale', stale_reasons: ['mapspec.revision:2->3'] } : null,
      impact: { level: 'recompute_required', reasons: ['mapspec.revision:2->3'] },
      staleReasons: ['mapspec.revision:2->3'],
    }));
    const { primaryRef } = harness();
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-1" />);
    await loadSecondary();
    expect(screen.getByTestId('comparison-candidate-status')).toHaveAttribute('data-candidate-state', 'stale');
    expect(screen.getByTestId('comparison-candidate-status')).toHaveAttribute('data-impact', 'recompute_required');
    expect(screen.getByTestId('comparison-pane-status-right')).toHaveAttribute('data-status', 'ready');
  });

  it('候选不可用 → typed 状态可见并摘掉上一候选层（不留陈旧画面）', async () => {
    setExternal(candidateState());
    const { secondary, primaryRef } = harness();
    const view = render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-1" />);
    await loadSecondary();
    await waitFor(() => expect(secondary._layers.some((l) => l.id === 'schools__pts')).toBe(true));

    setExternal(candidateState({ status: 'unavailable', code: 'candidate_not_found', spec: null }));
    await waitFor(() => {
      expect(screen.getByTestId('comparison-pane-status-right')).toHaveAttribute('data-status', 'unavailable');
      expect(screen.getByTestId('comparison-pane-status-right')).toHaveAttribute('data-code', 'candidate_unavailable');
      expect(secondary._layers.some((l) => l.id === 'schools__pts')).toBe(false);
    });
    view.unmount();
  });

  it('ready → loading 切换：立即摘掉上一候选层，不留陈旧画面', async () => {
    setExternal(candidateState());
    const { secondary, primaryRef } = harness();
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-1" ownerToken="token" />);
    await loadSecondary();
    await waitFor(() => expect(secondary._layers.some((l) => l.id === 'schools__pts')).toBe(true));
    setExternal(candidateState({ status: 'loading', spec: null }));
    await waitFor(() => {
      expect(secondary._layers.some((l) => l.id === 'schools__pts')).toBe(false);
    });
  });

  it('loading：不挂载旧层、不宣称 ready', async () => {
    setExternal(candidateState({ status: 'loading', spec: null }));
    const { secondary, primaryRef } = harness();
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-1" />);
    await loadSecondary();
    expect(screen.queryByTestId('comparison-pane-status-right')).not.toBeInTheDocument();
    expect(secondary._calls.addLayer.some((c) => c.def.id === 'schools__pts')).toBe(false);
  });

  it('左窗格候选来源：渲染左覆盖宿主，主图 committed spec 不变', async () => {
    setExternal(candidateState());
    const parentBefore = getCommittedMapSpec();
    const { primaryRef } = harness();
    useHudStore.getState().applyComparisonScene({
      kind: 'side-by-side',
      primaryLayerId: 'schools',
      secondaryLayerId: 'schools',
      panes: {
        left: {
          schema_version: 'map_comparison.pane_binding.v1',
          view_id: 'pv-0000000d', role: 'baseline',
          source: { kind: 'candidate', candidate_id: 'scn-left' }, time: { mode: 'linked' },
        },
        right: {
          schema_version: 'map_comparison.pane_binding.v1',
          view_id: 'pv-0000000e', role: 'comparee',
          source: { kind: 'current' }, time: { mode: 'linked' },
        },
      },
      sync: { pan: true, zoom: true, bearing: true, pitch: true, time: true },
      activePane: 'left',
    }, 'agent');
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-1" ownerToken="token" />);
    await act(async () => { rmg.propsById.get('comparison-primary-external')?.onLoad?.(); });
    await waitFor(() => {
      expect(screen.getByTestId('comparison-primary-map')).toBeInTheDocument();
      expect(screen.getByTestId('comparison-pane-status-left')).toHaveAttribute('data-status', 'ready');
    });
    expect(getCommittedMapSpec()).toBe(parentBefore);
  });

  it('左窗格 current 独立时相：脱离主图宿主，父会话 committed spec 不变', async () => {
    const parentBefore = getCommittedMapSpec();
    const { primaryRef } = harness();
    useHudStore.getState().applyComparisonScene({
      kind: 'side-by-side',
      primaryLayerId: 'schools',
      secondaryLayerId: 'schools',
      panes: {
        left: {
          schema_version: 'map_comparison.pane_binding.v1',
          view_id: 'pv-0000000d', role: 'baseline',
          source: { kind: 'current' }, time: { mode: 'independent', frame_id: 'f-2020' },
        },
        right: {
          schema_version: 'map_comparison.pane_binding.v1',
          view_id: 'pv-0000000e', role: 'comparee',
          source: { kind: 'current' }, time: { mode: 'linked' },
        },
      },
      sync: { pan: true, zoom: true, bearing: true, pitch: true, time: true },
      activePane: 'left',
    }, 'agent');
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-1" ownerToken="token" />);
    expect(screen.getByTestId('comparison-primary-map')).toBeInTheDocument();
    await act(async () => { rmg.propsById.get('comparison-primary-external')?.onLoad?.(); });
    await waitFor(() => {
      expect(screen.getByTestId('comparison-pane-status-left')).toHaveAttribute('data-status', 'unavailable');
      expect(screen.getByTestId('comparison-pane-status-left')).toHaveAttribute('data-code', 'frame_unavailable');
    });
    expect(getCommittedMapSpec()).toBe(parentBefore);
  });

  it('current/current 对比永不被导出注册表误标 review-only', async () => {
    const { primaryRef } = harness();
    useHudStore.getState().bindComparisonPane('right', {
      schema_version: 'map_comparison.pane_binding.v1',
      view_id: 'pv-0000000c', role: 'comparee',
      source: { kind: 'current' }, time: { mode: 'linked' },
    });
    render(<ComparisonView primaryMapRef={primaryRef} mapStyle={STUB_STYLE} sessionId="sess-1" ownerToken="token" />);
    await loadSecondary();
    await waitFor(() => expect(getComparisonExport()).not.toBeNull());
    expect(getComparisonExport()?.reviewOnly).toBe(false);
    expect(getComparisonExport()?.primary?.reviewOnly).toBe(false);
    expect(getComparisonExport()?.secondary?.reviewOnly).toBe(false);
  });
});
