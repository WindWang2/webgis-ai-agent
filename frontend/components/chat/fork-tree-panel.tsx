'use client';

import { useCallback, useEffect, useState } from 'react';
import { GitFork } from 'lucide-react';
import { apiFetch } from '@/lib/api/transport';
import { useT } from '@/lib/i18n/useT';

/**
 * ADR-0344 WP3 —— 分叉族树面板（只读）。
 *
 * 数据面：`GET /chat/sessions/{id}/fork-tree`（族根 + 各成员的来源 turn /
 * 创建时间 / 创建时的恢复结果快照 / 深度与父子关系）。恢复结果是 fork
 * meta 落账时刻的快照披露（服务端单一事实源），面板绝不重算 revalidate。
 *
 * 跳转面：点击节点走宿主注入的 `onOpenSession`（面板不自己发明导航 ——
 * 会话切换的所有权/地图状态恢复都在宿主链路上）；未注入时节点降级为
 * 不可点击的纯展示。
 *
 * 刷新面：sessionId 变化时重拉（先清空 —— 陈旧会话的族树绝不涂到新
 * 会话的面板上）；ContinuationPanel 分叉成功后广播 `webgis:fork-tree-
 * changed`，本面板监听重拉（同会话分叉后族树即时出现新节点）。
 *
 * 诚实约定（与后端口径一致）：非分叉族（仅族根单节点）/ 拉取失败 →
 * 整卡隐藏；truncated 截断如实披露；技术 id 只进 title 诊断属性。
 */

export interface ForkTreeMember {
  session_id?: string;
  parent_session_id?: string;
  forked_from_turn?: string;
  created_at?: number | null;
  restore?: string;
  checkpoint_found?: boolean;
  depth?: number;
}

export interface ForkTreeView {
  family_root?: string;
  members?: ForkTreeMember[];
  truncated?: boolean;
}

/** ADR-0347 WP5：fork-merge 端点的单来源报告形状（面板摘要消费子集）。 */
export interface ForkMergeSourceReport {
  source_session_id?: string;
  idempotent?: boolean;
  decisions_merged?: number;
  usage_turns_merged?: number;
  artifacts_merged?: number;
  checkpoint_revalidate?: {
    status?: string;
    checkpoint_merged?: boolean;
  };
}

export interface ForkMergeResponse {
  merged?: boolean;
  session_id?: string;
  sources?: ForkMergeSourceReport[];
  totals?: {
    decisions?: number;
    usage_turns?: number;
    artifacts?: number;
  };
}

/** ContinuationPanel 分叉成功后的广播事件名（面板间无 props 依赖的刷新缝）。 */
export const FORK_TREE_CHANGED_EVENT = 'webgis:fork-tree-changed';

function fetchForkTree(
  sessionId: string,
  ownerToken: string | null | undefined,
): Promise<ForkTreeView | null> {
  return apiFetch<ForkTreeView>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/fork-tree`,
    { ownerToken },
  );
}

function mergeForkIntoSession(
  sessionId: string,
  sourceSessionId: string,
  ownerToken: string | null | undefined,
): Promise<ForkMergeResponse | null> {
  return apiFetch<ForkMergeResponse>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/fork-merge`,
    {
      method: 'POST',
      body: { source_session_ids: [sourceSessionId] },
      ownerToken,
    },
  );
}

interface Props {
  sessionId?: string | null;
  /** SEC-08：匿名会话经 X-Session-Token 回传所有权 token。 */
  ownerToken?: string | null;
  /** 点击节点跳转到对应会话（宿主注入；缺省时节点不可点击）。 */
  onOpenSession?: (sessionId: string) => void;
}

export function ForkTreePanel({ sessionId, ownerToken, onOpenSession }: Props) {
  const t = useT();
  const [view, setView] = useState<ForkTreeView | null>(null);
  // ADR-0347 WP6：合并动作状态（仅当前会话 = 族根时呈现 —— 合并方向是
  // 分叉 → 主会话，方向由数据面决定，面板不发明反向语义）。
  const [mergingSid, setMergingSid] = useState<string | null>(null);
  const [mergeSummary, setMergeSummary] = useState<{
    source: string;
    idempotent: boolean;
    decisions: number;
    turns: number;
    artifacts: number;
    checkpointStatus: string;
  } | null>(null);
  const [mergeError, setMergeError] = useState<string | null>(null);

  const load = useCallback(
    (sid: string) => {
      let cancelled = false;
      fetchForkTree(sid, ownerToken)
        .then((data) => {
          if (!cancelled) setView(data);
        })
        .catch(() => {
          if (!cancelled) setView(null); // 降级：隐藏而非报错
        });
      return () => {
        cancelled = true;
      };
    },
    [ownerToken],
  );

  useEffect(() => {
    if (!sessionId) {
      setView(null);
      return;
    }
    // 会话切换先清空：陈旧会话的族树绝不涂到新会话的面板上。
    setView(null);
    return load(sessionId);
  }, [sessionId, load]);

  useEffect(() => {
    if (!sessionId) return;
    const onForkCreated = () => {
      load(sessionId);
    };
    window.addEventListener(FORK_TREE_CHANGED_EVENT, onForkCreated);
    return () => {
      window.removeEventListener(FORK_TREE_CHANGED_EVENT, onForkCreated);
    };
  }, [sessionId, load]);

  const members = view?.members ?? [];
  // 诚实缺席：仅族根单节点的会话不是分叉族 —— 整卡隐藏。
  if (!sessionId || !view || members.length <= 1) return null;

  const rootId = view.family_root ?? '';
  const isCurrentRoot = sessionId === rootId;

  const mergeFork = async (sid: string) => {
    if (!sessionId || mergingSid) return;
    setMergingSid(sid);
    setMergeError(null);
    setMergeSummary(null);
    try {
      const data = await mergeForkIntoSession(sessionId, sid, ownerToken);
      const report = data?.sources?.[0];
      if (report && report.source_session_id === sid) {
        setMergeSummary({
          source: sid,
          idempotent: report.idempotent ?? false,
          decisions: report.decisions_merged ?? 0,
          turns: report.usage_turns_merged ?? 0,
          artifacts: report.artifacts_merged ?? 0,
          checkpointStatus: report.checkpoint_revalidate?.status ?? 'absent',
        });
      } else {
        setMergeError('empty_report');
      }
    } catch (err) {
      // typed 拒绝（404/422）与网络失败都如实成一行 —— 不阻断族树。
      const code =
        typeof err === 'object' && err !== null && 'code' in err
          ? String((err as { code: unknown }).code)
          : err instanceof Error
            ? err.message
            : 'unknown';
      setMergeError(code.slice(0, 48));
    } finally {
      setMergingSid(null);
    }
  };

  return (
    <div
      data-testid="fork-tree-panel"
      title={rootId}
      className="mx-panel mt-2 rounded-md border border-edge-subtle bg-surface-raised px-2.5 py-1.5"
    >
      <div className="flex items-center gap-1.5">
        <GitFork className="h-3 w-3 shrink-0 text-ink-muted" aria-hidden />
        <span
          className="text-meta text-ink-muted"
          aria-label={t('chat.forkTree.forkAria')}
        >
          {t('chat.forkTree.title', { n: members.length })}
        </span>
        {view.truncated && (
          <span className="ml-auto text-meta text-ink-muted" role="status">
            {t('chat.forkTree.truncated')}
          </span>
        )}
      </div>
      <ul
        id="fork-tree-members"
        className="mt-1 list-none space-y-0.5"
        aria-label={t('chat.forkTree.forkAria')}
      >
        {members.map((m) => {
          const sid = m.session_id ?? '';
          const isRoot = sid === rootId;
          const restoreKey =
            m.restore === 'resumed'
              ? 'chat.forkTree.restoreResumed'
              : m.restore === 'requires_replan'
                ? 'chat.forkTree.restoreRequiresReplan'
                : m.restore === 'blocked'
                  ? 'chat.forkTree.restoreBlocked'
                  : 'chat.forkTree.restoreAbsent';
          const label = isRoot
            ? t('chat.forkTree.rootLabel')
            : t('chat.forkTree.nodeAria', {
                turn: m.forked_from_turn ?? '',
                restore: t(restoreKey),
              });
          return (
            <li
              key={sid || `depth-${m.depth}`}
              style={{ paddingLeft: `${(m.depth ?? 0) * 12}px` }}
            >
              <button
                type="button"
                className="flex w-full items-center gap-1 text-left text-meta text-ink-muted underline-offset-2 hover:underline disabled:cursor-default disabled:no-underline disabled:opacity-80"
                disabled={!onOpenSession || !sid || isRoot}
                onClick={() => {
                  if (onOpenSession && sid && !isRoot) onOpenSession(sid);
                }}
                aria-label={label}
                data-testid={`fork-tree-node-${sid}`}
                data-fork-depth={m.depth ?? 0}
                data-fork-restore={m.restore ?? ''}
              >
                <span aria-hidden>{isRoot ? '◆' : '└'}</span>
                <span className="min-w-0 truncate">
                  {isRoot
                    ? t('chat.forkTree.rootLabel')
                    : `${m.forked_from_turn ?? ''}`}
                </span>
                {!isRoot && (
                  <span className="ml-auto shrink-0">{t(restoreKey)}</span>
                )}
              </button>
              {/* ADR-0347 WP6：合并回主会话（仅当前会话 = 族根时分叉节点呈现；
                  真实 button，键盘可达；幂等由端点保证，重复点击只读摘要）。 */}
              {!isRoot && isCurrentRoot && sid && (
                <button
                  type="button"
                  className="ml-2 shrink-0 text-meta text-ink-muted underline-offset-2 hover:underline disabled:opacity-50"
                  disabled={mergingSid === sid || mergingSid !== null}
                  onClick={() => {
                    void mergeFork(sid);
                  }}
                  aria-label={t('chat.forkTree.mergeActionAria', {
                    turn: m.forked_from_turn ?? '',
                  })}
                  data-testid={`fork-tree-merge-${sid}`}
                >
                  {mergingSid === sid
                    ? t('chat.forkTree.mergeBusy')
                    : t('chat.forkTree.mergeAction')}
                </button>
              )}
            </li>
          );
        })}
      </ul>
      {(mergeSummary || mergeError) && (
        <div
          className="mt-1 space-y-0.5"
          role="status"
          data-testid="fork-tree-merge-summary"
        >
          {mergeSummary && (
            <p className="text-meta text-ink-muted">
              {mergeSummary.idempotent
                ? t('chat.forkTree.mergeIdempotent')
                : t('chat.forkTree.mergeDone', {
                    decisions: mergeSummary.decisions,
                    turns: mergeSummary.turns,
                    artifacts: mergeSummary.artifacts,
                  })}{' '}
              {t('chat.forkTree.mergeCheckpointNote', {
                status: mergeSummary.checkpointStatus,
              })}
            </p>
          )}
          {mergeError && (
            <p className="text-meta text-ink-muted">
              {t('chat.forkTree.mergeFail', { code: mergeError })}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
