/**
 * #qa25（C5-case07 补验）：悬浮提示交互闭环（低成本专项）。
 *
 * QA-25 战役遗留（第 7 节）：case07（能源饼图）popup 交互未做像素级验证。
 * 本测试补组件级交互证据：命中要素 → 弹窗渲染图层名 + ≤3 属性；
 * 移出 → 弹窗消失；未命中 → 不渲染。
 */
/* eslint-disable @typescript-eslint/no-require-imports -- vi.mock hoist 纪律 */
import { render, screen, act, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { HoverTooltipOverlay } from './hover-tooltip-overlay';
import type { MapRef } from 'react-map-gl/maplibre';

const rmg = vi.hoisted(() => ({
  map: null as {
    on: ReturnType<typeof vi.fn>;
    off: ReturnType<typeof vi.fn>;
    queryRenderedFeatures: ReturnType<typeof vi.fn>;
  } | null,
}));

vi.mock('react-map-gl/maplibre', () => {
  const React = require('react');
  const PopupMock = (props: Record<string, unknown>) =>
    React.createElement(
      'div',
      { 'data-testid': 'hover-popup' },
      React.createElement('div', { 'data-testid': 'hover-popup-body' }, props.children),
    );
  return { Popup: PopupMock };
});

type MouseHandler = (evt: unknown) => void;
const handlers: Record<string, MouseHandler[]> = {};

function makeMapRef(): React.RefObject<MapRef | null> {
  const map = {
    on: vi.fn((event: string, handler: MouseHandler) => {
      (handlers[event] ??= []).push(handler);
    }),
    off: vi.fn(),
    queryRenderedFeatures: vi.fn(() => []),
  };
  rmg.map = map as never;
  return { current: { getMap: () => map } as unknown as MapRef };
}

const energyLayer = {
  id: 'energy-mix',
  name: '能源结构（case07）',
  type: 'vector',
  visible: true,
  opacity: 1,
} as never;

function setup() {
  handlers.mousemove = [];
  handlers.mouseout = [];
  const mapRef = makeMapRef();
  const interactiveIdsRef = { current: ['energy-mix__pie'] };
  const layerIdsSetRef = { current: new Set(['energy-mix']) };
  const layersMapRef = { current: { 'energy-mix': energyLayer } };
  render(
    <HoverTooltipOverlay
      mapRef={mapRef}
      interactiveIdsRef={interactiveIdsRef}
      layerIdsSetRef={layerIdsSetRef}
      layersMapRef={layersMapRef}
    />,
  );
  return mapRef;
}

function fire(event: 'mousemove' | 'mouseout', evt?: unknown) {
  for (const handler of handlers[event] ?? []) {
    handler(evt);
  }
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('HoverTooltipOverlay（case07 popup 交互补验）', () => {
  it('命中要素 → 弹窗渲染图层名与 ≤3 属性', async () => {
    const mapRef = setup();
    const map = mapRef.current!.getMap() as never as {
      queryRenderedFeatures: ReturnType<typeof vi.fn>;
    };
    map.queryRenderedFeatures.mockReturnValue([
      {
        layer: { id: 'energy-mix__pie' },
        properties: { district: '成都', coal_gwh: 42, solar_gwh: 18, wind_gwh: 7, gas_gwh: 3 },
      },
    ]);
    act(() => {
      fire('mousemove', { point: [120, 80], lngLat: { lng: 104.06, lat: 30.66 } });
    });
    await waitFor(() => expect(screen.getByTestId('hover-popup')).toBeTruthy());
    expect(screen.getByText('能源结构（case07）')).toBeTruthy();
    // ≤3 属性上限（FE-3 契约）：前三个键（district/coal/solar）在案，
    // 第 4 个起截断（wind/gas 不出现）。
    const body = screen.getByTestId('hover-popup-body').textContent ?? '';
    expect(body).toContain('district');
    expect(body).toContain('coal_gwh');
    expect(body).toContain('solar_gwh');
    expect(body).not.toContain('wind_gwh');
    expect(body).not.toContain('gas_gwh');
  });

  it('移出地图 → 弹窗清除（FIX-3-3 不残留）', async () => {
    const mapRef = setup();
    const map = mapRef.current!.getMap() as never as {
      queryRenderedFeatures: ReturnType<typeof vi.fn>;
    };
    map.queryRenderedFeatures.mockReturnValue([
      { layer: { id: 'energy-mix__pie' }, properties: { district: '成都' } },
    ]);
    act(() => {
      fire('mousemove', { point: [120, 80], lngLat: { lng: 104.06, lat: 30.66 } });
    });
    await waitFor(() => expect(screen.getByTestId('hover-popup')).toBeTruthy());
    act(() => {
      fire('mouseout');
    });
    await waitFor(() => expect(screen.queryByTestId('hover-popup')).toBeNull());
  });

  it('未命中要素 → 不渲染弹窗', async () => {
    setup();
    act(() => {
      fire('mousemove', { point: [1, 1], lngLat: { lng: 0, lat: 0 } });
    });
    await waitFor(() => expect(screen.queryByTestId('hover-popup')).toBeNull());
  });
});
