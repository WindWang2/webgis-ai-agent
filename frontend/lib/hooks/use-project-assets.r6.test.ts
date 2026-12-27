/**
 * F367（F05a#2）回归：项目资产变更回包绑定发起时的项目/会话作用域。
 *
 * 此前 attach/restore（以及同钩子的 detach/clone/save/remove）回包只检查
 * `mounted`：在项目 A 发起后切到 B，A 的迟到回包会把数据集、schema、验证
 * 报告写进 B 的 UI，或用 A 的 reload 闭包覆盖 B 的列表。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';

const api = vi.hoisted(() => ({
  fetchProjectDatasetPage: vi.fn(),
  attachDataset: vi.fn(),
  detachDataset: vi.fn(),
  fetchProjectArtifacts: vi.fn(),
  cloneArtifact: vi.fn(),
  listWorkspaceSnapshots: vi.fn(),
  inspectWorkspaceSnapshot: vi.fn(),
  restoreWorkspaceSnapshot: vi.fn(),
  deleteWorkspaceSnapshot: vi.fn(),
  saveWorkspaceSnapshot: vi.fn(),
  cloneWorkspaceSnapshot: vi.fn(),
}));

vi.mock('@/lib/api/project-assets', () => api);
vi.mock('@/lib/api/project', () => ({ fetchArtifactLineage: vi.fn() }));

import { useProjectArtifacts, useProjectDatasets, useProjectSnapshots } from './use-project-assets';

function page<T>(items: T[], total = items.length) {
  return { items, total, limit: 50, offset: 0, has_more: false };
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((res) => { resolve = res; });
  return { promise, resolve };
}

function dataset(id: string, projectId: string) {
  return { id, project_id: projectId, name: `D-${id}`, source_type: 'upload', schema_profile: { [id]: 'x' } };
}

function artifact(id: string) {
  return { id, artifact_type: 'table', name: `A-${id}`, created_at: '', size_bytes: 1, pinned: false } as never;
}

function snapshot(id: string) {
  return { snapshot_id: id, label: `S-${id}`, created_at: '' } as never;
}

function verification(id: string, marker: string) {
  return {
    snapshot_id: id,
    exists: true,
    integrity_ok: true,
    restorable: true,
    artifacts: { total: 0, live: 0, missing: [], marker },
    layers: { total: 0, live: 0, missing: [] },
    mapspec_available: true,
    integrity: {},
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  api.fetchProjectDatasetPage.mockImplementation(async (projectId: string) =>
    projectId === 'p1' ? page([]) : page([dataset('ds-B', 'p2')]));
  api.fetchProjectArtifacts.mockImplementation(async (projectId: string) =>
    projectId === 'p1' ? page([artifact('a-A')]) : page([artifact('a-B')]));
  api.listWorkspaceSnapshots.mockImplementation(async (projectId: string) => ({
    project_id: projectId,
    count: projectId === 'p1' ? 2 : 1,
    bounded: 50,
    items: projectId === 'p1' ? [snapshot('s1'), snapshot('s2')] : [snapshot('s3')],
  }));
});

describe('F367 F05a#2 · useProjectDatasets.attach 作用域', () => {
  it('A 的 attach 在切到项目 B 后返回：不把 A 的数据集/schema 写进 B，不改 B 的计数', async () => {
    const attach = deferred<ReturnType<typeof dataset>>();
    api.attachDataset.mockReturnValue(attach.promise);
    const { result, rerender } = renderHook(
      ({ projectId }: { projectId: string }) => useProjectDatasets(projectId),
      { initialProps: { projectId: 'p1' } },
    );
    await waitFor(() => expect(api.fetchProjectDatasetPage).toHaveBeenCalledTimes(1));

    let pending: Promise<unknown> = Promise.resolve(null);
    act(() => { pending = result.current.attach({} as never); });
    expect(api.attachDataset).toHaveBeenCalledWith('p1', {});

    rerender({ projectId: 'p2' });
    await waitFor(() => expect(result.current.datasets.map((d) => d.id)).toEqual(['ds-B']));
    expect(result.current.total).toBe(1);

    await act(async () => { attach.resolve(dataset('ds-A', 'p1')); await pending; });

    // 旧实现：只查 mounted → B 的列表混入 A 的数据集、total 变 2、schema 带入 A 的快照。
    expect(result.current.datasets.map((d) => d.id)).toEqual(['ds-B']);
    expect(result.current.total).toBe(1);
    expect(result.current.schemaByDataset).toEqual({});
    expect(result.current.busyId).toBe('');
  });

  it('同项目内 attach 照常写入（既有行为不变）', async () => {
    api.attachDataset.mockResolvedValue(dataset('ds-A', 'p1'));
    const { result } = renderHook(() => useProjectDatasets('p1'));
    await waitFor(() => expect(api.fetchProjectDatasetPage).toHaveBeenCalledTimes(1));
    await act(async () => { await result.current.attach({} as never); });
    expect(result.current.datasets.map((d) => d.id)).toEqual(['ds-A']);
    expect(result.current.total).toBe(1);
    expect(result.current.schemaByDataset['ds-A']).toEqual({ 'ds-A': 'x' });
  });
});

describe('F367 F05a#2 · useProjectSnapshots.restore/remove 作用域', () => {
  it('A 的 restore 在切到项目 B/会话 B 后返回：验证报告不写进新作用域', async () => {
    const restore = deferred<{ mode: string; verification: ReturnType<typeof verification> }>();
    api.restoreWorkspaceSnapshot.mockReturnValue(restore.promise);
    const { result, rerender } = renderHook(
      ({ projectId, sessionId }: { projectId: string; sessionId: string }) =>
        useProjectSnapshots(projectId, sessionId),
      { initialProps: { projectId: 'p1', sessionId: 'sess-1' } },
    );
    await waitFor(() => expect(result.current.count).toBe(2));

    let pending: Promise<unknown> = Promise.resolve(null);
    act(() => { pending = result.current.restore('s1', 'verify'); });
    expect(api.restoreWorkspaceSnapshot).toHaveBeenCalledTimes(1);

    rerender({ projectId: 'p2', sessionId: 'sess-2' });
    await waitFor(() => expect(result.current.count).toBe(1));
    expect(result.current.verifications).toEqual({});

    await act(async () => {
      restore.resolve({ mode: 'verify', verification: verification('s1', 'from-A') });
      await pending;
    });

    // 旧实现：只查 mounted → verifications['s1'] = A 的报告。
    expect(Object.keys(result.current.verifications)).toEqual([]);
    expect(result.current.busyId).toBe('');
  });

  it('A 的 remove 在切到项目 B 后返回：不改动 B 的列表计数', async () => {
    const remove = deferred<{ status: string; snapshot_id: string; home: string }>();
    api.deleteWorkspaceSnapshot.mockReturnValue(remove.promise);
    const { result, rerender } = renderHook(
      ({ projectId, sessionId }: { projectId: string; sessionId: string }) =>
        useProjectSnapshots(projectId, sessionId),
      { initialProps: { projectId: 'p1', sessionId: 'sess-1' } },
    );
    await waitFor(() => expect(result.current.count).toBe(2));

    let pending: Promise<unknown> = Promise.resolve(null);
    act(() => { pending = result.current.remove('s1'); });

    rerender({ projectId: 'p2', sessionId: 'sess-2' });
    await waitFor(() => expect(result.current.count).toBe(1));

    await act(async () => { remove.resolve({ status: 'deleted', snapshot_id: 's1', home: '' }); await pending; });

    // 旧实现：B 的 count 被 A 的删除减成 0。
    expect(result.current.count).toBe(1);
    expect(result.current.snapshots.map((s) => s.snapshot_id)).toEqual(['s3']);
  });
});

describe('F367 F05a#2 · useProjectArtifacts.clone 作用域', () => {
  it('A 的 clone 在切到项目 B 后返回：不写 cloneResult、不用 A 的 reload 覆盖 B 的列表', async () => {
    const clone = deferred<{ artifact_id: string; new_artifact_id: string }>();
    api.cloneArtifact.mockReturnValue(clone.promise);
    const { result, rerender } = renderHook(
      ({ projectId }: { projectId: string }) => useProjectArtifacts(projectId),
      { initialProps: { projectId: 'p1' } },
    );
    await waitFor(() => expect(result.current.artifacts.map((a) => a.id)).toEqual(['a-A']));

    let pending: Promise<unknown> = Promise.resolve(null);
    act(() => { pending = result.current.clone('a-A'); });
    expect(api.cloneArtifact).toHaveBeenCalledWith('a-A', 'p1');

    rerender({ projectId: 'p2' });
    await waitFor(() => expect(result.current.artifacts.map((a) => a.id)).toEqual(['a-B']));
    api.fetchProjectArtifacts.mockClear();

    await act(async () => { clone.resolve({ artifact_id: 'a-A', new_artifact_id: 'a-A-copy' }); await pending; });

    // 旧实现：setCloneResult(A) + A 闭包的 reload() → 以 A 的项目拉列表并覆盖 B。
    expect(result.current.cloneResult).toBeNull();
    expect(api.fetchProjectArtifacts).not.toHaveBeenCalled();
    expect(result.current.artifacts.map((a) => a.id)).toEqual(['a-B']);
  });
});
