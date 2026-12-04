/**
 * Pane-aware 选择测试（GOAL-20261201-06 WP04）。
 *
 * 锁定：同一 selection-store 权威；稳定 id 解析；同源才跨窗格投影；异源同 id
 * 不联动；无稳定 id 不发布；归属 revision 与选择同步；失效只清归属。
 */
import { beforeEach, describe, expect, it } from 'vitest';
import {
  canProjectSelection,
  getPaneSelectionAttribution,
  invalidatePaneSelection,
  publishPaneSelection,
  resetPaneSelectionAttribution,
  selectionAllowedForPrimary,
  sourceIdentityOf,
} from './pane-selection';
import {
  getSelection,
  resetSelectionStore,
  subscribeSelection,
} from '@/lib/selection/selection-store';
import { PANE_BINDING_SCHEMA, type PaneBinding } from './binding';

const BINDING: PaneBinding = {
  schema_version: PANE_BINDING_SCHEMA,
  view_id: 'pv-0000000r',
  role: 'comparee',
  source: { kind: 'candidate', candidate_id: 'scn-1' },
  time: { mode: 'linked' },
};

const SOURCES = {
  schools: { ref_id: 'ref:schools', content_revision: 3 },
  other: { ref_id: 'ref:other', content_revision: 3 },
};

function feature(id: string | number, source = 'schools', layerId = 'schools__pts') {
  return { id, source, layer: { id: layerId }, properties: { id, name: `school-${id}` } };
}

beforeEach(() => {
  resetSelectionStore();
  resetPaneSelectionAttribution();
});

describe('publishPaneSelection', () => {
  it('发布到唯一 selection-store，并记录 view_id / revision / 真实 ref 身份', () => {
    let emissions = 0;
    const unsubscribe = subscribeSelection(() => { emissions += 1; });
    const result = publishPaneSelection([feature('sch-1')], { side: 'right', binding: BINDING, sources: SOURCES });
    unsubscribe();
    expect(result.published).toBe(true);
    expect(getSelection()).toMatchObject({
      source: 'map', layer_id: 'schools__pts', feature_id: 'sch-1',
      selected_ids: ['sch-1'], id_field: 'id',
    });
    expect(getPaneSelectionAttribution()).toMatchObject({
      view_id: 'pv-0000000r', side: 'right', layer_id: 'schools__pts',
      selection_revision: getSelection()?.revision,
      source_identity: 'ref:schools@3', id_field: 'id', relation: 'same_source',
    });
    expect(emissions).toBe(1);
  });

  it('无稳定 id → 不发布、不伪造归属', () => {
    const result = publishPaneSelection(
      [{ source: 'schools', layer: { id: 'schools__pts' }, properties: { name: 'x' } }],
      { side: 'right', binding: BINDING, sources: SOURCES },
    );
    expect(result).toMatchObject({ published: false, reason: 'no_stable_id', attribution: null });
    expect(getSelection()).toBeNull();
    expect(getPaneSelectionAttribution()).toBeNull();
  });

  it('空命中 / 无绑定 → 不发布', () => {
    expect(publishPaneSelection([], { side: 'right', binding: BINDING, sources: SOURCES }).published).toBe(false);
    expect(publishPaneSelection([feature(1)], { side: 'right', binding: undefined, sources: SOURCES }).published).toBe(false);
  });

  it('顶层 GeoJSON id 回退 $id；h- 内容哈希不当稳定 id', () => {
    const top = publishPaneSelection(
      [{ id: 42, source: 'schools', layer: { id: 'schools__pts' }, properties: {} }],
      { side: 'right', binding: BINDING, sources: SOURCES },
    );
    expect(top.attribution?.id_field).toBe('$id');
    expect(getSelection()?.selected_ids).toEqual(['42']);
    resetSelectionStore();
    const hashed = publishPaneSelection(
      [{ source: 'schools', layer: { id: 'schools__pts' }, properties: { id: 'h-deadbeef' } }],
      { side: 'right', binding: BINDING, sources: SOURCES },
    );
    expect(hashed.published).toBe(false);
  });

  it('快速重选：归属 revision 跟随最新选择，不污染旧值', () => {
    publishPaneSelection([feature('sch-1')], { side: 'right', binding: BINDING, sources: SOURCES });
    const first = getPaneSelectionAttribution();
    publishPaneSelection([feature('sch-2')], { side: 'right', binding: BINDING, sources: SOURCES });
    const second = getPaneSelectionAttribution();
    expect(second?.selection_revision).toBeGreaterThan(first?.selection_revision ?? 0);
    expect(getSelection()?.feature_id).toBe('sch-2');
    expect(second?.selection_revision).toBe(getSelection()?.revision);
  });
});

describe('canProjectSelection · 异源不猜', () => {
  it('同窗格可投影（即使数据身份未知）', () => {
    publishPaneSelection([feature('sch-1')], { side: 'right', binding: BINDING, sources: SOURCES });
    expect(canProjectSelection(getSelection(), getPaneSelectionAttribution(), {
      view_id: BINDING.view_id, source_identity: null, layer_id: 'schools__pts',
    })).toBe(true);
  });

  it('同 ref + 同 revision + 同层 + 同 id 字段 → 跨窗格可投影', () => {
    publishPaneSelection([feature('sch-1')], { side: 'right', binding: BINDING, sources: SOURCES });
    expect(canProjectSelection(getSelection(), getPaneSelectionAttribution(), {
      view_id: 'pv-0000000l', source_identity: 'ref:schools@3', layer_id: 'schools__pts', id_field: 'id',
    })).toBe(true);
  });

  it('异源同 id / 同 ref 不同 revision / 不同层 → 均不投影', () => {
    publishPaneSelection([feature('sch-1')], { side: 'right', binding: BINDING, sources: SOURCES });
    const selection = getSelection();
    const attribution = getPaneSelectionAttribution();
    for (const target of [
      { view_id: 'pv-0000000l', source_identity: 'ref:other@3', layer_id: 'schools__pts', id_field: 'id' },
      { view_id: 'pv-0000000l', source_identity: 'ref:schools@4', layer_id: 'schools__pts', id_field: 'id' },
      { view_id: 'pv-0000000l', source_identity: 'ref:schools@3', layer_id: 'schools__pts', id_field: '$id' },
      { view_id: 'pv-0000000l', source_identity: 'ref:schools@3', layer_id: 'other__pts', id_field: 'id' },
      { view_id: 'pv-0000000l', source_identity: null, layer_id: 'schools__pts', id_field: 'id' },
    ]) {
      expect(canProjectSelection(selection, attribution, target)).toBe(false);
    }
  });

  it('归属 revision 与当前选择不一致（迟到/被其他视图替换）→ 不投影', () => {
    publishPaneSelection([feature('sch-1')], { side: 'right', binding: BINDING, sources: SOURCES });
    const attribution = getPaneSelectionAttribution();
    expect(canProjectSelection(getSelection(), { ...attribution!, selection_revision: 0 }, {
      view_id: BINDING.view_id, source_identity: 'ref:schools@3', layer_id: 'schools__pts',
    })).toBe(false);
  });
});

describe('selectionAllowedForPrimary · 右图选择不污染主图', () => {
  it('异源同 layer id → 主图拒绝投影', () => {
    publishPaneSelection([feature('sch-1')], { side: 'right', binding: BINDING, sources: SOURCES });
    expect(selectionAllowedForPrimary(getSelection(), getPaneSelectionAttribution(), {
      schools: { ref_id: 'ref:other', content_revision: 3 },
    }, [{ id: 'schools__pts', source: 'schools', id_field: 'id' }])).toBe(false);
  });

  it('同 ref 同 revision → 主图允许投影', () => {
    publishPaneSelection([feature('sch-1')], { side: 'right', binding: BINDING, sources: SOURCES });
    expect(selectionAllowedForPrimary(getSelection(), getPaneSelectionAttribution(), SOURCES, [
      { id: 'schools__pts', source: 'schools', id_field: 'id' },
    ])).toBe(true);
  });

  it('无 pane 归属（旧主图选择）→ 保持旧行为', () => {
    expect(selectionAllowedForPrimary(null, null, SOURCES, [])).toBe(true);
  });

  it('左外部候选选择在对比关闭后仍不得污染主图', () => {
    publishPaneSelection([feature('sch-1')], {
      side: 'left',
      binding: { ...BINDING, view_id: 'pv-0000000l', role: 'baseline' },
      sources: SOURCES,
    });
    expect(selectionAllowedForPrimary(getSelection(), getPaneSelectionAttribution(), {
      schools: { ref_id: 'ref:other', content_revision: 3 },
    }, [{ id: 'schools__pts', source: 'schools', id_field: 'id' }])).toBe(false);
  });
});

describe('sourceIdentityOf / invalidate', () => {
  it('身份只来自真实 ref + revision；名称/层 id 不替代', () => {
    expect(sourceIdentityOf(SOURCES, 'schools')).toBe('ref:schools@3');
    expect(sourceIdentityOf({ x: { ref_id: 'ref:x' } }, 'x')).toBeNull();
    // url-only 来源（无 ref_id/ref）：经变量传入绕开字面量 excess-property
    // 检查 —— 意图不变：非 ref 来源不参与身份（函数只读 ref_id/ref）。
    type SourceRef = { ref_id?: string; ref?: string; content_revision?: number };
    const urlOnlySource: SourceRef & Record<string, unknown> = { url: 'https://example.test/x' };
    expect(sourceIdentityOf({ x: urlOnlySource }, 'x')).toBeNull();
    expect(sourceIdentityOf(SOURCES, 'missing')).toBeNull();
  });

  it('invalidate 只清匹配 view_id 的归属，不替 selection-store 清选择', () => {
    publishPaneSelection([feature('sch-1')], { side: 'right', binding: BINDING, sources: SOURCES });
    invalidatePaneSelection('pv-other');
    expect(getPaneSelectionAttribution()).not.toBeNull();
    invalidatePaneSelection(BINDING.view_id);
    expect(getPaneSelectionAttribution()).toBeNull();
    expect(getSelection()).not.toBeNull();
  });
});
