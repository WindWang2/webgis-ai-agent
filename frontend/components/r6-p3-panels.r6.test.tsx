/**
 * R6 #2537 面板组件回归：
 * F420 readiness 要素数/字段数各行其是（静态说明 + 数值）；
 * F418 发布预览后改勾选使预览失效，必须重新预览才能建草稿/发布；
 * F418 follow-up 发布闸核对「草稿内容 ⊆ 最新预览」（改勾选 → 重新预览 → 仍不得发布旧草稿）；
 * F426 AcceptancePanel 透传 ownerToken 给验收与修复 API。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { setSessionIdentity } from '@/lib/store/session-identity';

const readinessApi = vi.hoisted(() => ({ fetchDatasetReadiness: vi.fn() }));
vi.mock('@/lib/api/dataset-readiness', () => readinessApi);

const pubApi = vi.hoisted(() => ({
  createPublicationDraft: vi.fn(),
  getPublication: vi.fn(),
  listSessionPublications: vi.fn(),
  mintPublicationLink: vi.fn(),
  previewPublication: vi.fn(),
  publishPublication: vi.fn(),
  revokePublication: vi.fn(),
  revokePublicationLink: vi.fn(),
}));
vi.mock('@/lib/api/publication-authoring', () => pubApi);

const accApi = vi.hoisted(() => ({
  fetchAcceptance: vi.fn(),
  planRemediation: vi.fn(),
  previewRemediation: vi.fn(),
  applyRemediation: vi.fn(),
  rejectRemediation: vi.fn(),
}));
vi.mock('@/lib/api/cartography-acceptance', () => accApi);

vi.mock('@/lib/i18n/useT', () => ({
  useT: () => (key: string, params?: Record<string, unknown>) => {
    if (key === 'refs.featureCountLabel') return '要素数';
    if (key === 'refs.fieldCountLabel') return '字段数';
    let out = key;
    for (const [k, v] of Object.entries(params ?? {})) {
      out = out.replace(`{{${k}}}`, String(v));
    }
    return out;
  },
}));

import { ReadinessPanel } from './readiness/readiness-panel';
import { PublicationPanel } from './sidebar/publication-panel';
import { AcceptancePanel } from './sidebar/project/acceptance-panel';

afterEach(() => {
  cleanup();
  setSessionIdentity(undefined, undefined);
});

beforeEach(() => {
  vi.clearAllMocks();
  setSessionIdentity('sess-1', 'tok-1');
});

describe('F420: ReadinessPanel 要素数行文案', () => {
  it('feature_count=123、field_count=4：要素数行与字段数行各自是「说明 + 数值」，不出现同一短语左右各一次', async () => {
    readinessApi.fetchDatasetReadiness.mockResolvedValue({
      verdict: 'ready',
      reason_codes: [],
      evidence_tiers: { quality: 'exact' },
      preflight: { gaps: [] },
      refs: [{
        ref: 'ref:abc', alias: 'roads', read_status: 'ok', crs: 'EPSG:4326',
        feature_count: 123, field_count: 4, has_time_field: false, coverage: null,
      }],
      roles: [],
    });
    render(<ReadinessPanel />);
    const featureRow = await screen.findByTestId('readiness-feature-count');
    expect(featureRow).toHaveTextContent('要素数');
    expect(featureRow).toHaveTextContent('123');
    expect(screen.getByTestId('readiness-field-count')).toHaveTextContent('字段数');
    expect(screen.getByTestId('readiness-field-count')).toHaveTextContent('4');
    // 同一短语不再左右各渲染一次（#2554 的字面修法会显示「123 要素 | 123 要素」）。
    expect(screen.queryByText('123 要素')).not.toBeInTheDocument();
    expect(screen.queryByText('4 字段')).not.toBeInTheDocument();
  });
});

describe('F418: PublicationPanel 勾选变化使预览失效', () => {
  const plan = {
    title: 'Plan',
    spec_valid: true,
    blockers: [],
    layers: [{
      layer_id: 'L1', title: 'Layer 1', projectable: true, feature_count: 3,
      candidate_fields: ['name', 'secret'], blocker: null,
    }],
  };

  it('预览后取消勾选敏感字段 → 显示失效提示、禁用并拦截建草稿；重新预览后放行且按新勾选发送', async () => {
    pubApi.previewPublication.mockResolvedValue(plan);
    pubApi.listSessionPublications.mockResolvedValue([]);
    pubApi.createPublicationDraft.mockResolvedValue({
      id: 'pub-1', session_id: 'sess-1', title: 'Plan', status: 'draft', version: 1,
      has_share_link: false, access_policy: 'private', materialized: false, blockers: [],
    });
    render(<PublicationPanel />);

    fireEvent.click(screen.getByRole('button', { name: 'author.previewPlan' }));
    const secretBox = await screen.findByLabelText('secret') as HTMLInputElement;
    expect(secretBox.checked).toBe(true);

    // 预览后取消勾选 secret
    fireEvent.click(secretBox);
    expect(screen.getByTestId('publication-plan-stale')).toBeInTheDocument();
    const draftBtn = screen.getByRole('button', { name: 'author.createDraft' }) as HTMLButtonElement;
    expect(draftBtn.disabled).toBe(true);
    fireEvent.click(draftBtn);
    expect(pubApi.createPublicationDraft).not.toHaveBeenCalled();

    // 重新预览（使用新选择）→ 失效提示消失、按钮恢复
    fireEvent.click(screen.getByRole('button', { name: 'author.previewPlan' }));
    await waitFor(() => {
      expect(screen.queryByTestId('publication-plan-stale')).not.toBeInTheDocument();
    });
    expect(draftBtn.disabled).toBe(false);

    fireEvent.click(draftBtn);
    await waitFor(() => {
      expect(pubApi.createPublicationDraft).toHaveBeenCalledTimes(1);
    });
    const draftBody = pubApi.createPublicationDraft.mock.calls[0][1] as { field_whitelists?: Record<string, string[]> };
    // secret 已取消勾选 → 不在 field_whitelists.L1 中（不误带敏感字段）
    expect(draftBody.field_whitelists?.L1 ?? []).not.toContain('secret');
  });
});

describe('F418 follow-up: PublicationPanel 发布闸核对草稿内容被最新预览覆盖', () => {
  const layer = (whitelist: string[]) => ({
    layer_id: 'L1', title: 'Layer 1', projectable: true, feature_count: 3,
    candidate_fields: ['name', 'secret'], field_whitelist: whitelist, blocker: null,
  });
  const planWith = (whitelist: string[]) => ({
    title: 'Plan', spec_valid: true, blockers: [], layers: [layer(whitelist)],
  });
  const draftWith = (whitelist: string[]) => ({
    id: 'pub-1', session_id: 'sess-1', title: 'Plan', status: 'draft', version: 1,
    has_share_link: false, access_policy: 'private', materialized: false, blockers: [],
    selection: { layer_ids: ['L1'], field_whitelists: { L1: whitelist } },
  });
  const publishButton = () =>
    screen.getByRole('button', { name: 'author.publish' }) as HTMLButtonElement;
  const confirmPublish = async () => {
    // 草稿可能由 listSessionPublications 异步载入 —— 等确认框出现再勾。
    fireEvent.click(await screen.findByLabelText('author.confirmPublish'));
  };

  it('草稿含 secret → 取消勾选 → 重新预览（不含 secret）→ 旧草稿仍不可发布', async () => {
    pubApi.previewPublication
      .mockResolvedValueOnce(planWith(['name', 'secret']))
      .mockResolvedValueOnce(planWith(['name']));
    pubApi.listSessionPublications.mockResolvedValue([]);
    pubApi.createPublicationDraft.mockResolvedValue(draftWith(['name', 'secret']));
    render(<PublicationPanel />);

    fireEvent.click(screen.getByRole('button', { name: 'author.previewPlan' }));
    const secretBox = await screen.findByLabelText('secret') as HTMLInputElement;
    fireEvent.click(screen.getByRole('button', { name: 'author.createDraft' }));
    await waitFor(() => expect(pubApi.createPublicationDraft).toHaveBeenCalledTimes(1));

    fireEvent.click(secretBox);
    expect(screen.getByTestId('publication-plan-stale')).toBeInTheDocument();
    // 重新预览：这次预览里没有 secret —— 「当前勾选 == 预览勾选」成立……
    fireEvent.click(screen.getByRole('button', { name: 'author.previewPlan' }));
    await waitFor(() => {
      expect(screen.queryByTestId('publication-plan-stale')).not.toBeInTheDocument();
    });
    // ……但草稿里有 secret，最新预览没展示过它 → 发布仍被拦。
    await confirmPublish();
    expect(screen.getByTestId('publication-draft-unpreviewed')).toHaveTextContent('author.draftNotCovered');
    expect(publishButton().disabled).toBe(true);
    publishButton().click();
    expect(pubApi.publishPublication).not.toHaveBeenCalled();
  });

  it('重新进入面板载入的草稿：未预览前不可发布；预览覆盖草稿内容后放行', async () => {
    pubApi.previewPublication.mockResolvedValue(planWith(['name', 'secret']));
    pubApi.listSessionPublications.mockResolvedValue([draftWith(['name', 'secret'])]);
    pubApi.publishPublication.mockResolvedValue({ job: { job_id: 'job-1' } });
    pubApi.getPublication.mockResolvedValue(draftWith(['name', 'secret']));
    render(<PublicationPanel />);

    await confirmPublish();
    await waitFor(() => {
      expect(screen.getByTestId('publication-draft-unpreviewed')).toHaveTextContent('author.previewBeforePublish');
    });
    expect(publishButton().disabled).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: 'author.previewPlan' }));
    await waitFor(() => {
      expect(screen.queryByTestId('publication-draft-unpreviewed')).not.toBeInTheDocument();
    });
    expect(publishButton().disabled).toBe(false);
    fireEvent.click(publishButton());
    await waitFor(() => expect(pubApi.publishPublication).toHaveBeenCalledTimes(1));
  });

  it('预览比草稿多出字段（少发方向）不拦截；草稿里的层在预览中被阻断则拦截', async () => {
    pubApi.previewPublication
      .mockResolvedValueOnce(planWith(['name', 'secret', 'extra']))
      .mockResolvedValueOnce({
        ...planWith(['name', 'secret']),
        layers: [{ ...layer(['name', 'secret']), blocker: { reason: 'r', message: 'm' } }],
      });
    pubApi.listSessionPublications.mockResolvedValue([draftWith(['name', 'secret'])]);
    render(<PublicationPanel />);
    await confirmPublish();

    fireEvent.click(screen.getByRole('button', { name: 'author.previewPlan' }));
    await waitFor(() => {
      expect(screen.queryByTestId('publication-draft-unpreviewed')).not.toBeInTheDocument();
    });
    expect(publishButton().disabled).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: 'author.previewPlan' }));
    await waitFor(() => {
      expect(screen.getByTestId('publication-draft-unpreviewed')).toHaveTextContent('author.draftNotCovered');
    });
    expect(publishButton().disabled).toBe(true);
  });
});

describe('F426: AcceptancePanel 透传 ownerToken', () => {
  it('fetchAcceptance 与修复 plan/apply 均携带 ownerToken', async () => {
    accApi.fetchAcceptance.mockResolvedValue({
      report: {
        schema_version: 'cartography_acceptance.v1', session_id: 'sess-1', mapspec_revision: 2,
        mapspec_fingerprint: 'fp', frame_id: '', stale: false,
        summary: { total: 1, verified: 1, blocking: 0, degraded: 0, unknown: 0, stale: 0, report_stale: false },
        generated_from: {},
        items: [{
          id: 'i1', check: 'c', layer: 'content', scope: { layer_id: 'L1' }, status: 'verified',
          evidence_class: 'deterministic', stale: false, repairability: 'none', severity: 'info',
        }],
      },
      format_support: [], work_id: 'w', work_fingerprint: 'fp',
    });
    accApi.planRemediation.mockResolvedValue({
      schema_version: 'cartography_remediation.v1', plan_id: 'pl-1', session_id: 'sess-1',
      base_revision: 2, report_stale: false, plan_fingerprint: 'fp',
      candidates: [{
        candidate_id: 'cand-1', finding_id: 'f-1', finding_check: 'c', finding_status: 'verified',
        severity: 'info', kind: 'component_upsert', capability_ref: 'mutation:patch_component',
        executable: true, requires_user: false, evidence: { grade: 'deterministic', stale: false },
        scope: {}, params: {}, impact: '', risk: '', expected_invariant: '', rationale: 'r',
      }],
      skipped: [],
      summary: { finding_total: 1, candidate_total: 1, executable: 1, requires_user: 0, skipped: 0, omitted: 0 },
    });
    accApi.applyRemediation.mockResolvedValue({
      session_id: 'sess-1', plan_id: 'pl-1', applied: [], refused: [], partial: false,
      mutation_revision: 2, reverify: '',
    });

    render(<AcceptancePanel sessionId="sess-1" ownerToken="owner-anon-tok" />);
    await waitFor(() => {
      expect(accApi.fetchAcceptance).toHaveBeenCalledWith('sess-1', '', 'owner-anon-tok');
    });
    fireEvent.click(await screen.findByRole('button', { name: 'remediation.plan' }));
    await waitFor(() => {
      expect(accApi.planRemediation).toHaveBeenCalledWith('sess-1', [], 'owner-anon-tok');
    });
    const applyBtn = await screen.findByTestId('remediation-apply:cand-1');
    fireEvent.click(applyBtn);
    await waitFor(() => {
      expect(accApi.applyRemediation).toHaveBeenCalledWith(
        'sess-1', 'pl-1', expect.objectContaining({ ownerToken: 'owner-anon-tok' }),
      );
    });
  });
});
