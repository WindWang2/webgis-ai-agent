'use client';

/**
 * 统计支撑转换工作台面板（GOAL-20261128-02 WP4）—— 纵向步骤流。
 *
 * 输入（源/目标 ref + 值字段/语义/单位/舍入/容差）→ 体检（资格 + 拒绝
 * 原因）→ 生成计划（有界投影）→ 执行（两段式：预览 → 确认；守恒/残差/
 * 覆盖回执）→ 多尺度比较（MAUP 描述性：变体摘要 + Spearman/迁移矩阵）。
 *
 * 诚实纪律：全部数值来自服务端回执（service 单一实现，与 Pi 工具零分叉），
 * 前端不杜撰/不自算任何统计量；估计语义标签（coverage/method/残差）恒
 * 展示；compare 无显著性检验、无置信区间（服务端不产，前端绝不造）；
 * 错误一律渲染后端 detail.reason_code + message + correction_hint。
 */

import { useCallback, useMemo, useRef, useState } from 'react';
import { MoveHorizontal, X } from 'lucide-react';

import {
  asSupportTransformError,
  supportTransformApi,
} from '@/lib/api/support-transform';
import type {
  SupportCompareResponse,
  SupportExecuteResponse,
  SupportInspectResponse,
  SupportPlanResponse,
  SupportPlanView,
  SupportRefusalView,
} from '@/lib/api/support-transform';
import { useT } from '@/lib/i18n/useT';

interface MountProps {
  sessionId?: string | null;
  ownerToken?: string | null;
}

interface PanelProps {
  sessionId: string;
  ownerToken?: string | null;
  onClose?: () => void;
}

export type { MountProps as SupportTransformPanelProps };

type ApiErrorView = { code: string; message: string; hint: string };

type InspectState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'ready'; data: SupportInspectResponse }
  | { status: 'error'; error: ApiErrorView };

interface VariantInput {
  name: string;
  ref: string;
}

function formatNum(value: unknown): string {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return String(Number(value.toPrecision(6)));
  }
  return value === null || value === undefined ? '—' : String(value);
}

function ErrorBox({
  title, error, testId,
}: {
  title: string;
  error: ApiErrorView;
  testId: string;
}) {
  const t = useT('supportTransform');
  return (
    <div
      role="alert"
      className="rounded border border-destructive/40 bg-destructive/10 px-2 py-1.5 text-xs"
      data-testid={testId}
    >
      <span className="mr-1 font-medium text-destructive">{title}</span>
      <span className="mr-1 font-mono text-destructive">{error.code}</span>
      <span>{error.message}</span>
      {error.hint && (
        <p className="mt-0.5 text-muted-foreground">
          {t('errors.hintLabel')}: {error.hint}
        </p>
      )}
    </div>
  );
}

function RefusalList({ refusals, testId }: {
  refusals: SupportRefusalView[];
  testId: string;
}) {
  const t = useT('supportTransform');
  if (refusals.length === 0) {
    return <p className="text-muted-foreground" data-testid={testId}>{t('inspect.noRefusals')}</p>;
  }
  return (
    <ul className="list-disc pl-4" data-testid={testId}>
      {refusals.map((r, i) => (
        <li key={`${r.code}-${i}`}>
          <span className="font-mono">{r.code}</span>
          {r.field ? <span className="font-mono">[{r.field}]</span> : null}
          <span className="mr-1">: {r.message}</span>
          {r.correction_hint && (
            <span className="text-muted-foreground">{`（${r.correction_hint}）`}</span>
          )}
        </li>
      ))}
    </ul>
  );
}

/** 默认导出：自持开关态的挂载面（未开时只渲染左侧启动钮）。 */
export default function SupportTransformMount({ sessionId, ownerToken }: MountProps) {
  const t = useT('supportTransform');
  const [open, setOpen] = useState(false);

  if (!sessionId) return null;

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={t('panel.launch')}
        title={t('panel.launch')}
        className="fixed left-14 top-1/2 z-30 flex -translate-y-1/2 flex-col items-center gap-1 rounded-full border border-border bg-background px-1.5 py-2 text-xs shadow-lg hover:bg-accent"
        data-testid="support-transform-launch"
      >
        <MoveHorizontal className="h-4 w-4" aria-hidden />
        <span className="text-[10px] [writing-mode:vertical-rl]">{t('panel.launch')}</span>
      </button>
    );
  }

  return (
    <div
      className="fixed inset-y-0 right-0 z-40 flex w-full max-w-[560px] flex-col border-l border-border bg-background shadow-2xl"
      role="dialog"
      aria-label={t('panel.title')}
      data-testid="support-transform-dialog"
    >
      <header className="flex items-center justify-between border-b border-border px-4 py-3">
        <div className="flex items-center gap-2 text-sm font-semibold">
          <MoveHorizontal className="h-4 w-4" aria-hidden />
          {t('panel.title')}
        </div>
        <button
          type="button"
          onClick={() => setOpen(false)}
          aria-label={t('panel.close')}
          className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
          data-testid="support-transform-close"
        >
          <X className="h-4 w-4" aria-hidden />
        </button>
      </header>
      <SupportTransformPanel
        sessionId={sessionId}
        ownerToken={ownerToken}
        onClose={() => setOpen(false)}
      />
    </div>
  );
}

export function SupportTransformPanel({ sessionId, ownerToken = null }: PanelProps) {
  const t = useT('supportTransform');
  const api = useMemo(
    () => supportTransformApi.client(sessionId, ownerToken),
    [sessionId, ownerToken],
  );

  // ── 输入 ────────────────────────────────────────────────────────────────
  const [sourceRef, setSourceRef] = useState('');
  const [targetRef, setTargetRef] = useState('');
  const [valueField, setValueField] = useState('');
  const [valueSemantics, setValueSemantics] = useState<'extensive' | 'count'>('extensive');
  const [valueUnit, setValueUnit] = useState('');
  const [rounding, setRounding] = useState<'none' | 'largest_remainder'>('none');
  const [toleranceM2, setToleranceM2] = useState(1e-6);

  // ── 体检 ────────────────────────────────────────────────────────────────
  const [inspect, setInspect] = useState<InspectState>({ status: 'idle' });
  const inspectSeq = useRef(0);

  // ── 计划 ────────────────────────────────────────────────────────────────
  const [plan, setPlan] = useState<SupportPlanView | null>(null);
  const [planning, setPlanning] = useState(false);
  const [planNotice, setPlanNotice] = useState('');
  const [planError, setPlanError] = useState<ApiErrorView | null>(null);
  const planSeq = useRef(0);

  // ── 执行（两段式）───────────────────────────────────────────────────────
  const [confirmed, setConfirmed] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [receipt, setReceipt] = useState<SupportExecuteResponse | null>(null);
  const [executeError, setExecuteError] = useState<ApiErrorView | null>(null);
  const executeSeq = useRef(0);

  // ── 比较 ────────────────────────────────────────────────────────────────
  const [variants, setVariants] = useState<VariantInput[]>([
    { name: 'grid1km', ref: '' },
    { name: 'grid2km', ref: '' },
  ]);
  const [quantileClasses, setQuantileClasses] = useState<3 | 4 | 5>(4);
  const [comparing, setComparing] = useState(false);
  const [compareOut, setCompareOut] = useState<SupportCompareResponse | null>(null);
  const [compareError, setCompareError] = useState<ApiErrorView | null>(null);
  const compareSeq = useRef(0);

  const inputReady = sourceRef.trim() !== '' && targetRef.trim() !== ''
    && valueField.trim() !== '';

  const handleInspect = useCallback(async () => {
    if (!inputReady) { setPlanNotice(t('plan.needInspect')); return; }
    const seq = ++inspectSeq.current;
    setInspect({ status: 'loading' });
    try {
      const data = await api.inspect({
        source: { ref: sourceRef.trim() },
        target: { ref: targetRef.trim() },
        value_field: valueField.trim(),
        value_semantics: valueSemantics,
        value_unit: valueUnit.trim(),
      });
      if (seq !== inspectSeq.current) return;
      setInspect({ status: 'ready', data });
    } catch (err) {
      if (seq !== inspectSeq.current) return;
      setInspect({ status: 'error', error: asSupportTransformError(err) });
    }
  }, [api, inputReady, sourceRef, targetRef, valueField, valueSemantics, valueUnit, t]);

  const handlePlan = useCallback(async () => {
    if (!inputReady) { setPlanNotice(t('plan.needInspect')); return; }
    setPlanNotice('');
    setPlanError(null);
    setPlanning(true);
    const seq = ++planSeq.current;
    try {
      const res = await api.plan({
        source: { ref: sourceRef.trim() },
        target: { ref: targetRef.trim() },
        value_field: valueField.trim(),
        value_semantics: valueSemantics,
        value_unit: valueUnit.trim(),
        rounding,
        tolerance_m2: toleranceM2,
      });
      if (seq !== planSeq.current) return;
      setPlan(res.plan);
      // 新计划使下游证据全部失效（不跨计划复用）。
      setReceipt(null);
      setConfirmed(false);
      setExecuteError(null);
    } catch (err) {
      if (seq !== planSeq.current) return;
      setPlan(null);
      setPlanError(asSupportTransformError(err));
    } finally {
      if (seq === planSeq.current) setPlanning(false);
    }
  }, [api, inputReady, sourceRef, targetRef, valueField, valueSemantics, valueUnit, rounding, toleranceM2, t]);

  const runExecute = useCallback(async (confirm: boolean) => {
    if (!plan) return;
    setExecuting(true);
    setExecuteError(null);
    const seq = ++executeSeq.current;
    try {
      const res = await api.execute({
        source: { ref: sourceRef.trim() },
        target: { ref: targetRef.trim() },
        value_field: valueField.trim(),
        value_semantics: valueSemantics,
        value_unit: valueUnit.trim(),
        rounding,
        tolerance_m2: toleranceM2,
        plan_id: plan.plan_id,
        confirm,
      });
      if (seq !== executeSeq.current) return;
      if (!confirm && 'plan' in res) {
        // 两段式第一步：服务端回计划投影 + requires_confirm（零写入）
        setPlan((res as SupportPlanResponse).plan);
        setConfirmed(false);
        setReceipt(null);
      } else {
        setReceipt(res as SupportExecuteResponse);
        setConfirmed(true);
      }
    } catch (err) {
      if (seq !== executeSeq.current) return;
      setConfirmed(false);
      setExecuteError(asSupportTransformError(err));
    } finally {
      if (seq === executeSeq.current) setExecuting(false);
    }
  }, [api, plan, sourceRef, targetRef, valueField, valueSemantics, valueUnit, rounding, toleranceM2]);

  const handleCompare = useCallback(async () => {
    const usable = variants.filter((v) => v.name.trim() && v.ref.trim());
    if (usable.length < 2) { setCompareError(null); return; }
    setComparing(true);
    setCompareError(null);
    const seq = ++compareSeq.current;
    try {
      const res = await api.compare({
        source: { ref: sourceRef.trim() },
        targets: usable.map((v) => ({
          name: v.name.trim(),
          data: { ref: v.ref.trim() },
        })),
        value_field: valueField.trim(),
        value_semantics: valueSemantics,
        value_unit: valueUnit.trim(),
        quantile_classes: quantileClasses,
      });
      if (seq !== compareSeq.current) return;
      setCompareOut(res);
    } catch (err) {
      if (seq !== compareSeq.current) return;
      setCompareOut(null);
      setCompareError(asSupportTransformError(err));
    } finally {
      if (seq === compareSeq.current) setComparing(false);
    }
  }, [api, variants, sourceRef, valueField, valueSemantics, valueUnit, quantileClasses]);

  const updateVariant = useCallback((idx: number, patch: Partial<VariantInput>) => {
    setVariants((prev) => prev.map((v, i) => (i === idx ? { ...v, ...patch } : v)));
  }, []);

  return (
    <div className="flex h-full flex-col overflow-hidden text-sm" data-testid="support-transform-panel">
      <div className="border-b border-border px-4 py-2">
        <p className="text-xs opacity-70">{t('panel.subtitle')}</p>
      </div>

      <div className="flex-1 space-y-5 overflow-y-auto px-4 py-3">
        {/* 输入 */}
        <section aria-label={t('input.section')} className="space-y-2" data-testid="st-input">
          <h3 className="text-xs font-medium">{t('input.section')}</h3>
          <label className="block text-xs font-medium text-muted-foreground" htmlFor="st-source">
            {t('input.sourceRef')}
          </label>
          <input
            id="st-source"
            type="text"
            className="w-full rounded border border-border bg-background px-2 py-1.5 text-xs"
            placeholder={t('input.sourceRefPlaceholder')}
            value={sourceRef}
            onChange={(e) => setSourceRef(e.target.value)}
            data-testid="st-source-input"
            aria-label={t('input.sourceRef')}
          />
          <label className="block text-xs font-medium text-muted-foreground" htmlFor="st-target">
            {t('input.targetRef')}
          </label>
          <input
            id="st-target"
            type="text"
            className="w-full rounded border border-border bg-background px-2 py-1.5 text-xs"
            placeholder={t('input.targetRefPlaceholder')}
            value={targetRef}
            onChange={(e) => setTargetRef(e.target.value)}
            data-testid="st-target-input"
            aria-label={t('input.targetRef')}
          />
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label className="block text-xs font-medium text-muted-foreground" htmlFor="st-value-field">
                {t('input.valueField')}
              </label>
              <input
                id="st-value-field"
                type="text"
                className="w-32 rounded border border-border bg-background px-2 py-1 text-xs"
                placeholder={t('input.valueFieldPlaceholder')}
                value={valueField}
                onChange={(e) => setValueField(e.target.value)}
                data-testid="st-value-field-input"
                aria-label={t('input.valueField')}
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-muted-foreground" htmlFor="st-semantics">
                {t('input.valueSemantics')}
              </label>
              <select
                id="st-semantics"
                className="rounded border border-border bg-background px-2 py-1 text-xs"
                value={valueSemantics}
                onChange={(e) => setValueSemantics(e.target.value as 'extensive' | 'count')}
                data-testid="st-semantics-select"
                aria-label={t('input.valueSemantics')}
              >
                <option value="extensive">{t('input.semanticsExtensive')}</option>
                <option value="count">{t('input.semanticsCount')}</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-muted-foreground" htmlFor="st-unit">
                {t('input.valueUnit')}
              </label>
              <input
                id="st-unit"
                type="text"
                className="w-28 rounded border border-border bg-background px-2 py-1 text-xs"
                placeholder={t('input.valueUnitPlaceholder')}
                value={valueUnit}
                onChange={(e) => setValueUnit(e.target.value)}
                data-testid="st-unit-input"
                aria-label={t('input.valueUnit')}
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-muted-foreground" htmlFor="st-rounding">
                {t('input.rounding')}
              </label>
              <select
                id="st-rounding"
                className="rounded border border-border bg-background px-2 py-1 text-xs"
                value={rounding}
                onChange={(e) => setRounding(e.target.value as 'none' | 'largest_remainder')}
                data-testid="st-rounding-select"
                aria-label={t('input.rounding')}
              >
                <option value="none">{t('input.roundingNone')}</option>
                <option value="largest_remainder">{t('input.roundingLargestRemainder')}</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-muted-foreground" htmlFor="st-tolerance">
                {t('input.tolerance')}
              </label>
              <input
                id="st-tolerance"
                type="number"
                min={1e-9}
                step="any"
                className="w-24 rounded border border-border bg-background px-2 py-1 text-xs"
                value={toleranceM2}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  if (Number.isFinite(v) && v > 0) setToleranceM2(v);
                }}
                data-testid="st-tolerance-input"
                aria-label={t('input.tolerance')}
              />
            </div>
          </div>
          <p className="text-xs text-muted-foreground">{t('input.hint')}</p>
        </section>

        {/* 体检 */}
        <section aria-label={t('inspect.btn')} className="space-y-2" data-testid="st-inspect">
          <h3 className="text-xs font-medium">{t('inspect.btn')}</h3>
          <button
            type="button"
            onClick={() => void handleInspect()}
            disabled={inspect.status === 'loading' || !inputReady}
            className="rounded bg-primary px-2 py-1 text-xs text-primary-foreground disabled:opacity-50"
            data-testid="st-inspect-btn"
          >
            {inspect.status === 'loading' ? t('inspect.loading') : t('inspect.btn')}
          </button>
          {inspect.status === 'idle' && (
            <p className="text-xs text-muted-foreground" data-testid="st-inspect-empty">
              {t('inspect.empty')}
            </p>
          )}
          {inspect.status === 'error' && (
            <ErrorBox title={t('errors.inspectFailed')} error={inspect.error} testId="st-inspect-error" />
          )}
          {inspect.status === 'ready' && (
            <div
              className="space-y-1 rounded border border-border bg-muted/40 px-3 py-2 text-xs"
              data-testid="st-inspect-result"
            >
              <p
                className={inspect.data.eligibility.passed ? 'font-medium text-primary' : 'font-medium text-destructive'}
                data-testid="st-inspect-passed"
              >
                {inspect.data.eligibility.passed ? t('inspect.passed') : t('inspect.failed')}
              </p>
              <p data-testid="st-inspect-draft">{t('inspect.semanticsDraft')}</p>
              <RefusalList refusals={inspect.data.refusals} testId="st-inspect-refusals" />
              <p>{`${t('inspect.refusalsTitle')}：`}</p>
              <RefusalList
                refusals={inspect.data.eligibility.refusals}
                testId="st-inspect-verdict-refusals"
              />
              {inspect.data.declared_semantics_refusals && (
                <>
                  <p>{t('inspect.declaredRefusals')}</p>
                  <RefusalList
                    refusals={inspect.data.declared_semantics_refusals}
                    testId="st-inspect-declared-refusals"
                  />
                </>
              )}
              {inspect.data.eligibility.disclosures.length > 0 && (
                <p className="text-muted-foreground" data-testid="st-inspect-disclosures">
                  {t('inspect.disclosures')}: {inspect.data.eligibility.disclosures.join('；')}
                </p>
              )}
            </div>
          )}
        </section>

        {/* 计划 */}
        <section aria-label={t('plan.btn')} className="space-y-2" data-testid="st-plan">
          <h3 className="text-xs font-medium">{t('plan.btn')}</h3>
          <button
            type="button"
            onClick={() => void handlePlan()}
            disabled={planning || !inputReady}
            className="rounded bg-primary px-2 py-1 text-xs text-primary-foreground disabled:opacity-50"
            data-testid="st-plan-btn"
          >
            {planning ? t('plan.compiling') : t('plan.btn')}
          </button>
          {planNotice && (
            <p role="status" className="text-xs text-destructive" data-testid="st-plan-notice">
              {planNotice}
            </p>
          )}
          {planError && (
            <ErrorBox title={t('errors.planFailed')} error={planError} testId="st-plan-error" />
          )}
          {!plan && (
            <p className="text-xs text-muted-foreground" data-testid="st-plan-empty">
              {t('plan.empty')}
            </p>
          )}
          {plan && (
            <div className="space-y-1 rounded border border-border bg-muted/40 px-3 py-2 text-xs" data-testid="st-plan-summary">
              <p data-testid="st-plan-id">
                {t('plan.planId')}: <span className="font-mono">{plan.plan_id.slice(0, 16)}…</span>
              </p>
              <p
                className={plan.executable ? 'text-primary' : 'text-destructive'}
                data-testid="st-plan-executable"
              >
                {plan.executable ? t('plan.executable') : t('plan.notExecutable')}
              </p>
              {typeof plan.summary.estimated_crosswalk_rows_max === 'number' && (
                <p data-testid="st-plan-rows">
                  {t('plan.estimatedRows')}: {plan.summary.estimated_crosswalk_rows_max}
                </p>
              )}
              {plan.disclosures.length > 0 && (
                <p className="text-muted-foreground">
                  {t('plan.disclosures')}: {plan.disclosures.join('；')}
                </p>
              )}
              <RefusalList refusals={plan.refusals} testId="st-plan-refusals" />
              {plan.requires_confirm && (
                <p className="text-primary" data-testid="st-plan-confirm-hint">
                  {plan.confirm_hint || t('execute.requiresConfirm')}
                </p>
              )}
            </div>
          )}
        </section>

        {/* 执行（两段式）*/}
        <section aria-label={t('execute.previewBtn')} className="space-y-2" data-testid="st-execute">
          <h3 className="text-xs font-medium">{t('execute.previewBtn')}</h3>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void runExecute(false)}
              disabled={executing || !plan || confirmed}
              className="rounded border border-border px-2 py-1 text-xs hover:bg-accent disabled:opacity-50"
              data-testid="st-execute-preview-btn"
            >
              {t('execute.previewBtn')}
            </button>
            <button
              type="button"
              onClick={() => void runExecute(true)}
              disabled={executing || !plan}
              className="rounded bg-primary px-2 py-1 text-xs text-primary-foreground disabled:opacity-50"
              data-testid="st-execute-confirm-btn"
            >
              {executing ? t('execute.loading') : t('execute.confirmBtn')}
            </button>
          </div>
          {!receipt && (
            <p className="text-xs text-muted-foreground" data-testid="st-execute-empty">
              {t('execute.empty')}
            </p>
          )}
          {executeError && (
            <ErrorBox title={t('errors.executeFailed')} error={executeError} testId="st-execute-error" />
          )}
          {receipt && (
            <div className="space-y-1 rounded border border-border px-3 py-2 text-xs" data-testid="st-execute-receipt">
              <p className="font-medium">{t('execute.receiptTitle')}</p>
              <p data-testid="st-execute-ref">
                {t('execute.resultRef')}: <span className="font-mono">{receipt.result_ref}</span>
              </p>
              <p data-testid="st-execute-counts">
                {t('execute.featureCount')}: {receipt.feature_count}
                {' · '}{t('execute.sourceTotal')}: {formatNum(receipt.ledger.source_total)}
                {' · '}{t('execute.targetTotal')}: {formatNum(receipt.ledger.target_total)}
              </p>
              <p data-testid="st-execute-residual">
                {t('execute.residual')}: {formatNum(receipt.ledger.residual_total)}
                {' · '}{t('execute.conservation')}: {formatNum(receipt.ledger.conservation_rel_error)}
              </p>
              <p data-testid="st-execute-coverage">
                {t('execute.coverageMin')}: {formatNum(receipt.ledger.coverage_min)}
                {' · '}{t('execute.missingValues')}: {formatNum(receipt.ledger.missing_value_count)}
              </p>
              <p className="text-muted-foreground">{t('execute.estimateNote')}</p>
              <div data-testid="st-execute-preview">
                <p className="font-medium">{t('execute.previewTitle')}</p>
                <table className="mt-1 w-full">
                  <thead>
                    <tr className="border-b border-border text-left text-muted-foreground">
                      <th className="px-1 py-0.5 font-medium">{t('execute.colTarget')}</th>
                      <th className="px-1 py-0.5 font-medium">{t('execute.colValue')}</th>
                      <th className="px-1 py-0.5 font-medium">{t('execute.colCoverage')}</th>
                      <th className="px-1 py-0.5 font-medium">{t('execute.colMethod')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {receipt.preview.map((row) => (
                      <tr
                        key={row.target_id}
                        className="border-b border-border last:border-0"
                        data-testid={`st-preview-row-${row.target_id}`}
                      >
                        <td className="px-1 py-0.5 font-mono">{row.target_id}</td>
                        <td className="px-1 py-0.5 tabular-nums">{formatNum(row.value)}</td>
                        <td className="px-1 py-0.5 tabular-nums">{formatNum(row.coverage)}</td>
                        <td className="px-1 py-0.5 font-mono">{row.method}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>

        {/* 多尺度比较 */}
        <section aria-label={t('compare.section')} className="space-y-2" data-testid="st-compare">
          <h3 className="text-xs font-medium">{t('compare.section')}</h3>
          <p className="text-xs font-medium text-muted-foreground">{t('compare.variantsTitle')}</p>
          {variants.map((v, idx) => (
            <div key={idx} className="flex items-center gap-2">
              <input
                type="text"
                className="w-28 rounded border border-border bg-background px-2 py-1 text-xs"
                placeholder={t('compare.variantName')}
                value={v.name}
                onChange={(e) => updateVariant(idx, { name: e.target.value })}
                data-testid={`st-variant-name-${idx}`}
                aria-label={t('compare.variantName')}
              />
              <input
                type="text"
                className="flex-1 rounded border border-border bg-background px-2 py-1 text-xs"
                placeholder={t('input.targetRefPlaceholder')}
                value={v.ref}
                onChange={(e) => updateVariant(idx, { ref: e.target.value })}
                data-testid={`st-variant-ref-${idx}`}
                aria-label={t('compare.variantRef')}
              />
              {variants.length > 2 && (
                <button
                  type="button"
                  onClick={() => setVariants((prev) => prev.filter((_, i) => i !== idx))}
                  className="rounded border border-border px-1.5 py-1 text-xs hover:bg-accent"
                  data-testid={`st-variant-remove-${idx}`}
                >
                  {t('compare.removeVariant')}
                </button>
              )}
            </div>
          ))}
          <div className="flex flex-wrap items-center gap-2">
            {variants.length < 4 && (
              <button
                type="button"
                onClick={() => setVariants((prev) => [...prev, { name: '', ref: '' }])}
                className="rounded border border-border px-2 py-1 text-xs hover:bg-accent"
                data-testid="st-variant-add"
              >
                {t('compare.addVariant')}
              </button>
            )}
            <label className="text-xs text-muted-foreground" htmlFor="st-quantiles">
              {t('compare.quantiles')}
            </label>
            <select
              id="st-quantiles"
              className="rounded border border-border bg-background px-2 py-1 text-xs"
              value={quantileClasses}
              onChange={(e) => setQuantileClasses(Number(e.target.value) as 3 | 4 | 5)}
              data-testid="st-quantiles-select"
              aria-label={t('compare.quantiles')}
            >
              <option value={3}>3</option>
              <option value={4}>4</option>
              <option value={5}>5</option>
            </select>
            <button
              type="button"
              onClick={() => void handleCompare()}
              disabled={comparing || !sourceRef.trim()}
              className="rounded border border-border px-2 py-1 text-xs hover:bg-accent disabled:opacity-50"
              data-testid="st-compare-btn"
            >
              {comparing ? t('compare.loading') : t('compare.btn')}
            </button>
          </div>
          <p className="text-xs text-muted-foreground" data-testid="st-compare-descriptive">
            {t('compare.descriptiveOnly')}
          </p>
          {!compareOut && (
            <p className="text-xs text-muted-foreground" data-testid="st-compare-empty">
              {t('compare.empty')}
            </p>
          )}
          {compareError && (
            <ErrorBox title={t('errors.compareFailed')} error={compareError} testId="st-compare-error" />
          )}
          {compareOut && (
            <div className="space-y-2 rounded border border-border px-3 py-2 text-xs" data-testid="st-compare-result">
              <p className="font-medium">{t('compare.variantSummary')}</p>
              <table className="w-full">
                <thead>
                  <tr className="border-b border-border text-left text-muted-foreground">
                    <th className="px-1 py-0.5 font-medium">{t('compare.colVariant')}</th>
                    <th className="px-1 py-0.5 font-medium">{t('compare.colConservation')}</th>
                    <th className="px-1 py-0.5 font-medium">{t('compare.colResidual')}</th>
                    <th className="px-1 py-0.5 font-medium">{t('compare.colCoverage')}</th>
                  </tr>
                </thead>
                <tbody>
                  {compareOut.receipt.variants.map((v) => (
                    <tr
                      key={v.name}
                      className="border-b border-border last:border-0"
                      data-testid={`st-variant-summary-${v.name}`}
                    >
                      <td className="px-1 py-0.5 font-mono">{v.name}</td>
                      <td className="px-1 py-0.5 tabular-nums">{formatNum(v.conservation_rel_error)}</td>
                      <td className="px-1 py-0.5 tabular-nums">{formatNum(v.residual_total)}</td>
                      <td className="px-1 py-0.5 tabular-nums">{formatNum(v.coverage_mean)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {compareOut.receipt.unit_comparisons.length > 0 ? (
                <div data-testid="st-compare-units">
                  <p className="font-medium">{t('compare.unitTitle')}</p>
                  {compareOut.receipt.unit_comparisons.map((u) => (
                    <div
                      key={u.pair.join('-')}
                      className="mt-1 rounded border border-border px-2 py-1"
                      data-testid={`st-unit-comp-${u.pair.join('-')}`}
                    >
                      <p>
                        <span className="font-mono">{u.pair.join(' × ')}</span>
                        {' · '}<span className="font-mono">{u.mode}</span>
                        {u.mode === 'skipped' && <span>{`（${t('compare.skipped')}）`}</span>}
                        {u.spearman !== null && u.spearman !== undefined && (
                          <span data-testid="st-unit-spearman">
                            {' · '}{t('compare.colSpearman')}: {formatNum(u.spearman)}
                          </span>
                        )}
                        <span> · {t('compare.colUnits')}: {u.paired_units}</span>
                        {u.boundary_crossing_ratio !== null
                          && u.boundary_crossing_ratio !== undefined && (
                          <span> · {t('compare.colCrossing')}: {formatNum(u.boundary_crossing_ratio)}</span>
                        )}
                      </p>
                      {u.mode === 'skipped' && (
                        <p className="text-muted-foreground">{u.disclosures.join('；')}</p>
                      )}
                      {u.migration_matrix.length > 0 && (
                        <table className="mt-1" data-testid="st-migration-matrix">
                          <caption className="text-left text-muted-foreground">
                            {t('compare.migrationTitle')}
                          </caption>
                          <tbody>
                            {u.migration_matrix.map((row, ri) => (
                              <tr key={ri}>
                                {row.map((cell, ci) => (
                                  <td key={ci} className="border border-border px-2 py-0.5 tabular-nums">
                                    {cell}
                                  </td>
                                ))}
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-muted-foreground" data-testid="st-compare-no-units">
                  {t('compare.noUnits')}
                </p>
              )}
              <p className="text-muted-foreground">{t('compare.descriptiveOnly')}</p>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
