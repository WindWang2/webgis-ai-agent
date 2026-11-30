/**
 * Attribute table typed contracts（GOAL-20261130-03 WP1）。
 *
 * 权威来源分工（DECISIONS D2）：
 * - **类型/缺失/值域**：descriptor `field_schema`（store 时全量单趟，
 *   `app/schemas/ref_descriptor.py collect_field_schema`；inline 层由
 *   `deriveInlineFieldSchema` 以同语义在客户端推导）—— 这是唯一权威类型面；
 * - **语义增强**：G44 field contract（label/unit/enum/nullable/contractType）
 *   可选叠加 —— 有合同才显示，绝不虚构；
 * - **可编辑性**：运行时源权限（read_only 标记/qualification），合同不做权限源。
 *
 * 该模块只承载有界 typed 元数据：样本值 ≤5、字段 ≤100、值域仅有限数 ——
 * 与后端预算同纪律，绝不携带全表或几何。
 */

/** descriptor field_schema 的单字段形状（后端 collect_field_schema 输出）。 */
export interface DescriptorFieldInfo {
  type: 'number' | 'boolean' | 'string';
  null_count?: number;
  min?: number | null;
  max?: number | null;
  sampleValues?: Array<string | number | boolean>;
}

/** descriptor 的 field_schema（字段 → 元信息）；`field_schema_complete=false` 表示 100 键截断。 */
export type DescriptorFieldSchema = Record<string, DescriptorFieldInfo>;

/** G44 field contract 规则 —— 直接复用既有前端合同类型（不建第二模型）。 */
import type { FieldContractFieldRule } from '@/lib/types/field-contracts';
export type FieldContractRule = FieldContractFieldRule;

/** 合同增强投影：属性表只消费 document.fields 的规则列表。 */
export interface FieldContractBindingProjection {
  rules: FieldContractRule[];
}

/** 列筛选语义类别（date/datetime 合同字段走 ISO 区间 —— 后端定宽字符串字典序）。 */
export type AttributeFilterKind = 'number' | 'boolean' | 'text' | 'category' | 'date';

/** 属性表单字段统一视图（descriptor 权威 + 合同增强）。 */
export interface AttributeField {
  name: string;
  /** descriptor 权威类型（number|boolean|string）；inline 推导同语义。 */
  type: 'number' | 'boolean' | 'string';
  /** 显式 null 计数；null = 未知（截断/缺失披露）。 */
  nullCount: number | null;
  min?: number | null;
  max?: number | null;
  samples?: Array<string | number | boolean>;
  /** 参与推导的行数（nullCount 是否权威的参照）。 */
  rowCountScanned?: number | null;
  // ── G44 合同增强（可选，缺席即无合同）──
  label?: string;
  unit?: string | null;
  enum?: Array<string | number>;
  nullable?: boolean;
  contractType?: FieldContractRule['type'];
  /** 筛选语义类别（默认由 type 映射；date/datetime 合同提升为 'date'）。 */
  filterKind?: AttributeFilterKind;
}

/** 行数诚实三态：exact=descriptor 全量计数；unknown=不可证（绝不以已返回数假冒）。 */
export interface RowCountDisclosure {
  kind: 'exact' | 'estimated' | 'unknown';
  value: number | null;
}
