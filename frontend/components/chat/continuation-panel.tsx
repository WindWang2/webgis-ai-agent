'use client';

import { useCallback, useEffect, useState } from 'react';
import { Compass, GitFork, History, RefreshCw } from 'lucide-react';
import { apiFetch } from '@/lib/api/transport';
import { useT } from '@/lib/i18n/useT';
import { FORK_TREE_CHANGED_EVENT } from './fork-tree-panel';

/**
 * GOAL-20261129-01 WP5 —— 续作位置面板（可操作的继续工作界面）。
 *
 * 数据面：`GET /chat/sessions/{id}/runtime` 的加性 `continuation` 块
 * （版本化续作检查点的四态投影：已完成/待执行/需重新验证/无法恢复 +
 * 候选下一步 + 压缩记录 + token 可见性）；「重新验证」按钮拉
 * `?revalidate=1`（同一只读投影附 WP4 全量 verdicts + typed 计划）。
 * **计划不是执行**：继续工作由用户下一轮对话推进；本面板没有任何
 * 会触发副作用的操作（写操作仍走 dispatch 既有 CAS/权限/幂等链）。
 *
 * ADR-0337 WP3 —— 「从检查点恢复」：宿主恢复入口的第三面（工具动作 /
 * runtime `?restore=1&source=` / 本按钮）。`restoreSourceSessionId` 由
 * 宿主在知道 fork 来源时传入（面板绝不自己发明 source）；点击走
 * `?restore=1&source=` 让**服务器**做只读恢复核验并返回 typed 四态
 * （resumed / requires_replan / absent / blocked），面板只如实呈现
 * 服务端结果——restore 不落任何恢复态（alias 不继承，首次 settle 重建）。
 *
 * ADR-0342 WP3 —— 「从此检查点分叉」：`forkTurnId` 由宿主从 continuation
 * 视图的 `turn_id`（检查点 task.turn_id 同源投影）传入（面板不发明
 * turn）；点击走 `POST /chat/sessions/{id}/fork {turn_id}` 让**服务器**
 * 创建新会话并继承该 turn 时刻的检查点（typed 四态 + 用量起点清零），
 * 面板如实呈现新会话 id 与 restore 结果——分叉后的两个会话独立演进。
 *
 * 诚实约定（与后端口径一致）：检查点缺席 / 存储不可用 / 拉取失败 →
 * 整卡隐藏；技术 id（checkpoint/fingerprint/ref/job）只进 title 诊断
 * 属性；provider 窗口未知 → 明示 unknown，不编造数字。
 */

export interface ContinuationTaskPosition {
  completed?: Array<{ step_id?: string; goal?: string; evidence_ref?: string }>;
  pending?: Array<{ step_id?: string; goal?: string; status?: string; reason?: string }>;
  needs_revalidation?: Array<{ ref?: string; verdict?: string }>;
  unrecoverable?: Array<{ authority?: string; reason?: string }>;
}

/** ADR-0337 WP3：恢复核验的 typed 四态结果（服务端 `continuation.restore`）。 */
export interface ContinuationRestoreResult {
  restore?: 'resumed' | 'requires_replan' | 'absent' | 'blocked';
  reason_code?: string;
  source_session_id?: string;
  checkpoint_id?: string;
  alias_inherited?: boolean;
}

/** ADR-0342 WP3：分叉结果的 typed 投影（POST .../fork 响应）。 */
export interface SessionForkResult {
  forked?: boolean;
  idempotent?: boolean;
  session_id?: string;
  source_session_id?: string;
  turn_id?: string;
  continuation?: {
    restore?: 'resumed' | 'requires_replan' | 'absent' | 'blocked';
    checkpoint_found?: boolean;
    reason_code?: string;
  };
}

export interface ContinuationView {
  available?: boolean;
  reason?: string;
  checkpoint_id?: string;
  fingerprint?: string;
  sequence?: number | null;
  /** ADR-0344 WP3：检查点定位的 turn（分叉动作事实源；runtime 加性键）。 */
  turn_id?: string;
  compaction?: Record<string, unknown>;
  task_position?: ContinuationTaskPosition;
  next_step_candidates?: Array<{
    step_id?: string;
    goal?: string;
    suggestion?: string;
    reason?: string;
  }>;
  token_visibility?: {
    window_unknown?: boolean;
    estimated?: { context_window?: number; reserved_output?: number; usable?: number };
    actual?: { available?: boolean; contextUsage?: { tokens?: number; contextWindow?: number; percent?: number } | null };
  };
  revalidation?: {
    map_verdict?: string;
    map_verdict_reason?: string;
    ref_verdicts?: Record<string, string>;
    job_verdicts?: Array<Record<string, unknown>>;
    user_lock_verdict?: { lost_layers?: string[]; retained_layers?: string[] };
  };
  plan?: Record<string, unknown>;
  restore?: ContinuationRestoreResult;
}

interface Props {
  sessionId?: string | null;
  /** SEC-08：匿名会话经 X-Session-Token 回传所有权 token。 */
  ownerToken?: string | null;
  /** ADR-0337 WP3：fork 来源会话 id（宿主知道来源时传入；缺省无恢复入口）。 */
  restoreSourceSessionId?: string | null;
  /** ADR-0342 WP3：分叉点 turn id（宿主从 continuation.turn_id 传入；缺省无分叉入口）。 */
  forkTurnId?: string | null;
}

function fetchContinuation(
  sessionId: string,
  ownerToken: string | null | undefined,
  revalidate: boolean,
  restoreSource?: string | null,
): Promise<ContinuationView | null> {
  const qs = restoreSource
    ? `?${revalidate ? 'revalidate=1&' : ''}restore=1&source=${encodeURIComponent(restoreSource)}`
    : revalidate
      ? '?revalidate=1'
      : '';
  return apiFetch<{ continuation?: ContinuationView }>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/runtime${qs}`,
    { ownerToken },
  ).then((data) => data?.continuation ?? null);
}

export function ContinuationPanel({
  sessionId,
  ownerToken,
  restoreSourceSessionId,
  forkTurnId,
}: Props) {
  const t = useT();
  const [view, setView] = useState<ContinuationView | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [revalidating, setRevalidating] = useState(false);
  const [revalidatingRestore, setRevalidatingRestore] = useState(false);
  const [forking, setForking] = useState(false);
  const [revalidation, setRevalidation] = useState<
    ContinuationView['revalidation'] | null
  >(null);
  const [plan, setPlan] = useState<ContinuationView['plan'] | null>(null);
  const [restoreResult, setRestoreResult] = useState<
    ContinuationRestoreResult | null
  >(null);
  const [forkResult, setForkResult] = useState<SessionForkResult | null>(
    null,
  );

  useEffect(() => {
    if (!sessionId) {
      setView(null);
      return;
    }
    let cancelled = false;
    // 会话切换先清空：陈旧会话的检查点绝不涂到新会话的面板上。
    setView(null);
    setRevalidation(null);
    setPlan(null);
    fetchContinuation(sessionId, ownerToken, false)
      .then((data) => {
        if (!cancelled) setView(data);
      })
      .catch(() => {
        if (!cancelled) setView(null); // 降级：隐藏而非报错
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId, ownerToken]);

  const revalidate = useCallback(async () => {
    if (!sessionId || revalidating) return;
    setRevalidating(true);
    try {
      const data = await fetchContinuation(sessionId, ownerToken, true);
      if (data) {
        setView(data);
        setRevalidation(data.revalidation ?? null);
        setPlan(data.plan ?? null);
        setExpanded(true);
      }
    } catch {
      // 降级：保留既有视图，不弹错误阻断聊天面。
    } finally {
      setRevalidating(false);
    }
  }, [sessionId, ownerToken, revalidating]);

  const restore = useCallback(async () => {
    if (!sessionId || !restoreSourceSessionId || revalidatingRestore) return;
    setRevalidatingRestore(true);
    try {
      const data = await fetchContinuation(
        sessionId, ownerToken, false, restoreSourceSessionId,
      );
      if (data) {
        setView(data);
        setRestoreResult(data.restore ?? null);
        setExpanded(true);
      }
    } catch {
      // 降级：保留既有视图，不弹错误阻断聊天面。
    } finally {
      setRevalidatingRestore(false);
    }
  }, [sessionId, restoreSourceSessionId, ownerToken, revalidatingRestore]);

  // ADR-0342 WP3：分叉（服务器创建新会话并继承该 turn 的检查点）。
  // ADR-0344 WP3：宿主未显式传 forkTurnId 时，从同一视图的 turn_id
  // （检查点 task.turn_id 的服务端投影）派生 —— 仍是服务器事实，面板
  // 不发明 turn；分叉成功广播 fork-tree-changed（族树面板即时重拉）。
  const forkTurn = forkTurnId || view?.turn_id || '';
  const fork = useCallback(async () => {
    if (!sessionId || !forkTurn || forking) return;
    setForking(true);
    try {
      const data = await apiFetch<SessionForkResult>(
        `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/fork`,
        { ownerToken, method: 'POST', body: { turn_id: forkTurn } },
      );
      if (data) {
        setForkResult(data);
        setExpanded(true);
        try {
          window.dispatchEvent(new CustomEvent(FORK_TREE_CHANGED_EVENT));
        } catch {
          // 广播尽力而为：分叉主结果不受影响
        }
      }
    } catch {
      // 降级：保留既有视图，不弹错误阻断聊天面。
    } finally {
      setForking(false);
    }
  }, [sessionId, forkTurn, ownerToken, forking]);

  // 诚实缺席：检查点不存在 / 存储不可用 / 拉取失败 → 整卡隐藏。
  if (!sessionId || !view || view.available !== true) return null;

  const pos = view.task_position ?? {};
  const completed = pos.completed ?? [];
  const pending = pos.pending ?? [];
  const needsRevalidation = pos.needs_revalidation ?? [];
  const unrecoverable = pos.unrecoverable ?? [];
  const candidates = view.next_step_candidates ?? [];
  const tv = view.token_visibility;
  const hasRevalidationIssues =
    needsRevalidation.length > 0 || unrecoverable.length > 0;

  return (
    <div
      data-testid="continuation-panel"
      title={`${view.checkpoint_id ?? ''} · ${view.fingerprint ?? ''}`}
      className="mx-panel mt-2 rounded-md border border-edge-subtle bg-surface-raised px-2.5 py-1.5"
    >
      <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
        <Compass
          className="h-3 w-3 shrink-0 text-ink-muted"
          aria-hidden
        />
        <button
          type="button"
          className="flex items-center gap-1 text-meta text-ink-muted underline-offset-2 hover:underline"
          aria-expanded={expanded}
          aria-controls="continuation-detail"
          onClick={() => setExpanded((v) => !v)}
        >
          {t('chat.continuation.title', {
            done: completed.length,
            pending: pending.length,
            reval: needsRevalidation.length,
            lost: unrecoverable.length,
          })}
        </button>
        {hasRevalidationIssues && (
          <span
            className="text-meta text-ink-muted"
            role="status"
          >
            {t('chat.continuation.needsAttention')}
          </span>
        )}
        {restoreSourceSessionId && (
          <button
            type="button"
            className="ml-auto flex items-center gap-1 text-meta text-ink-muted underline-offset-2 hover:underline disabled:opacity-50"
            onClick={restore}
            disabled={revalidatingRestore}
            aria-label={t('chat.continuation.restoreAria')}
            data-testid="continuation-restore"
          >
            <History
              className={`h-3 w-3 ${revalidatingRestore ? 'animate-spin' : ''}`}
              aria-hidden
            />
            {revalidatingRestore
              ? t('chat.continuation.restoring')
              : t('chat.continuation.restore')}
          </button>
        )}
        {forkTurn && (
          <button
            type="button"
            className={`${restoreSourceSessionId ? '' : 'ml-auto '}flex items-center gap-1 text-meta text-ink-muted underline-offset-2 hover:underline disabled:opacity-50`}
            onClick={fork}
            disabled={forking}
            aria-label={t('chat.continuation.forkAria')}
            data-testid="continuation-fork"
          >
            <GitFork
              className={`h-3 w-3 ${forking ? 'animate-spin' : ''}`}
              aria-hidden
            />
            {forking
              ? t('chat.continuation.forking')
              : t('chat.continuation.fork')}
          </button>
        )}
        <button
          type="button"
          className={`${restoreSourceSessionId || forkTurnId ? '' : 'ml-auto '}flex items-center gap-1 text-meta text-ink-muted underline-offset-2 hover:underline disabled:opacity-50`}
          onClick={revalidate}
          disabled={revalidating}
          aria-label={t('chat.continuation.revalidateAria')}
        >
          <RefreshCw
            className={`h-3 w-3 ${revalidating ? 'animate-spin' : ''}`}
            aria-hidden
          />
          {revalidating
            ? t('chat.continuation.revalidating')
            : t('chat.continuation.revalidate')}
        </button>
      </div>

      {expanded && (
        <div id="continuation-detail" className="mt-1.5 space-y-1">
          {completed.length > 0 && (
            <ul className="list-none space-y-0.5" aria-label={t('chat.continuation.completedAria')}>
              {completed.slice(0, 5).map((c) => (
                <li key={c.step_id ?? c.goal} className="text-meta text-ink-muted">
                  ✓ {c.goal || c.step_id}
                </li>
              ))}
              {completed.length > 5 && (
                <li className="text-meta text-ink-muted">
                  {t('chat.continuation.moreCount', { n: completed.length - 5 })}
                </li>
              )}
            </ul>
          )}
          {pending.length > 0 && (
            <ul className="list-none space-y-0.5" aria-label={t('chat.continuation.pendingAria')}>
              {pending.slice(0, 5).map((p) => (
                <li key={p.step_id ?? p.goal} className="text-meta text-ink-muted">
                  ○ {p.goal || p.step_id}
                  {p.reason ? ` — ${p.reason}` : ''}
                </li>
              ))}
            </ul>
          )}
          {needsRevalidation.length > 0 && (
            <p className="text-meta text-ink-muted">
              {t('chat.continuation.needsRevalidation', { n: needsRevalidation.length })}
            </p>
          )}
          {unrecoverable.length > 0 && (
            <p className="text-meta text-ink-muted">
              {t('chat.continuation.unrecoverable', { n: unrecoverable.length })}
            </p>
          )}
          {candidates.length > 0 && (
            <p className="text-meta text-ink-muted">
              {t('chat.continuation.nextHint', {
                next: candidates[0]?.goal || candidates[0]?.step_id || '',
              })}
            </p>
          )}
          {tv?.window_unknown && (
            <p className="text-meta text-ink-muted">
              {t('chat.continuation.windowUnknown')}
            </p>
          )}
          {revalidation && (
            <p className="text-meta text-ink-muted">
              {t('chat.continuation.mapVerdict', {
                verdict: revalidation.map_verdict ?? 'unknown',
              })}
              {revalidation.user_lock_verdict?.lost_layers?.length
                ? ` · ${t('chat.continuation.locksLost', {
                    n: revalidation.user_lock_verdict.lost_layers.length,
                  })}`
                : ''}
            </p>
          )}
          {plan && (
            <p className="text-meta text-ink-muted">
              {t('chat.continuation.planSummary', {
                resume: (plan.resumable as unknown[] | undefined)?.length ?? 0,
                replan: (plan.requires_replan as unknown[] | undefined)?.length ?? 0,
              })}
              {' · '}
              {t('chat.continuation.planNotExecution')}
            </p>
          )}
          {restoreResult && (
            <p
              className="text-meta text-ink-muted"
              role="status"
              data-testid="continuation-restore-result"
            >
              {restoreResult.restore === 'resumed'
                ? t('chat.continuation.restoreResumed')
                : restoreResult.restore === 'requires_replan'
                  ? t('chat.continuation.restoreRequiresReplan')
                  : restoreResult.restore === 'absent'
                    ? t('chat.continuation.restoreAbsent')
                    : t('chat.continuation.restoreBlocked', {
                        reason: restoreResult.reason_code ?? 'unknown',
                      })}
            </p>
          )}
          {forkResult?.forked && (
            <p
              className="text-meta text-ink-muted"
              role="status"
              data-testid="continuation-fork-result"
            >
              {t('chat.continuation.forkedResult', {
                session: forkResult.session_id ?? '',
                restore: forkResult.continuation?.restore ?? 'absent',
              })}
              {forkResult.idempotent
                ? ` · ${t('chat.continuation.forkIdempotent')}`
                : ''}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
