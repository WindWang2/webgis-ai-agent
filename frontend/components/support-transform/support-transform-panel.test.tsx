/**
 * 统计支撑转换面板交互测试（experiment-panel.test 同款模式：mock
 * @/lib/api/transport 的 apiFetch，组件走真实 client + 真实
 * asSupportTransformError）。
 *
 * 覆盖：挂载空态 → 体检拒绝态渲染（typed reason_code）→ 计划投影渲染 →
 * 执行两段式（预览 requires_confirm → 确认回执：守恒/残差/覆盖 + 预览
 * 行）→ 执行 typed 失败（correction_hint）→ 比较摘要 + Spearman/迁移
 * 矩阵（服务端给了才显示）。
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as transport from '@/lib/api/transport';
import { SupportTransformPanel } from '@/components/support-transform/support-transform-panel';

vi.mock('@/lib/api/transport', () => ({
  apiFetch: vi.fn(),
}));

const apiFetchMock = vi.mocked(transport.apiFetch);

// ── fixtures（形状与后端路由返回一致） ────────────────────────────────────

const INSPECT_OK = {
  contract: {},
  refusals: [
    { code: 'semantics_undeclared', message: "field 'pop' has undeclared semantics", field: 'pop', correction_hint: '声明字段语义' },
  ],
  eligibility: {
    passed: true,
    refusals: [],
    disclosures: ['source_features=3', 'target_features=3', 'area_crs=EPSG:32648'],
    source_fingerprint: 'a'.repeat(64),
    target_fingerprint: 'b'.repeat(64),
  },
  note: '合同草案',
  readonly: true,
  declared_semantics_refusals: [],
};

const INSPECT_DECLINED = {
  ...INSPECT_OK,
  eligibility: {
    ...INSPECT_OK.eligibility,
    passed: false,
    refusals: [
      {
        code: 'target_overlap',
        message: 'target layer is not a partition: T1 × T2 overlap by 500000 m2',
        field: 'target',
        correction_hint: '目标支撑面必须互斥真分区；重叠层请先融合/拆分',
      },
    ],
  },
};

const PLAN = {
  plan: {
    plan_id: 'c'.repeat(64),
    executable: true,
    method: 'area_weighted',
    summary: {
      source_features: 3,
      target_features: 3,
      estimated_crosswalk_rows_max: 5,
      source_fingerprint: 'a'.repeat(64),
      target_fingerprint: 'b'.repeat(64),
    },
    disclosures: ['transform_kind=areal_interpolation'],
    refusals: [],
    value_field: 'pop',
    value_semantics: 'extensive',
    unit: 'persons',
    rounding: 'none',
    preview_only: true,
  },
};

const PLAN_GATE = {
  plan: {
    ...PLAN.plan,
    requires_confirm: true,
    confirm_hint: '两段式确认：以上是计划投影（零写入）。',
  },
};

const EXECUTE_RECEIPT = {
  result_ref: 'ref:geojson-test-1',
  feature_count: 3,
  plan_id: 'c'.repeat(64),
  estimate: true,
  lineage: { area_crs: 'EPSG:32648', kernel_version: '1.0.0' },
  ledger: {
    kind: 'extensive',
    unit: 'persons',
    source_total: 2100,
    target_total: 2100,
    residual_total: 0,
    conservation_rel_error: 1.2e-16,
    mass_conserving: true,
    missing_value_count: 0,
    coverage_min: 0.999875,
    coverage_mean: 0.958,
    no_coverage_targets: 0,
    rounding: 'none',
  },
  disclosures: ['crosswalk_rows=5'],
  preview: [
    { target_id: 'T1', value: 1200.030003, coverage: 1.0, method: 'area_weighted' },
    { target_id: 'T2', value: 599.939994, coverage: 0.9998, method: 'area_weighted' },
    { target_id: 'T3', value: 300.030003, coverage: 0.875, method: 'area_weighted' },
  ],
  summary: '支撑转换完成',
};

const COMPARE = {
  receipt: {
    schema_version: 1,
    kernel_version: '1.0.0',
    value_field: 'pop',
    quantile_classes: 4,
    seed: null,
    descriptive_only: true,
    variants: [
      {
        name: 'grid1km', executed: true, plan_id: 'p1',
        source_total: 2100, target_total: 2100,
        conservation_abs_error: 0, conservation_rel_error: 0,
        residual_total: 0, coverage_min: 1, coverage_mean: 1,
        no_coverage_targets: 0, distribution: { n: 16, mean: 131.25 },
        refusals: [],
      },
      {
        name: 'grid2km', executed: true, plan_id: 'p2',
        source_total: 2100, target_total: 2100,
        conservation_abs_error: 0, conservation_rel_error: 0,
        residual_total: 0, coverage_min: 1, coverage_mean: 1,
        no_coverage_targets: 0, distribution: { n: 4, mean: 525 },
        refusals: [],
      },
    ],
    unit_comparisons: [
      {
        pair: ['grid1km', 'grid2km'],
        mode: 'nested_aggregation',
        paired_units: 4,
        spearman: 1.0,
        unit_abs_error: { n: 4, mean: 0 },
        unit_rel_error: { n: 4, mean: 0 },
        migration_matrix: [[4, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]],
        boundary_crossing_ratio: 0,
        disclosures: ['exact nesting verified: 16 fine units tile 4 coarse units'],
      },
    ],
    disclosures: ['scale_sensitivity_descriptive_only=true'],
    refusals: [],
  },
  variant_layers: [
    { variant: 'grid1km', ref: 'ref:geojson-v1', plan_id: 'p1', feature_count: 16, preview: [] },
    { variant: 'grid2km', ref: 'ref:geojson-v2', plan_id: 'p2', feature_count: 4, preview: [] },
  ],
  descriptive_only: true,
};

/** ApiError 同形错误（transport 层抛出；asSupportTransformError 消费真实实现）。 */
function stHttpError(status: number, code: string, message: string, hint = ''): unknown {
  return {
    status,
    body: { detail: { reason_code: code, message, correction_hint: hint } },
  };
}

type RouteMap = Record<string, unknown | (() => unknown)>;
const DEFAULT_ROUTES: RouteMap = {
  '/inspect': INSPECT_OK,
  '/plan': PLAN,
  '/execute': PLAN_GATE,
  '/compare': COMPARE,
};

function routeApi(map: RouteMap = DEFAULT_ROUTES) {
  apiFetchMock.mockImplementation(async (path: string) => {
    for (const [key, value] of Object.entries(map)) {
      if (path.includes(key)) {
        return (typeof value === 'function' ? (value as () => unknown)() : value) as never;
      }
    }
    throw new Error(`unexpected path: ${String(path)}`);
  });
}

function sentBody(fragment: string, last = false): Record<string, unknown> {
  const matches = apiFetchMock.mock.calls.filter(([p]) => String(p).includes(fragment));
  const call = last ? matches[matches.length - 1] : matches[0];
  if (!call) throw new Error(`no request to ${fragment}`);
  return (call[1]?.body ?? {}) as Record<string, unknown>;
}

/** 渲染并推进到「计划已编译」状态（体检 → 生成计划）。 */
async function renderAndBuildPlan(overrides: RouteMap = {}) {
  routeApi({ ...DEFAULT_ROUTES, ...overrides });
  render(<SupportTransformPanel sessionId="sess-1" ownerToken={null} />);
  fireEvent.change(screen.getByTestId('st-source-input'), { target: { value: 'ref:old-zones' } });
  fireEvent.change(screen.getByTestId('st-target-input'), { target: { value: 'ref:new-zones' } });
  fireEvent.change(screen.getByTestId('st-value-field-input'), { target: { value: 'pop' } });
  fireEvent.click(screen.getByTestId('st-plan-btn'));
  await screen.findByTestId('st-plan-summary');
}

beforeEach(() => {
  apiFetchMock.mockReset();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('SupportTransformPanel', () => {
  it('挂载渲染空态（体检空态 + 输入禁用逻辑：无输入时按钮禁用）', () => {
    routeApi({});
    render(<SupportTransformPanel sessionId="sess-1" ownerToken={null} />);
    expect(screen.getByTestId('support-transform-panel')).toBeTruthy();
    expect(screen.getByTestId('st-inspect-empty')).toBeTruthy();
    expect(screen.getByTestId('st-plan-empty')).toBeTruthy();
    // 未填输入前体检/计划按钮禁用（禁用态）
    const inspectBtn = screen.getByTestId('st-inspect-btn') as HTMLButtonElement;
    expect(inspectBtn.disabled).toBe(true);
    expect(apiFetchMock).not.toHaveBeenCalled();
  });

  it('体检拒绝态：资格未通过 + 服务端拒绝原因/修复提示如实渲染', async () => {
    routeApi({ '/inspect': INSPECT_DECLINED });
    render(<SupportTransformPanel sessionId="sess-1" ownerToken={null} />);
    fireEvent.change(screen.getByTestId('st-source-input'), { target: { value: 'ref:old-zones' } });
    fireEvent.change(screen.getByTestId('st-target-input'), { target: { value: 'ref:overlap-zones' } });
    fireEvent.change(screen.getByTestId('st-value-field-input'), { target: { value: 'pop' } });
    fireEvent.click(screen.getByTestId('st-inspect-btn'));
    await screen.findByTestId('st-inspect-result');
    expect(screen.getByTestId('st-inspect-passed').textContent).toContain('资格未通过');
    // 资格裁决拒绝（verdict）与语义草案拒绝分开如实渲染
    const verdict = screen.getByTestId('st-inspect-verdict-refusals');
    expect(verdict.textContent).toContain('target_overlap');
    expect(verdict.textContent).toContain('互斥真分区');
    const draft = screen.getByTestId('st-inspect-refusals');
    expect(draft.textContent).toContain('semantics_undeclared');
    // 请求载荷：ref 槽位形状
    expect(sentBody('/inspect').source).toEqual({ ref: 'ref:old-zones' });
    expect(sentBody('/inspect').target).toEqual({ ref: 'ref:overlap-zones' });
  });

  it('生成计划渲染有界投影（plan_id/可执行/预计行数，无权重表）', async () => {
    await renderAndBuildPlan();
    const summary = screen.getByTestId('st-plan-summary');
    expect(summary.textContent).toContain('cccccccc'); // plan_id 截断显示
    expect(screen.getByTestId('st-plan-executable').textContent).toContain('可执行');
    expect(screen.getByTestId('st-plan-rows').textContent).toContain('5');
    const body = sentBody('/plan');
    expect(body.value_field).toBe('pop');
    expect(body.value_semantics).toBe('extensive');
    expect(body.value_unit).toBe('');
    expect(body.rounding).toBe('none');
    // 计划不含权重表本体（有界投影）
    expect(JSON.stringify(PLAN.plan)).not.toContain('weights');
  });

  it('执行两段式：预览回 requires_confirm → 确认回守恒/残差/覆盖回执', async () => {
    await renderAndBuildPlan();
    // 第一步：预览（confirm=false）
    fireEvent.click(screen.getByTestId('st-execute-preview-btn'));
    await screen.findByTestId('st-plan-confirm-hint');
    expect(sentBody('/execute', true).confirm).toBe(false);
    expect(sentBody('/execute', true).plan_id).toBe('c'.repeat(64));
    // 第二步：确认执行（confirm=true）
    routeApi({ ...DEFAULT_ROUTES, '/execute': EXECUTE_RECEIPT });
    fireEvent.click(screen.getByTestId('st-execute-confirm-btn'));
    await screen.findByTestId('st-execute-receipt');
    expect(sentBody('/execute', true).confirm).toBe(true);
    expect(screen.getByTestId('st-execute-ref').textContent).toContain('ref:geojson-test-1');
    // 回执数字全部来自服务端
    expect(screen.getByTestId('st-execute-residual').textContent).toContain('0');
    expect(screen.getByTestId('st-execute-coverage').textContent).toContain('0.999875');
    const row = screen.getByTestId('st-preview-row-T1');
    expect(row.textContent).toContain('1200.03');
    expect(row.textContent).toContain('area_weighted');
  });

  it('执行 typed 失败渲染 reason_code + 修复提示', async () => {
    await renderAndBuildPlan({
      '/execute': () => {
        throw stHttpError(422, 'extent_unsupported', 'source layer spans >6° longitude', '按 UTM 带拆分区域分别转换');
      },
    });
    fireEvent.click(screen.getByTestId('st-execute-confirm-btn'));
    const err = await screen.findByTestId('st-execute-error');
    expect(err.textContent).toContain('extent_unsupported');
    expect(err.textContent).toContain('按 UTM 带拆分区域分别转换');
    expect(screen.queryByTestId('st-execute-receipt')).toBeNull();
  });

  it('比较渲染变体摘要 + Spearman/迁移矩阵（服务端给了才显示）', async () => {
    await renderAndBuildPlan();
    fireEvent.change(screen.getByTestId('st-variant-ref-0'), { target: { value: 'ref:grid1k' } });
    fireEvent.change(screen.getByTestId('st-variant-ref-1'), { target: { value: 'ref:grid2k' } });
    fireEvent.click(screen.getByTestId('st-compare-btn'));
    await screen.findByTestId('st-compare-result');
    expect(screen.getByTestId('st-variant-summary-grid1km').textContent).toContain('grid1km');
    expect(screen.getByTestId('st-variant-summary-grid2km').textContent).toContain('0');
    expect(screen.getByTestId('st-unit-spearman').textContent).toContain('1');
    expect(screen.getByTestId('st-migration-matrix').textContent).toContain('4');
    const body = sentBody('/compare');
    expect(body.targets).toEqual([
      { name: 'grid1km', data: { ref: 'ref:grid1k' } },
      { name: 'grid2km', data: { ref: 'ref:grid2k' } },
    ]);
    expect(body.quantile_classes).toBe(4);
    // 描述性红线：fixture 无显著性/区间字段，面板只渲染服务端内容
    expect(JSON.stringify(COMPARE.receipt)).not.toContain('confidence');
    expect(JSON.stringify(COMPARE.receipt)).not.toContain('ci95');
  });

  it('无可比单元对时如实显示 skipped（不伪造统计量）', async () => {
    const skipped = {
      ...COMPARE,
      receipt: {
        ...COMPARE.receipt,
        unit_comparisons: [
          {
            ...COMPARE.receipt.unit_comparisons[0],
            mode: 'skipped',
            spearman: null,
            migration_matrix: [],
            boundary_crossing_ratio: null,
            disclosures: ['not_comparable_units: containment/tiling verification failed'],
          },
        ],
      },
    };
    await renderAndBuildPlan({ '/compare': skipped });
    fireEvent.change(screen.getByTestId('st-variant-ref-0'), { target: { value: 'ref:a' } });
    fireEvent.change(screen.getByTestId('st-variant-ref-1'), { target: { value: 'ref:b' } });
    fireEvent.click(screen.getByTestId('st-compare-btn'));
    await screen.findByTestId('st-compare-result');
    const unit = screen.getByTestId('st-unit-comp-grid1km-grid2km');
    expect(unit.textContent).toContain('skipped');
    expect(unit.textContent).toContain('not_comparable_units');
    expect(screen.queryByTestId('st-unit-spearman')).toBeNull();
    expect(screen.queryByTestId('st-migration-matrix')).toBeNull();
  });
});
