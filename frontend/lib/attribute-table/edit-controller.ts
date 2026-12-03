/**
 * attribute-table edit controller（GOAL-20261130-03 WP3）。
 *
 * 权威复用纪律（DECISIONS D5）：表内编辑只是 **G14/G32 既有权威面的编排薄
 * 层** —— preview → 用户确认 → decide；不新建写路径、不建 undo 栈（G14
 * journal 是 undo 权威）、不新建权限判定（服务端 policy/qualification 裁决，
 * 客户端只按 typed 结果给出回退动作）。
 *
 * 字段保护：canonical 身份（FEATURE_ID_KEYS 链）、`_` 前缀服务端权威键与
 * meta 不出现在可编辑列（服务端仍复核 —— 此处只是 UI 预防）。
 */
import {
  previewFeatureEdit,
  decideFeatureEditPlan,
  createEditableCopy,
  getEditQualification,
} from '@/lib/api/feature-edit';
import { createFeatureProposal } from '@/lib/api/feature-proposals';
import type { FeatureEditQualification } from '@/lib/types/feature-edit';
import type { FeatureEditOpPayload, FeatureEditPreviewSummary, FeatureEditDecisionResult, FeatureEditProvisionResult } from '@/lib/types/feature-edit';
import type { AttributeField } from './types';

/** 与后端 feature_pages FEATURE_ID_KEYS 链 + 前端 feature-id.ts 同域的身份/权威保护键。 */
const PROTECTED_KEYS = new Set([
  '_wfid', 'id', 'OBJECTID', 'fid', 'FID', 'osm_id', '@id', 'featureId', 'feature_id',
  'meta', 'geometry', 'properties',
]);

export type CellValueParse =
  | { ok: true; value: string | number | boolean | null }
  | { ok: false; reason: 'not_finite' | 'not_boolean' | 'too_long' };

const MAX_CELL_EDIT_CHARS = 64; // 与服务端标量门对齐（合同 max_length 可更严，服务端裁决）

/** 表格单元格输入 → typed 值（空串 = 置空 null；无效输入 typed 拒绝）。 */
export function parseCellValue(raw: string, type: AttributeField['type']): CellValueParse {
  if (type === 'number') {
    const s = raw.trim();
    if (!s) return { ok: true, value: null };
    const n = Number(s);
    return Number.isFinite(n) ? { ok: true, value: n } : { ok: false, reason: 'not_finite' };
  }
  if (type === 'boolean') {
    const s = raw.trim().toLowerCase();
    if (s === 'true') return { ok: true, value: true };
    if (s === 'false') return { ok: true, value: false };
    return { ok: false, reason: 'not_boolean' };
  }
  if (raw.length > MAX_CELL_EDIT_CHARS) return { ok: false, reason: 'too_long' };
  return { ok: true, value: raw };
}

/** G14 set_fields op（多字段合并单 op；wfids = feature_ids 目标）。 */
export function buildSetFieldsOp(
  fields: Record<string, string | number | boolean | null>,
  wfids: string[],
): FeatureEditOpPayload {
  return { op: 'set_fields', fields, wfids };
}

/** 可编辑字段推导：排除身份/服务端权威键；保持 schema 顺序。 */
export function editableFieldsOf(fields: Map<string, AttributeField>): AttributeField[] {
  return Array.from(fields.values()).filter((f) => !PROTECTED_KEYS.has(f.name) && !f.name.startsWith('_'));
}

/** 表内改值预览（G14 权威 preview；零落盘）。 */
export function previewTableCellEdit(params: {
  sessionId: string;
  ownerToken?: string | null;
  refId: string;
  wfids: string[];
  fields: Record<string, string | number | boolean | null>;
}): Promise<FeatureEditPreviewSummary> {
  return previewFeatureEdit(
    params.sessionId,
    { refId: params.refId, featureIds: params.wfids },
    [buildSetFieldsOp(params.fields, params.wfids)],
    params.ownerToken,
  );
}

/** 用户确认后提交（服务端同事务：CAS + journal + 盖章 + 广播）。 */
export function commitTableCellEdit(params: {
  sessionId: string;
  ownerToken?: string | null;
  planId: string;
}): Promise<FeatureEditDecisionResult> {
  return decideFeatureEditPlan(params.sessionId, params.planId, 'approve', params.ownerToken);
}

/** 只读源回退：G32 提案（单提案多目标；无批准权 —— 走提案生命周期）。 */
export function proposeTableCellEdit(params: {
  refId: string;
  title?: string;
  wfids: string[];
  fields: Record<string, string | number | boolean | null>;
}): Promise<unknown> {
  return createFeatureProposal({
    ref_id: params.refId,
    title: params.title,
    ops: [buildSetFieldsOp(params.fields, params.wfids) as unknown as Record<string, unknown>],
    feature_ids: params.wfids,
    submit: true,
  });
}

/** 只读源回退：可编辑副本（副本 pop read_only；原源不动）。 */
export function createEditableCopyForTable(params: {
  sessionId: string;
  ownerToken?: string | null;
  refId: string;
  name?: string;
}): Promise<FeatureEditProvisionResult> {
  return createEditableCopy(params.sessionId, params.refId, params.name, params.ownerToken);
}

/** 编辑资格（服务端裁决：read_only/可编辑/上限）。 */
export function qualifyTableForEdit(params: {
  sessionId: string;
  ownerToken?: string | null;
  refId: string;
}): Promise<FeatureEditQualification> {
  return getEditQualification(params.sessionId, params.refId, params.ownerToken);
}
