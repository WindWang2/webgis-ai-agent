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
            </li>
          );
        })}
      </ul>
    </div>
  );
}
