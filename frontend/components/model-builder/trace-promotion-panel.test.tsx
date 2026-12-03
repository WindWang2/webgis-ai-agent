import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { defaultTranslator } from '@/lib/i18n/translator';
import { TracePromotionPanel } from './trace-promotion-panel';
import type { ModelDraft, TracePromotionPreview } from '@/lib/api/model-authoring';

vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: 'sess-1', ownerToken: 'tok' }),
}));

const T = (key: string, params?: Record<string, string | number>) =>
  defaultTranslator(`modelBuilder.${key}`, params);

const preview: TracePromotionPreview = {
  eligible: true,
  document: {
    schema_version: '1',
    name: '学校缓冲',
    source: { kind: 'successful_trace', ref: 'a'.repeat(64) },
    nodes: [], edges: [], params: [], output_node_ids: [], layout: {},
    evidence: { validation_level: 'not_evaluated', model_fingerprint: 'fp' },
  },
  findings: [],
  trace_digest: 'a'.repeat(64),
  evidence: { validation_level: 'not_evaluated', model_fingerprint: 'fp' },
  idempotency_key: 'tp_x',
  reusable_scope: 'full_task',
  omitted_call_ids: [],
  skill_association: { supported: false, reason: 'linear only' },
};

const draft = {
  id: 'd1', project_id: 'p1', model_slug: 'school_buffer', name: '学校缓冲',
  description: '', document: preview.document!, revision_no: 1,
  document_fingerprint: 'fp', source_kind: 'successful_trace',
  source_ref: 'a'.repeat(64), template_id: '', latest_published_package_id: '',
  latest_published_version: '', created_by: 'u1', created_at: '', updated_at: '',
} as ModelDraft;

let calls: Array<{ path: string; body: unknown }> = [];

function stubFetch() {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ path: url.pathname, body });
    if (url.pathname.endsWith('/preview')) {
      return new Response(JSON.stringify({ success: true, preview }), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      });
    }
    if (url.pathname.endsWith('/drafts')) {
      return new Response(JSON.stringify({ success: true, draft, preview, idempotent_reuse: false }), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      });
    }
    throw new Error(`unexpected ${url.pathname}`);
  }));
}

beforeEach(() => {
  calls = [];
  stubFetch();
});

afterEach(() => vi.unstubAllGlobals());

describe('TracePromotionPanel', () => {
  it('preview is read-only until explicit reuse confirmation', async () => {
    const onCreated = vi.fn();
    render(<TracePromotionPanel projectId="p1" ownerToken="tok" onCreated={onCreated} />);
    fireEvent.click(screen.getByRole('button', { name: T('promotion.title') }));
    fireEvent.change(screen.getByTestId('trace-turn-id'), { target: { value: 'turn-1' } });
    fireEvent.click(screen.getByTestId('trace-preview-btn'));

    await waitFor(() => expect(screen.getByTestId('trace-preview-result')).toBeInTheDocument());
    expect(screen.getByText(T('promotion.eligible'))).toBeInTheDocument();
    expect(screen.getByTestId('trace-save-draft-btn')).toBeDisabled();
    expect(calls).toHaveLength(1);
    expect(calls[0].path).toContain('/preview');

    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.change(screen.getByLabelText(T('promotion.slug')), { target: { value: 'school_buffer' } });
    fireEvent.click(screen.getByTestId('trace-save-draft-btn'));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(draft));
    expect(calls[1].path).toContain('/drafts');
    expect(calls[1].body).toMatchObject({
      confirm_reuse: true,
      model_slug: 'school_buffer',
      preview_digest: `${'a'.repeat(64)}:fp`,
    });
  });

  it('changing trace inputs invalidates the reviewed preview and confirmation', async () => {
    render(<TracePromotionPanel projectId="p1" ownerToken="tok" onCreated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: T('promotion.title') }));
    fireEvent.change(screen.getByTestId('trace-turn-id'), { target: { value: 'turn-1' } });
    fireEvent.click(screen.getByTestId('trace-preview-btn'));
    await waitFor(() => expect(screen.getByTestId('trace-preview-result')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('checkbox'));
    expect(screen.getByTestId('trace-save-draft-btn')).toBeEnabled();

    fireEvent.change(screen.getByLabelText(T('promotion.name')), { target: { value: '另一个模型' } });
    expect(screen.queryByTestId('trace-preview-result')).toBeNull();
    expect(screen.queryByTestId('trace-save-draft-btn')).toBeNull();
    expect(calls).toHaveLength(1);
  });

  it('ignores a stale preview response after trace inputs change', async () => {
    let resolvePreview!: (value: Response) => void;
    const pending = new Promise<Response>((resolve) => { resolvePreview = resolve; });
    vi.stubGlobal('fetch', vi.fn(async () => pending));
    render(<TracePromotionPanel projectId="p1" ownerToken="tok" onCreated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: T('promotion.title') }));
    fireEvent.change(screen.getByTestId('trace-turn-id'), { target: { value: 'turn-1' } });
    fireEvent.click(screen.getByTestId('trace-preview-btn'));
    fireEvent.change(screen.getByTestId('trace-turn-id'), { target: { value: 'turn-2' } });

    resolvePreview(new Response(JSON.stringify({ success: true, preview }), {
      status: 200, headers: { 'Content-Type': 'application/json' },
    }));
    await waitFor(() => expect(screen.getByTestId('trace-preview-btn')).toBeEnabled());
    expect(screen.queryByTestId('trace-preview-result')).toBeNull();
  });

  it('blocked preview never enables save', async () => {
    const blocked = { ...preview, eligible: false, document: null,
      findings: [{ code: 'TRACE_TOOL_ERROR', severity: 'error', call_id: 'c1', node_id: '', detail: 'failed' }] };
    vi.stubGlobal('fetch', vi.fn(async () => new Response(
      JSON.stringify({ success: true, preview: blocked }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    )));
    render(<TracePromotionPanel projectId="p1" ownerToken="tok" onCreated={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: T('promotion.title') }));
    fireEvent.change(screen.getByTestId('trace-turn-id'), { target: { value: 'turn-1' } });
    fireEvent.click(screen.getByTestId('trace-preview-btn'));
    await waitFor(() => expect(screen.getByText(T('promotion.blocked'))).toBeInTheDocument());
    expect(screen.queryByTestId('trace-save-draft-btn')).toBeNull();
  });
});
