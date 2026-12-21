/**
 * ProfileCursorOverlay 测试（qa-openapi-b2 / Open-6）：剖面 hover 联动
 * 的地图侧渲染 —— store 有位置时在给定经纬度渲染脉冲光标 Marker，
 * 清除时不渲染。react-map-gl Marker 以捕获面替换（jsdom 无 GL 上下文）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render } from '@testing-library/react';
import React from 'react';

const markerProps = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('react-map-gl/maplibre', async () => {
  const React = await import('react');
  return {
    Marker: (props: Record<string, unknown>) => {
      markerProps.current = props;
      return React.createElement('div', { 'data-testid': 'profile-cursor-marker' });
    },
  };
});

import { ProfileCursorOverlay } from './profile-cursor-overlay';
import { useProfileCursorStore } from '@/lib/store/useProfileCursorStore';

beforeEach(() => {
  markerProps.current = null;
  useProfileCursorStore.getState().clear();
});

describe('ProfileCursorOverlay', () => {
  it('store 无位置 → 不渲染任何 Marker', () => {
    const { container } = render(<ProfileCursorOverlay />);
    expect(container.firstChild).toBeNull();
  });

  it('store 有位置 → Marker 落在该经纬度且带联动光标样式锚点', () => {
    useProfileCursorStore.getState().setPosition({ lon: 138.7274, lat: 35.3606 });
    render(<ProfileCursorOverlay />);
    expect(markerProps.current).toBeTruthy();
    expect(markerProps.current?.['longitude']).toBe(138.7274);
    expect(markerProps.current?.['latitude']).toBe(35.3606);
  });

  it('store 清除后 → Marker 消失（重渲染响应）', () => {
    useProfileCursorStore.getState().setPosition({ lon: 138.7274, lat: 35.3606 });
    const { rerender, container } = render(<ProfileCursorOverlay />);
    expect(markerProps.current).toBeTruthy();
    useProfileCursorStore.getState().clear();
    rerender(<ProfileCursorOverlay />);
    expect(container.querySelector('[data-testid="profile-cursor-marker"]')).toBeNull();
  });
});
