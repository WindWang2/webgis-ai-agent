/**
 * F367（F04#6）回归：数据交付对话框的打开代次守卫。
 *
 * 调用方常驻挂载本组件，关闭只是把 source 置空，重开复用同一实例。此前
 * submitDataDelivery 返回后无条件创建新 controller 并轮询、setJob(view)——
 * 提交源 A 后在响应前关闭并以源 B 重开，A 的迟到响应会在 B 界面显示 A 的
 * 任务状态与下载入口；直接换源时在飞轮询也不会被作废。
 */
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { DataDeliveryDialog } from './delivery-dialog';
import { useToastStore } from '@/components/ui/toast';
import type { DeliveryJobView, DeliveryPreview } from '@/lib/api/data-delivery';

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
vi.mock('@/lib/api/jobs', () => ({ cancelJob: vi.fn() }));
vi.mock('@/lib/api/authenticated-download', () => ({ downloadWithAuth: vi.fn() }));

const sourceA = { kind: 'session_ref' as const, session_id: 'sess-1', ref: 'ref:data-fabric-aaa' };
const sourceB = { kind: 'session_ref' as const, session_id: 'sess-1', ref: 'ref:data-fabric-bbb' };

function previewStub(): DeliveryPreview {
  return {
    spec_fingerprint: 'fp-1',
    source: {
      kind: 'session_ref',
      label: 'ref',
      content_fingerprint: 'sha',
      row_count: 3,
      is_table: false,
      crs: 'EPSG:4326',
      crs_known: true,
      fields: [{ name: 'name', inferred_type: 'str' }],
    },
    requested_format: { format: 'geojson', available: true, constrained: false, reason: null, notes: [] },
    formats: [],
    estimated_rows: 3,
    estimated_bytes: 2700,
    losses: [],
    blocking_issues: [],
    required_acknowledgments: [],
  };
}

function completedJob(jobId: string, filename: string): DeliveryJobView {
  return {
    job_id: jobId,
    status: 'completed',
    progress: 100,
    format: 'geojson',
    filename,
    receipt: {
      delivery_id: `d-${jobId}`, job_id: jobId, format: 'geojson', status: 'completed',
      filename, members: [], row_count: 3, bytes_total: 900,
      crs: { transformed: false }, losses_applied: [], scope: {},
      source: {}, writer_versions: {},
    },
    download_url: `/api/v1/data-delivery/jobs/${jobId}/download`,
  } as DeliveryJobView;
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

const submitBtn = () => screen.getByText('确认损失并交付') as HTMLButtonElement;

/** 预览 → 提交（等到提交请求真正发出）。 */
async function previewAndSubmit(label: string) {
  const user = userEvent.setup();
  await user.click(screen.getByText('预览交付'));
  await waitFor(() => expect(submitBtn()).toBeTruthy());
  const before = submitMock.mock.calls.length;
  await user.click(submitBtn());
  await waitFor(() => expect(submitMock.mock.calls.length).toBe(before + 1));
  expect(screen.getByText(label)).toBeTruthy();
}

beforeEach(() => {
  previewMock.mockReset();
  submitMock.mockReset();
  listMock.mockReset();
  getJobMock.mockReset();
  listMock.mockResolvedValue([]);
  previewMock.mockResolvedValue(previewStub());
  useToastStore.setState({ toasts: [] });
});

describe('F367 F04#6 · DataDeliveryDialog 打开代次', () => {
  it('提交源 A 后在响应前关闭并以源 B 重开：A 的迟到响应不在 B 轮询/显示回执与下载', async () => {
    const submitA = deferred<{ job_id: string; status: string; idempotent_reuse: boolean; message: string }>();
    submitMock.mockReturnValue(submitA.promise);
    getJobMock.mockResolvedValue(completedJob('job-A', 'a-delivery'));
    const { rerender } = render(
      <DataDeliveryDialog open onClose={() => {}} source={sourceA} sourceLabel="源 A" />,
    );
    await previewAndSubmit('源 A');
    expect(submitMock).toHaveBeenCalledTimes(1);
    expect((submitMock.mock.calls[0][0] as { source: typeof sourceA }).source).toEqual(sourceA);
    expect(screen.getByText('交付中…')).toBeTruthy();

    // 关闭（调用方仅把 source 置空）并以源 B 重开：同一组件实例被复用。
    rerender(<DataDeliveryDialog open={false} onClose={() => {}} source={null} />);
    rerender(<DataDeliveryDialog open onClose={() => {}} source={sourceB} sourceLabel="源 B" />);
    await waitFor(() => expect(screen.getByText('源 B')).toBeTruthy());

    await act(async () => {
      submitA.resolve({ job_id: 'job-A', status: 'running', idempotent_reuse: false, message: '' });
    });

    // 旧实现：无条件新建 controller 轮询 job-A 并 setJob → B 界面出现 A 的状态/下载。
    expect(getJobMock).not.toHaveBeenCalled();
    expect(screen.queryByText('下载')).toBeNull();
    expect(screen.queryByText(/a-delivery/)).toBeNull();
    expect(screen.queryByText(/completed/)).toBeNull();
    // 任务确已提交到服务端：提交成功提示仍然告知（可去历史/任务中心查看）。
    expect(useToastStore.getState().toasts.some((t) => t.message.includes('已提交交付任务'))).toBe(true);

    // 新源对话框不被旧提交卡在「交付中」：B 可正常预览并提交自己的任务。
    submitMock.mockResolvedValue({ job_id: 'job-B', status: 'running', idempotent_reuse: false, message: 'ok' });
    getJobMock.mockResolvedValue({ ...completedJob('job-B', 'b-delivery'), status: 'running', download_url: null });
    const user = userEvent.setup();
    await user.click(screen.getByText('预览交付'));
    await waitFor(() => expect(submitBtn()).toBeTruthy());
    expect(submitBtn().disabled).toBe(false);
    await user.click(submitBtn());
    await waitFor(() => expect(submitMock).toHaveBeenCalledTimes(2));
    expect((submitMock.mock.calls[1][0] as { source: typeof sourceB }).source).toEqual(sourceB);
  });

  it('直接换源（A→B）时在飞轮询被作废：A 的任务状态不再写进 B', async () => {
    submitMock.mockResolvedValue({ job_id: 'job-A', status: 'running', idempotent_reuse: false, message: 'ok' });
    const pollA = deferred<DeliveryJobView>();
    getJobMock.mockReturnValue(pollA.promise);
    const { rerender } = render(
      <DataDeliveryDialog open onClose={() => {}} source={sourceA} sourceLabel="源 A" />,
    );
    await previewAndSubmit('源 A');
    await waitFor(() => expect(getJobMock).toHaveBeenCalledWith('job-A'));

    rerender(<DataDeliveryDialog open onClose={() => {}} source={sourceB} sourceLabel="源 B" />);
    await waitFor(() => expect(screen.getByText('源 B')).toBeTruthy());

    await act(async () => {
      pollA.resolve(completedJob('job-A', 'a-delivery'));
    });
    // 旧实现：换源不 abort 轮询，循环里的 setJob(view) 把 A 的任务写进 B。
    expect(screen.queryByText('下载')).toBeNull();
    expect(screen.queryByText(/a-delivery/)).toBeNull();
    expect(screen.queryByText(/completed/)).toBeNull();
  });

  it('同一代次内的提交照常轮询并渲染回执与下载（守卫不过度）', async () => {
    submitMock.mockResolvedValue({ job_id: 'job-A', status: 'running', idempotent_reuse: false, message: 'ok' });
    getJobMock.mockResolvedValue(completedJob('job-A', 'a-delivery'));
    render(<DataDeliveryDialog open onClose={() => {}} source={sourceA} sourceLabel="源 A" />);
    await previewAndSubmit('源 A');
    await waitFor(() => expect(screen.getByText('下载')).toBeTruthy());
    expect(screen.getByText(/completed/)).toBeTruthy();
    expect(getJobMock).toHaveBeenCalledWith('job-A');
    await waitFor(() =>
      expect(useToastStore.getState().toasts.some((t) => t.message.includes('交付完成'))).toBe(true));
  });
});
