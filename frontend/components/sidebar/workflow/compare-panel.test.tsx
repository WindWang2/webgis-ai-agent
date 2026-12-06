import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ComparePanel, type ComparePanelProps } from './compare-panel';
import type { RunComparison } from '@/lib/api/project';

const base: RunComparison = {
  run_a_id: 'a',
  run_b_id: 'b',
  revision: { graph_same: true, run_a_revision: 'r', run_b_revision: 'r' },
  inputs_changed: { diff_keys: [] },
  dataset_versions_changed: { diff_keys: [] },
  tool_versions_changed: {},
  params_changed: {},
  output_artifacts_changed: {},
  metrics_changed: {},
  warnings_changed: {},
  run_fingerprint: { run_a: 'x', run_b: 'x', same: false },
};

describe('ComparePanel', () => {
  it('does not treat matching display fields as fingerprint equality', () => {
    render(
      <ComparePanel
        runs={[
          { id: 'a', workflow_id: 'w', workflow_version: 1, status: 'completed', created_at: '' },
          { id: 'b', workflow_id: 'w', workflow_version: 1, status: 'completed', created_at: '' },
        ]}
        selectedRunId="a"
        peerId="b"
        onPeerChange={vi.fn()}
        onCompare={vi.fn()}
        result={base}
      />,
    );
    expect(screen.getByText('后端判定运行指纹不相同')).toBeInTheDocument();
    expect(screen.queryByText('后端判定运行指纹相同')).not.toBeInTheDocument();
  });
});

describe('ComparePanel peer search & pagination (ADR-0331)', () => {
  const runs = [
    { id: 'a', workflow_id: 'w', workflow_version: 1, status: 'completed', created_at: '' },
    { id: 'b', workflow_id: 'w', workflow_version: 1, status: 'completed', created_at: '' },
  ] as ComparePanelProps['runs'];

  it('submits the search query via onSearch', async () => {
    const user = userEvent.setup();
    const onSearch = vi.fn();
    render(
      <ComparePanel
        runs={runs}
        selectedRunId="a"
        peerId=""
        onPeerChange={vi.fn()}
        onCompare={vi.fn()}
        result={null}
        onSearch={onSearch}
      />,
    );
    await user.type(screen.getByLabelText('搜索运行（ID 前缀或名称）'), 'run-00');
    await user.click(screen.getByRole('button', { name: '搜索' }));
    expect(onSearch).toHaveBeenCalledWith('run-00');
  });

  it('exposes load-more only when a handler and hasMore are provided', async () => {
    const user = userEvent.setup();
    const onLoadMore = vi.fn();
    const { rerender } = render(
      <ComparePanel
        runs={runs}
        selectedRunId="a"
        peerId=""
        onPeerChange={vi.fn()}
        onCompare={vi.fn()}
        result={null}
        onLoadMore={onLoadMore}
        hasMore
      />,
    );
    await user.click(screen.getByRole('button', { name: '加载更多候选' }));
    expect(onLoadMore).toHaveBeenCalledTimes(1);
    rerender(
      <ComparePanel
        runs={runs}
        selectedRunId="a"
        peerId=""
        onPeerChange={vi.fn()}
        onCompare={vi.fn()}
        result={null}
        onLoadMore={onLoadMore}
        hasMore={false}
      />,
    );
    expect(screen.queryByRole('button', { name: '加载更多候选' })).not.toBeInTheDocument();
  });
});
