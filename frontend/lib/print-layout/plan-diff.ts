/**
 * G34 交互提交的最小 operation 计算（WP1）。
 *
 * 任务约束：既有 `replace_plan` 路径保持兼容，但**交互**使用最小 operation，
 * 避免整份覆盖把无关字段（他人在别页的 override、模板表等）一并重写。
 *
 * 策略（纯函数，draft 与 committed 都来自同一 UI 会话的 clone）：
 * * 组件级 diff（frame/typography/text/legend/map_slot/visible）→ 对应 set_* op；
 *   同族且**目标值完全相等**的组件合成一个批量 op（后端 op 对全体
 *   component_ids 生效），值不同则每组件一个 op（≤32 op 预算由调用方把
 *   组件帽 32 与单组件单 op 对齐）。
 * * z 差异 → `reorder`（overlay 重排只产出 0..k-1 连续 z，与后端语义一致）。
 * * paper / safe_area 差异 → `set_paper` / `set_safe_area`。
 * * 其余顶层差异（legend_defaults/templates/atlas 结构/source…）或组件
 *   身份集合变化 → `fallbackReplace=true`，调用方退回整份 `replace_plan`
 *  （CAS + 锁收口仍是权威）。
 */

import type { PageOverride, PrintComponent, PrintLayoutV1 } from './contracts';
import { frameEq } from './paper-geometry';

/** 与后端 apply_operations 的 32 op/笔 上限一致（operations.py L396）。 */
export const MAX_DIFF_OPERATIONS = 32;

export interface PlanDiffResult {
  operations: Array<Record<string, unknown>>;
  /** true = 无法用最小 op 表达，调用方应退回 replace_plan。 */
  fallbackReplace: boolean;
  /** 参与 diff 的组件 id（诊断/测试用）。 */
  changedIds: string[];
  /**
   * 仅锁约束导致回退时提供：保留 committed 锁定组件 z 的整份计划。
   * 调用方应优先使用它，而不是原样 replace_plan（否则后端锁校验会拒绝）。
   */
  replacementPlan?: PrintLayoutV1;
}

function shallowEq(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

function componentById(plan: PrintLayoutV1 | null): Map<string, PrintComponent> {
  return new Map((plan?.components ?? []).map((c) => [c.id, c]));
}

/** 同值分组：Map<json 值, ids[]>（插入序稳定）。 */
function groupByValue(
  entries: Array<{ id: string; value: unknown }>,
): Array<{ value: unknown; ids: string[] }> {
  const groups = new Map<string, { value: unknown; ids: string[] }>();
  for (const e of entries) {
    const key = JSON.stringify(e.value ?? null);
    const g = groups.get(key);
    if (g) g.ids.push(e.id);
    else groups.set(key, { value: e.value, ids: [e.id] });
  }
  return [...groups.values()];
}

const RESERVED_KEYS: Array<keyof PrintLayoutV1> = [
  'legend_defaults', 'templates', 'template_id', 'template_version',
  'source', 'font_asset_version', 'updated_at', 'version', 'render_path',
];

/** diffPlans 能无损映射的组件字段；其余字段变化必须整笔回退。 */
const HANDLED_COMPONENT_KEYS = new Set([
  'id', 'kind', 'frame', 'z', 'locked', 'visible',
  'typography', 'text', 'legend', 'map_slot',
]);
const MAP_SLOT_KEYS = new Set(['fit', 'frame_id', 'frame_index']);

function authoritativeLocks(lockedIds?: Iterable<string>): ReadonlySet<string> {
  return new Set([...(lockedIds ?? [])].filter((id) => typeof id === 'string' && id.length > 0));
}

/** 与后端 workbench lock 同口径：精确命中 + 双向显式 `__` 族前缀。 */
function lockMatches(lockId: string, componentId: string): boolean {
  return lockId === componentId
    || componentId.startsWith(`${lockId}__`)
    || lockId.startsWith(`${componentId}__`);
}

function componentIsLocked(
  component: PrintComponent,
  before: PrintComponent | undefined,
  lockedIds: ReadonlySet<string>,
): boolean {
  if (component.locked || before?.locked) return true;
  for (const lockId of lockedIds) {
    if (lockMatches(lockId, component.id)) return true;
  }
  return false;
}

function fallback(changedIds: string[] = [], replacementPlan?: PrintLayoutV1): PlanDiffResult {
  return {
    operations: [], fallbackReplace: true, changedIds,
    ...(replacementPlan ? { replacementPlan: structuredClone(replacementPlan) } : {}),
  };
}

/** 页册结构/元数据比较：只剔除由 diffPageOverrides 专门处理的 overrides。 */
function atlasMetadata(plan: PrintLayoutV1): unknown {
  return {
    ...plan.atlas,
    pages: plan.atlas.pages.map(({ overrides: _overrides, ...metadata }) => metadata),
  };
}

/** 锁定组件不可参与 reorder；整份回退计划保留其 committed z。 */
function lockPreservingReorderPlan(
  committed: PrintLayoutV1, draft: PrintLayoutV1, lockedIds: ReadonlySet<string>,
): PrintLayoutV1 {
  const replacement = structuredClone(draft);
  const base = componentById(committed);
  for (const component of replacement.components) {
    const before = base.get(component.id);
    if (before && componentIsLocked(component, before, lockedIds)) component.z = before.z;
  }
  return replacement;
}

export function diffPlans(
  committed: PrintLayoutV1 | null, draft: PrintLayoutV1, lockedIds?: Iterable<string>,
): PlanDiffResult {
  const operations: Array<Record<string, unknown>> = [];
  const changedIds: string[] = [];
  const locks = authoritativeLocks(lockedIds);
  if (!committed) return fallback();
  const base = componentById(committed);
  const next = componentById(draft);
  // 身份集合变化（新增/删除组件）没有交互 op。
  if (base.size !== next.size || [...base.keys()].some((id) => !next.has(id))) {
    return fallback();
  }
  // 页级 overrides 由 diffPageOverrides 发 set_pages；页集合/顺序/元数据仍须回退。
  if (!shallowEq(atlasMetadata(committed), atlasMetadata(draft))) return fallback();

  const frames: Array<{ id: string; value: unknown }> = [];
  const typos: Array<{ id: string; value: unknown }> = [];
  const texts: Array<{ id: string; value: unknown }> = [];
  const legends: Array<{ id: string; value: unknown }> = [];
  const mapSlots: Array<{ id: string; value: unknown }> = [];
  const visibles: Array<{ id: string; value: unknown }> = [];
  const zChanged: Array<{ id: string; z: number }> = [];

  for (const [id, c] of next) {
    const b = base.get(id)!;
    const changed: string[] = [];
    const keys = new Set([...Object.keys(b), ...Object.keys(c)]);
    for (const key of keys) {
      if (HANDLED_COMPONENT_KEYS.has(key) || key === 'locked') continue;
      if (!shallowEq((b as unknown as Record<string, unknown>)[key],
                     (c as unknown as Record<string, unknown>)[key])) {
        return fallback(changedIds);
      }
    }
    if (b.kind !== c.kind) return fallback([...changedIds, id]);
    if (!frameEq(c.frame, b.frame)) { changed.push('frame'); frames.push({ id, value: c.frame }); }
    if (!shallowEq(c.typography ?? null, b.typography ?? null)) {
      // set_typography 是 merge，无法删除整个字段。
      if (c.typography == null) return fallback([...changedIds, id]);
      changed.push('typography'); typos.push({ id, value: c.typography });
    }
    if (!shallowEq(c.text ?? null, b.text ?? null)) {
      if (c.text == null) return fallback([...changedIds, id]);
      changed.push('text'); texts.push({ id, value: c.text });
    }
    if (!shallowEq(c.legend ?? null, b.legend ?? null)) {
      if (c.legend == null) return fallback([...changedIds, id]);
      changed.push('legend'); legends.push({ id, value: c.legend });
    }
    if (!shallowEq(c.map_slot ?? null, b.map_slot ?? null)) {
      if (c.map_slot == null) return fallback([...changedIds, id]);
      const previousKeys = Object.keys(b.map_slot ?? {});
      if (previousKeys.some((key) => !Object.hasOwn(c.map_slot!, key))
          || Object.keys(c.map_slot).some((key) => !MAP_SLOT_KEYS.has(key))) {
        return fallback([...changedIds, id]); // set_map_slot 只能写入/置空已知键。
      }
      changed.push('map_slot'); mapSlots.push({ id, value: c.map_slot });
    }
    if (c.visible !== b.visible) {
      changed.push('visible'); visibles.push({ id, value: c.visible });
    }
    if (c.z !== b.z) zChanged.push({ id, z: c.z });
    if (changed.length > 0) changedIds.push(id);
  }

  if (!shallowEq(committed.paper, draft.paper)) {
    operations.push({
      op: 'set_paper',
      profile: draft.paper.profile,
      width_mm: draft.paper.width_mm,
      height_mm: draft.paper.height_mm,
    });
  }
  if (!shallowEq(committed.safe_area, draft.safe_area)) {
    operations.push({ op: 'set_safe_area', safe_area: draft.safe_area });
  }
  // set_typography/set_text 是合并 patch（后端 {**old, **patch}）；同值组直接批量。
  for (const g of groupByValue(typos)) {
    operations.push({ op: 'set_typography', component_ids: g.ids, typography: g.value });
  }
  for (const g of groupByValue(texts)) {
    operations.push({ op: 'set_text', component_ids: g.ids, text: g.value });
  }
  for (const g of groupByValue(legends)) {
    operations.push({ op: 'set_legend', component_ids: g.ids, legend: g.value });
  }
  for (const g of groupByValue(mapSlots)) {
    operations.push({
      op: 'set_map_slot', component_ids: g.ids, ...(g.value as Record<string, unknown>),
    });
  }
  for (const g of groupByValue(visibles)) {
    operations.push({ op: 'set_visibility', component_ids: g.ids, visible: g.value });
  }
  // set_frame 每组件一个 op（各帧坐标不同；后端 op 的 frame 对全体 targets 生效）。
  for (const e of frames) {
    operations.push({ op: 'set_frame', component_ids: [e.id], frame: e.value });
  }
  if (zChanged.length > 0) {
    // z 只表达渲染顺序；后端 reorder 把 selection 的 z 重写为 0..k-1。
    // 因此用**全组件**按 draft z 归一化（稳定排序，z 相等保持现有顺序），
    // 能精确复现 draft 顺序时产出单个 reorder op；稀疏 z 不可复现 → fallback。
    const identitySame = committed.components.length === draft.components.length
      && committed.components.every((c, i) => draft.components[i]?.id === c.id);
    if (!identitySame) return fallback(changedIds);
    const orderAll = [...draft.components]
      .map((c, i) => ({ id: c.id, z: c.z, i }))
      .sort((a, b) => a.z - b.z || a.i - b.i);
    const normalizable = orderAll.every((e, i) => e.z === i);
    if (!normalizable) return fallback(changedIds);
    // reorder 会锁定全部 targets；即使某个锁定组件 z 恰好不变也会被后端拒绝。
    // 回退为保留锁定 z 的整份计划，绝不发出必然失败的 reorder。
    if (draft.components.some((c) => componentIsLocked(c, base.get(c.id), locks))) {
      return fallback(changedIds, lockPreservingReorderPlan(committed, draft, locks));
    }
    operations.push({
      op: 'reorder',
      component_ids: orderAll.map((e) => e.id),
      order: orderAll.map((e) => e.id),
    });
  }

  // 顶层保留字段的差异没有最小 op（模板表/legend_defaults/source…）。
  // atlas 已单独比较，override-only 差异刻意留给 diffPageOverrides。
  for (const key of RESERVED_KEYS) {
    if (!shallowEq(committed[key], draft[key])) return fallback(changedIds);
  }
  // 后端 apply_operations 上限 32 op/笔；超了就退回单笔 replace_plan。
  if (operations.length > MAX_DIFF_OPERATIONS) return fallback(changedIds);
  return { operations, fallbackReplace: false, changedIds };
}

/**
 * 基础组件 + 页级 override 的合并 diff。set_pages 必须先于基础 op；
 * 两族 operation 共用后端单笔 32 op 预算，不能各自通过后再相加超限。
 */
export function diffPlanChanges(
  committed: PrintLayoutV1 | null, draft: PrintLayoutV1,
  maxOperations = MAX_DIFF_OPERATIONS, lockedIds?: Iterable<string>,
): PlanDiffResult {
  const base = diffPlans(committed, draft, lockedIds);
  if (base.fallbackReplace) return base;
  const pages = diffPageOverrides(committed, draft);
  if (pages.fallbackReplace) return pages;
  const operations = [...pages.operations, ...base.operations];
  const budget = Math.max(0, Math.min(maxOperations, MAX_DIFF_OPERATIONS));
  if (operations.length > budget) {
    return fallback([...base.changedIds, ...pages.changedIds]);
  }
  return {
    operations,
    fallbackReplace: false,
    changedIds: [...new Set([...base.changedIds, ...pages.changedIds])],
  };
}


export interface PageOverrideMergeResult {
  plan: PrintLayoutV1;
  changedPageIds: string[];
}

const PAGE_OVERRIDE_FIELDS = ['frame', 'typography', 'text', 'legend', 'visible'] as const;

function overrideMap(overrides: PageOverride[]): Map<string, PageOverride> | null {
  const result = new Map<string, PageOverride>();
  for (const override of overrides) {
    const id = String(override.component_id ?? '');
    if (!id || result.has(id)) return null;
    result.set(id, override);
  }
  return result;
}

function fieldState(value: unknown, present: boolean): {
  present: boolean; value?: unknown; json: string;
} {
  if (!present || value === undefined) return { present: false, json: 'absent' };
  return { present: true, value, json: JSON.stringify(value) ?? 'undefined' };
}

function objectFieldState(value: object | undefined, field: string): ReturnType<typeof fieldState> {
  const record = value as Record<string, unknown> | undefined;
  return fieldState(record?.[field], Boolean(record && Object.hasOwn(record, field)));
}

function sameField(a: object | undefined, b: object | undefined, field: string): boolean {
  const left = objectFieldState(a, field);
  const right = objectFieldState(b, field);
  return left.present === right.present && left.json === right.json;
}

function chooseField(
  base: object | undefined, local: object | undefined, fresh: object | undefined, field: string,
): ReturnType<typeof fieldState> | null {
  const mine = objectFieldState(local, field);
  const theirs = objectFieldState(fresh, field);
  if (sameField(local, base, field)) return theirs;
  if (sameField(fresh, base, field) || sameField(fresh, local, field)) return mine;
  return null;
}

function mergeOverrides(
  baseOverrides: PageOverride[], localOverrides: PageOverride[], freshOverrides: PageOverride[],
): PageOverride[] | null {
  const base = overrideMap(baseOverrides);
  const local = overrideMap(localOverrides);
  const fresh = overrideMap(freshOverrides);
  if (!base || !local || !fresh) return null; // 重复 component_id 的页无法安全三方合并。

  // 保留 fresh 顺序；本地新建条目按 local 顺序追加；base-only 条目也要检查冲突。
  const orderedIds = [
    ...fresh.keys(),
    ...[...local.keys()].filter((id) => !fresh.has(id)),
    ...[...base.keys()].filter((id) => !fresh.has(id) && !local.has(id)),
  ];
  const merged: PageOverride[] = [];
  for (const id of orderedIds) {
    const before = base.get(id);
    const mine = local.get(id);
    const theirs = fresh.get(id);
    const override: Record<string, unknown> = { component_id: id };
    let hasField = false;
    for (const field of PAGE_OVERRIDE_FIELDS) {
      const chosen = chooseField(before, mine, theirs, field);
      if (chosen === null) return null;
      if (chosen.present) {
        override[field] = structuredClone(chosen.value);
        hasField = true;
      }
    }
    if (hasField) merged.push(override as unknown as PageOverride);
  }
  return merged;
}

const SUPPORTED_COMPONENT_MERGE_FIELDS = [
  'frame', 'typography', 'text', 'legend', 'map_slot', 'visible', 'group_id',
] as const;
const SUPPORTED_COMPONENT_KEYS = new Set<string>([
  'id', 'kind', 'locked', 'z', ...SUPPORTED_COMPONENT_MERGE_FIELDS,
]);
const STRUCTURAL_PLAN_KEYS: Array<keyof PrintLayoutV1> = [
  'version', 'render_path', 'legend_defaults', 'templates', 'template_id', 'template_version',
];

function componentMap(components: PrintComponent[]): Map<string, PrintComponent> | null {
  const result = new Map<string, PrintComponent>();
  for (const component of components) {
    if (!component.id || result.has(component.id)) return null;
    result.set(component.id, component);
  }
  return result;
}

function componentChanged(before: PrintComponent, local: PrintComponent): boolean {
  const keys = new Set([...Object.keys(before), ...Object.keys(local)]);
  for (const key of keys) {
    if (key === 'locked') continue; // 只读投影不是作者 delta。
    if (!sameField(before, local, key)) return true;
  }
  return false;
}

function mergeSupportedPlan(
  base: PrintLayoutV1, local: PrintLayoutV1, fresh: PrintLayoutV1,
): PrintLayoutV1 | null {
  for (const key of STRUCTURAL_PLAN_KEYS) {
    if (!shallowEq(base[key], local[key]) || !shallowEq(base[key], fresh[key])) return null;
  }
  const plan = structuredClone(fresh);
  for (const field of ['paper', 'safe_area'] as const) {
    const chosen = chooseField(base, local, fresh, field);
    if (chosen === null) return null;
    if (chosen.present) (plan as unknown as Record<string, unknown>)[field] =
      structuredClone(chosen.value);
  }

  const baseComponents = componentMap(base.components);
  const localComponents = componentMap(local.components);
  const freshComponents = componentMap(fresh.components);
  if (!baseComponents || !localComponents || !freshComponents) return null;
  // 本地组件身份/kind 变化没有安全的最小合并语义；fresh 的新增组件则原样保留。
  if (baseComponents.size !== localComponents.size
      || [...baseComponents.keys()].some((id) => !localComponents.has(id))) {
    return null;
  }
  for (const [id, mine] of localComponents) {
    const before = baseComponents.get(id)!;
    if (mine.kind !== before.kind) return null;
    const keys = new Set([...Object.keys(before), ...Object.keys(mine)]);
    for (const key of keys) {
      if (SUPPORTED_COMPONENT_KEYS.has(key)) continue;
      if (!sameField(before, mine, key)) return null;
    }
  }

  for (let index = 0; index < fresh.components.length; index += 1) {
    const theirs = fresh.components[index];
    const before = baseComponents.get(theirs.id);
    if (!before) continue; // fresh 新增组件：完整保留。
    const mine = localComponents.get(theirs.id)!;
    if (theirs.kind !== before.kind) return null;
    const target = plan.components[index];
    for (const field of SUPPORTED_COMPONENT_MERGE_FIELDS) {
      const chosen = chooseField(before, mine, theirs, field);
      if (chosen === null) return null;
      if (chosen.present) (target as unknown as Record<string, unknown>)[field] =
        structuredClone(chosen.value);
      else delete (target as unknown as Record<string, unknown>)[field];
    }
    if (mine.z !== before.z) {
      // fresh 只要动过本地涉及的 z 就视为顺序冲突，不能拿旧本地顺序覆盖新顺序。
      if (theirs.z !== before.z) return null;
      target.z = mine.z;
    }
  }
  for (const [id, before] of baseComponents) {
    if (freshComponents.has(id)) continue;
    if (componentChanged(before, localComponents.get(id)!)) return null;
  }
  return plan;
}

/**
 * 三方合并受支持的作者计划：从 fresh 出发，只应用 local 相对 base 的
 * paper/safe_area、组件字段与页 override delta。fresh 无关字段/新增组件保留；
 * 结构/模板/atlas 元数据变化、同字段冲突或本地涉及 z 的 fresh 顺序变化返回 null。
 */
export function mergePageOverrideDeltas(
  base: PrintLayoutV1, local: PrintLayoutV1, fresh: PrintLayoutV1,
): PageOverrideMergeResult | null {
  const plan = mergeSupportedPlan(base, local, fresh);
  if (!plan || !shallowEq(atlasMetadata(base), atlasMetadata(local))
      || !shallowEq(atlasMetadata(base), atlasMetadata(fresh))) {
    return null;
  }
  const changedPageIds: string[] = [];
  for (let index = 0; index < fresh.atlas.pages.length; index += 1) {
    const freshPage = fresh.atlas.pages[index];
    const merged = mergeOverrides(
      base.atlas.pages[index].overrides ?? [],
      local.atlas.pages[index].overrides ?? [],
      freshPage.overrides ?? [],
    );
    if (merged === null) return null;
    if (!shallowEq(merged, freshPage.overrides ?? [])) {
      plan.atlas.pages[index].overrides = merged;
      changedPageIds.push(freshPage.page_id);
    }
  }
  return { plan, changedPageIds };
}

/**
 * 页级覆写 diff（WP4）：overrides 结构变化的页 → 一个 set_pages op
 * （页级覆写必须以页为单位原子提交；组件身份不在覆写里的新增/删除
 * 也走这里）。页集合变化（新增/删除页）不可最小表达 → fallbackReplace。
 */
export function diffPageOverrides(
  committed: PrintLayoutV1 | null, draft: PrintLayoutV1,
): PlanDiffResult {
  const operations: Array<Record<string, unknown>> = [];
  if (!committed) return { operations: [], fallbackReplace: true, changedIds: [] };
  const baseById = new Map((committed.atlas.pages ?? []).map((p) => [p.page_id, p]));
  const nextPages = draft.atlas.pages ?? [];
  if ((committed.atlas.pages ?? []).length !== nextPages.length
    || nextPages.some((p) => !baseById.has(p.page_id))) {
    return { operations: [], fallbackReplace: true, changedIds: [] };
  }
  const changedIds: string[] = [];
  for (const page of nextPages) {
    const before = baseById.get(page.page_id)!;
    const beforeJson = JSON.stringify(before.overrides ?? []);
    const afterJson = JSON.stringify(page.overrides ?? []);
    if (beforeJson === afterJson) continue;
    for (const raw of page.overrides ?? []) {
      const cid = String((raw as { component_id?: unknown }).component_id ?? '');
      if (cid && !changedIds.includes(cid)) changedIds.push(cid);
    }
    operations.push({
      op: 'set_pages',
      pages: [{ page_id: page.page_id, overrides: structuredClone(page.overrides ?? []) }],
    });
  }
  return { operations, fallbackReplace: false, changedIds };
}
