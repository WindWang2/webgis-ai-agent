import { describe, expect, it } from 'vitest';
import { defaultPrintLayout, type PrintLayoutV1 } from './contracts';
import { diffPageOverrides, diffPlanChanges, diffPlans } from './plan-diff';

function clone(plan: PrintLayoutV1): PrintLayoutV1 {
  return structuredClone(plan);
}

describe('G34 plan diff → minimal operations', () => {
  it('identical plans produce no operations and no fallback', () => {
    const plan = defaultPrintLayout();
    const r = diffPlans(plan, clone(plan));
    expect(r.operations).toEqual([]);
    expect(r.fallbackReplace).toBe(false);
    expect(r.changedIds).toEqual([]);
  });

  it('single frame change → one set_frame op for that component', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    draft.components[1].frame = { x: 20, y: 40, width: 270, height: 150 };
    const r = diffPlans(committed, draft);
    expect(r.fallbackReplace).toBe(false);
    expect(r.changedIds).toEqual(['map']);
    expect(r.operations).toEqual([
      { op: 'set_frame', component_ids: ['map'], frame: { x: 20, y: 40, width: 270, height: 150 } },
    ]);
  });

  it('same typography value on several components batches into one op', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    const typo = { ...committed.components[0].typography!, size_pt: 20 };
    draft.components[0].typography = typo;
    draft.components[3].typography = typo;
    const r = diffPlans(committed, draft);
    expect(r.fallbackReplace).toBe(false);
    expect(r.operations).toEqual([
      { op: 'set_typography', component_ids: ['title', 'scale'], typography: typo },
    ]);
  });

  it('different typography values produce per-component ops', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    draft.components[0].typography = { ...committed.components[0].typography!, size_pt: 20 };
    draft.components[3].typography = { ...committed.components[3].typography!, size_pt: 8 };
    const r = diffPlans(committed, draft);
    expect(r.operations).toHaveLength(2);
    expect(r.operations[0].component_ids).toEqual(['title']);
    expect(r.operations[1].component_ids).toEqual(['scale']);
  });

  it('visibility toggles batch only when the target value is uniform', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    draft.components[0].visible = false;
    draft.components[2].visible = false;
    let r = diffPlans(committed, draft);
    expect(r.operations).toEqual([
      { op: 'set_visibility', component_ids: ['title', 'legend'], visible: false },
    ]);
    // 混合目标值：committed 里 scale 本来就隐藏 → draft 恢复 true，
    // 与 title→false 值不同 → 每组件一个 op。
    const committed2 = clone(committed);
    committed2.components[3].visible = false;
    const draft2 = clone(committed2);
    draft2.components[0].visible = false;
    draft2.components[3].visible = true;
    r = diffPlans(committed2, draft2);
    expect(r.operations).toHaveLength(2);
    expect(r.operations.map((o) => o.component_ids)).toEqual([['title'], ['scale']]);
  });

  it('z reorder expresses as reorder op only for contiguous 0..k-1 z', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    draft.components[0].z = 1;
    draft.components[1].z = 0;
    let r = diffPlans(committed, draft);
    expect(r.fallbackReplace).toBe(true);
    const draft2 = clone(committed);
    draft2.components[0].z = 0;
    draft2.components[1].z = 1;
    draft2.components[2].z = 2;
    draft2.components[3].z = 3;
    draft2.components[4].z = 4;
    r = diffPlans(committed, draft2);
    expect(r.fallbackReplace).toBe(false);
    expect(r.operations).toEqual([
      { op: 'reorder', component_ids: ['title', 'map', 'legend', 'scale', 'attribution'],
        order: ['title', 'map', 'legend', 'scale', 'attribution'] },
    ]);
  });

  it('paper change becomes set_paper op', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    draft.paper = { profile: 'a3_landscape', width_mm: 420, height_mm: 297, orientation: 'landscape' };
    const r = diffPlans(committed, draft);
    expect(r.fallbackReplace).toBe(false);
    expect(r.operations).toContainEqual({
      op: 'set_paper', profile: 'a3_landscape', width_mm: 420, height_mm: 297,
    });
  });

  it('component added/removed or atlas/template edits fall back to replace_plan', () => {
    const committed = defaultPrintLayout();
    const added = clone(committed);
    added.components.push({
      id: 'north', kind: 'north_arrow', frame: { x: 260, y: 10, width: 20, height: 20 },
      z: 0, locked: false, visible: true,
    });
    expect(diffPlans(committed, added).fallbackReplace).toBe(true);
    const atlasEdit = clone(committed);
    atlasEdit.atlas.toc = true;
    expect(diffPlans(committed, atlasEdit).fallbackReplace).toBe(true);
    const legendDefaults = clone(committed);
    legendDefaults.legend_defaults.columns = 3;
    expect(diffPlans(committed, legendDefaults).fallbackReplace).toBe(true);
  });

  it('null committed (initialize path) falls back to replace_plan', () => {
    const r = diffPlans(null, defaultPrintLayout());
    expect(r.fallbackReplace).toBe(true);
    expect(r.operations).toEqual([]);
  });

  it('map_slot changes emit set_map_slot with backend-supported keys', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    draft.components[1].map_slot = { fit: 'crop', frame_id: 'frame-2', frame_index: 2 };
    const r = diffPlans(committed, draft);
    expect(r.fallbackReplace).toBe(false);
    expect(r.changedIds).toEqual(['map']);
    expect(r.operations).toEqual([{
      op: 'set_map_slot', component_ids: ['map'],
      fit: 'crop', frame_id: 'frame-2', frame_index: 2,
    }]);
  });

  it('unhandled component fields fall back instead of producing an empty successful diff', () => {
    const committed = defaultPrintLayout();
    const groupChange = clone(committed);
    groupChange.components[0].group_id = 'group-1';
    expect(diffPlans(committed, groupChange)).toMatchObject({
      fallbackReplace: true, operations: [],
    });

    const kindChange = clone(committed);
    kindChange.components[0].kind = 'subtitle';
    expect(diffPlans(committed, kindChange)).toMatchObject({
      fallbackReplace: true, operations: [],
    });

    const extra = clone(committed);
    (extra.components[0] as unknown as Record<string, unknown>).unexpected = { value: 1 };
    expect(diffPlans(committed, extra)).toMatchObject({
      fallbackReplace: true, operations: [],
    });
  });

  it('map_slot removal or unsupported keys fall back because set_map_slot cannot express them', () => {
    const committed = defaultPrintLayout();
    const removed = clone(committed);
    removed.components[1].map_slot = undefined;
    expect(diffPlans(committed, removed).fallbackReplace).toBe(true);

    const unsupported = clone(committed);
    unsupported.components[1].map_slot = { fit: 'crop', unknown: true } as never;
    expect(diffPlans(committed, unsupported).fallbackReplace).toBe(true);
  });

  it('locked reorder falls back to a whole plan that preserves locked z', () => {
    const committed = defaultPrintLayout();
    committed.components[0].locked = true;
    const draft = clone(committed);
    draft.components[0].z = 4;
    draft.components[1].z = 0;
    draft.components[2].z = 1;
    draft.components[3].z = 2;
    draft.components[4].z = 3;
    const r = diffPlans(committed, draft);
    expect(r.fallbackReplace).toBe(true);
    expect(r.operations).toEqual([]);
    expect(r.replacementPlan?.components.find((c) => c.id === 'title')?.z).toBe(0);
    expect(draft.components.find((c) => c.id === 'title')?.z).toBe(4);
  });

  it('more than 32 ops degrades to a single replace_plan', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    // 默认计划只有 5 个组件 → 先补满 32 个（同 id 集合约束：这里直接在
    // 两份计划里同步补，保持身份一致）。
    for (let i = 0; i < 30; i += 1) {
      const comp = {
        id: `extra${i}`, kind: 'text_block' as const,
        frame: { x: 10 + i, y: 100, width: 10, height: 5 },
        z: 0, locked: false, visible: true,
      };
      committed.components.push(comp);
      draft.components.push({ ...comp });
    }
    for (const c of draft.components) {
      c.frame = { ...c.frame, x: c.frame.x + 1 };
    }
    const r = diffPlans(committed, draft);
    expect(r.fallbackReplace).toBe(true);
    expect(r.operations).toEqual([]);
  });
});

describe('G34 page override diff (WP4)', () => {
  it('override change on one page emits a single set_pages op', () => {
    const committed = defaultPrintLayout();
    committed.atlas.pages = [{
      page_id: 'p2', enabled: true, order: 1, title: 'P2',
      overrides: [], binding_digest: 'd',
    }];
    const draft = structuredClone(committed);
    draft.atlas.pages[0].overrides = [
      { component_id: 'legend', frame: { x: 180, y: 150, width: 100, height: 40 } },
    ];
    const r = diffPageOverrides(committed, draft);
    expect(r.fallbackReplace).toBe(false);
    expect(r.operations).toHaveLength(1);
    expect(r.operations[0]).toEqual({
      op: 'set_pages',
      pages: [{ page_id: 'p2', overrides: [{ component_id: 'legend', frame: { x: 180, y: 150, width: 100, height: 40 } }] }],
    });
    expect(r.changedIds).toEqual(['legend']);
  });

  it('override-only changes are ignored by base diff and emitted by page diff', () => {
    const committed = defaultPrintLayout();
    committed.atlas.pages = [{
      page_id: 'p2', enabled: true, order: 1, title: 'P2',
      overrides: [], binding_digest: 'd',
    }];
    const draft = structuredClone(committed);
    draft.atlas.pages[0].overrides = [
      { component_id: 'legend', frame: { x: 180, y: 150, width: 100, height: 40 } },
    ];
    expect(diffPlans(committed, draft)).toEqual({
      operations: [], fallbackReplace: false, changedIds: [],
    });
    expect(diffPageOverrides(committed, draft).operations).toHaveLength(1);
  });

  it('page metadata or ordering changes still force whole-plan fallback', () => {
    const committed = defaultPrintLayout();
    committed.atlas.pages = [
      { page_id: 'p1', enabled: true, order: 1, title: 'One', overrides: [], binding_digest: 'a' },
      { page_id: 'p2', enabled: true, order: 2, title: 'Two', overrides: [], binding_digest: 'b' },
    ];
    const metadata = structuredClone(committed);
    metadata.atlas.pages[0].title = 'Renamed';
    expect(diffPlans(committed, metadata).fallbackReplace).toBe(true);
    const reordered = structuredClone(committed);
    reordered.atlas.pages.reverse();
    expect(diffPlans(committed, reordered).fallbackReplace).toBe(true);
  });

  it('combined base and page operations share the 32-op budget', () => {
    const committed = defaultPrintLayout();
    for (let i = 0; i < 27; i += 1) {
      committed.components.push({
        id: `extra${i}`, kind: 'text_block',
        frame: { x: 10 + i, y: 100, width: 10, height: 5 },
        z: 0, locked: false, visible: true,
      });
    }
    committed.atlas.pages = [
      { page_id: 'p1', enabled: true, order: 1, title: '', overrides: [], binding_digest: '' },
      { page_id: 'p2', enabled: true, order: 2, title: '', overrides: [], binding_digest: '' },
    ];
    const draft = structuredClone(committed);
    for (const component of draft.components) component.frame.x += 1;
    draft.atlas.pages[0].overrides = [{ component_id: 'title', visible: false }];
    draft.atlas.pages[1].overrides = [{ component_id: 'legend', visible: false }];
    // 32 base frame ops + 2 page ops：分别看都合法，合并后必须回退。
    expect(diffPlans(committed, draft).fallbackReplace).toBe(false);
    expect(diffPageOverrides(committed, draft).operations).toHaveLength(2);
    expect(diffPlanChanges(committed, draft)).toMatchObject({
      fallbackReplace: true, operations: [],
    });
    expect(diffPlanChanges(committed, draft, 100).fallbackReplace).toBe(true);
  });

  it('combined diff emits page ops before base ops at the exact budget boundary', () => {
    const committed = defaultPrintLayout();
    for (let i = 0; i < 26; i += 1) {
      committed.components.push({
        id: `extra${i}`, kind: 'text_block',
        frame: { x: 10 + i, y: 100, width: 10, height: 5 },
        z: 0, locked: false, visible: true,
      });
    }
    committed.atlas.pages = [{
      page_id: 'p1', enabled: true, order: 1, title: '', overrides: [], binding_digest: '',
    }];
    const draft = structuredClone(committed);
    for (const component of draft.components) component.frame.x += 1;
    draft.atlas.pages[0].overrides = [{ component_id: 'title', visible: false }];
    const r = diffPlanChanges(committed, draft);
    expect(r.fallbackReplace).toBe(false);
    expect(r.operations).toHaveLength(32);
    expect(r.operations[0].op).toBe('set_pages');
    expect(r.operations.at(-1)?.op).toBe('set_frame');
  });

  it('identical overrides and page-set changes are handled honestly', () => {
    const committed = defaultPrintLayout();
    const same = structuredClone(committed);
    expect(diffPageOverrides(committed, same).operations).toEqual([]);
    const addedPage = structuredClone(committed);
    addedPage.atlas.pages.push({ page_id: 'pX', enabled: true, order: 9, title: '', overrides: [], binding_digest: '' });
    expect(diffPageOverrides(committed, addedPage).fallbackReplace).toBe(true);
    expect(diffPageOverrides(null, same).fallbackReplace).toBe(true);
  });
});
