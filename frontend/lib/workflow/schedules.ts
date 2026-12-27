'use client';
/**
 * Workflow Schedules — 调度 API 边界 + 纯函数（ADR-0331）。
 *
 * Backend contract: `app/api/routes/workflow_schedules.py`
 * (`/projects/{p}/workflows/{w}/schedules[...]`, response_model 全配)。
 * cron 表达式的前端即时校验是**纯函数**（与后端 `schedules.parse_cron`
 * 同一 5 字段子集：星号、星号加步长、区间、区间加步长、逗号列表；
 * DOW 0/7=周日），仅做形状校验，权威判定在后端（422 typed）。
 */
import { apiFetch } from '@/lib/api/transport';

const API = '/api/v1/projects';

/* ── wire shapes ──────────────────────────────────────────────────────── */

export interface ScheduleWire {
  id: string;
  workflow_id: string;
  project_id: string;
  kind: 'cron' | 'interval';
  expr: string;
  timezone: string;
  misfire: 'skip' | 'run_once';
  inputs_json: Record<string, unknown> | null;
  enabled: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  last_run_id: string | null;
  created_by: string | null;
  created_at: string | null;
}

export interface ScheduleView {
  id: string;
  workflowId: string;
  projectId: string;
  kind: 'cron' | 'interval';
  expr: string;
  timezone: string;
  misfire: 'skip' | 'run_once';
  inputs: Record<string, unknown>;
  enabled: boolean;
  nextRunAt: string | null;
  lastRunAt: string | null;
  lastRunId: string | null;
}

export function scheduleFromWire(wire: ScheduleWire): ScheduleView {
  return {
    id: wire.id,
    workflowId: wire.workflow_id,
    projectId: wire.project_id,
    kind: wire.kind,
    expr: wire.expr,
    timezone: wire.timezone,
    misfire: wire.misfire,
    inputs: wire.inputs_json ?? {},
    enabled: wire.enabled,
    nextRunAt: wire.next_run_at,
    lastRunAt: wire.last_run_at,
    lastRunId: wire.last_run_id,
  };
}

/* ── cron 形状校验（纯函数；与后端子集一致）─────────────────────────── */

/**
 * 校验错误键封闭词表 —— 与 catalog `workflowSchedule.schedule.cronError.*`
 * 一一对应（F-06）。消费方按封闭词表做静态键映射（switch/字面量），
 * 不得拼模板串键；词表与 catalog 的对应由
 * test/i18n/workflowschedule-real-translator.test.ts 双语言真 translator 兜住。
 */
export type CronExprErrorKey = 'fiveFields' | 'fieldRange';
export type IntervalExprErrorKey = 'intervalSeconds';
export type ScheduleExprErrorKey = CronExprErrorKey | IntervalExprErrorKey;

const CRON_FIELD_RANGES: ReadonlyArray<readonly [number, number]> = [
  [0, 59], // minute
  [0, 23], // hour
  [1, 31], // day of month
  [1, 12], // month
  [0, 7], // day of week（7 视作周日）
];

function cronFieldOk(field: string, lo: number, hi: number): boolean {
  return field.split(',').every((part) => {
    let body = part.trim();
    if (!body) return false;
    if (body.includes('/')) {
      const [, stepStr] = body.split('/');
      const step = Number(stepStr);
      if (!Number.isInteger(step) || step < 1) return false;
      body = body.slice(0, body.indexOf('/'));
    }
    if (body === '*') return true;
    if (body.includes('-')) {
      const [a, b] = body.split('-');
      const start = Number(a);
      const end = Number(b);
      return (
        Number.isInteger(start) && Number.isInteger(end)
        && start >= lo && end <= hi && start <= end
      );
    }
    const value = Number(body);
    return Number.isInteger(value) && value >= lo && value <= hi;
  });
}

/**
 * cron 表达式形状校验（5 字段子集）。返回 null = 合法，否则返回封闭词表错误键。
 */
export function validateCronExpr(expr: string): CronExprErrorKey | null {
  const fields = expr.trim().split(/\s+/);
  if (fields.length !== 5) return 'fiveFields';
  for (let i = 0; i < 5; i += 1) {
    const [lo, hi] = CRON_FIELD_RANGES[i];
    if (!cronFieldOk(fields[i], lo, hi)) return 'fieldRange';
  }
  return null;
}

/**
 * interval 表达式校验：正整数秒。返回 null = 合法。
 */
export function validateIntervalExpr(expr: string): IntervalExprErrorKey | null {
  const seconds = Number(expr.trim());
  if (!Number.isInteger(seconds) || seconds < 1) return 'intervalSeconds';
  return null;
}

export function validateScheduleExpr(kind: 'cron' | 'interval', expr: string): ScheduleExprErrorKey | null {
  return kind === 'cron' ? validateCronExpr(expr) : validateIntervalExpr(expr);
}

/* ── API boundary ─────────────────────────────────────────────────────── */

export interface ScheduleUpsertPatch {
  kind: 'cron' | 'interval';
  expr: string;
  timezone: string;
  misfire: 'skip' | 'run_once';
  inputs?: Record<string, unknown>;
}

function wfBase(projectId: string, workflowId: string): string {
  return `${API}/${encodeURIComponent(projectId)}/workflows/${encodeURIComponent(workflowId)}`;
}

export async function fetchSchedules(
  projectId: string,
  workflowId: string,
  opts?: { signal?: AbortSignal },
): Promise<ScheduleView[]> {
  const wire = await apiFetch<{ items: ScheduleWire[]; total: number }>(
    `${wfBase(projectId, workflowId)}/schedules`,
    { signal: opts?.signal, label: 'Workflow schedules error' },
  );
  return (wire.items ?? []).map(scheduleFromWire);
}

export async function createSchedule(
  projectId: string,
  workflowId: string,
  patch: ScheduleUpsertPatch,
  opts?: { signal?: AbortSignal },
): Promise<ScheduleView> {
  const wire = await apiFetch<{ schedule: ScheduleWire; run_id: string | null; run_error: string | null }>(
    `${wfBase(projectId, workflowId)}/schedules`,
    {
      method: 'POST',
      body: {
        kind: patch.kind,
        expr: patch.expr,
        timezone: patch.timezone,
        misfire: patch.misfire,
        ...(patch.inputs ? { inputs: patch.inputs } : {}),
      },
      signal: opts?.signal,
      label: 'Workflow schedule create error',
    },
  );
  return scheduleFromWire(wire.schedule);
}

export async function updateSchedule(
  projectId: string,
  workflowId: string,
  scheduleId: string,
  patch: Partial<ScheduleUpsertPatch>,
  opts?: { signal?: AbortSignal },
): Promise<ScheduleView> {
  const wire = await apiFetch<{ schedule: ScheduleWire }>(
    `${wfBase(projectId, workflowId)}/schedules/${encodeURIComponent(scheduleId)}`,
    {
      method: 'PUT',
      body: {
        ...(patch.kind ? { kind: patch.kind } : {}),
        ...(patch.expr ? { expr: patch.expr } : {}),
        ...(patch.timezone ? { timezone: patch.timezone } : {}),
        ...(patch.misfire ? { misfire: patch.misfire } : {}),
        ...(patch.inputs ? { inputs: patch.inputs } : {}),
      },
      signal: opts?.signal,
      label: 'Workflow schedule update error',
    },
  );
  return scheduleFromWire(wire.schedule);
}

export async function deleteSchedule(
  projectId: string,
  workflowId: string,
  scheduleId: string,
  opts?: { signal?: AbortSignal },
): Promise<void> {
  await apiFetch<{ ok: boolean }>(
    `${wfBase(projectId, workflowId)}/schedules/${encodeURIComponent(scheduleId)}`,
    { method: 'DELETE', signal: opts?.signal, label: 'Workflow schedule delete error' },
  );
}

async function scheduleAction(
  projectId: string,
  workflowId: string,
  scheduleId: string,
  action: 'pause' | 'resume' | 'run-now',
  opts?: { signal?: AbortSignal },
): Promise<{ schedule: ScheduleView; runId: string | null; runError: string | null }> {
  const wire = await apiFetch<{ schedule: ScheduleWire; run_id: string | null; run_error: string | null }>(
    `${wfBase(projectId, workflowId)}/schedules/${encodeURIComponent(scheduleId)}/${action}`,
    { method: 'POST', signal: opts?.signal, label: 'Workflow schedule action error' },
  );
  return {
    schedule: scheduleFromWire(wire.schedule),
    runId: wire.run_id,
    runError: wire.run_error,
  };
}

export const pauseSchedule = (
  projectId: string,
  workflowId: string,
  scheduleId: string,
  opts?: { signal?: AbortSignal },
) => scheduleAction(projectId, workflowId, scheduleId, 'pause', opts);

export const resumeSchedule = (
  projectId: string,
  workflowId: string,
  scheduleId: string,
  opts?: { signal?: AbortSignal },
) => scheduleAction(projectId, workflowId, scheduleId, 'resume', opts);

export const runScheduleNow = (
  projectId: string,
  workflowId: string,
  scheduleId: string,
  opts?: { signal?: AbortSignal },
) => scheduleAction(projectId, workflowId, scheduleId, 'run-now', opts);

/* ── 调度执行历史台账（ADR-0334 WP3）────────────────────────────────── */

export interface ScheduleRunWire {
  id: number;
  schedule_id: string;
  /** 被认领的到期时刻（UTC ISO）；run_now 为其触发时刻。 */
  slot: string;
  run_id: string | null;
  /** running = run_now 同步在途（不建 durable job）；pending = durable job 已认领待建/在途。 */
  status: 'pending' | 'running' | 'triggered' | 'failed' | 'skipped';
  triggered_at: string | null;
  error_code: string | null;
}

export interface ScheduleRunView {
  id: number;
  slot: string;
  runId: string | null;
  status: ScheduleRunWire['status'];
  triggeredAt: string | null;
  errorCode: string | null;
}

export function scheduleRunFromWire(wire: ScheduleRunWire): ScheduleRunView {
  return {
    id: wire.id,
    slot: wire.slot,
    runId: wire.run_id,
    status: wire.status,
    triggeredAt: wire.triggered_at,
    errorCode: wire.error_code,
  };
}

export async function fetchScheduleRuns(
  projectId: string,
  workflowId: string,
  scheduleId: string,
  opts?: { signal?: AbortSignal; limit?: number; offset?: number },
): Promise<{ items: ScheduleRunView[]; total: number }> {
  const params = new URLSearchParams();
  if (opts?.limit != null) params.set('limit', String(opts.limit));
  if (opts?.offset != null) params.set('offset', String(opts.offset));
  const suffix = params.size > 0 ? `?${params.toString()}` : '';
  const wire = await apiFetch<{ items: ScheduleRunWire[]; total: number }>(
    `${wfBase(projectId, workflowId)}/schedules/${encodeURIComponent(scheduleId)}/runs${suffix}`,
    { signal: opts?.signal, label: 'Workflow schedule runs error' },
  );
  return {
    items: (wire.items ?? []).map(scheduleRunFromWire),
    total: wire.total ?? 0,
  };
}

// ── 调度日历（ADR-0336 WP7）────────────────────────────────────────────

export interface SchedulePreviewItemView {
  /** naive UTC ISO（slot 语义，与台账一致）。 */
  slot: string;
  /** 调度时区本地 ISO（含偏移量）。 */
  local: string;
}

export interface ScheduleDescribe {
  kind: 'cron' | 'interval';
  /** cron：五字段排序值集合 + 全域布尔；interval：seconds。 */
  minute?: number[];
  hour?: number[];
  day_of_month?: number[];
  month?: number[];
  day_of_week?: number[];
  minute_all?: boolean;
  hour_all?: boolean;
  day_of_month_all?: boolean;
  month_all?: boolean;
  day_of_week_all?: boolean;
  seconds?: number;
}

export interface SchedulePreview {
  scheduleId: string;
  kind: 'cron' | 'interval';
  expr: string;
  timezone: string;
  count: number;
  items: SchedulePreviewItemView[];
  describe: ScheduleDescribe;
}

/**
 * 下次 N 次运行预览（ADR-0336 WP7；纯读面，服务端不推进 next_run_at）。
 */
export async function previewSchedule(
  projectId: string,
  workflowId: string,
  scheduleId: string,
  n: number,
  opts?: { signal?: AbortSignal },
): Promise<SchedulePreview> {
  const wire = await apiFetch<{
    schedule_id: string;
    kind: 'cron' | 'interval';
    expr: string;
    timezone: string;
    count: number;
    items: Array<{ slot: string; local: string }>;
    describe: ScheduleDescribe;
  }>(
    `${wfBase(projectId, workflowId)}/schedules/${encodeURIComponent(scheduleId)}/preview?n=${n}`,
    { signal: opts?.signal, label: 'Workflow schedule preview error' },
  );
  return {
    scheduleId: wire.schedule_id,
    kind: wire.kind,
    expr: wire.expr,
    timezone: wire.timezone,
    count: wire.count,
    items: wire.items ?? [],
    describe: wire.describe ?? { kind: wire.kind },
  };
}

/**
 * 结构化描述 → 人话摘要（zh/en 由调用方传入文案词表；纯函数可测）。
 *
 * cron 例：「分 30 · 时 9 · 日 * · 月 * · 周 1-5」压缩为
 * ``"30 9 * * 1-5"`` + 友好行；本函数产出**字段级**片段数组，句子组装
 * 交给组件（i18n 属组件层）。
 */
export function describeScheduleParts(d: ScheduleDescribe): string[] {
  if (d.kind === 'interval') {
    return [String(d.seconds ?? 0)];
  }
  const field = (values: number[] | undefined, all: boolean | undefined, lo: number, hi: number): string => {
    if (all) return '*';
    if (!values || values.length === 0) return '*';
    // 连续区间压缩（1-5 形态）；离散集合逗号列出
    const sorted = [...values].sort((a, b) => a - b);
    const parts: string[] = [];
    let start = sorted[0];
    let prev = sorted[0];
    for (let i = 1; i <= sorted.length; i += 1) {
      const cur = sorted[i];
      if (cur !== prev + 1) {
        parts.push(start === prev ? String(start) : `${start}-${prev}`);
        start = cur;
      }
      prev = cur;
    }
    void lo;
    void hi;
    return parts.join(',');
  };
  return [
    field(d.minute, d.minute_all, 0, 59),
    field(d.hour, d.hour_all, 0, 23),
    field(d.day_of_month, d.day_of_month_all, 1, 31),
    field(d.month, d.month_all, 1, 12),
    field(d.day_of_week, d.day_of_week_all, 0, 6),
  ];
}
