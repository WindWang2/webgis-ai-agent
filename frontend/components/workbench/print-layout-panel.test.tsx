/**
 * G34 PrintLayoutPanel 回归测试：能力/草稿边界条件。
 * - 字体清单为空 ≠ 字体不可用（不得禁用导出）；
 * - 无草稿时纸张选择器不可交互（patch-plan 会被 reducer 丢弃）；
 * - 清空数值输入不得把 0/NaN 写进版式草稿。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const session = vi.hoisted(() => ({
  cursor: { sessionId: 'sess-print', ownerToken: 'tok', revision: 5 },
  generation: 0,
  listeners: new Set<() => void>(),
}));

vi.mock('@/lib/mapspec/session-cursor', () => ({
  getMapSpecSessionCursor: () => session.cursor,
  setMapSpecRevision: vi.fn(),
  getMapSpecLiveGeneration: () => session.generation,
  subscribeMapSpecLive: (listener: () => void) => {
    session.listeners.add(listener);
    return () => session.listeners.delete(listener);
  },
}));

vi.mock('@/lib/print-layout/api', () => ({
  fetchInspect: vi.fn(),
  fetchCapabilities: vi.fn(),
  fetchPages: vi.fn(),
  postApply: vi.fn(),
  postAuthorContext: vi.fn(),
  deleteAuthorContext: vi.fn(),
  postPreview: vi.fn(),
  postPropose: vi.fn(),
  postExport: vi.fn(),
  postTemplate: vi.fn(),
  asPrintLayoutError: vi.fn(() => ({ code: 'PRINT_LAYOUT_REQUEST_FAILED', message: 'x' })),
}));

import { PrintLayoutPanel } from './print-layout-panel';
import { defaultPrintLayout, type PrintLayoutV1 } from '@/lib/print-layout/contracts';
import { deleteAuthorContext, fetchCapabilities, fetchInspect, fetchPages, postApply, postAuthorContext, postPreview, postPropose } from '@/lib/print-layout/api';
import type { Capabilities, PagesResult } from '@/lib/print-layout/api';

const mocked = vi.mocked;

function capabilities(fonts: Capabilities['fonts'] = [{
  font_id: 'noto-sans-sc-embedded', family: 'Noto Sans SC', available: true,
  weights: [], supports_cjk: true, sha256: '',
}]): Capabilities {
  return {
    success: true,
    schema_version: 'print_layout.v1',
    fonts,
    font_asset_version: '',
    paper_profiles: { a4_landscape: { width_mm: 297, height_mm: 210 } },
    operations: [],
    component_kinds: [],
    text_bindings: [],
    budgets: {},
  };
}

function inspect(plan: PrintLayoutV1 | null = defaultPrintLayout(), revision = 5) {
  if (plan && plan.atlas.pages.length === 0) plan.atlas.pages = [{ page_id: 'main', enabled: true, order: 0, title: '主图', overrides: [], binding_digest: 'd' }];
  return {
    success: true, status: 'configured' as const, plan, locks: [],
    mapspec_revision: revision, font_asset_version: '',
  };
}

const PAGES: PagesResult = {
  success: true, page_count: 1, page_budget: 20, planner_page_count: 1,
  exceeds_budget: false, toc: [],
  pages: [{ page_id: 'main', title: '主图', page_number: 1 }], disabled_pages: [],
};

beforeEach(() => {
  vi.resetAllMocks();
  session.cursor = { sessionId: 'sess-print', ownerToken: 'tok', revision: 5 };
  session.generation = 0;
  session.listeners.clear();
  mocked(fetchInspect).mockResolvedValue(inspect());
  mocked(fetchCapabilities).mockResolvedValue(capabilities());
  mocked(fetchPages).mockResolvedValue(PAGES);
  mocked(postPropose).mockResolvedValue({ success: true, status: 'validated' } as never);
  mocked(postApply).mockResolvedValue({ success: true, committed: true, mutation_revision: 6 } as never);
  mocked(postPreview).mockResolvedValue({ success: true, svg: '<svg />', plan_source: 'draft' } as never);
  mocked(postAuthorContext).mockImplementation(async () => {});
});

afterEach(() => {
  vi.restoreAllMocks();
});

async function renderLoaded() {
  render(<PrintLayoutPanel />);
  await waitFor(() => {
    expect(screen.getByTestId('print-layout-status').getAttribute('data-status')).toBe('committed');
  });
}

function bumpRevision() {
  session.cursor.revision += 1;
  session.generation += 1;
  session.listeners.forEach((listener) => listener());
}

describe('PrintLayoutPanel', () => {
  it('shows measured typography diagnostics from inspect', async () => {
    mocked(fetchInspect).mockResolvedValue({
      ...inspect(),
      typography: [{
        component_id: 'title', kind: 'title', locked: false,
        font: { requested_font_id: 'noto-sans-sc-embedded', applied_font_id: 'noto-sans-sc-embedded', issues: [] },
        text: { status: 'ok', truncated: false, missing_glyphs: ['😀'] },
        legend: null,
      }],
    } as never);
    await renderLoaded();
    const diagnostics = screen.getByTestId('print-layout-typography-diagnostics');
    expect(diagnostics).toHaveTextContent('title');
    expect(diagnostics).toHaveTextContent('缺字');
    expect(diagnostics).toHaveTextContent('😀');
  });

  it('keeps export enabled when capabilities report an empty font list', async () => {
    mocked(fetchCapabilities).mockResolvedValue(capabilities([]));
    await renderLoaded();
    for (const fmt of ['pdf', 'svg', 'png']) {
      expect(screen.getByTestId(`print-layout-export-${fmt}`)).toBeEnabled();
    }
  });

  it('disables the paper selector when there is no draft to patch', async () => {
    mocked(fetchInspect).mockResolvedValue(inspect(null));
    render(<PrintLayoutPanel />);
    await waitFor(() => {
      expect(screen.getByTestId('print-layout-status').getAttribute('data-status')).toBe('idle');
    });
    expect(screen.getAllByRole('combobox')[0]).toBeDisabled();
  });

  it('ignores cleared numeric inputs instead of writing zero or NaN into the draft', async () => {
    await renderLoaded();
    const user = userEvent.setup();
    const frameX = screen.getByLabelText('title-x');
    await user.clear(frameX);
    expect(frameX).toHaveValue(15);
    const zoom = screen.getAllByRole('spinbutton')[0];
    await user.clear(zoom);
    expect(zoom).toHaveValue(1);
  });
  it('uses the selected page paper profile for the preview surface', async () => {
    const plan = defaultPrintLayout();
    plan.atlas.pages = [{
      page_id: 'main', enabled: true, order: 0, title: '主图',
      paper_profile: 'a4_portrait', overrides: [], binding_digest: 'd',
    }];
    mocked(fetchInspect).mockResolvedValue(inspect(plan));
    const caps = capabilities();
    caps.paper_profiles.a4_portrait = { width_mm: 210, height_mm: 297 };
    mocked(fetchCapabilities).mockResolvedValue(caps);
    await renderLoaded();
    expect(screen.getByTestId('print-layout-paper')).toHaveStyle({ width: '210px', height: '297px' });
  });

  it('nudge clamps one shared delta across the selected group', async () => {
    await renderLoaded();
    fireEvent.change(screen.getByLabelText('title-x'), { target: { value: '115' } });
    const title = screen.getByTestId('print-layout-component-title');
    const legend = screen.getByTestId('print-layout-component-legend');
    fireEvent.keyDown(title, { key: 'Enter' });
    fireEvent.keyDown(legend, { key: 'Enter', shiftKey: true });
    fireEvent.keyDown(legend, { key: 'ArrowRight', shiftKey: true });
    // title can move only 2mm; legend must move by the same 2mm, not 5mm.
    expect(screen.getByLabelText('title-x')).toHaveValue(117);
    expect(screen.getByLabelText('legend-x')).toHaveValue(17);
  });

  it('stale preview releases busy and keeps the newer draft editable', async () => {
    let resolvePreview!: (value: unknown) => void;
    mocked(postPreview).mockImplementation(() => new Promise((resolve) => {
      resolvePreview = resolve;
    }) as never);
    await renderLoaded();
    fireEvent.change(screen.getByLabelText('title-x'), { target: { value: '20' } });
    fireEvent.click(screen.getByTestId('print-layout-preview'));
    await waitFor(() => expect(postPreview).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByLabelText('title-x'), { target: { value: '30' } });
    await act(async () => resolvePreview({ success: true, svg: '<svg>old</svg>', plan_source: 'draft' }));
    await waitFor(() => expect(screen.getByTestId('print-layout-status')).toHaveAttribute('data-status', 'draft'));
    expect(screen.getByTestId('print-layout-preview')).toBeEnabled();
    expect(screen.getByLabelText('title-x')).toHaveValue(30);
  });

  it('sanitizes a malicious preview SVG before innerHTML injection', async () => {
    const malicious = [
      '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)">',
      '<script>alert(2)</script>',
      '<foreignObject><div xmlns="http://www.w3.org/1999/xhtml"><script>alert(3)</script></div></foreignObject>',
      '<rect width="10" height="10" fill="#fff" onclick="alert(4)"/>',
      '<a href="javascript:alert(5)"><text x="1" y="1">bad</text></a>',
      '</svg>',
    ].join('');
    mocked(postPreview).mockResolvedValue({ success: true, svg: malicious, plan_source: 'committed' } as never);
    await renderLoaded();
    fireEvent.click(screen.getByTestId('print-layout-preview'));
    await waitFor(() => {
      expect(screen.getByTestId('print-layout-svg').querySelector('rect')).not.toBeNull();
    });
    const injected = screen.getByTestId('print-layout-svg');
    const html = injected.innerHTML.toLowerCase();
    expect(html).not.toContain('<script');
    expect(html).not.toContain('foreignobject');
    expect(html).not.toContain('onload');
    expect(html).not.toContain('onclick');
    expect(html).not.toContain('javascript:');
    expect(html).not.toContain('alert(');
    expect(injected.querySelector('rect')).toHaveAttribute('fill', '#fff');
  });

  it('debounced propose ignores a response after the draft identity changes', async () => {
    let resolvePropose!: (value: unknown) => void;
    mocked(postPropose).mockImplementationOnce(() => new Promise((resolve) => {
      resolvePropose = resolve;
    }) as never);
    await renderLoaded();
    fireEvent.change(screen.getByLabelText('title-x'), { target: { value: '20' } });
    await waitFor(() => expect(postPropose).toHaveBeenCalledTimes(1), { timeout: 3000 });
    fireEvent.change(screen.getByLabelText('title-x'), { target: { value: '30' } });
    await act(async () => resolvePropose({ success: false, issues: [{ code: 'STALE_PROPOSAL' }] }));
    expect(screen.queryByTestId('print-layout-validation')).toBeNull();
  });

  it('publishes a monotonic time-based author sequence with the abort signal', async () => {
    const before = Date.now() * 1000;
    await renderLoaded();
    await waitFor(() => expect(postAuthorContext).toHaveBeenCalled(), { timeout: 3000 });
    const [ctx, payload] = mocked(postAuthorContext).mock.calls[0];
    expect(ctx.signal).toBeInstanceOf(AbortSignal);
    expect(payload.sequence).toBeGreaterThanOrEqual(before);
  });

  it('uses a higher author sequence after closing and reopening the panel', async () => {
    const now = vi.spyOn(Date, 'now').mockReturnValue(1_000);
    const first = render(<PrintLayoutPanel />);
    await waitFor(() => expect(screen.getByTestId('print-layout-status')).toHaveAttribute('data-status', 'committed'));
    await waitFor(() => expect(postAuthorContext).toHaveBeenCalledTimes(1), { timeout: 3000 });
    const firstSequence = mocked(postAuthorContext).mock.calls[0][1].sequence!;
    first.unmount();
    expect(deleteAuthorContext).toHaveBeenCalledWith(
      expect.objectContaining({ sessionId: 'sess-print' }), firstSequence);
    now.mockReturnValue(2_000);
    render(<PrintLayoutPanel />);
    await waitFor(() => expect(screen.getByTestId('print-layout-status')).toHaveAttribute('data-status', 'committed'));
    await waitFor(() => expect(postAuthorContext).toHaveBeenCalledTimes(2), { timeout: 3000 });
    expect(mocked(postAuthorContext).mock.calls[1][1].sequence!).toBeGreaterThan(firstSequence);
    now.mockRestore();
  });

  it('forces a lock-preserving replacement when reorder includes author locks', async () => {
    const plan = defaultPrintLayout();
    mocked(fetchInspect).mockResolvedValue({ ...inspect(plan), locks: ['title'] });
    await renderLoaded();
    fireEvent.click(screen.getByTestId('print-layout-list-legend'));
    fireEvent.click(screen.getByTestId('print-layout-z-front'));
    fireEvent.click(screen.getByTestId('print-layout-apply'));
    await waitFor(() => expect(postApply).toHaveBeenCalledTimes(1));
    const body = mocked(postApply).mock.calls[0][1] as { operations: Array<Record<string, unknown>> };
    expect(body.operations[0].op).toBe('replace_plan');
    const replacement = body.operations[0].plan as PrintLayoutV1;
    expect(replacement.components.find((c) => c.id === 'title')!.z).toBe(0);
  });

  it('rebase merges page deltas onto fresh without clobbering unrelated external overrides', async () => {
    const base = defaultPrintLayout();
    base.atlas.pages = [{
      page_id: 'main', enabled: true, order: 0, title: '主图', binding_digest: 'd',
      overrides: [{ component_id: 'legend', frame: { x: 15, y: 186, width: 110, height: 14 } }],
    }];
    mocked(fetchInspect).mockResolvedValue(inspect(base));
    await renderLoaded();
    fireEvent.change(screen.getByLabelText('title-x'), { target: { value: '20' } });
    act(() => bumpRevision());

    const fresh = structuredClone(base);
    fresh.atlas.pages[0].overrides[0].frame!.x = 50;
    const canonical = structuredClone(fresh);
    canonical.atlas.pages[0].overrides.push({
      component_id: 'title', frame: { x: 20, y: 10, width: 180, height: 18 },
    });
    mocked(fetchInspect).mockResolvedValueOnce(inspect(fresh, 6)).mockResolvedValueOnce(inspect(canonical, 7));
    fireEvent.click(screen.getByTestId('print-layout-rebase'));
    await waitFor(() => expect(postApply).toHaveBeenCalledTimes(1));
    const body = mocked(postApply).mock.calls[0][1] as { operations: Array<Record<string, unknown>> };
    const pagesOp = body.operations.find((op) => op.op === 'set_pages');
    expect(pagesOp).toBeTruthy();
    const overrides = pagesOp!.pages as Array<{ overrides: Array<{ component_id: string; frame?: { x: number } }> }>;
    expect(overrides[0].overrides.find((o) => o.component_id === 'legend')?.frame?.x).toBe(50);
    expect(overrides[0].overrides.find((o) => o.component_id === 'title')?.frame?.x).toBe(20);
    await waitFor(() => expect(screen.getByLabelText('legend-x')).toHaveValue(50));
  });

  it('rebase preserves edits made after its snapshot while the request is pending', async () => {
    const base = defaultPrintLayout();
    base.atlas.pages = [{
      page_id: 'main', enabled: true, order: 0, title: '主图', binding_digest: 'd', overrides: [],
    }];
    mocked(fetchInspect).mockResolvedValue(inspect(base));
    await renderLoaded();
    fireEvent.change(screen.getByLabelText('title-x'), { target: { value: '20' } });
    act(() => bumpRevision());

    let resolveApply!: (value: unknown) => void;
    mocked(postApply).mockImplementationOnce(() => new Promise((resolve) => {
      resolveApply = resolve;
    }) as never);
    const fresh = structuredClone(base);
    const canonical = structuredClone(base);
    canonical.atlas.pages[0].overrides.push({
      component_id: 'title', frame: { x: 20, y: 10, width: 180, height: 18 },
    });
    mocked(fetchInspect).mockResolvedValueOnce(inspect(fresh, 6)).mockResolvedValueOnce(inspect(canonical, 7));
    fireEvent.click(screen.getByTestId('print-layout-rebase'));
    await waitFor(() => expect(postApply).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByLabelText('title-x'), { target: { value: '30' } });
    await act(async () => resolveApply({ success: true, committed: true, mutation_revision: 7 }));
    await waitFor(() => expect(screen.getByTestId('print-layout-status')).toHaveAttribute('data-status', 'draft'));
    expect(screen.getByLabelText('title-x')).toHaveValue(30);
  });

  it('rebase rejects a conflicting three-way merge and preserves the draft', async () => {
    const base = defaultPrintLayout();
    base.atlas.pages = [{
      page_id: 'main', enabled: true, order: 0, title: '主图', binding_digest: 'd',
      overrides: [{ component_id: 'legend', frame: { x: 15, y: 186, width: 110, height: 14 } }],
    }];
    mocked(fetchInspect).mockResolvedValue(inspect(base));
    await renderLoaded();
    fireEvent.change(screen.getByLabelText('legend-x'), { target: { value: '20' } });
    act(() => bumpRevision());
    const fresh = structuredClone(base);
    fresh.atlas.pages[0].overrides[0].frame!.x = 50;
    mocked(fetchInspect).mockResolvedValueOnce(inspect(fresh, 6));
    fireEvent.click(screen.getByTestId('print-layout-rebase'));
    await waitFor(() => expect(screen.getByTestId('print-layout-validation')).toHaveTextContent('rebase_requires_manual'));
    expect(postApply).not.toHaveBeenCalled();
    expect(screen.getByLabelText('legend-x')).toHaveValue(20);
  });

  it('late Apply success preserves edits made while the request was pending', async () => {
    let resolveApply!: (value: unknown) => void;
    mocked(postApply).mockImplementation(() => new Promise((resolve) => { resolveApply = resolve; }) as never);
    await renderLoaded();
    const x = screen.getByLabelText('title-x');
    fireEvent.change(x, { target: { value: '20' } });
    fireEvent.click(screen.getByTestId('print-layout-apply'));
    await waitFor(() => expect(postApply).toHaveBeenCalledTimes(1));
    // 请求在途时继续编辑到 30
    fireEvent.change(x, { target: { value: '30' } });
    resolveApply({ success: true, committed: true, mutation_revision: 6 });
    await waitFor(() => expect(screen.getByTestId('print-layout-status')).toHaveAttribute('data-status', 'draft'));
    expect(x).toHaveValue(30);
    // committed 已推进，但较新的草稿仍在（apply 再次可用）
    expect(screen.getByTestId('print-layout-apply')).toBeEnabled();
  });
});
