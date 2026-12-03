/**
 * PaneBinding v1 合同测试（GOAL-20261201-06 WP02）。
 *
 * 锁定：稳定 view_id、判别联合来源、正交时相、严格守卫（未知 kind / 越界
 * 标识 / 多余键一律拒绝）、交换不改变绑定身份。
 */
import { describe, it, expect } from 'vitest';
import {
  PANE_BINDING_SCHEMA,
  bindingKey,
  comparisonSceneSummary,
  comparisonSyncDims,
  isPaneBinding,
  isReviewOnlySource,
  mintViewId,
  paneNeedsDetachedHost,
  parsePaneBinding,
  swapPaneBindings,
  type PaneBinding,
} from './binding';

const CURRENT: PaneBinding = {
  schema_version: PANE_BINDING_SCHEMA,
  view_id: 'pv-1234abcd',
  role: 'baseline',
  source: { kind: 'current' },
  time: { mode: 'linked' },
};

const CANDIDATE: PaneBinding = {
  schema_version: PANE_BINDING_SCHEMA,
  view_id: 'pv-00cafe99',
  role: 'comparee',
  source: { kind: 'candidate', candidate_id: 'scn-abc123' },
  time: { mode: 'independent', frame_id: 'f-2025' },
};

describe('parsePaneBinding · 守卫', () => {
  it('接受四类来源与两种时相', () => {
    for (const b of [
      CURRENT,
      CANDIDATE,
      { ...CURRENT, source: { kind: 'history_anchor', anchor_id: 'vwa-sess-abcdef' } },
      { ...CURRENT, source: { kind: 'checkpoint', map_revision: 12 } },
    ]) {
      expect(parsePaneBinding(b)).toEqual({ ok: true, binding: b });
      expect(isPaneBinding(b)).toBe(true);
    }
  });

  it.each([
    ['非对象', null],
    ['schema 版本不符', { ...CURRENT, schema_version: 'map_comparison.pane_binding.v2' }],
    ['未知来源 kind', { ...CURRENT, source: { kind: 'other_project_layer' } }],
    ['候选缺 candidate_id', { ...CURRENT, source: { kind: 'candidate' } }],
    ['候选 id 含路径分隔', { ...CURRENT, source: { kind: 'candidate', candidate_id: '../x' } }],
    ['候选 id 含会话派生段', { ...CURRENT, source: { kind: 'candidate', candidate_id: 'a__wif_b' } }],
    ['锚点缺 anchor_id', { ...CURRENT, source: { kind: 'history_anchor' } }],
    ['checkpoint 负 revision', { ...CURRENT, source: { kind: 'checkpoint', map_revision: -1 } }],
    ['独立时相缺 frame_id', { ...CURRENT, time: { mode: 'independent' } }],
    ['未知时相 mode', { ...CURRENT, time: { mode: 'offset', frame_id: 'x' } }],
    ['未知 role', { ...CURRENT, role: 'overlay' }],
    ['view_id 形状非法', { ...CURRENT, view_id: 'left' }],
    ['多余顶层键（合同闭合）', { ...CURRENT, spec: { layers: [] } }],
    ['来源多余键（不收 MapSpec/geometry）', { ...CURRENT, source: { kind: 'current', mapspec: {} } }],
    ['标识超长', { ...CURRENT, source: { kind: 'candidate', candidate_id: 'x'.repeat(200) } }],
    ['标识含空白', { ...CURRENT, source: { kind: 'candidate', candidate_id: 'scn 1' } }],
  ])('拒绝：%s', (_label, value) => {
    const parsed = parsePaneBinding(value as unknown);
    expect(parsed.ok).toBe(false);
    if (!parsed.ok) expect(parsed.reason).toBeTruthy();
    expect(isPaneBinding(value as unknown)).toBe(false);
  });
});

describe('身份与键', () => {
  it('mintViewId 形状 pv-<8hex> 且两两不同', () => {
    const a = mintViewId();
    const b = mintViewId();
    expect(a).toMatch(/^pv-[0-9a-f]{8}$/);
    expect(a).not.toBe(b);
  });

  it('bindingKey 只取决于来源与时相（与 view_id / role / 视觉位置无关）', () => {
    const left = { ...CANDIDATE, role: 'comparee' as const };
    const right = { ...CANDIDATE, role: 'baseline' as const, view_id: 'pv-zzzzzzzz' };
    expect(bindingKey(left)).toBe(bindingKey(right));
    expect(bindingKey(CANDIDATE)).not.toBe(bindingKey({ ...CANDIDATE, time: { mode: 'linked' } }));
  });

  it('交换左右后绑定对象逐字段不变（身份随 binding 移动）', () => {
    const swapped = swapPaneBindings({ left: CURRENT, right: CANDIDATE });
    expect(swapped).toEqual({ left: CANDIDATE, right: CURRENT });
  });
});

describe('宿主与审阅边界', () => {
  it('current 联动留在主图；current 独立时相与所有外部来源脱离主图', () => {
    expect(paneNeedsDetachedHost(CURRENT)).toBe(false);
    expect(paneNeedsDetachedHost({ ...CURRENT, time: { mode: 'independent', frame_id: 'f-2025' } })).toBe(true);
    expect(paneNeedsDetachedHost(CANDIDATE)).toBe(true);
    expect(paneNeedsDetachedHost({ ...CURRENT, source: { kind: 'history_anchor', anchor_id: 'vwa-1' } })).toBe(true);
    expect(paneNeedsDetachedHost({ ...CURRENT, source: { kind: 'checkpoint', map_revision: 1 } })).toBe(true);
  });

  it('候选与历史来源恒 review-only；current 永不被误标', () => {
    expect(isReviewOnlySource({ kind: 'current' })).toBe(false);
    expect(isReviewOnlySource({ kind: 'candidate', candidate_id: 'scn-1' })).toBe(true);
    expect(isReviewOnlySource({ kind: 'history_anchor', anchor_id: 'vwa-1' })).toBe(true);
    expect(isReviewOnlySource({ kind: 'checkpoint', map_revision: 1 })).toBe(true);
  });
});

describe('comparisonSyncDims · 缺省等价旧语义', () => {
  it('加性字段缺席时 bearing/pitch 随 pan（旧行为：归在 pan 分支内一并同步），time 缺省联动', () => {
    expect(comparisonSyncDims({ syncPan: true, syncZoom: false } as never)).toEqual({
      pan: true, zoom: false, bearing: true, pitch: true, time: true,
    });
    expect(comparisonSyncDims({ syncPan: false, syncZoom: true } as never)).toEqual({
      pan: false, zoom: true, bearing: false, pitch: false, time: true,
    });
  });

  it('显式关闭的维度不被缺省覆盖', () => {
    expect(comparisonSyncDims({
      syncPan: true, syncZoom: true, syncBearing: false, syncPitch: false, syncTime: false,
    } as never)).toEqual({ pan: true, zoom: true, bearing: false, pitch: false, time: false });
  });
});

describe('comparisonSceneSummary · refs-only 有界投影', () => {
  it('只含身份/来源/时相/同步维度，不含任何数据载荷', () => {
    const summary = comparisonSceneSummary({
      active: true,
      kind: 'side-by-side',
      primaryLayerId: 'schools',
      secondaryLayerId: null,
      syncPan: true,
      syncZoom: true,
      position: 0.5,
      panes: { left: CURRENT, right: CANDIDATE },
      activePane: 'right',
      sceneId: 'cmp-1',
      sceneVersion: 3,
      sceneOrigin: 'user',
    } as never);
    expect(summary).toEqual({
      active: true,
      kind: 'side-by-side',
      scene_id: 'cmp-1',
      scene_version: 3,
      origin: 'user',
      active_pane: 'right',
      sync: { pan: true, zoom: true, bearing: true, pitch: true, time: true },
      panes: {
        left: {
          view_id: 'pv-1234abcd', role: 'baseline', family: 'schools',
          source: { kind: 'current' }, time: { mode: 'linked' },
        },
        right: {
          view_id: 'pv-00cafe99', role: 'comparee', family: null,
          source: { kind: 'candidate', candidate_id: 'scn-abc123' },
          time: { mode: 'independent', frame_id: 'f-2025' },
        },
      },
    });
  });

  it('未激活 → null（不造空壳）', () => {
    expect(comparisonSceneSummary({ active: false } as never)).toBeNull();
  });

  it('旧 layer-only 对比（无 panes）→ panes 内只有来源 current 的隐式绑定且不标 scene', () => {
    const summary = comparisonSceneSummary({
      active: true, kind: 'swipe', primaryLayerId: 'A', secondaryLayerId: 'B',
      syncPan: true, syncZoom: true, position: 0.5,
    } as never);
    expect(summary?.scene_id).toBeNull();
    expect(summary?.panes.left).toMatchObject({ source: { kind: 'current' }, family: 'A', view_id: null });
    expect(summary?.panes.right).toMatchObject({ source: { kind: 'current' }, family: 'B', view_id: null });
  });
});
