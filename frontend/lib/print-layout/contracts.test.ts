import { describe, expect, it } from 'vitest';
import {
  DRAFT_UNDO_LIMIT, applyPageOverrides, defaultPrintLayout, draftFieldErrors, initialPrintLayoutState,
  isDraftDirty, reducePrintLayout,
} from './contracts';

describe('G34 print layout state machine', () => {
  it('default plan validates and is A4 landscape in millimetres', () => {
    const plan = defaultPrintLayout();
    expect(plan.version).toBe('print_layout.v1');
    expect(plan.paper.width_mm).toBe(297);
    expect(plan.paper.height_mm).toBe(210);
    expect(draftFieldErrors(plan)).toEqual([]);
    expect(plan.components.find((component) => component.id === 'title')?.typography?.weight)
      .toBe('normal');
  });

  it('rejects unknown versions, out-of-paper frames and invalid legend columns', () => {
    const plan = defaultPrintLayout();
    const bad = {
      ...plan,
      version: 'print_layout.v9' as never,
      components: [
        { ...plan.components[0], frame: { x: 290, y: 10, width: 100, height: 18 } },
        { ...plan.components[2], legend: { ...plan.components[2].legend!, columns: 9 } },
      ],
    };
    const errors = draftFieldErrors(bad);
    expect(errors).toContain('unknown_version');
    expect(errors.some((e) => e.startsWith('outside_paper:'))).toBe(true);
    expect(errors.some((e) => e.startsWith('invalid_legend_columns:'))).toBe(true);
  });

  it('zoom changes display only, never the stored millimetre frame', () => {
    const plan = defaultPrintLayout();
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan, revision: 7,
    });
    const before = JSON.stringify(state.draft);
    state = reducePrintLayout(state, { type: 'zoom', zoom: 3 });
    expect(state.zoom).toBe(3);
    expect(JSON.stringify(state.draft)).toBe(before);
  });

  it('generation guard drops a stale preview from a previous page', () => {
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan: defaultPrintLayout(), revision: 1,
    });
    state = reducePrintLayout(state, { type: 'page-switch', pageId: 'p2' });
    expect(state.generation).toBe(1);
    const stale = reducePrintLayout(state, {
      type: 'preview-ok', generation: 0, svg: '<svg>old</svg>',
      receipt: {}, fingerprint: 'old-page',
    });
    expect(stale.previewSvg).toBeNull();
    expect(stale.previewFingerprint).toBeNull();
    const fresh = reducePrintLayout(state, {
      type: 'preview-ok', generation: 1, svg: '<svg>new</svg>',
      receipt: {}, fingerprint: 'current-page',
    });
    expect(fresh.previewSvg).toContain('new');
    expect(fresh.previewFingerprint).toBe('current-page');
  });

  it('load-start can adopt a newer generation without an extra increment', () => {
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan: defaultPrintLayout(), revision: 1,
    });
    state = reducePrintLayout(state, { type: 'page-switch', pageId: 'p2' });
    expect(state.generation).toBe(1);
    state = reducePrintLayout(state, { type: 'load-start', generation: 7 });
    expect(state.generation).toBe(7);
    expect(state.phase).toBe('loading');
    const stale = reducePrintLayout(state, {
      type: 'load-ok', generation: 1, plan: defaultPrintLayout(), revision: 2,
    });
    expect(stale).toBe(state);
  });

  it('load-ok adopts an explicit first page without incrementing generation', () => {
    const state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-start', generation: 4,
    });
    const loaded = reducePrintLayout(state, {
      type: 'load-ok', generation: 4, plan: defaultPrintLayout(), revision: 2, pageId: 'p2',
    });
    expect(loaded.generation).toBe(4);
    expect(loaded.pageId).toBe('p2');
    expect(loaded.phase).toBe('committed');
  });

  it('draft is dirty until cancelled or committed', () => {
    const plan = defaultPrintLayout();
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan, revision: 3,
    });
    expect(isDraftDirty(state.committed, state.draft)).toBe(false);
    state = reducePrintLayout(state, {
      type: 'patch-component', id: 'title',
      patch: { frame: { x: 15, y: 10, width: 180, height: 24 } },
    });
    expect(state.phase).toBe('draft');
    expect(isDraftDirty(state.committed, state.draft)).toBe(true);
    state = reducePrintLayout(state, { type: 'restore-committed' });
    expect(isDraftDirty(state.committed, state.draft)).toBe(false);
  });

  it('cancel yields an explicit terminal state, never a fake completed', () => {
    const state = reducePrintLayout(initialPrintLayoutState(), { type: 'cancel' });
    expect(state.phase).toBe('cancelled');
    expect(state.errors).toContain('cancelled');
    expect(state.busy).toBe(false);
  });

  it('preview-stale releases busy without clobbering a newer operation', () => {
    const plan = defaultPrintLayout();
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan, revision: 1,
    });
    state = reducePrintLayout(state, {
      type: 'patch-component', id: 'title', patch: { visible: false },
    });
    state = reducePrintLayout(state, { type: 'preview-start' });
    expect(state.busy).toBe(true);
    state = reducePrintLayout(state, { type: 'preview-stale', generation: 0 });
    expect(state.busy).toBe(false);
    expect(state.phase).toBe('draft');

    const staleGeneration = reducePrintLayout(state, {
      type: 'preview-stale', generation: 99,
    });
    expect(staleGeneration).toBe(state);
  });

  it('successful older apply updates committed but preserves newer draft and undo stacks', () => {
    const plan = defaultPrintLayout();
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan, revision: 3,
    });
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit', frames: { title: { x: 30, y: 10, width: 180, height: 18 } },
    });
    // 模拟旧 Apply 在途时用户又产生新编辑。
    state = reducePrintLayout(state, {
      type: 'patch-component', id: 'title', patch: { visible: false },
    });
    const draftBefore = state.draft;
    const undoBefore = state.draftUndo;
    const redoBefore = state.draftRedo;
    const applied = structuredClone(plan);
    applied.components[1].frame.x = 20;
    state = reducePrintLayout(state, {
      type: 'apply-ok-preserve-draft', plan: applied, revision: 4,
    });
    expect(state.committed).toEqual(applied);
    expect(state.revision).toBe(4);
    expect(state.draft).toBe(draftBefore);
    expect(state.draftUndo).toBe(undoBefore);
    expect(state.draftRedo).toBe(redoBefore);
    expect(state.busy).toBe(false);
    expect(state.externalDrift).toBe(false);
    expect(state.phase).toBe('draft');
  });
});

describe('G34 gesture transaction (WP1)', () => {
  function loadedState() {
    return reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan: defaultPrintLayout(), revision: 5,
    });
  }

  it('ghost frames render without touching the draft until commit', () => {
    let state = loadedState();
    const before = JSON.stringify(state.draft);
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    expect(state.gestureActive).toBe(true);
    state = reducePrintLayout(state, {
      type: 'gesture-ghost', frames: { title: { x: 30, y: 10, width: 180, height: 18 } },
    });
    expect(state.ghostFrames?.title.x).toBe(30);
    expect(JSON.stringify(state.draft)).toBe(before);       // draft 未动
    expect(state.phase).toBe('committed');                  // phase 未动
    state = reducePrintLayout(state, { type: 'gesture-cancel' });
    expect(state.ghostFrames).toBeNull();
    expect(state.gestureActive).toBe(false);
    expect(JSON.stringify(state.draft)).toBe(before);       // 取消零写入
  });

  it('gesture commit applies the frame set atomically and records undo', () => {
    let state = loadedState();
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit',
      frames: {
        title: { x: 40, y: 12, width: 180, height: 18 },
        scale: { x: 220, y: 186, width: 62, height: 12 },
      },
    });
    expect(state.gestureActive).toBe(false);
    expect(state.phase).toBe('draft');
    expect(state.draft!.components.find((c) => c.id === 'title')!.frame.x).toBe(40);
    expect(state.draft!.components.find((c) => c.id === 'scale')!.frame.width).toBe(62);
    expect(state.draftUndo).toHaveLength(1);
    expect(Object.keys(state.draftUndo[0].frames).sort()).toEqual(['scale', 'title']);
    expect(state.draftUndo[0].pageId).toBe('');
    expect(state.draftRedo).toEqual([]);
  });

  it('page-scoped gesture commit writes page overrides, never the base frames', () => {
    const plan = defaultPrintLayout();
    plan.atlas.pages = [{
      page_id: 'p2', enabled: true, order: 1, title: '第二页',
      overrides: [], binding_digest: 'd2',
    }];
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan, revision: 2,
    });
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit',
      frames: { legend: { x: 180, y: 150, width: 100, height: 40 } },
      pageId: 'p2',
    });
    // 页生效帧 = 覆写后的值
    const page = state.draft!.atlas.pages.find((p) => p.page_id === 'p2')!;
    expect(page.overrides[0]).toEqual({
      component_id: 'legend',
      frame: { x: 180, y: 150, width: 100, height: 40 },
    });
    // 基础版式不动（其他页/主计划页不受影响）
    expect(state.draft!.components.find((c) => c.id === 'legend')!.frame.x).toBe(15);
    expect(state.draftUndo[0].pageId).toBe('p2');
    expect(state.draftUndo[0].priorOverrides).toEqual([]);
    // undo 恢复页作用域的完整覆写前结构：新建的 override 必须被删除。
    state = reducePrintLayout(state, { type: 'undo-draft' });
    const pageAfterUndo = state.draft!.atlas.pages.find((p) => p.page_id === 'p2')!;
    expect(pageAfterUndo.overrides).toEqual([]);
    state = reducePrintLayout(state, { type: 'redo-draft' });
    const pageAfterRedo = state.draft!.atlas.pages.find((p) => p.page_id === 'p2')!;
    expect(pageAfterRedo.overrides).toEqual([{
      component_id: 'legend',
      frame: { x: 180, y: 150, width: 100, height: 40 },
    }]);
  });

  it('page-scoped property patch writes only the override and preserves base fields', () => {
    const plan = defaultPrintLayout();
    plan.atlas.pages = [{
      page_id: 'p2', enabled: true, order: 1, title: '第二页',
      overrides: [{ component_id: 'title', frame: { x: 30, y: 10, width: 180, height: 18 } }],
      binding_digest: 'd2',
    }];
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan, revision: 2,
    });
    const baseBefore = structuredClone(state.draft!.components[0]);
    state = reducePrintLayout(state, {
      type: 'patch-component-page', pageId: 'p2', id: 'title',
      patch: { frame: { x: 40, y: 12, width: 170, height: 18 }, visible: false },
    });
    expect(state.draft!.components[0]).toEqual(baseBefore);
    const page = state.draft!.atlas.pages[0];
    expect(page.overrides).toEqual([{
      component_id: 'title',
      frame: { x: 40, y: 12, width: 170, height: 18 },
      visible: false,
    }]);
    const effective = applyPageOverrides(state.draft!.components, page)[0];
    expect(effective.frame.x).toBe(40);
    expect(effective.visible).toBe(false);
  });

  it('page-scoped property patch with empty pageId delegates to base component semantics', () => {
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan: defaultPrintLayout(), revision: 1,
    });
    state = reducePrintLayout(state, {
      type: 'patch-component-page', pageId: '', id: 'title', patch: { visible: false },
    });
    expect(state.draft!.components[0].visible).toBe(false);
    expect(state.draft!.atlas.pages).toEqual([]);
  });

  it('page-scoped undo restores exact prior override order and unrelated fields', () => {
    const plan = defaultPrintLayout();
    plan.atlas.pages = [{
      page_id: 'p2', enabled: true, order: 1, title: '第二页',
      overrides: [
        { component_id: 'scale', visible: false },
        { component_id: 'legend', frame: { x: 20, y: 180, width: 100, height: 14 } },
      ],
      binding_digest: 'd2',
    }];
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan, revision: 2,
    });
    const prior = structuredClone(state.draft!.atlas.pages[0].overrides);
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit', pageId: 'p2',
      frames: { title: { x: 35, y: 10, width: 180, height: 18 } },
    });
    expect(state.draft!.atlas.pages[0].overrides).toHaveLength(3);
    state = reducePrintLayout(state, { type: 'undo-draft' });
    expect(state.draft!.atlas.pages[0].overrides).toEqual(prior);
  });

  it('page-scoped commit ignores unknown pages (backend PAGE_NOT_FOUND 语义前端镜像)', () => {
    let state = loadedState();
    const beforeJson = JSON.stringify(state.draft);
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit',
      frames: { legend: { x: 180, y: 150, width: 100, height: 40 } },
      pageId: 'ghost-page',
    });
    expect(JSON.stringify(state.draft)).toBe(beforeJson);  // 零写入
    expect(state.gestureActive).toBe(false);
  });

  it('locked components are skipped by the gesture frame set', () => {
    const plan = defaultPrintLayout();
    plan.components.find((c) => c.id === 'title')!.locked = true;
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan, revision: 1,
    });
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit', frames: { title: { x: 99, y: 99, width: 5, height: 5 } },
    });
    expect(state.draft!.components.find((c) => c.id === 'title')!.frame.x).toBe(15);
    expect(state.gestureActive).toBe(false);
  });

  it('property and plan patches invalidate frame undo/redo snapshots', () => {
    let state = loadedState();
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit', frames: { title: { x: 30, y: 10, width: 180, height: 18 } },
    });
    state = reducePrintLayout(state, { type: 'undo-draft' });
    expect(state.draftRedo).toHaveLength(1);
    state = reducePrintLayout(state, {
      type: 'patch-component', id: 'title', patch: { visible: false },
    });
    expect(state.draftUndo).toEqual([]);
    expect(state.draftRedo).toEqual([]);
    expect(state.draft!.components[0].visible).toBe(false);

    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit', frames: { title: { x: 40, y: 10, width: 180, height: 18 } },
    });
    state = reducePrintLayout(state, {
      type: 'patch-plan', patch: { paper: { ...state.draft!.paper, profile: 'custom' } },
    });
    expect(state.draftUndo).toEqual([]);
    expect(state.draftRedo).toEqual([]);
  });

  it('page property patches invalidate prior override snapshots so undo cannot delete them', () => {
    const plan = defaultPrintLayout();
    plan.atlas.pages = [{
      page_id: 'p2', enabled: true, order: 1, title: '第二页',
      overrides: [], binding_digest: 'd2',
    }];
    let state = reducePrintLayout(initialPrintLayoutState(), {
      type: 'load-ok', generation: 0, plan, revision: 2,
    });
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit', pageId: 'p2',
      frames: { title: { x: 35, y: 10, width: 180, height: 18 } },
    });
    state = reducePrintLayout(state, {
      type: 'patch-component-page', pageId: 'p2', id: 'title', patch: { visible: false },
    });
    expect(state.draftUndo).toEqual([]);
    const before = state;
    state = reducePrintLayout(state, { type: 'undo-draft' });
    expect(state).toBe(before);
    expect(state.draft!.atlas.pages[0].overrides[0].visible).toBe(false);
  });

  it('draft undo/redo restores frames in LIFO order', () => {
    let state = loadedState();
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit', frames: { title: { x: 30, y: 10, width: 180, height: 18 } },
    });
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-commit', frames: { title: { x: 50, y: 14, width: 180, height: 18 } },
    });
    expect(state.draft!.components.find((c) => c.id === 'title')!.frame.x).toBe(50);
    state = reducePrintLayout(state, { type: 'undo-draft' });
    expect(state.draft!.components.find((c) => c.id === 'title')!.frame.x).toBe(30);
    state = reducePrintLayout(state, { type: 'undo-draft' });
    expect(state.draft!.components.find((c) => c.id === 'title')!.frame.x).toBe(15);
    state = reducePrintLayout(state, { type: 'redo-draft' });
    expect(state.draft!.components.find((c) => c.id === 'title')!.frame.x).toBe(30);
    state = reducePrintLayout(state, { type: 'redo-draft' });
    expect(state.draft!.components.find((c) => c.id === 'title')!.frame.x).toBe(50);
    // 两次 undo 把栈清空后再 undo 是 no-op（同引用）。
    state = reducePrintLayout(state, { type: 'undo-draft' });
    state = reducePrintLayout(state, { type: 'undo-draft' });
    const stuck = reducePrintLayout(state, { type: 'undo-draft' });
    expect(stuck).toBe(state);
    // restore-committed 清栈（提交后的撤销走系统机制，不建第二栈）。
    state = reducePrintLayout(state, { type: 'restore-committed' });
    expect(state.draftUndo).toEqual([]);
    expect(state.draftRedo).toEqual([]);
  });

  it('undo/redo stack is bounded at DRAFT_UNDO_LIMIT entries', () => {
    let state = loadedState();
    for (let i = 0; i < DRAFT_UNDO_LIMIT + 5; i += 1) {
      state = reducePrintLayout(state, { type: 'gesture-begin' });
      state = reducePrintLayout(state, {
        type: 'gesture-commit',
        frames: { title: { x: 15 + i, y: 10, width: 180, height: 18 } },
      });
    }
    expect(state.draftUndo.length).toBe(DRAFT_UNDO_LIMIT);
    expect(state.draft!.components.find((c) => c.id === 'title')!.frame.x).toBe(15 + DRAFT_UNDO_LIMIT + 4);
  });

  it('page switch aborts an active gesture (ghost dropped, draft kept)', () => {
    let state = loadedState();
    state = reducePrintLayout(state, { type: 'gesture-begin' });
    state = reducePrintLayout(state, {
      type: 'gesture-ghost', frames: { title: { x: 44, y: 10, width: 180, height: 18 } },
    });
    state = reducePrintLayout(state, { type: 'page-switch', pageId: 'p2' });
    expect(state.gestureActive).toBe(false);
    expect(state.ghostFrames).toBeNull();
    expect(state.draft!.components.find((c) => c.id === 'title')!.frame.x).toBe(15);
  });

  it('external drift clears on the next authoritative load', () => {
    let state = loadedState();
    state = reducePrintLayout(state, { type: 'external-drift', drift: true });
    expect(state.externalDrift).toBe(true);
    state = reducePrintLayout(state, {
      type: 'load-ok', generation: state.generation, plan: defaultPrintLayout(), revision: 6,
    });
    expect(state.externalDrift).toBe(false);
  });
});
