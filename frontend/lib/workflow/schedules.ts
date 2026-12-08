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
  status: 'pending' | 'triggered' | 'failed' | 'skipped';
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
