/**
 * G34 交互提交的最小 operation 计算（WP1）。
 *
 * 任务约束：既有 `replace_plan` 路径保持兼容，但**交互**使用最小 operation，
 * 避免整份覆盖把无关字段（他人在别页的 override、模板表等）一并重写。
 *
 * 策略（纯函数，draft 与 committed 都来自同一 UI 会话的 clone）：
 * * 组件级 diff（frame/typography/text/legend/visible）→ 对应 set_* op；
 *   同族且**目标值完全相等**的组件合成一个批量 op（后端 op 对全体
 *   component_ids 生效），值不同则每组件一个 op（≤32 op 预算由调用方把
 *   组件帽 32 与单组件单 op 对齐）。
 * * z 差异 → `reorder`（overlay 重排只产出 0..k-1 连续 z，与后端语义一致）。
 * * paper / safe_area 差异 → `set_paper` / `set_safe_area`。
 * * 其余顶层差异（legend_defaults/templates/atlas 结构/source…）或组件
 *   身份集合变化 → `fallbackReplace=true`，调用方退回整份 `replace_plan`
 *  （CAS + 锁收口仍是权威）。
 */

import type { PrintComponent, PrintLayoutV1 } from './contracts';
import { frameEq } from './paper-geometry';

/** 与后端 apply_operations 的 32 op/笔 上限一致（operations.py L396）。 */
export const MAX_DIFF_OPERATIONS = 32;

export interface PlanDiffResult {
  operations: Array<Record<string, unknown>>;
  /** true = 无法用最小 op 表达，调用方应退回 replace_plan。 */
  fallbackReplace: boolean;
  /** 参与 diff 的组件 id（诊断/测试用）。 */
  changedIds: string[];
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
  'legend_defaults', 'templates', 'atlas', 'template_id', 'template_version',
  'source', 'font_asset_version', 'updated_at', 'version', 'render_path',
];

export function diffPlans(committed: PrintLayoutV1 | null, draft: PrintLayoutV1): PlanDiffResult {
  const operations: Array<Record<string, unknown>> = [];
  const changedIds: string[] = [];
  if (!committed) {
    return { operations: [], fallbackReplace: true, changedIds: [] };
  }
  const base = componentById(committed);
  const next = componentById(draft);
  // 身份集合变化（新增/删除组件）没有交互 op。
  if (base.size !== next.size || [...base.keys()].some((id) => !next.has(id))) {
    return { operations: [], fallbackReplace: true, changedIds: [] };
  }

  const frames: Array<{ id: string; value: unknown }> = [];
  const typos: Array<{ id: string; value: unknown }> = [];
  const texts: Array<{ id: string; value: unknown }> = [];
  const legends: Array<{ id: string; value: unknown }> = [];
  const visibles: Array<{ id: string; value: unknown }> = [];
  const zChanged: Array<{ id: string; z: number }> = [];

  for (const [id, c] of next) {
    const b = base.get(id)!;
    const changed: string[] = [];
    if (!frameEq(c.frame, b.frame)) { changed.push('frame'); frames.push({ id, value: c.frame }); }
    if (!shallowEq(c.typography ?? null, b.typography ?? null)) {
      changed.push('typography'); typos.push({ id, value: c.typography ?? null });
    }
    if (!shallowEq(c.text ?? null, b.text ?? null)) {
      changed.push('text'); texts.push({ id, value: c.text ?? null });
    }
    if (!shallowEq(c.legend ?? null, b.legend ?? null)) {
      changed.push('legend'); legends.push({ id, value: c.legend ?? null });
    }
    if (c.visible !== b.visible) {
      changed.push('visible'); visibles.push({ id, value: c.visible });
    }
    if (c.z !== b.z) zChanged.push({ id, z: c.z });
    if (changed.length > 0) changedIds.push(id);
  }

  if (shallowEq(committed.paper, draft.paper) === false) {
    operations.push({
      op: 'set_paper',
      profile: draft.paper.profile,
      width_mm: draft.paper.width_mm,
      height_mm: draft.paper.height_mm,
    });
  }
  if (shallowEq(committed.safe_area, draft.safe_area) === false) {
    operations.push({ op: 'set_safe_area', safe_area: draft.safe_area });
  }
  // set_typography/set_text 是合并 patch（后端 {**old, **patch}）；同值组直接批量。
  for (const g of groupByValue(typos)) {
    operations.push({ op: 'set_typography', component_ids: g.ids, typography: g.value });
  }
  for (const g of groupByValue(texts)) {
    operations.push({ op: 'set_text', component_ids: g.ids, text: g.value });
  }
  // set_legend 是整体替换（后端直接赋值），同值组批量；null（清除）没有干净语义 → fallback。
  for (const g of groupByValue(legends)) {
    if (g.value === null) return { operations: [], fallbackReplace: true, changedIds };
    operations.push({ op: 'set_legend', component_ids: g.ids, legend: g.value });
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
    if (!identitySame) return { operations: [], fallbackReplace: true, changedIds };
    const orderAll = [...draft.components]
      .map((c, i) => ({ id: c.id, z: c.z, i }))
      .sort((a, b) => a.z - b.z || a.i - b.i);
    const normalizable = orderAll.every((e, i) => e.z === i);
    if (!normalizable) return { operations: [], fallbackReplace: true, changedIds };
    operations.push({
      op: 'reorder',
      component_ids: orderAll.map((e) => e.id),
      order: orderAll.map((e) => e.id),
    });
  }

  // 顶层保留字段的差异没有最小 op（模板表/图册结构/legend_defaults/source…）。
  for (const key of RESERVED_KEYS) {
    if (shallowEq(committed[key], draft[key]) === false) {
      return { operations, fallbackReplace: true, changedIds };
    }
  }
  // 后端 apply_operations 上限 32 op/笔；超了就退回单笔 replace_plan。
  if (operations.length > MAX_DIFF_OPERATIONS) {
    return { operations: [], fallbackReplace: true, changedIds };
  }
  return { operations, fallbackReplace: false, changedIds };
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
