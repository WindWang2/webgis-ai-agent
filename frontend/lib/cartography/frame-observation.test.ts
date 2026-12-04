/**
 * GOAL-20261129-04 WP2：帧级观察指纹不借债红测。
 *
 * 契约（frame-observation.ts）：
 * - live 帧只有「live_observed + resolved revision == 当前代 + 会话有已认证
 *   指纹（游标或 render-work 信封）」三条件齐备才携带 fingerprint；
 * - 旧代帧 / 无认证来源 / 跨会话游标 → fingerprint=null（后端帧门
 *   fail-closed → unknown，绝不虚构）；
 * - snapshot 帧行为不变（自带快照指纹）；
 * - 其他字段（mode/revision/camera/source_error）不被 WP2 改动影响。
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import {
  attestedSpecFingerprint,
  collectFrameObservationRows,
  clearFrameObservations,
  type FrameObservationInput,
} from './frame-observation';
import type { FrameRuntimeSlotView } from './frame-runtime';
import {
  getMapSpecSessionCursor,
  setMapSpecFingerprint,
  setMapSpecSessionCursor,
} from '@/lib/mapspec/session-cursor';
import {
  getLatestRenderWork,
  ingestRenderWork,
  resetRenderWorkStore,
} from '@/lib/render-protocol/render-work';

function envelope(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    schema_version: 'render_work.v1',
    work_id: 'rw-7-fplive',
    session_id: 'sess-frames',
    mapspec_revision: 7,
    mapspec_fingerprint: 'carto-sha256:envelope-fp',
    observation_target_seq: 12,
    data_dependencies: [
      { source_id: 's1', kind: 'geojson', revision: '3', fingerprint: 'd1' },
    ],
    layer_work: [
      { layer_id: 'l1', layer_type: 'circle', source_id: 's1', visible: true },
    ],
    component_work: [],
    invalidation: { data_changed: [], layers_added: [], layers_removed: [], components_changed: [] },
    required_capabilities: ['circle', 'geojson'],
    diagnostics: [],
    work_fingerprint: 'wf1',
    ...over,
  };
}

function slot(over: Partial<FrameRuntimeSlotView> = {}): FrameRuntimeSlotView {
  return {
    frameId: 'frame-a',
    title: 'A',
    order: 0,
    enabled: true,
    syncGroup: null,
    active: true,
    mountState: 'live',
    desiredSpecRevision: 7,
    resolvedSpecRevision: 7,
    resolvedDataRevision: 3,
    desiredDataRevision: 3,
    cameraDraft: { center: [104.06, 30.67], zoom: 10, bearing: 0, pitch: 0 },
    expectedCamera: null,
    snapshotFingerprint: null,
    snapshotCurrent: false,
    generation: 1,
    error: null,
    raw: {},
    ...over,
  };
}

function input(slots: FrameRuntimeSlotView[], specRevision = 7): FrameObservationInput {
  return {
    sessionId: 'sess-frames',
    specRevision,
    slots,
    snapshotStats: { count: 0, bytes: 0 },
    liveCount: slots.length,
    budget: 4,
  };
}

beforeEach(() => {
  resetRenderWorkStore();
  setMapSpecSessionCursor(undefined, 0, null);
  setMapSpecFingerprint(undefined);
});

afterEach(() => {
  resetRenderWorkStore();
  setMapSpecSessionCursor(undefined, 0, null);
  setMapSpecFingerprint(undefined);
  clearFrameObservations();
});

describe('attestedSpecFingerprint', () => {
  it('returns cursor fingerprint only for the bound session at matching revision', () => {
    setMapSpecSessionCursor('sess-frames', 7, null);
    setMapSpecFingerprint('carto-sha256:cursor-fp');
    expect(attestedSpecFingerprint('sess-frames', 7)).toBe('carto-sha256:cursor-fp');
    expect(attestedSpecFingerprint('sess-frames', 6)).toBeNull();
    expect(attestedSpecFingerprint('other-session', 7)).toBeNull();
  });

  it('falls back to render-work envelope at matching revision', () => {
    expect(ingestRenderWork(envelope(), 'sess-frames')).toBe(true);
    expect(getLatestRenderWork('sess-frames')?.mapspec_fingerprint).toBe('carto-sha256:envelope-fp');
    expect(attestedSpecFingerprint('sess-frames', 7)).toBe('carto-sha256:envelope-fp');
    expect(attestedSpecFingerprint('sess-frames', 8)).toBeNull();
  });

  it('is null with no attestation source', () => {
    expect(attestedSpecFingerprint('sess-frames', 7)).toBeNull();
  });
});

describe('collectFrameObservationRows fingerprint policy', () => {
  it('live frame at current revision carries the attested fingerprint', () => {
    setMapSpecSessionCursor('sess-frames', 7, null);
    setMapSpecFingerprint('carto-sha256:cursor-fp');
    const rows = collectFrameObservationRows(input([slot()]));
    expect(rows[0].mode).toBe('live_observed');
    expect(rows[0].fingerprint).toBe('carto-sha256:cursor-fp');
  });

  it('live frame of an older resolved revision never borrows the current fingerprint', () => {
    setMapSpecSessionCursor('sess-frames', 7, null);
    setMapSpecFingerprint('carto-sha256:cursor-fp');
    const rows = collectFrameObservationRows(input([
      slot({ resolvedSpecRevision: 6 }),
    ]));
    expect(rows[0].mode).toBe('live_observed');
    expect(rows[0].fingerprint).toBeNull();
    expect(rows[0].mapspec_revision).toBe(6);
  });

  it('live frame without attestation stays null (fail-closed unknown)', () => {
    const rows = collectFrameObservationRows(input([slot()]));
    expect(rows[0].mode).toBe('live_observed');
    expect(rows[0].fingerprint).toBeNull();
  });

  it('snapshot rows keep their own snapshot fingerprint', () => {
    const rows = collectFrameObservationRows(input([
      slot({
        mountState: 'snapshot',
        snapshotFingerprint: 'snap-fp-1',
        snapshotCurrent: true,
      }),
    ]));
    expect(rows[0].mode).toBe('snapshot');
    expect(rows[0].fingerprint).toBe('snap-fp-1');
  });

  it('stale and unmounted rows stay fingerprint-free', () => {
    const rows = collectFrameObservationRows(input([
      slot({ mountState: 'stale' }),
      slot({ mountState: 'loading', resolvedSpecRevision: null }),
    ]));
    expect(rows[0].mode).toBe('stale_observation');
    expect(rows[0].fingerprint).toBeNull();
    expect(rows[1].mode).toBe('not_observed');
    expect(rows[1].fingerprint).toBeNull();
  });

  it('envelope fallback flows into live rows', () => {
    expect(ingestRenderWork(envelope(), 'sess-frames')).toBe(true);
    const rows = collectFrameObservationRows(input([slot()]));
    expect(rows[0].fingerprint).toBe('carto-sha256:envelope-fp');
  });
});

describe('cursor invariants preserved', () => {
  it('cursor getter shape unchanged by WP2', () => {
    setMapSpecSessionCursor('sess-frames', 7, null);
    const cursor = getMapSpecSessionCursor();
    expect(cursor.sessionId).toBe('sess-frames');
    expect(cursor.revision).toBe(7);
  });
});
