/**
 * 成图验收 API 客户端测试（GOAL-20261128-03 WP5）：请求形状/端点契约/
 * base64 产物上行（transport mock 隔离 —— 客户端自身契约是被测对象）。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';

const apiFetch = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock('./transport', () => ({ apiFetch: apiFetch.apiFetch }));

import {
  diffAcceptanceReports,
  fetchAcceptance,
  previewAcceptance,
  verifyAcceptanceArtifact,
} from './cartography-acceptance';

beforeEach(() => {
  vi.clearAllMocks();
});

describe('fetchAcceptance', () => {
  it('GET 无 frame 时无查询串，frame 时带 frame_id', async () => {
    apiFetch.apiFetch.mockResolvedValue({
      report: { items: [], summary: {} },
      format_support: [],
      work_id: 'rw-1-x',
      work_fingerprint: 'fp',
    });
    await fetchAcceptance('sess-1');
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      '/api/v1/chat/sessions/sess-1/cartography-acceptance',
    );
    await fetchAcceptance('sess-1', 'frame-7');
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      '/api/v1/chat/sessions/sess-1/cartography-acceptance?frame_id=frame-7',
    );
  });

  it('会话 id 经 URL 编码（注入防御）', async () => {
    apiFetch.apiFetch.mockResolvedValue({ report: { items: [] } });
    await fetchAcceptance('a/b?c');
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      '/api/v1/chat/sessions/a%2Fb%3Fc/cartography-acceptance',
    );
  });
});

describe('previewAcceptance', () => {
  it('POST formats 列表，响应透传（artifacts 恒空由服务端保证）', async () => {
    apiFetch.apiFetch.mockResolvedValue({
      plans: [], unsupported_formats: [], artifacts: [],
    });
    await previewAcceptance('sess-1', ['vector_svg', 'mixed']);
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      '/api/v1/chat/sessions/sess-1/cartography-acceptance/preview-check',
      expect.objectContaining({ method: 'POST' }),
    );
    expect(apiFetch.apiFetch.mock.calls[0][1].body).toEqual({
      formats: ['vector_svg', 'mixed'],
    });
  });
});

describe('verifyAcceptanceArtifact', () => {
  it('产物字节 base64 上行 + expected_revision 透传', async () => {
    apiFetch.apiFetch.mockResolvedValue({
      format: 'png', ok: true, checksum: 'sha256:x', size_bytes: 4, rows: [],
    });
    const blob = new Blob([new Uint8Array([0x89, 0x50, 0x4e, 0x47])],
      { type: 'image/png' });
    await verifyAcceptanceArtifact('sess-1', 'png', blob, 7);
    const call = apiFetch.apiFetch.mock.calls[0];
    expect(call[0]).toBe(
      '/api/v1/chat/sessions/sess-1/cartography-acceptance/verify-artifact');
    const body = call[1].body as { format: string; data_b64: string; expected_revision?: number };
    expect(body.format).toBe('png');
    expect(body.expected_revision).toBe(7);
    // base64 往返必须还原原始字节（产物字节无损上行）。
    expect(typeof body.data_b64).toBe('string');
    const decoded = Buffer.from(body.data_b64, 'base64');
    expect([...decoded]).toEqual([0x89, 0x50, 0x4e, 0x47]);
  });
});

describe('diffAcceptanceReports', () => {
  it('POST before/after 两份报告', async () => {
    apiFetch.apiFetch.mockResolvedValue({ comparable: true, resolved: [] });
    const before = { mapspec_revision: 3 } as never;
    const after = { mapspec_revision: 3 } as never;
    await diffAcceptanceReports('sess-1', before, after);
    expect(apiFetch.apiFetch.mock.calls[0][1].body).toEqual({
      before, after,
    });
  });
});

/* ══ GOAL-20261129-04：修复事务面请求形状 ══ */
import {
  applyRemediation,
  planRemediation,
  previewRemediation,
  rejectRemediation,
} from './cartography-acceptance';

describe('remediation api', () => {
  it('planRemediation POST finding_ids（会话 id URL 编码）', async () => {
    apiFetch.apiFetch.mockResolvedValue({ plan_id: 'remed-x' });
    await planRemediation('a/b', ['layout:required_component:legend']);
    const [url, init] = apiFetch.apiFetch.mock.calls[0];
    expect(url).toBe(
      '/api/v1/chat/sessions/a%2Fb/cartography-remediation/plan');
    expect(init.method).toBe('POST');
    expect(init.body).toEqual({
      finding_ids: ['layout:required_component:legend'],
    });
  });

  it('previewRemediation POST plan_id + candidate_ids', async () => {
    apiFetch.apiFetch.mockResolvedValue({ previews: [], refusals: [] });
    await previewRemediation('sess-1', 'remed-x', ['cand:1']);
    expect(apiFetch.apiFetch.mock.calls[0][1].body).toEqual({
      plan_id: 'remed-x', candidate_ids: ['cand:1'],
    });
  });

  it('applyRemediation 透传 approved / 子集 / CAS 基线（缺省省略键）', async () => {
    apiFetch.apiFetch.mockResolvedValue({ applied: [] });
    await applyRemediation('sess-1', 'remed-x', {
      approved: true, candidateIds: ['cand:1'], expectedRevision: 3,
    });
    expect(apiFetch.apiFetch.mock.calls[0][1].body).toEqual({
      plan_id: 'remed-x', approved: true,
      candidate_ids: ['cand:1'], expected_revision: 3,
    });
    await applyRemediation('sess-1', 'remed-x', { approved: false });
    expect(apiFetch.apiFetch.mock.calls[1][1].body).toEqual({
      plan_id: 'remed-x', approved: false,
    });
  });

  it('rejectRemediation POST plan_id + reason', async () => {
    apiFetch.apiFetch.mockResolvedValue({ rejected: true });
    await rejectRemediation('sess-1', 'remed-x', 'user wants manual');
    expect(apiFetch.apiFetch.mock.calls[0][1].body).toEqual({
      plan_id: 'remed-x', reason: 'user wants manual',
    });
  });
});
