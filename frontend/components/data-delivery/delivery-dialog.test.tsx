/**
 * 数据交付对话框接线测试（G18 WP10）。
 *
 * 覆盖：源展示、格式选择、预览（损失/阻断）、损失确认提交、回执渲染。
 * API 客户端打桩（mock 只替代网络边界；被测的是组件接线与诚实性呈现）。
 */
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { DataDeliveryDialog } from './delivery-dialog';
import { useToastStore } from '@/components/ui/toast';
import type { DeliveryPreview } from '@/lib/api/data-delivery';

const previewMock = vi.hoisted(() => vi.fn());
const submitMock = vi.hoisted(() => vi.fn());
const listMock = vi.hoisted(() => vi.fn());
const getJobMock = vi.hoisted(() => vi.fn());

vi.mock('@/lib/api/data-delivery', () => ({
  previewDataDelivery: previewMock,
  submitDataDelivery: submitMock,
  listDeliveryJobs: listMock,
  getDeliveryJob: getJobMock,
  fetchDeliveryCapabilities: vi.fn(),
}));

const source = {
  kind: 'session_ref' as const,
  session_id: 'sess-1',
  ref: 'ref:data-fabric-abc',
};

function previewStub(overrides: Partial<DeliveryPreview> = {}): DeliveryPreview {
  return {
    spec_fingerprint: 'fp-1',
    source: {
      kind: 'session_ref',
      label: 'ref:data-fabric-abc',
      content_fingerprint: 'sha',
      row_count: 3,
      is_table: false,
      crs: 'EPSG:4326',
      crs_known: true,
      fields: [{ name: 'name', inferred_type: 'str' }],
    },
    requested_format: {
      format: 'geojson',
      available: true,
      constrained: false,
      reason: null,
      notes: [],
    },
    formats: [],
    estimated_rows: 3,
    estimated_bytes: 2700,
    losses: [
      { code: 'nested_value_json_encoded', message: '嵌套字段按 JSON 字符串编码', requires_ack: false },
    ],
    blocking_issues: [],
    required_acknowledgments: [],
    ...overrides,
  };
}

beforeEach(() => {
  previewMock.mockReset();
  submitMock.mockReset();
  listMock.mockReset();
  getJobMock.mockReset();
  listMock.mockResolvedValue([]);
  useToastStore.setState({ toasts: [] });
});

describe('DataDeliveryDialog', () => {
  it('renders source label and preview losses honestly', async () => {
    previewMock.mockResolvedValue(previewStub());
    render(
      <DataDeliveryDialog open onClose={() => {}} source={source} sourceLabel="首都设施" />,
    );
    expect(screen.getByText('首都设施')).toBeTruthy();
    await userEvent.click(screen.getByText('预览交付'));
    await waitFor(() => expect(screen.getByText(/嵌套字段按 JSON 字符串编码/)).toBeTruthy());
    // 无阻断项 → 提交按钮出现
    expect(screen.getByText('确认损失并交付')).toBeTruthy();
  });

  it('shows blocking issues and hides submit when source lacks CRS', async () => {
    previewMock.mockResolvedValue(previewStub({
      blocking_issues: [
        { code: 'MISSING_SOURCE_CRS', message: '源数据没有 CRS 标注，拒绝默认按 EPSG:4326 解释', requires_ack: false },
      ],
    }));
    render(<DataDeliveryDialog open onClose={() => {}} source={source} />);
    await userEvent.click(screen.getByText('预览交付'));
    await waitFor(() =>
      expect(screen.getByText(/拒绝默认按 EPSG:4326 解释/)).toBeTruthy());
    expect(screen.queryByText('确认损失并交付')).toBeNull();
  });

  it('submits with the preview required acknowledgments', async () => {
    previewMock.mockResolvedValue(previewStub({
      required_acknowledgments: ['crs_label_unknown'],
    }));
    submitMock.mockResolvedValue({ job_id: '7', status: 'running', idempotent_reuse: false, message: 'ok' });
    const { listDeliveryJobs } = await import('@/lib/api/data-delivery');
    (listDeliveryJobs as unknown as { mockResolvedValue: (v: unknown) => void })
      .mockResolvedValue([]);
    render(<DataDeliveryDialog open onClose={() => {}} source={source} />);
    await userEvent.click(screen.getByText('预览交付'));
    await waitFor(() => expect(screen.getByText('确认损失并交付')).toBeTruthy());
    await userEvent.click(screen.getByText('确认损失并交付'));
    await waitFor(() =>
      expect(submitMock).toHaveBeenCalledWith(
        expect.anything(),
        ['crs_label_unknown'],
        undefined,
      ));
  });

  it('recovers history list from server state', async () => {
    previewMock.mockResolvedValue(previewStub());
    listMock.mockResolvedValue([
      {
        job_id: '12',
        status: 'completed',
        progress: 100,
        format: 'geojson',
        filename: '首都设施',
        receipt: {
          delivery_id: 'd1', job_id: '12', format: 'geojson', status: 'completed',
          filename: '首都设施', members: [], row_count: 3, bytes_total: 900,
          crs: { transformed: false }, losses_applied: [], scope: {},
          source: {}, writer_versions: {},
        },
        download_url: '/api/v1/data-delivery/jobs/12/download',
      },
    ]);
    render(<DataDeliveryDialog open onClose={() => {}} source={source} />);
    await waitFor(() => expect(screen.getByText('历史交付')).toBeTruthy());
    expect(screen.getByText(/首都设施 · completed/)).toBeTruthy();
  });

  it('never puts a non-numeric precision (NaN) into the preview spec', async () => {
    // 全量 test:ci（maxWorkers=2）负载下默认 1s waitFor 会超时——显式放宽，
    // 断言语义不变，只消除负载敏感性。
    const LOAD_TIMEOUT = { timeout: 10_000, interval: 50 };
    previewMock.mockResolvedValue(previewStub());
    render(<DataDeliveryDialog open onClose={() => {}} source={source} />);
    const precisionInput = screen.getByPlaceholderText('留空 = 全精度');
    await userEvent.type(precisionInput, 'abc');
    await userEvent.click(screen.getByText('预览交付'));
    await waitFor(() => expect(previewMock).toHaveBeenCalled(), LOAD_TIMEOUT);
    const specArg = previewMock.mock.calls[0][0] as { crs?: Record<string, unknown> };
    expect(specArg.crs?.coordinate_precision).toBeUndefined();

    // 合法整数仍应原样下发
    await userEvent.clear(precisionInput);
    await userEvent.type(precisionInput, '9');
    // 慢负载下点击可能早于受控 state 提交（读到上一版 spec，precision 为空）；
    // 以受控 input 的 value 作为提交完成的确定性信号，并等首轮预览结束。
    await waitFor(() => expect((precisionInput as HTMLInputElement).value).toBe('9'), LOAD_TIMEOUT);
    await waitFor(() => expect(screen.getByText('预览交付')).not.toBeDisabled(), LOAD_TIMEOUT);
    await userEvent.click(screen.getByText('预览交付'));
    await waitFor(() => expect(previewMock).toHaveBeenCalledTimes(2), LOAD_TIMEOUT);
    const validSpecArg = previewMock.mock.calls[1][0] as { crs?: Record<string, unknown> };
    expect(validSpecArg.crs?.coordinate_precision).toBe(9);
  });

  it.each([
    // 逐键过滤语义（onChange 每个键独立校验 /^\d+$/）：非数字键被丢弃、
    // 数字键保留 —— '-3' 落 '3'、'2.5' 落 '25'，纯非数字输入落 ''。
    ['letters', 'abc', ''],
    ['negative', '-3', '3'],
    ['decimal', '2.5', '25'],
    ['infinity-word', 'Infinity', ''],
    ['nan-word', 'NaN', ''],
  ])('digit-filters precision input (%s): spec never sees NaN/Infinity/negative', async (_label, raw, expectedValue) => {
    // 契约钉扎（NaN 防线参数化）：不管键盘输入形态多脏，state 只可能是
    // 纯数字串，spec 的 coordinate_precision 只能是未定义或非负有限整数
    // —— Number(纯数字串) 不可能产出 NaN/Infinity，JSON 序列化不可能
    // 把 precision 丢成 null。
    const LOAD_TIMEOUT = { timeout: 10_000, interval: 50 };
    previewMock.mockResolvedValue(previewStub());
    render(<DataDeliveryDialog open onClose={() => {}} source={source} />);
    const precisionInput = screen.getByPlaceholderText('留空 = 全精度');
    await userEvent.type(precisionInput, raw);
    // 受控 value = 逐键过滤后的残留（非数字键不进 state）。
    expect((precisionInput as HTMLInputElement).value).toBe(expectedValue);
    await userEvent.click(screen.getByText('预览交付'));
    await waitFor(() => expect(previewMock).toHaveBeenCalled(), LOAD_TIMEOUT);
    const specArg = previewMock.mock.calls[0][0] as { crs?: Record<string, unknown> };
    const p = specArg.crs?.coordinate_precision;
    if (p !== undefined) {
      expect(Number.isInteger(p)).toBe(true);
      expect(Number.isFinite(p)).toBe(true);
      expect(p).toBeGreaterThanOrEqual(0);
    }
  });

  it('toasts a polling failure instead of silently swallowing it', async () => {
    previewMock.mockResolvedValue(previewStub());
    submitMock.mockResolvedValue({
      job_id: '7', status: 'running', idempotent_reuse: false, message: 'ok',
    });
    getJobMock.mockRejectedValue(new Error('boom'));
    render(<DataDeliveryDialog open onClose={() => {}} source={source} />);
    await userEvent.click(screen.getByText('预览交付'));
    await waitFor(() => expect(screen.getByText('确认损失并交付')).toBeTruthy());
    await userEvent.click(screen.getByText('确认损失并交付'));
    await waitFor(() =>
      expect(
        useToastStore.getState().toasts.some(
          (toast) => toast.type === 'error' && toast.message.includes('操作失败'),
        ),
      ).toBe(true));
  });

  it('invalidates a stale preview after a spec-affecting change', async () => {
    previewMock.mockResolvedValue(previewStub({
      required_acknowledgments: ['nested_value_json_encoded'],
    }));
    render(<DataDeliveryDialog open onClose={() => {}} source={source} />);
    await userEvent.click(screen.getByText('预览交付'));
    await waitFor(() => expect(screen.getByText('确认损失并交付')).toBeTruthy());
    await userEvent.selectOptions(screen.getByRole('combobox'), 'gpkg');
    await waitFor(() => expect(screen.queryByText('确认损失并交付')).toBeNull());
    expect(previewMock).toHaveBeenCalledTimes(1);
  });
});
