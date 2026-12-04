/**
 * WP4：字段详情抽屉 + 交付预绑 scope 契约。
 * - 抽屉：schema 统计（权威 descriptor 语义）+ 服务端分组频次（有界披露）；
 * - 交付：presetScope 注入 spec（既有 dialog 加性参数，不建第二交付流）。
 */
import { describe, expect, it, beforeEach, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AttributeFieldDetail } from './attribute-field-detail';
import type { AttributeField } from '@/lib/attribute-table/types';

vi.mock('@/lib/data-plane/paged-features', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/data-plane/paged-features')>();
  return { ...actual, fetchLayerAggregate: vi.fn() };
});
import { fetchLayerAggregate } from '@/lib/data-plane/paged-features';
const mockAgg = vi.mocked(fetchLayerAggregate);

const catField: AttributeField = {
  name: 'kind', type: 'string', nullCount: 3, rowCountScanned: 120,
  label: '类型', enum: ['小学', '中学'],
};

beforeEach(() => {
  cleanup();
  mockAgg.mockReset();
});

describe('AttributeFieldDetail', () => {
  it('schema 统计：类型/缺失率/合同值域/样本呈现', () => {
    render(<AttributeFieldDetail field={catField} onClose={() => undefined} />);
    const schemaTable = screen.getByTestId('attribute-field-schema');
    expect(schemaTable.textContent).toContain('类型'); // label
    expect(schemaTable.textContent).toContain('3'); // nullCount
    expect(schemaTable.textContent).toContain('小学'); // enum domain
    // 无 refId → 不发 aggregate 请求
    expect(mockAgg).not.toHaveBeenCalled();
  });

  it('ref 通道：服务端分组频次（有界）+ 扫描口径披露', async () => {
    mockAgg.mockResolvedValue({
      rows: [
        { key: '小学', count: 70 },
        { key: '中学', count: 47 },
        { key: null, count: 3 },
      ],
      groupCount: 3, isComplete: true, truncated: false, scanned: 120,
      totalMatching: 120, nullKeyCount: 3, nonNumericCount: 0, revision: 7, reasonCodes: [],
    });
    render(<AttributeFieldDetail field={catField} revision={7} refId="ref:schools" sessionId="sess-detail-test-0001" ownerToken="tok" onClose={() => undefined} />);
    await waitFor(() => expect(screen.getByTestId('attribute-field-agg')).toBeTruthy());
    expect(mockAgg).toHaveBeenCalledWith(expect.objectContaining({
      sessionId: 'sess-detail-test-0001', refId: 'ref:schools', groupBy: 'kind', maxGroups: 16, revision: 7,
    }));
    const aggBox = screen.getByTestId('attribute-field-agg');
    expect(aggBox.textContent).toContain('70');
    expect(aggBox.textContent).toContain('全量扫描'); // 口径=全表
    expect(aggBox.textContent).toContain('（缺失）');
  });

  it('部分扫描 → 显式口径披露（不冒充全表）', async () => {
    mockAgg.mockResolvedValue({
      rows: [{ key: '小学', count: 10 }],
      groupCount: 9, isComplete: false, truncated: true, scanned: 2000,
      totalMatching: null, nullKeyCount: 0, nonNumericCount: 0, revision: 7, reasonCodes: ['scan_budget_stop'],
    });
    render(<AttributeFieldDetail field={catField} revision={7} refId="ref:schools" sessionId="sess-detail-test-0001" ownerToken="tok" onClose={() => undefined} />);
    await waitFor(() => expect(screen.getByTestId('attribute-field-agg').textContent).toContain('部分扫描'));
  });
});

describe('DataDeliveryDialog presetScope（加性参数）', () => {
  it('spec 携带预绑 scope + 披露行（不改既有全量行为）', async () => {
    vi.mock('@/lib/api/data-delivery', async (importOriginal) => {
      const actual = await importOriginal<typeof import('@/lib/api/data-delivery')>();
      return {
        ...actual,
        previewDataDelivery: vi.fn().mockResolvedValue({
          spec_fingerprint: 'fp-1',
          source: { kind: 'session_ref', label: '成都学校', row_count: 2, is_table: false, crs: 'EPSG:4326', crs_known: true, fields: [] },
          requested_format: { format: 'geojson', available: true, constrained: false },
          formats: [{ format: 'geojson', available: true, constrained: false }],
          estimated_rows: 2, estimated_bytes: 128, losses: [], blocking_issues: [],
          required_acknowledgments: [], scope_note: 'ids',
        }),
        listDeliveryJobs: vi.fn().mockResolvedValue([]),
        fetchDeliveryCapabilities: vi.fn().mockResolvedValue({ formats: [], limits: {}, writer_versions: {} }),
      };
    });
    const { DataDeliveryDialog } = await import('@/components/data-delivery/delivery-dialog');
    const { previewDataDelivery } = await import('@/lib/api/data-delivery');
    render(
      <DataDeliveryDialog
        open
        onClose={() => undefined}
        source={{ kind: 'session_ref', session_id: 'sess-detail-test-0001', ref: 'ref:schools' }}
        sourceLabel="成都学校"
        presetScope={{ type: 'ids', ids: ['a', 'b'], id_field: 'id' }}
        presetScopeNote="范围：所选行（2 行）"
      />,
    );
    expect(screen.getByTestId('delivery-preset-scope-note').textContent).toContain('所选行');
    fireEvent.click(screen.getByText(/预览/));
    await waitFor(() => expect(vi.mocked(previewDataDelivery)).toHaveBeenCalled());
    const spec = vi.mocked(previewDataDelivery).mock.calls[0][0];
    expect((spec as { scope?: unknown }).scope).toEqual({ type: 'ids', ids: ['a', 'b'], id_field: 'id' });
  });
});

describe('DataDeliveryDialog Escape 隔离（R2-C）', () => {
  it('Esc 只关闭交付对话框，不连锁折叠外层 Dock', async () => {
    const { DataDeliveryDialog } = await import('@/components/data-delivery/delivery-dialog');
    const onClose = vi.fn();
    const outerKey = vi.fn();
    render(<div onKeyDown={outerKey}><DataDeliveryDialog open onClose={onClose} source={{ kind: 'session_ref', session_id: 's', ref: 'ref:x' }} /></div>);
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(outerKey).not.toHaveBeenCalled();
  });
});
