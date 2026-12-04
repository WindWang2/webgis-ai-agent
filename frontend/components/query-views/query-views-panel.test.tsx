/**
 * 查询视图面板单元测试（GOAL-20261129-02 WP4c）。
 *
 * mock API client；验证：无会话守卫、保存走 typed definition（属性+空间），
 * stale 显示确认切换按钮、apply 带 expected_mapspec_revision（会话 cursor）、
 * 服务端错误如实呈现（无本地兜底成功）。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import type { QueryViewRow } from '@/lib/api/query-views';

const mockApi = vi.hoisted(() => ({
  previewQuery: vi.fn(),
  listQueryViews: vi.fn((): { views: QueryViewRow[]; count: number } => ({ views: [], count: 0 })),
  saveQueryView: vi.fn(),
  updateQueryView: vi.fn(),
  deleteQueryView: vi.fn(async () => ({ deleted: true, view_id: 'v1' })),
  previewQueryViewDiff: vi.fn(),
  materializeQueryView: vi.fn(),
  applyQueryViewLayer: vi.fn(),
}));

vi.mock('@/lib/api/query-views', () => mockApi);

const mockCursor = vi.hoisted(() => ({ sessionId: 'sess-1', ownerToken: 'tok', revision: 7 }));
vi.mock('@/lib/mapspec/session-cursor', () => ({
  getMapSpecSessionCursor: () => mockCursor,
}));

const mockHud = vi.hoisted(() => ({
  layers: [
    { id: 'custom-a', name: '小学', _refId: 'ref:sqvfc-a' },
    { id: 'custom-b', name: '无ref', _refId: undefined },
  ],
  viewport: { bounds: [104.0, 30.5, 104.2, 30.8] as [number, number, number, number] },
}));
vi.mock('@/lib/store/useHudStore', () => ({
  useHudStore: (selector: (s: typeof mockHud) => unknown) => selector(mockHud),
}));

vi.mock('@/lib/hooks/use-dialog-focus', () => ({ useDialogFocus: () => {} }));

const mockApiFetch = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api/transport', () => ({
  apiFetch: (...args: unknown[]) => mockApiFetch(...args),
}));
vi.mock('@/lib/i18n/useT', () => ({
  useT: () => (key: string) => `zh:${key}`,
}));

import { QueryViewsPanel } from './query-views-panel';
import { useQueryViewsPanelStore } from '@/lib/hooks/use-query-views-panel';

describe('QueryViewsPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApiFetch.mockResolvedValue({
      success: true,
      source_ref: 'ref:sqvfc-a',
      content_revision: 1,
      feature_count: 3,
      fields: { 学生数: 'number', 类型: 'string', 名称: 'string' },
    });
    useQueryViewsPanelStore.getState().openPanel();
  });

  it('opens with saved views fetched', async () => {
    render(<QueryViewsPanel />);
    await waitFor(() => expect(mockApi.listQueryViews).toHaveBeenCalled());
    expect(screen.getByTestId('query-views-panel')).toBeTruthy();
  });

  it('save sends typed definition with attribute + spatial conditions', async () => {
    mockApi.saveQueryView.mockResolvedValueOnce({ success: true, view_id: 'v1' });
    render(<QueryViewsPanel />);
    fireEvent.change(screen.getByTestId('query-views-source'), { target: { value: 'ref:sqvfc-a' } });
    await waitFor(() => expect(screen.getByTestId('query-views-field')).toBeTruthy());
    fireEvent.change(screen.getByTestId('query-views-field'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByTestId('query-views-value'), { target: { value: '550' } });
    fireEvent.click(screen.getByTestId('query-views-save'));
    await waitFor(() => expect(mockApi.saveQueryView).toHaveBeenCalled());
    const body = mockApi.saveQueryView.mock.calls[0][1] as { definition: string };
    const def = JSON.parse(body.definition);
    expect(def.source_ref).toBe('ref:sqvfc-a');
    expect(def.where).toEqual({ field: '学生数', op: 'gte', value: 550 });
    expect(def.spatial.kind).toBe('within');
    expect(def.spatial.geometry.coordinates[0].length).toBe(5); // 闭合 bbox 环
  });

  it('preview error surfaces as typed notice (no local fallback)', async () => {
    mockApi.previewQuery.mockRejectedValueOnce(new Error('bad_definition: where 谓词非法'));
    render(<QueryViewsPanel />);
    fireEvent.change(screen.getByTestId('query-views-source'), { target: { value: 'ref:sqvfc-a' } });
    await waitFor(() => expect(screen.getByTestId('query-views-field')).toBeTruthy());
    fireEvent.change(screen.getByTestId('query-views-field'), { target: { value: '学生数' } });
    fireEvent.change(screen.getByTestId('query-views-value'), { target: { value: '550' } });
    fireEvent.click(screen.getByTestId('query-views-preview'));
    await waitFor(() => {
      const notice = screen.getByTestId('query-views-notice');
      expect(notice.textContent).toContain('bad_definition');
    });
  });

  it('stale diff shows confirm-switch and blocks plain materialize', async () => {
    const view: QueryViewRow = {
      view_id: 'v1', title: '达标', status: 'draft', revision: 1,
      definition_digest: 'd', fingerprint: 'f', source_ref: 'ref:sqvfc-a',
      source_revision: 1, snapshot: { ref_id: 'ref:sqv-1', feature_count: 2 },
    };
    mockApi.listQueryViews.mockResolvedValueOnce({ views: [view], count: 1 });
    mockApi.previewQueryViewDiff.mockResolvedValueOnce({
      success: true, stale: true, mutation: 'none',
      diff: { added_count: 1, removed_count: 0, changed_count: 1, unchanged_count: 1 },
    });
    render(<QueryViewsPanel />);
    await waitFor(() => expect(screen.getByTestId('query-views-item')).toBeTruthy());
    fireEvent.click(screen.getByTestId('query-views-diff'));
    await waitFor(() => expect(screen.getByTestId('query-views-materialize-confirm')).toBeTruthy());
    // 普通 materialize 在 stale 下禁用。
    expect((screen.getByTestId('query-views-materialize') as HTMLButtonElement).disabled).toBe(true);
  });

  it('apply sends expected_mapspec_revision from session cursor', async () => {
    const view: QueryViewRow = {
      view_id: 'v1', title: '达标', status: 'draft', revision: 1,
      definition_digest: 'd', fingerprint: 'f', source_ref: 'ref:sqvfc-a',
      source_revision: 1, snapshot: { ref_id: 'ref:sqv-1', feature_count: 2 },
    };
    mockApi.listQueryViews.mockResolvedValueOnce({ views: [view], count: 1 });
    mockApi.applyQueryViewLayer.mockResolvedValueOnce({ success: true, layer_id: 'sqv-v1', condition_note: '学生数 ≥ 550 且 范围内' });
    render(<QueryViewsPanel />);
    await waitFor(() => expect(screen.getByTestId('query-views-item')).toBeTruthy());
    fireEvent.click(screen.getByTestId('query-views-apply'));
    await waitFor(() => expect(mockApi.applyQueryViewLayer).toHaveBeenCalled());
    const body = mockApi.applyQueryViewLayer.mock.calls[0][2] as { expected_mapspec_revision: number };
    expect(body.expected_mapspec_revision).toBe(7);
  });
});
