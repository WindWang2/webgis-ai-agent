import { describe, expect, it } from 'vitest';
import { defaultPrintLayout, type PrintLayoutV1 } from './contracts';
import { diffPageOverrides, diffPlanChanges, diffPlans, mergePageOverrideDeltas } from './plan-diff';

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

  it('authoritative workbench locks prevent reorder even when component projection is stale', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    draft.components[0].z = 1;
    draft.components[1].z = 0;
    draft.components[2].z = 2;
    draft.components[3].z = 3;
    draft.components[4].z = 4;
    expect(draft.components[0].locked).toBe(false);
    const r = diffPlans(committed, draft, ['title']);
    expect(r.fallbackReplace).toBe(true);
    expect(r.operations).toEqual([]);
    expect(r.replacementPlan?.components.find((c) => c.id === 'title')?.z).toBe(0);
  });

  it('authoritative locks block reorder targets even when the locked z is unchanged', () => {
    const committed = defaultPrintLayout();
    const draft = clone(committed);
    draft.components[0].z = 1;
    draft.components[1].z = 0;
    draft.components[2].z = 2;
    draft.components[3].z = 3;
    draft.components[4].z = 4;
    const r = diffPlans(committed, draft, new Set(['map']));
    expect(r.fallbackReplace).toBe(true);
    expect(r.operations).toEqual([]);
    expect(r.replacementPlan?.components.find((c) => c.id === 'map')?.z).toBe(0);
  });

  it('authoritative locks use bidirectional workbench family matching', () => {
    const committed = defaultPrintLayout();
    committed.components[2].id = 'legend__v2';
    const draft = clone(committed);
    draft.components[0].z = 1;
    draft.components[1].z = 0;
    draft.components[2].z = 2;
    draft.components[3].z = 3;
    draft.components[4].z = 4;
    const r = diffPlanChanges(committed, draft, 32, ['legend']);
    expect(r.fallbackReplace).toBe(true);
    expect(r.replacementPlan?.components.find((c) => c.id === 'legend__v2')?.z).toBe(0);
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

describe('G34 three-way page override merge', () => {
  function withPages(overrides: PrintLayoutV1['atlas']['pages'][number]['overrides'][] = [[], []]) {
    const plan = defaultPrintLayout();
    plan.atlas.pages = overrides.map((pageOverrides, index) => ({
      page_id: `p${index + 1}`, enabled: true, order: index + 1,
      title: `Page ${index + 1}`, overrides: pageOverrides, binding_digest: `d${index + 1}`,
    }));
    return plan;
  }

  it('merges a local base frame change while preserving external title text', () => {
    const base = defaultPrintLayout();
    const local = clone(base);
    local.components[1].frame = { x: 20, y: 40, width: 270, height: 150 };
    const fresh = clone(base);
    fresh.components[0].text = {
      ...fresh.components[0].text!, mode: 'literal', value: 'external title',
    };
    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.plan.components[1].frame).toEqual(local.components[1].frame);
    expect(merged?.plan.components[0].text?.value).toBe('external title');
  });

  it('merges local paper changes while preserving external component changes', () => {
    const base = defaultPrintLayout();
    const local = clone(base);
    local.paper = { profile: 'a3_landscape', width_mm: 420, height_mm: 297, orientation: 'landscape' };
    const fresh = clone(base);
    fresh.components[2].frame = { x: 25, y: 180, width: 100, height: 20 };
    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.plan.paper).toEqual(local.paper);
    expect(merged?.plan.components[2].frame).toEqual(fresh.components[2].frame);
  });

  it('returns null when fresh changed a z that local also changed', () => {
    const base = defaultPrintLayout();
    const local = clone(base);
    local.components[0].z = 1;
    local.components[1].z = 0;
    const fresh = clone(base);
    fresh.components[0].z = 2;
    expect(mergePageOverrideDeltas(base, local, fresh)).toBeNull();
  });

  it('preserves fresh added components while applying local field changes', () => {
    const base = defaultPrintLayout();
    const local = clone(base);
    local.components[1].frame.x = 20;
    const fresh = clone(base);
    fresh.components.push({
      id: 'north', kind: 'north_arrow', frame: { x: 260, y: 10, width: 20, height: 20 },
      z: 5, locked: false, visible: true,
    });
    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.plan.components.find((c) => c.id === 'north')).toEqual(fresh.components[5]);
    expect(merged?.plan.components[1].frame.x).toBe(20);
  });

  it('rejects local structural component changes', () => {
    const base = defaultPrintLayout();
    const local = clone(base);
    local.components.push({
      id: 'north', kind: 'north_arrow', frame: { x: 260, y: 10, width: 20, height: 20 },
      z: 5, locked: false, visible: true,
    });
    expect(mergePageOverrideDeltas(base, local, clone(base))).toBeNull();
  });

  it('merges local map_slot and group_id fields while preserving fresh unrelated fields', () => {
    const base = defaultPrintLayout();
    const local = clone(base);
    local.components[1].map_slot = { fit: 'crop' };
    local.components[0].group_id = 'header-group';
    const fresh = clone(base);
    fresh.components[1].visible = false;
    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.plan.components[1].map_slot?.fit).toBe('crop');
    expect(merged?.plan.components[1].visible).toBe(false);
    expect(merged?.plan.components[0].group_id).toBe('header-group');
  });

  it('preserves fresh unrelated component overrides on the same page', () => {
    const base = withPages([[
      { component_id: 'title', visible: false },
    ], []]);
    const local = clone(base);
    local.atlas.pages[0].overrides.push({
      component_id: 'legend', frame: { x: 180, y: 150, width: 100, height: 40 },
    });
    const fresh = clone(base);
    fresh.atlas.pages[0].overrides.push({ component_id: 'scale', visible: false });

    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.changedPageIds).toEqual(['p1']);
    expect(merged?.plan.atlas.pages[0].overrides).toEqual([
      { component_id: 'title', visible: false },
      { component_id: 'scale', visible: false },
      { component_id: 'legend', frame: { x: 180, y: 150, width: 100, height: 40 } },
    ]);
    expect(merged?.plan.atlas.pages[1].overrides).toEqual([]);
  });

  it('preserves a fresh unrelated field on the same component', () => {
    const base = withPages([[
      { component_id: 'legend', frame: { x: 15, y: 186, width: 110, height: 14 }, visible: true },
    ]]);
    const local = clone(base);
    local.atlas.pages[0].overrides[0].frame = { x: 30, y: 180, width: 100, height: 20 };
    const fresh = clone(base);
    fresh.atlas.pages[0].overrides[0].visible = false;

    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.plan.atlas.pages[0].overrides[0]).toEqual({
      component_id: 'legend', frame: { x: 30, y: 180, width: 100, height: 20 }, visible: false,
    });
  });

  it('applies local field deletion without disturbing fresh fields', () => {
    const base = withPages([[
      { component_id: 'legend', frame: { x: 15, y: 186, width: 110, height: 14 }, visible: false },
    ]]);
    const local = clone(base);
    delete local.atlas.pages[0].overrides[0].visible;
    const fresh = clone(base);
    fresh.atlas.pages[0].overrides[0].frame = { x: 20, y: 180, width: 100, height: 20 };

    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.plan.atlas.pages[0].overrides[0]).toEqual({
      component_id: 'legend', frame: { x: 20, y: 180, width: 100, height: 20 },
    });
  });

  it('creates a local override and preserves fresh fields on that component', () => {
    const base = withPages();
    const local = clone(base);
    local.atlas.pages[0].overrides.push({
      component_id: 'legend', frame: { x: 30, y: 180, width: 100, height: 20 },
    });
    const fresh = clone(base);
    fresh.atlas.pages[0].overrides.push({ component_id: 'legend', visible: false });

    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.plan.atlas.pages[0].overrides).toEqual([{
      component_id: 'legend', visible: false,
      frame: { x: 30, y: 180, width: 100, height: 20 },
    }]);
  });

  it('deletes a whole local override when fresh did not change it', () => {
    const base = withPages([[
      { component_id: 'legend', frame: { x: 15, y: 186, width: 110, height: 14 }, visible: false },
      { component_id: 'title', visible: true },
    ]]);
    const local = clone(base);
    local.atlas.pages[0].overrides = local.atlas.pages[0].overrides.filter(
      (override) => override.component_id !== 'legend');
    const fresh = clone(base);
    fresh.atlas.pages[0].overrides[1].visible = false;

    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.plan.atlas.pages[0].overrides).toEqual([
      { component_id: 'title', visible: false },
    ]);
  });

  it('returns null on a same-field conflict instead of losing either edit', () => {
    const base = withPages([[
      { component_id: 'legend', frame: { x: 15, y: 186, width: 110, height: 14 } },
    ]]);
    const local = clone(base);
    local.atlas.pages[0].overrides[0].frame = { x: 30, y: 180, width: 100, height: 20 };
    const fresh = clone(base);
    fresh.atlas.pages[0].overrides[0].frame = { x: 40, y: 170, width: 90, height: 25 };
    expect(mergePageOverrideDeltas(base, local, fresh)).toBeNull();
  });

  it('returns null for unsafe page set or metadata changes', () => {
    const base = withPages();
    const local = clone(base);
    const fresh = clone(base);
    fresh.atlas.pages[0].title = 'External rename';
    expect(mergePageOverrideDeltas(base, local, fresh)).toBeNull();

    const added = clone(base);
    added.atlas.pages.push({
      page_id: 'p3', enabled: true, order: 3, title: '', overrides: [], binding_digest: '',
    });
    expect(mergePageOverrideDeltas(base, local, added)).toBeNull();
    expect(mergePageOverrideDeltas(base, added, fresh)).toBeNull();
  });

  it('reports only pages whose merged overrides differ from fresh', () => {
    const base = withPages();
    const local = clone(base);
    local.atlas.pages[1].overrides.push({ component_id: 'scale', visible: false });
    const fresh = clone(base);
    fresh.atlas.pages[0].overrides.push({ component_id: 'title', visible: false });
    const merged = mergePageOverrideDeltas(base, local, fresh);
    expect(merged?.changedPageIds).toEqual(['p2']);
    expect(merged?.plan.atlas.pages[0].overrides).toEqual(fresh.atlas.pages[0].overrides);
  });

  it('rejects duplicate component override ids as ambiguous', () => {
    const base = withPages();
    const local = clone(base);
    local.atlas.pages[0].overrides.push(
      { component_id: 'legend', visible: false },
      { component_id: 'legend', visible: true },
    );
    expect(mergePageOverrideDeltas(base, local, clone(base))).toBeNull();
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
