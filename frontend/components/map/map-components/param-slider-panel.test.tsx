/**
 * qa-cases-v2 param_slider 渲染器测试：options 解析（坏值降级）/
 * 绑定缺失禁用态 / 释放触发 rerun POST（baseArgs 合并 + paramKey 覆盖）/
 * ok/error typed 状态条 / 拖动过程不连发。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import React from 'react';

vi.mock('@/lib/api/transport', () => {
  // 与真实 ApiError 签名对齐 (status, statusText, body)——typecheck 下
  // 测试内 new ApiError(...) 与真实构造函数同形。
  class ApiError extends Error {
    status: number;
    statusText: string;
    body: unknown;
    constructor(status: number, statusText: string, body?: unknown) {
      super(`API ${status}${statusText ? ` ${statusText}` : ''}`);
      this.status = status;
      this.statusText = statusText;
      this.body = body;
    }
  }
  return { apiFetch: vi.fn(), ApiError };
});

import { setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import { apiFetch } from '@/lib/api/transport';
import { renderComponent } from './index';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';

function sliderComponent(options: Record<string, unknown>): MapSpecComponent {
  return {
    id: 'param-slider-1',
    type: 'param_slider',
    position: 'bottom-right',
    priority: 43,
    variant: 'default',
    options,
  } as unknown as MapSpecComponent;
}

const VALID_OPTIONS = {
  paramKey: 'eps_m',
  label: 'DBSCAN eps',
  min: 100,
  max: 2000,
  step: 50,
  value: 500,
  unit: 'm',
  tool: 'spatial_cluster',
  targetLayerId: 'layer-clusters',
  baseArgsJson: '{"geojson":"ref:data-1","min_pts":4}',
};

describe('param_slider renderer', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setMapSpecSessionCursor('sess-test', 3, null);
  });

  it('renders slider with readout for valid bound options', () => {
    render(<>{renderComponent(sliderComponent(VALID_OPTIONS), {} as never)}</>);
    const input = screen.getByTestId('param-slider-input') as HTMLInputElement;
    expect(input.value).toBe('500');
    expect(screen.getByTestId('param-slider-readout').textContent).toBe('500m');
  });

  it('unbound placeholder options render disabled disclosure, no slider', () => {
    render(<>{renderComponent(
      sliderComponent({ min: 0, max: 100, step: 1, value: 50, paramKey: '', label: '', unit: '', tool: '', targetLayerId: '', baseArgsJson: '{}' }),
      {} as never,
    )}</>);
    expect(screen.queryByTestId('param-slider-input')).toBeNull();
    expect(screen.getByText('重算绑定未配置')).toBeTruthy();
  });

  it('broken numeric options degrade to unbound disclosure', () => {
    render(<>{renderComponent(
      sliderComponent({ ...VALID_OPTIONS, min: 900, max: 100 }),
      {} as never,
    )}</>);
    expect(screen.queryByTestId('param-slider-input')).toBeNull();
  });

  it('pointer release POSTs rerun with merged baseArgs and paramKey override', async () => {
    (apiFetch as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: true, tool: 'spatial_cluster', result: { clusters: 5 } });
    render(<>{renderComponent(sliderComponent(VALID_OPTIONS), {} as never)}</>);
    const input = screen.getByTestId('param-slider-input');
    fireEvent.change(input, { target: { value: '800' } });
    // 拖动过程不连发
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.pointerUp(input);
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    const [path, init] = (apiFetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(path).toBe('/api/v1/analysis/rerun');
    expect(init.body.session_id).toBe('sess-test');
    expect(init.body.tool).toBe('spatial_cluster');
    expect(init.body.arguments).toEqual({ geojson: 'ref:data-1', min_pts: 4, eps_m: 800 });
    await waitFor(() => expect(screen.getByTestId('param-slider-status').textContent).toBe('已重算'));
  });

  it('ok=false surfaces typed error bar', async () => {
    (apiFetch as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({ ok: false, tool: 'spatial_cluster', error: 'eps out of range' });
    render(<>{renderComponent(sliderComponent(VALID_OPTIONS), {} as never)}</>);
    const input = screen.getByTestId('param-slider-input');
    fireEvent.change(input, { target: { value: '800' } });
    fireEvent.pointerUp(input);
    await waitFor(() => expect(screen.getByTestId('param-slider-status').textContent).toContain('eps out of range'));
  });


  it('#qa25（C3）：422 UNKNOWN_ARGUMENT_NAMES → 可操作披露（有效参数名清单）', async () => {
    const { ApiError } = await import('@/lib/api/transport');
    (apiFetch as unknown as ReturnType<typeof vi.fn>).mockRejectedValue(
      new ApiError(422, 'Unprocessable Entity', { detail: {
        code: 'UNKNOWN_ARGUMENT_NAMES',
        message: '参数名 radius_m 不在工具 spatial_cluster 的契约参数中',
        unknown: ['radius_m'],
        valid_parameters: ['eps_m', 'min_pts'],
      } }));
    render(<>{renderComponent(sliderComponent(VALID_OPTIONS), {} as never)}</>);
    const input = screen.getByTestId('param-slider-input');
    fireEvent.change(input, { target: { value: '800' } });
    fireEvent.pointerUp(input);
    await waitFor(() => {
      const text = screen.getByTestId('param-slider-status').textContent ?? '';
      expect(text).toContain('radius_m');
      expect(text).toContain('eps_m');
      expect(text).toContain('min_pts');
    });
  });

  it('no session shows disclosure instead of POSTing', async () => {
    setMapSpecSessionCursor(undefined);
    render(<>{renderComponent(sliderComponent(VALID_OPTIONS), {} as never)}</>);
    const input = screen.getByTestId('param-slider-input');
    fireEvent.change(input, { target: { value: '800' } });
    fireEvent.pointerUp(input);
    await waitFor(() => expect(screen.getByTestId('param-slider-status').textContent).toContain('无绑定会话'));
    expect(apiFetch).not.toHaveBeenCalled();
  });
});
