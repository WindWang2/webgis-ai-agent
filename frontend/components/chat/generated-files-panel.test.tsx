import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { GeneratedFilesPanel } from './generated-files-panel';
import { downloadViaTicket, downloadWithTicketFallback } from '@/lib/api/authenticated-download';
import { getGeneratedFileDetail, listGeneratedFiles, type GeneratedFile, type GeneratedFileDetail } from '@/lib/api/generated-files';

vi.mock('@/lib/api/generated-files', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/api/generated-files')>(),
  listGeneratedFiles: vi.fn(),
  getGeneratedFileDetail: vi.fn(),
}));
vi.mock('@/lib/api/authenticated-download', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/api/authenticated-download')>(),
  downloadWithTicketFallback: vi.fn(),
  downloadViaTicket: vi.fn(),
}));

const list = vi.mocked(listGeneratedFiles);
const detail = vi.mocked(getGeneratedFileDetail);
const download = vi.mocked(downloadWithTicketFallback);
const viaTicket = vi.mocked(downloadViaTicket);
const panel = { sessionId: 'first', ownerToken: 'owner-a', messages: [], onBack: vi.fn() };
const map: GeneratedFile = {
  id: 'map', name: 'Zoning.png', format: 'png', source: 'export', created_at: 1700000000,
  download_url: '/api/v1/export/download/Zoning.png',
  status: 'ready', size_bytes: 1024, media_type: 'image/png', progress: null,
};
const report: GeneratedFile = {
  id: 'report', name: 'Atlas.pdf', format: 'pdf', source: 'report', created_at: null,
  download_url: null, status: 'pending', size_bytes: null, media_type: null, progress: 30,
};
const messages = [{
  id: 'reply', role: 'assistant', content: '[roads.csv](/api/v1/export/download/roads.csv)',
}];

beforeEach(() => {
  localStorage.clear();
  list.mockReset().mockResolvedValue([]);
  detail.mockReset();
  download.mockReset().mockResolvedValue('native');
  viaTicket.mockReset().mockResolvedValue(undefined);
  panel.onBack.mockClear();
});

describe('GeneratedFilesPanel', () => {
  it('focuses the back button, exposes an empty state, and returns to chat', async () => {
    render(<GeneratedFilesPanel {...panel} />);
    const back = screen.getByRole('button', { name: '返回聊天' });
    expect(back).toHaveFocus();
    expect(await screen.findByText('暂无文件')).toBeVisible();
    expect(list).toHaveBeenCalledWith('first', { ownerToken: 'owner-a', signal: expect.any(AbortSignal) });
    fireEvent.click(back);
    expect(panel.onBack).toHaveBeenCalledOnce();
  });

  it('sorts dated files first, then supports name sorting, case-insensitive search and format filtering', async () => {
    list.mockResolvedValue([report, map]);
    render(<GeneratedFilesPanel {...panel} />);
    await screen.findByText(map.name);
    const rows = () => screen.getAllByRole('listitem');
    expect(rows()[0]).toHaveTextContent(map.name);
    expect(rows()[0].querySelector('time')).toHaveAttribute('datetime', '2023-11-14T22:13:20.000Z');
    expect(within(rows()[1]).getByText('暂不可下载')).toBeVisible();
    expect(within(rows()[1]).queryByRole('button', { name: /下载/ })).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: '文件排序' }), { target: { value: 'name' } });
    expect(rows()[0]).toHaveTextContent(report.name);
    fireEvent.change(screen.getByRole('combobox', { name: '文件类型' }), { target: { value: 'PNG' } });
    expect(rows()).toHaveLength(1);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'ZONING' } });
    expect(rows()[0]).toHaveTextContent(map.name);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Atlas' } });
    expect(screen.getByText('没有匹配的文件')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: '清除筛选' }));
    expect(rows()).toHaveLength(2);
    expect(list).toHaveBeenCalledTimes(1);
  });

  it('keeps message files after a catalog failure, refreshes on demand, and does not refetch for streamed text', async () => {
    list.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce([map]);
    const view = render(<GeneratedFilesPanel {...panel} messages={messages} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('文件列表刷新失败');
    expect(screen.getByText('roads.csv')).toBeVisible();
    view.rerender(<GeneratedFilesPanel {...panel} messages={[{ ...messages[0], content: messages[0].content + ' Done.' }]} />);
    expect(list).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: '刷新文件列表' }));
    expect(await screen.findByText(map.name)).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('roads.csv')).toBeVisible();
    expect(list).toHaveBeenCalledTimes(2);
  });

  it('uses local message files without fetching a null session', async () => {
    render(<GeneratedFilesPanel {...panel} sessionId={null} messages={messages} />);
    expect(screen.getByText('roads.csv')).toBeVisible();
    expect(list).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: '刷新文件列表' })).toBeDisabled();
  });

  it('aborts an old session request and ignores its late response, including after switching credentials', async () => {
    let finish!: (files: GeneratedFile[]) => void;
    list.mockResolvedValueOnce([report]).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const view = render(<GeneratedFilesPanel {...panel} />);
    expect(await screen.findByText(report.name)).toBeVisible();
    view.rerender(<GeneratedFilesPanel {...panel} ownerToken="owner-b" />);
    expect(screen.queryByText(report.name)).not.toBeInTheDocument();
    expect(screen.getByText('正在加载文件…')).toBeVisible();
    const tokenRequest = list.mock.calls[1][1]?.signal;
    view.rerender(<GeneratedFilesPanel {...panel} sessionId="second" ownerToken="owner-b" />);
    expect(tokenRequest?.aborted).toBe(true);
    expect(await screen.findByText('暂无文件')).toBeVisible();
    await act(async () => finish([map]));
    expect(screen.queryByText(map.name)).not.toBeInTheDocument();
    expect(list.mock.calls.map(([session]) => session)).toEqual(['first', 'first', 'second']);
  });

  it('downloads with the session token, reports failure, and allows retry', async () => {
    list.mockResolvedValue([map]);
    download.mockRejectedValueOnce(new Error('forbidden'));
    render(<GeneratedFilesPanel {...panel} />);
    const button = await screen.findByRole('button', { name: '下载 Zoning.png' });
    fireEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('无法下载 Zoning.png');
    expect(download).toHaveBeenCalledWith(map.id, {
      url: map.download_url,
      fallbackFilename: map.name,
      ownerToken: 'owner-a',
      signal: expect.any(AbortSignal),
      sizeBytes: map.size_bytes,
      sessionId: null,
    });
    fireEvent.click(button);
    await waitFor(() => expect(button).toBeEnabled());
    expect(download).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });


  it('#qa25（E2）：票据 409/410 → typed 通知 + 一键重铸（重新铸票下载）', async () => {
    const { ApiError } = await import('@/lib/api/transport');
    list.mockResolvedValue([map]);
    download.mockRejectedValueOnce(new ApiError(409, 'Conflict', { detail: 'ticket version mismatch' }));
    render(<GeneratedFilesPanel {...panel} />);
    const button = await screen.findByRole('button', { name: '下载 Zoning.png' });
    fireEvent.click(button);
    // typed 通知（role=status 而非 alert）+ 重铸按钮在案
    const retry = await screen.findByTestId('files-retry-download');
    expect(retry).toHaveTextContent('重新获取');
    expect(screen.queryByRole('alert')).toBeNull();
    // 一键重铸：点击 → 再次下载（重新铸票），通知清除。
    download.mockResolvedValueOnce('native');
    fireEvent.click(retry);
    await waitFor(() => expect(download).toHaveBeenCalledTimes(2));
    expect(screen.queryByTestId('files-retry-download')).toBeNull();
    // 重铸按 id 从当前目录重取 file（非陈旧闭包快照）：第二次调用携带
    // 同一 file id——若目录已刷新（size/状态演进），走的是新对象。
    const [secondId, secondOpts] = download.mock.calls[1] as [string, { sizeBytes?: number | null }];
    expect(secondId).toBe(map.id);
    expect(secondOpts.sizeBytes).toBe(map.size_bytes);
  });

  it('shows lifecycle state and hides the download button for pending files', async () => {
    list.mockResolvedValue([{ ...report, status: 'pending', progress: 30 }, map]);
    render(<GeneratedFilesPanel {...panel} />);
    expect(await screen.findByText('生成中')).toBeVisible();
    expect(screen.queryByRole('button', { name: '下载 Atlas.pdf' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '下载 Zoning.png' })).toBeEnabled();
  });

  it('cancels an in-flight download when leaving the session', async () => {
    list.mockResolvedValue([map]);
    download.mockImplementation(() => new Promise(() => {}));
    const view = render(<GeneratedFilesPanel {...panel} />);
    fireEvent.click(await screen.findByRole('button', { name: '下载 Zoning.png' }));
    expect(screen.getByRole('button', { name: '正在下载 Zoning.png' })).toBeDisabled();
    view.unmount();
    expect(download.mock.calls[0][1]?.signal?.aborted).toBe(true);
  });

  it('keeps pins above the chosen sort, remembers them per session, and persists only unsigned keys', async () => {
    const signedReport = { ...report, download_url: '/api/v1/reports/123/download?signature=secret' };
    list.mockResolvedValue([map, signedReport]);
    const first = render(<GeneratedFilesPanel {...panel} />);
    const pin = await screen.findByRole('button', { name: '置顶 Atlas.pdf' });
    expect(screen.getAllByRole('listitem')[0]).toHaveTextContent(map.name);
    fireEvent.click(pin);
    expect(screen.getAllByRole('listitem')[0]).toHaveTextContent(report.name);
    expect(screen.getByRole('button', { name: '取消置顶 Atlas.pdf' })).toHaveAttribute('aria-pressed', 'true');
    expect(localStorage.length).toBe(1);
    const key = localStorage.key(0)!;
    expect(key).not.toContain('owner-a');
    expect(JSON.parse(localStorage.getItem(key)!)).toEqual(['/api/v1/reports/123/download']);
    first.unmount();

    list.mockResolvedValue([map, { ...signedReport, download_url: '/api/v1/reports/123/download?signature=renewed' }]);
    const second = render(<GeneratedFilesPanel {...panel} />);
    expect(await screen.findByRole('button', { name: '取消置顶 Atlas.pdf' })).toBeVisible();
    expect(screen.getAllByRole('listitem')[0]).toHaveTextContent(report.name);
    second.rerender(<GeneratedFilesPanel {...panel} sessionId="second" />);
    expect(await screen.findByRole('button', { name: '置顶 Atlas.pdf' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getAllByRole('listitem')[0]).toHaveTextContent(map.name);
    second.rerender(<GeneratedFilesPanel {...panel} />);
    fireEvent.click(await screen.findByRole('button', { name: '取消置顶 Atlas.pdf' }));
    expect(screen.getAllByRole('listitem')[0]).toHaveTextContent(map.name);
    expect(localStorage.getItem(key)).toBeNull();
  });

  it('supports pinning on the page when browser storage is unavailable', async () => {
    list.mockResolvedValue([report, map]);
    vi.mocked(localStorage.getItem).mockImplementationOnce(() => { throw new Error('unavailable'); });
    vi.mocked(localStorage.setItem).mockImplementationOnce(() => { throw new Error('unavailable'); });
    render(<GeneratedFilesPanel {...panel} />);
    fireEvent.click(await screen.findByRole('button', { name: '置顶 Atlas.pdf' }));
    expect(screen.getByRole('button', { name: '取消置顶 Atlas.pdf' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getAllByRole('listitem')[0]).toHaveTextContent(report.name);
  });

  it('expands a batch group, renders members with version/status, and downloads a ticket-only member', async () => {
    const batchFile: GeneratedFile = {
      id: 'batch:9', name: 'suitability', format: '', source: 'batch',
      created_at: 1700000000, download_url: null, status: 'ready',
      size_bytes: null, media_type: null, progress: null,
    };
    const batchDetail: GeneratedFileDetail = {
      id: 'batch:9', name: 'suitability', format: '', source: 'batch',
      media_type: null, created_at: 1700000000, download_url: null,
      lifecycle: { status: 'ready', progress: null, progress_message: null, error_code: null },
      evidence: { attestation: 'stat_only', size_bytes: null, sha256: null },
      capabilities: { download: true, range_requests: true, native_ticket: true, preview: [] },
      provenance: { kind: 'batch', authority_id: '9', revision: 2, mapspec_revision: null },
      members: [
        {
          id: 'batch:9:0', name: 'r1.png', role: 'data', size_bytes: 2048,
          sha256: 'a'.repeat(64), media_type: 'image/png', download_url: null,
          status: 'ready', error_code: null, alias_of: null,
        },
        {
          id: 'batch:9:1', name: 'child.png', role: 'data', size_bytes: 1024,
          sha256: null, media_type: 'image/png',
          download_url: '/api/v1/export/download/child.png',
          status: 'ready', error_code: null, alias_of: null,
        },
      ],
      versions: [],
    };
    list.mockResolvedValue([batchFile]);
    detail.mockResolvedValue(batchDetail);
    render(<GeneratedFilesPanel {...panel} />);
    const expand = await screen.findByRole('button', { name: '展开成员' });
    expect(expand).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(expand);
    expect(detail).toHaveBeenCalledWith('batch:9', {
      ownerToken: 'owner-a', sessionId: 'first', signal: expect.any(AbortSignal),
    });
    // 成员名/版本/大小渲染。
    expect(await screen.findByText('r1.png')).toBeVisible();
    expect(screen.getByText('版本 r2')).toBeVisible();
    expect(screen.getByText('2 KB')).toBeVisible();
    // ticket-only 成员（无既有 URL）走铸票通道。
    fireEvent.click(screen.getByRole('checkbox', { name: '选择 r1.png' }));
    fireEvent.click(screen.getByRole('button', { name: '下载 r1.png' }));
    await waitFor(() => expect(viaTicket).toHaveBeenCalledWith('batch:9:0', {
      ownerToken: 'owner-a', sessionId: 'first', filename: 'r1.png',
      signal: expect.any(AbortSignal),
    }));
    expect(await screen.findByText('已开始下载 r1.png')).toBeVisible();
  });

  it('marks unavailable members honestly: status text, no checkbox, no download button', async () => {
    const temporalGroup: GeneratedFile = {
      id: 'temporal:t1', name: 'temporal_t1', format: 'gif', source: 'temporal',
      created_at: 1700000000, download_url: null, status: 'pending',
      size_bytes: null, media_type: null, progress: 30,
    };
    list.mockResolvedValue([temporalGroup]);
    detail.mockResolvedValue({
      id: 'temporal:t1', name: 'temporal_t1', format: '', source: 'temporal',
      media_type: null, created_at: 1700000000, download_url: null,
      lifecycle: { status: 'unavailable', progress: null, progress_message: null, error_code: null },
      evidence: { attestation: 'none', size_bytes: null, sha256: null },
      capabilities: { download: false, range_requests: false, native_ticket: false, preview: [] },
      provenance: { kind: 'temporal', authority_id: 't1', revision: null, mapspec_revision: null },
      members: [{
        id: 'temporal:t1:animation', name: 'anim.gif', role: 'data',
        size_bytes: 512, sha256: null, media_type: 'image/gif',
        download_url: null, status: 'unavailable', error_code: 'bytes_missing',
        alias_of: null,
      }],
      versions: [],
    });
    render(<GeneratedFilesPanel {...panel} />);
    fireEvent.click(await screen.findByRole('button', { name: '展开成员' }));
    expect(await screen.findByText('anim.gif')).toBeVisible();
    expect(screen.queryByRole('checkbox', { name: '选择 anim.gif' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '下载 anim.gif' })).not.toBeInTheDocument();
    const memberList = screen.getByRole('list', { name: 'temporal_t1 的成员' });
    expect(within(memberList).getByText('暂不可下载')).toBeVisible();
  });
});
