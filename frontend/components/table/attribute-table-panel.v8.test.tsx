/**
 * AttributeTablePanel V8（GOAL-20261130-03 WP2）新能力契约：
 * - ref 层（_refId）→ 服务端分页体：列 schema、翻页、typed 列筛选下推、
 *   409 冲突横幅、位置 id 披露与 '$id' 选择发布；
 * - inline 层 → typed 列菜单排序/筛选（本地求值，与后端同语义）；
 * - ctrl/cmd 多选（≤50 有界）；计数披露行。
 */
import { describe, expect, it, beforeEach, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useHudStore } from '@/lib/store/useHudStore';
import { getSelection, publishSelection, resetSelectionStore } from '@/lib/selection/selection-store';
import { setSessionIdentity } from '@/lib/store/session-identity';
import { PagedRevisionConflict } from '@/lib/data-plane/paged-features';
import { AttributeTablePanel } from './attribute-table-panel';

vi.mock('@/lib/data-plane/paged-features', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/data-plane/paged-features')>();
  return {
    ...actual,
    fetchFeaturePage: vi.fn(),
  };
});

import { fetchFeaturePage } from '@/lib/data-plane/paged-features';
const mockFetch = vi.mocked(fetchFeaturePage);

function makeFeature(i: number) {
  return {
    type: 'Feature',
    id: i + 1,
    properties: { name: `学校${i}`, students: (i * 37) % 900, kind: i % 2 ? '小学' : '中学' },
    geometry: { type: 'Point', coordinates: [104 + (i % 30) * 0.01, 30.6] },
  };
}

function pageOf(features: Array<Record<string, unknown>>, extra: Record<string, unknown> = {}) {
  return {
    features,
    nextCursor: null,
    hasMore: false,
    revision: 7,
    featureCount: 120,
    bboxMode: null,
    totalMatching: null,
    isComplete: true,
    truncated: false,
    reasonCodes: [],
    idMode: 'native' as const,
    duplicateIdCount: 0,
    ...extra,
  };
}

function seedRefLayer() {
  act(() => {
    useHudStore.setState({
      layers: [{
        id: 'L-ref',
        name: '成都学校(ref)',
        type: 'vector',
        visible: true,
        opacity: 1,
        source: { type: 'vector' },
        _tileUrl: '/api/v1/layers/data/ref:schools/tiles/{z}/{x}/{y}.mvt?session_id=session-v8-test-0001',
        _refId: 'ref:schools',
        _descriptor: { mvt_capable: true, feature_count: 120, content_revision: 7 },
      }] as never,
    });
  });
}

function seedInlineLayer(n: number) {
  act(() => {
    useHudStore.setState({
      layers: [{
        id: 'L-inline',
        name: '内联学校',
        type: 'vector',
        visible: true,
        opacity: 1,
        source: {
          type: 'FeatureCollection',
          features: Array.from({ length: n }, (_, i) => ({
            type: 'Feature',
            id: `f-${i}`,
            geometry: { type: 'Point', coordinates: [104, 30] },
            properties: { name: `学校${i}`, students: (n - i) * 10, 公办: i % 2 === 0 },
          })),
        },
      }] as never,
    });
  });
}

beforeEach(() => {
  cleanup();
  resetSelectionStore();
  useHudStore.getState().resetDockState();
  mockFetch.mockReset();
  setSessionIdentity('session-v8-test-0001', 'tok-v8');
  act(() => useHudStore.setState({ layers: [] as never }));
});

describe('AttributeTablePanel V8 ref 通道', () => {
  it('ref 层走服务端分页：渲染页行 + 总数披露 + 翻页追加', async () => {
    seedRefLayer();
    mockFetch
      .mockResolvedValueOnce(pageOf([makeFeature(0), makeFeature(1)], { nextCursor: 'cur-2', hasMore: true }))
      .mockResolvedValueOnce(pageOf([makeFeature(2)]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    expect(screen.getByRole('columnheader', { name: /students/ })).toBeTruthy();
    // 总数披露（descriptor feature_count exact）
    expect(screen.getByTestId('attribute-row-count').textContent).toContain('120');
    fireEvent.click(screen.getByTestId('attribute-load-more'));
    await waitFor(() => expect(screen.getByTestId('attribute-row-2')).toBeTruthy());
    expect(mockFetch).toHaveBeenCalledTimes(2);
    // 第二次请求带 cursor 续页
    const second = mockFetch.mock.calls[1][0];
    expect(second.cursor).toBe('cur-2');
    // revision guard 锚
    expect(second.revision).toBe(7);
  });

  it('typed 列筛选下推：between 应用后 fetch 带 where AST（and 组合）', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(1)]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());

    fireEvent.click(screen.getByTestId('attribute-col-menu-btn-students'));
    const menu = screen.getByTestId('attribute-col-menu-students');
    expect(menu).toBeTruthy();
    // between 需要双边（后端契约）：填 gte/lte 后应用。
    fireEvent.change(screen.getByLabelText('下限'), { target: { value: '300' } });
    fireEvent.change(screen.getByLabelText('上限'), { target: { value: '800' } });
    fireEvent.click(screen.getByText('应用'));

    await waitFor(() => {
      const call = mockFetch.mock.calls[mockFetch.mock.calls.length - 1][0];
      expect(call.where).toBeDefined();
      const ast = JSON.parse(call.where!);
      expect(ast.op).toBe('between');
      expect(ast.gte).toBe(300);
      expect(ast.lte).toBe(800);
    });
    // 筛选激活徽标 + 无效计数披露（totalMatching null → 匹配数未知）
    expect(screen.getByTestId('attribute-row-count').textContent).toContain('匹配数未知');
  });

  it('409 冲突 → typed 横幅 + 重载按钮采纳 revision', async () => {
    seedRefLayer();
    mockFetch
      .mockRejectedValueOnce(new PagedRevisionConflict(9))
      .mockResolvedValueOnce(pageOf([makeFeature(0)], { revision: 9 }));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-error-banner')).toBeTruthy());
    fireEvent.click(screen.getByText('重新加载'));
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    // 重载请求带服务端 current_revision 9
    const call = mockFetch.mock.calls[mockFetch.mock.calls.length - 1][0];
    expect(call.revision).toBe(9);
  });

  it('行点击发布 table 选择：native id 用链内字段；positional → $id', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-row-0'));
    let sel = getSelection();
    expect(sel?.source).toBe('table');
    expect(sel?.id_field).toBe('$id'); // properties 无链键 → 顶层 id（非 h-）→ '$id'
    expect(sel?.selected_ids).toEqual(['1']);

    // positional 数据集：清理旧实例与选择后重新渲染
    cleanup();
    resetSelectionStore();
    mockFetch.mockReset();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)], { idMode: 'positional', reasonCodes: ['positional_id_projected'] }));
    seedRefLayer();
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-positional-note')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-row-0'));
    sel = getSelection();
    expect(sel?.id_field).toBe('$id');
  });
});

describe('AttributeTablePanel V8 inline 通道 typed 能力', () => {
  it('列菜单本地类型化排序：students 升序后首行是最小值行', () => {
    seedInlineLayer(12);
    render(<AttributeTablePanel />);
    fireEvent.click(screen.getByTestId('attribute-col-menu-btn-students'));
    fireEvent.click(screen.getByText('升序'));
    // students = (12-i)*10 → 升序首行 = i=11（10 分）；列序 = schema 插入序（name 先）
    const firstRow = screen.getByTestId('attribute-row-0');
    expect(firstRow.getAttribute('aria-selected')).toBeNull();
    const cells = firstRow.querySelectorAll('[role="cell"]');
    expect(cells[0]?.textContent).toBe('学校11'); // 首行是最小值行（i=11）
    expect(cells[1]?.textContent).toBe('10');
  });

  it('列菜单 between 筛选（本地求值）：只保留区间内行 + 清除全部筛选恢复', () => {
    seedInlineLayer(10);
    render(<AttributeTablePanel />);
    fireEvent.click(screen.getByTestId('attribute-col-menu-btn-students'));
    fireEvent.change(screen.getByLabelText('下限'), { target: { value: '50' } });
    fireEvent.change(screen.getByLabelText('上限'), { target: { value: '80' } });
    fireEvent.click(screen.getByText('应用'));
    const count = screen.getByTestId('attribute-row-count');
    const shown = Number(count.textContent?.match(/显示\s*([\d,]+)/)?.[1]?.replace(/,/g, ''));
    // students = (10-i)*10 → [50,80] → i∈{2,3,4,5} → 4 行
    expect(shown).toBe(4);
    fireEvent.click(screen.getByText('清除全部筛选'));
    const restored = Number(screen.getByTestId('attribute-row-count').textContent?.match(/显示\s*([\d,]+)/)?.[1]?.replace(/,/g, ''));
    expect(restored).toBe(10);
  });

  it('ctrl/cmd 多选：两行加入选择（≤50 有界），清除高亮一键清空', () => {
    seedInlineLayer(5);
    render(<AttributeTablePanel />);
    const r0 = screen.getByTestId('attribute-row-0');
    fireEvent.click(r0, { ctrlKey: true });
    fireEvent.click(screen.getByTestId('attribute-row-1'), { metaKey: true });
    const sel = getSelection();
    expect(sel?.selected_ids).toHaveLength(2);
    expect(sel?.selected_ids).toEqual(['f-0', 'f-1']);
    fireEvent.click(screen.getByText(/清除高亮/));
    expect(getSelection()).toBeNull();
  });

  it('无 ref 无内联的瓦片层 → mvtNote 披露（不伪造空表）', () => {
    act(() => {
      useHudStore.setState({
        layers: [{
          id: 'L-mvt', name: '瓦片层', type: 'vector', visible: true, opacity: 1,
          source: { type: 'vector' }, _tileUrl: 'http://x/{z}/{x}/{y}.mvt?session_id=session-v8-test-0001',
        }] as never,
      });
    });
    render(<AttributeTablePanel />);
    expect(screen.getByText(/矢量瓦片（MVT）通道/)).toBeTruthy();
  });
});

// ── 选择全部过滤结果 / 保存为查询视图（WP2 phase 2）─────────────────────────
vi.mock('@/lib/api/selection-handles', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/selection-handles')>();
  return { ...actual, createSelectionHandle: vi.fn(), fetchSelectionFeatures: vi.fn() };
});
vi.mock('@/lib/api/query-views', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/query-views')>();
  return { ...actual, saveQueryView: vi.fn() };
});

import { createSelectionHandle, fetchSelectionFeatures } from '@/lib/api/selection-handles';
import { saveQueryView } from '@/lib/api/query-views';

describe('AttributeTablePanel V8 动作', () => {
  beforeEach(() => {
    vi.mocked(createSelectionHandle).mockReset();
    vi.mocked(fetchSelectionFeatures).mockReset();
    vi.mocked(saveQueryView).mockReset();
  });

  it('选择全部过滤结果（ref）：建 where-scope handle + 首页样本发布（handle 语义）', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0), makeFeature(1)]));
    vi.mocked(createSelectionHandle).mockResolvedValue({
      handle: 'sel-h-1', count: 42, count_exact: true, revision: 7, scope: {}, ttl_seconds: 900,
    });
    vi.mocked(fetchSelectionFeatures).mockResolvedValue({
      features: [makeFeature(3), makeFeature(5)],
      nextCursor: null, hasMore: false, isComplete: true, truncated: false,
      count: 42, countExact: true, revision: 7, reasonCodes: [],
    });
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    fireEvent.change(screen.getByLabelText('过滤属性行'), { target: { value: '学校' } });
    fireEvent.click(screen.getByTestId('attribute-select-all-filtered'));
    await waitFor(() => expect(screen.getByTestId('attribute-action-notice')).toBeTruthy());
    // scope = where AST（search or-contains）
    const scopeArg = vi.mocked(createSelectionHandle).mock.calls[0][0].scope as { kind: string; where?: unknown };
    expect(scopeArg.kind).toBe('where');
    expect(scopeArg.where).toBeDefined();
    // publish 携带 handle + 权威计数 + 首页样本
    const sel = getSelection();
    expect(sel?.handle).toBe('sel-h-1');
    expect(sel?.handle_count).toBe(42);
    expect(sel?.handle_count_exact).toBe(true);
    expect(sel?.selected_ids).toHaveLength(2);
  });

  it('保存为查询视图（ref）：definition 绑定 source_ref + where AST', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    vi.mocked(saveQueryView).mockResolvedValue({
      view_id: 'qv-1', session_id: 's', source_ref: 'ref:schools', title: 't', definition: '{}',
      fingerprint: 'f', revision: 1, created_at: '', success: true,
    } as never);
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    fireEvent.change(screen.getByLabelText('过滤属性行'), { target: { value: '学校' } });
    fireEvent.click(screen.getByTestId('attribute-save-as-view'));
    await waitFor(() => expect(screen.getByTestId('attribute-action-notice')).toBeTruthy());
    const body = vi.mocked(saveQueryView).mock.calls[0][1];
    const def = JSON.parse(body.definition);
    expect(def.schema_version).toBe(1);
    expect(def.source_ref).toBe('ref:schools');
    expect(def.where).toBeDefined();
    expect(def.spatial).toBeNull();
  });

  it('inline 选择全部过滤结果：≤50 有界发布 + 超限截断披露', async () => {
    seedInlineLayer(60);
    render(<AttributeTablePanel />);
    fireEvent.change(screen.getByLabelText('过滤属性行'), { target: { value: '学校' } });
    fireEvent.click(screen.getByTestId('attribute-select-all-filtered'));
    await waitFor(() => expect(screen.getByTestId('attribute-action-notice')).toBeTruthy());
    const sel = getSelection();
    expect(sel?.selected_ids).toHaveLength(50);
    expect(screen.getByTestId('attribute-action-notice').textContent).toContain('60');
  });
});

describe('AttributeTablePanel V8 编辑入口', () => {
  it('ref+native+选中 → 编辑所选按钮；无选中不显示', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0), makeFeature(1)]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    expect(screen.queryByTestId('attribute-edit-selected')).toBeNull();
    fireEvent.click(screen.getByTestId('attribute-row-0'));
    expect(screen.getByTestId('attribute-edit-selected')).toBeTruthy();
  });

  it('positional 数据集 → 编辑入口不出现（无稳定身份，诚实降级）', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)], { idMode: 'positional', reasonCodes: ['positional_id_projected'] }));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-row-0'));
    expect(screen.queryByTestId('attribute-edit-selected')).toBeNull();
  });
});

describe('AttributeTablePanel R1 修复回归', () => {
  it('计数行不重复 total：显示 N · 共 N', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    const text = screen.getByTestId('attribute-row-count').textContent ?? '';
    expect(text).toBe('显示 1 · 共 120');
  });

  it('顶层 id 与 _wfid 并存：行选择与 handle 样本统一 resolveRowId（顶层 id 优先）', async () => {
    seedRefLayer();
    const feature = { ...makeFeature(0), id: 1, properties: { ...makeFeature(0).properties, _wfid: 'wf-1' } };
    mockFetch.mockResolvedValue(pageOf([feature]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-row-0'));
    expect(getSelection()?.selected_ids).toEqual(['1']);
    expect(getSelection()?.id_field).toBe('$id');
  });

  it('列菜单 Escape 不冒泡到外层 Dock', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    const outerKey = vi.fn();
    render(<div onKeyDown={outerKey}><AttributeTablePanel /></div>);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-col-menu-btn-students'));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByTestId('attribute-col-menu-students')).toBeNull();
    expect(outerKey).not.toHaveBeenCalled();
  });

  it('handle 权威计数 > 样本数：编辑/导出所选禁用并披露原因', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    act(() => {
      publishSelection('select', {
        source: 'table', layer_id: 'L-ref', selected_ids: ['1'], id_field: '$id',
        handle: 'h-1', handle_count: 1000, handle_count_exact: true,
      });
    });
    expect(screen.queryByTestId('attribute-edit-selected')).toBeNull();
    expect(screen.queryByTestId('attribute-export-selected')).toBeNull();
    expect(screen.getByTestId('attribute-handle-scope-note')).toBeTruthy();
  });
});


describe('AttributeTablePanel 选择视图故障态（R1-A/C）', () => {
  beforeEach(() => {
    vi.mocked(fetchSelectionFeatures).mockReset();
  });

  it('stale：显式失效横幅，不静默显示空表/全表', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    const { SelectionHandleStale } = await import('@/lib/api/selection-handles');
    vi.mocked(fetchSelectionFeatures).mockRejectedValue(new SelectionHandleStale('stale', 8));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    act(() => publishSelection('select', {
      source: 'table', layer_id: 'L-ref', selected_ids: ['1'], id_field: '$id',
      handle: 'h-stale', handle_count: 10, handle_count_exact: true,
    }));
    fireEvent.click(screen.getByTestId('attribute-selection-view-toggle'));
    await waitFor(() => expect(screen.getByTestId('attribute-selection-error')).toBeTruthy());
    expect(screen.getByTestId('attribute-selection-error').textContent).toContain('失效');
    expect(screen.queryByTestId('attribute-row-0')).toBeNull();
  });

  it('error：明确错误 + 返回全部，不回退全表冒充选中集', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    vi.mocked(fetchSelectionFeatures).mockRejectedValue(new Error('network'));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    act(() => publishSelection('select', {
      source: 'table', layer_id: 'L-ref', selected_ids: ['1'], id_field: '$id',
      handle: 'h-error', handle_count: 10, handle_count_exact: true,
    }));
    fireEvent.click(screen.getByTestId('attribute-selection-view-toggle'));
    await waitFor(() => expect(screen.getByTestId('attribute-selection-error')).toBeTruthy());
    expect(screen.queryByTestId('attribute-row-0')).toBeNull();
    fireEvent.click(screen.getByText('返回全部'));
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
  });
});

describe('AttributeTablePanel 时窗范围一致（R1-A P1）', () => {
  it('选择全部过滤结果/保存视图的 where 包含当前时窗谓词', async () => {
    const { commitMapSpecDocument } = await import('@/lib/mapspec/session-cursor');
    commitMapSpecDocument({
      version: '2', layers: [], sources: {},
      temporal: {
        enabled: true, source_ref: 'ref:schools', time_field: 'when',
        time_semantics: 'valid_time', time_representation: 'iso_string',
        granularity: 'day', extent: ['2024-01-01T00:00:00Z', '2024-12-31T23:59:59Z'],
        frames: [{ id: 'f1', label: '2024', start: '2024-01-01T00:00:00Z', end: '2024-02-01T00:00:00Z' }],
        cursor_frame: 'f1',
      },
    });
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    vi.mocked(createSelectionHandle).mockResolvedValue({ handle: 'h-time', count: 1, count_exact: true, revision: 7, scope: {}, ttl_seconds: 900 });
    vi.mocked(fetchSelectionFeatures).mockResolvedValue({ features: [makeFeature(0)], nextCursor: null, hasMore: false, isComplete: true, truncated: false, count: 1, countExact: true, revision: 7, reasonCodes: [] });
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-select-all-filtered'));
    await waitFor(() => expect(vi.mocked(createSelectionHandle)).toHaveBeenCalled());
    const where = vi.mocked(createSelectionHandle).mock.calls[0][0].scope as { where: { terms: Array<{ field?: string }> } };
    const fields = JSON.stringify(where.where).match(/"field":"when"/g) ?? [];
    expect(fields.length).toBeGreaterThanOrEqual(2);
  });
});

describe('AttributeColumnMenu 浮层定位（R1-C P2）', () => {
  it('菜单 Portal 到 body，不被 Dock overflow 裁剪', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    fireEvent.click(screen.getByTestId('attribute-col-menu-btn-students'));
    const menu = screen.getByTestId('attribute-col-menu-students');
    expect(document.body.contains(menu)).toBe(true);
    expect(menu.parentElement).toBe(document.body);
    expect(menu.getAttribute('style')).not.toContain('-9999');
  });
});

describe('AttributeTablePanel R2 残余修复回归', () => {
  it('未知总数 handle：禁用编辑/导出所选并披露', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    act(() => publishSelection('select', {
      source: 'table', layer_id: 'L-ref', selected_ids: ['1'], id_field: '$id',
      handle: 'h-unknown', handle_count_exact: false,
    }));
    expect(screen.queryByTestId('attribute-edit-selected')).toBeNull();
    expect(screen.queryByTestId('attribute-export-selected')).toBeNull();
    expect(screen.getByTestId('attribute-handle-scope-note')).toBeTruthy();
  });

  it('选择视图行点击沿用 handle 发布的 id_field', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    vi.mocked(fetchSelectionFeatures).mockResolvedValue({
      features: [{ type: 'Feature', properties: { _wfid: 'wf-1', name: ' only-wfid' } }],
      nextCursor: null, hasMore: false, isComplete: true, truncated: false,
      count: 1, countExact: true, revision: 7, reasonCodes: [],
    });
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    act(() => publishSelection('select', {
      source: 'table', layer_id: 'L-ref', selected_ids: ['wf-1'], id_field: '_wfid',
      handle: 'h-wfid', handle_count: 1, handle_count_exact: true,
    }));
    fireEvent.click(screen.getByTestId('attribute-selection-view-toggle'));
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    // ctrl 点击避免同一行 toggle-clear，专门核验发布身份字段。
    fireEvent.click(screen.getByTestId('attribute-row-0'), { ctrlKey: true });
    expect(getSelection()?.id_field).toBe('_wfid');
    expect(getSelection()?.selected_ids).toEqual(['wf-1']);
  });

  it('第 17 条列条件：拒绝新增且不发起降级查询', async () => {
    const fields = Object.fromEntries(Array.from({ length: 17 }, (_, i) => [`c${i}`, { type: 'string', null_count: 0 }]));
    act(() => useHudStore.setState({
      layers: [{
        id: 'L-wide', name: 'wide', type: 'vector', visible: true, opacity: 1,
        source: { type: 'vector' }, _refId: 'ref:wide',
        _tileUrl: '/api/v1/layers/data/ref:wide/tiles/{z}/{x}/{y}.mvt?session_id=session-v8-test-0001',
        _descriptor: { mvt_capable: true, feature_count: 1, content_revision: 7, field_schema: fields, field_schema_complete: true },
      }] as never,
    }));
    mockFetch.mockResolvedValue(pageOf([{ type: 'Feature', id: 1, properties: Object.fromEntries(Array.from({ length: 17 }, (_, i) => [`c${i}`, 'x'])) }]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    for (let i = 0; i < 16; i += 1) {
      fireEvent.click(screen.getByTestId(`attribute-col-menu-btn-c${i}`));
      fireEvent.change(screen.getByLabelText('等于'), { target: { value: 'x' } });
      fireEvent.click(screen.getByText('应用', { exact: true }));
      await waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(i + 2));
    }
    const before = mockFetch.mock.calls.length;
    fireEvent.click(screen.getByTestId('attribute-col-menu-btn-c16'));
    fireEvent.change(screen.getByLabelText('等于'), { target: { value: 'x' } });
    fireEvent.click(screen.getByText('应用', { exact: true }));
    expect(screen.getByTestId('attribute-action-notice').textContent).toContain('超出服务端预算');
    await new Promise((r) => setTimeout(r, 50));
    expect(mockFetch.mock.calls.length).toBe(before);
  }, 30_000); // 16 次真实菜单交互 + 每次查询身份重取，串行 UI 回归

  it('Portal 菜单打开后焦点进入，Esc 关闭后归还触发按钮', async () => {
    seedRefLayer();
    mockFetch.mockResolvedValue(pageOf([makeFeature(0)]));
    render(<AttributeTablePanel />);
    await waitFor(() => expect(screen.getByTestId('attribute-row-0')).toBeTruthy());
    const trigger = screen.getByTestId('attribute-col-menu-btn-students');
    trigger.focus();
    fireEvent.click(trigger);
    const menu = screen.getByTestId('attribute-col-menu-students');
    await waitFor(() => expect(menu.contains(document.activeElement)).toBe(true));
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(document.activeElement).toBe(trigger));
  });
});
