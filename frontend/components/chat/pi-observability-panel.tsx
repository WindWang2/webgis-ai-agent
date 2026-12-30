'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch } from '@/lib/api/transport';
import { useT } from '@/lib/i18n/useT';

/**
 * ADR-0339 WP1 —— Pi 运行时可观测面板（「看得见、测得准、省得下」）。
 *
 * 数据面：`GET /chat/sessions/{id}/pi-observability`（只读聚合，端点全部
 * 块为既有权威的有界投影）：provider 健康表、strict 回落计数、provider
 * 故障切换披露（ADR-0339 WP2：provider_switched 事件同源投影）、用量与
 * prompt cache 命中率（ADR-0339 WP3 加性视图）、续作检查点状态。
 *
 * 呈现约定（与后端口径一致）：
 * - 原生 SVG 条形与状态徽标（无图标库依赖），条形/徽标均带 aria 语义；
 * - 键盘可达：折叠开关是真实 <button>（aria-expanded/aria-controls），
 *   刷新按钮真实 <button>（aria-label）；
 * - 诚实缺席：拉取失败 / 无 sessionId → 整卡隐藏；cache 分母 0（unknown）、
 *   检查点缺席、块不可用 → 明示 unknown/unavailable，不编造数字。
 */

export interface ProviderHealthEntry {
  available?: boolean;
  cooldown_remaining_s?: number;
  consecutive_failures?: number;
  last_failure_kind?: string | null;
  rate_limited_recently?: boolean;
  capability_mismatch?: boolean;
  total_success?: number;
  total_failure?: number;
}

export interface ProviderSwitchEvent {
  seq?: number;
  role?: string;
  from_model?: string;
  to_model?: string;
  direction?: string;
  trigger?: string;
}

export interface PiObservabilityView {
  session_id?: string;
  provider_health?: Record<string, ProviderHealthEntry>;
  strict_fallback?: {
    available?: boolean;
    fallbacks_observed?: number;
    reason?: string;
  };
  provider_switch?: {
    available?: boolean;
    session_count?: number;
    total?: number;
    session_events?: ProviderSwitchEvent[];
    reason?: string;
    /** ADR-0342 WP1：归属三桶 + 归属率（分母不含设计性不归属）。 */
    attributed?: number;
    unattributed?: number;
    unattributed_by_design?: number;
    attributed_ratio?: number | null;
  };
  usage_summary?: {
    available?: boolean;
    totals?: Record<string, number>;
    cost_total_micro_usd?: number | null;
    cost_source?: string;
    turns_recorded?: number;
    reason?: string;
  };
  cache_hit_rate?: {
    rate?: number | null;
    state?: string;
    cache_read?: number;
    input?: number;
  };
  continuation_checkpoint?: {
    available?: boolean;
    status?: string;
    reason_code?: string;
  };
  /** ADR-0347 WP3：工具面预算（canonical 单域代表查询的代码树治理面）。 */
  tool_budget?: {
    available?: boolean;
    reason?: string;
    canonical_query?: string;
    tier2?: {
      budget_chars?: number;
      used_chars?: number;
      headroom_chars?: number;
      packed_count?: number;
      evicted_count?: number;
    };
    tier2_evicted?: string[];
    dynamic?: {
      budget_chars?: number;
      used_chars?: number;
      headroom_chars?: number;
      active_count?: number;
      dropped_count?: number;
    };
    dynamic_dropped?: string[];
  };
  /** ADR-0366（组 C）：决策辅助触发观测。 */
  decision_assist?: {
    available?: boolean;
    reason?: string;
    totals?: {
      total?: number;
      applied?: number;
      by_status?: Record<string, number>;
      by_reason?: Record<string, number>;
      latency_p50_ms?: number | null;
      latency_p95_ms?: number | null;
    };
    session_observations?: number;
    session_tokens_total?: number;
  };
  /** ADR-0366（组 C）：直呼面观测（vendor directCallError 应答不经宿主遥测）。 */
  direct_call_surface?: {
    available?: boolean;
    reason?: string;
    counters?: Record<string, number>;
  };
  /** ADR-0366（组 B）：catalog 中毒自愈观测。 */
  catalog_selfheal?: {
    available?: boolean;
    reason?: string;
    counters?: Record<string, number>;
    session_audit_events?: Array<{
      kind?: string;
      turn_id?: string;
      detail?: Record<string, unknown>;
    }>;
  };
}

interface Props {
  sessionId?: string | null;
  /** SEC-08：匿名会话经 X-Session-Token 回传所有权 token。 */
  ownerToken?: string | null;
}

function fetchPiObservability(
  sessionId: string,
  ownerToken: string | null | undefined,
): Promise<PiObservabilityView | null> {
  return apiFetch<PiObservabilityView>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/pi-observability`,
    { ownerToken },
  ).then((data) => data ?? null);
}

/** 状态徽标：原生 SVG 圆点（ok=绿 / 降级=琥珀 / 不可用=灰）。 */
function StatusDot({ tone, label }: { tone: 'ok' | 'warn' | 'muted'; label: string }) {
  const fill = tone === 'ok' ? 'fill-emerald-500' : tone === 'warn' ? 'fill-amber-500' : 'fill-zinc-400';
  return (
    <svg
      viewBox="0 0 8 8"
      className={`h-2 w-2 shrink-0 ${fill}`}
      role="img"
      aria-label={label}
    >
      <circle cx="4" cy="4" r="4" />
    </svg>
  );
}

/** 命中率条形：原生 SVG（0-100 viewBox），unknown 态不画填充条。
 * 宽度按 100 钳制（review P2-4：越界分母口径下防御视觉溢出，数值仍如实）。 */
function CacheBar({ rate, label }: { rate: number | null; label: string }) {
  const pct =
    rate !== null && rate !== undefined
      ? Math.max(0, Math.min(100, Math.round(rate * 100)))
      : null;
  return (
    <svg
      viewBox="0 0 100 8"
      preserveAspectRatio="none"
      className="h-2 w-full rounded-sm bg-edge-subtle"
      role="img"
      aria-label={label}
      data-testid="pi-observability-cache-bar"
    >
      {pct !== null && (
        <rect x="0" y="0" width={pct} height="8" className="fill-sky-500" />
      )}
    </svg>
  );
}

/** ADR-0347 WP3：预算占用条形（原生 SVG，占用百分比 = used/budget；
 * 保留带语义下 headroom ≥1KB，条形只呈现占用比例，数值如实）。 */
function BudgetBar({
  used,
  budget,
  label,
  testid,
}: {
  used: number;
  budget: number;
  label: string;
  testid: string;
}) {
  const pct =
    budget > 0 ? Math.max(0, Math.min(100, Math.round((used / budget) * 100))) : 0;
  return (
    <svg
      viewBox="0 0 100 8"
      preserveAspectRatio="none"
      className="h-2 w-full rounded-sm bg-edge-subtle"
      role="img"
      aria-label={label}
      data-testid={testid}
    >
      <rect x="0" y="0" width={pct} height="8" className="fill-emerald-500" />
    </svg>
  );
}

export function PiObservabilityPanel({ sessionId, ownerToken }: Props) {
  const t = useT();
  const [view, setView] = useState<PiObservabilityView | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  /**
   * F367（F03#3）：加载代次 + 当前会话引用。手动刷新的回包此前只与「发起时
   * 的 target」比较，用户刷新 A 后切到 B，A 的迟到回包仍能通过并涂到 B 的
   * 面板上；初始请求的 cancelled 只保护 effect 自己发的那一次。
   */
  const loadGenRef = useRef(0);
  const sessionRef = useRef(sessionId);
  sessionRef.current = sessionId;

  const load = useCallback(
    async (target: string) => {
      const gen = ++loadGenRef.current;
      setRefreshing(true);
      try {
        const data = await fetchPiObservability(target, ownerToken);
        // 期间切换了会话，或有更新的加载 → 丢弃。
        if (gen !== loadGenRef.current || sessionRef.current !== target) return;
        if (data && data.session_id === target) setView(data);
      } catch {
        // 降级：保留既有视图，不弹错误阻断聊天面。
      } finally {
        if (gen === loadGenRef.current) setRefreshing(false);
      }
    },
    [ownerToken],
  );

  useEffect(() => {
    if (!sessionId) {
      setView(null);
      // F367（F03#3）：在飞的手动刷新作废，刷新态复位。
      loadGenRef.current += 1;
      setRefreshing(false);
      return;
    }
    let cancelled = false;
    // 会话切换先清空：陈旧会话的运行态绝不涂到新会话的面板上。
    setView(null);
    setExpanded(false);
    // F367（F03#3）：新会话 = 新代次；旧会话在飞的手动刷新随之作废。
    const gen = ++loadGenRef.current;
    setRefreshing(false);
    fetchPiObservability(sessionId, ownerToken)
      .then((data) => {
        if (!cancelled && gen === loadGenRef.current && data && data.session_id === sessionId) setView(data);
      })
      .catch(() => {
        if (!cancelled) setView(null); // 降级：隐藏而非报错
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId, ownerToken]);

  // 诚实缺席：无会话 / 拉取失败 / 响应无会话标识 → 整卡隐藏。
  // F367（F03#3）：视图必须属于当前会话（会话切换后的首个渲染帧也不能露出旧会话数据）。
  if (!sessionId || !view || !view.session_id || view.session_id !== sessionId) return null;

  const cache = view.cache_hit_rate ?? {};
  const cacheKnown = cache.state === 'measured' && typeof cache.rate === 'number';
  const cachePct = cacheKnown ? Math.round((cache.rate as number) * 100) : null;
  const switches = view.provider_switch ?? {};
  const strict = view.strict_fallback ?? {};
  const checkpoint = view.continuation_checkpoint ?? {};
  const healthEntries = Object.entries(view.provider_health ?? {});
  const cooling = healthEntries.filter(
    ([, h]) => (h.cooldown_remaining_s ?? 0) > 0,
  ).length;
  const mismatched = healthEntries.filter(([, h]) => h.capability_mismatch).length;
  const budget = view.tool_budget ?? {};
  const budgetReady =
    budget.available === true &&
    typeof budget.tier2?.budget_chars === 'number' &&
    typeof budget.dynamic?.budget_chars === 'number';
  // ADR-0366：决策辅助触发 / 直呼面 / catalog 自愈（缺省键 → 不可用态）。
  const decisionAssist = view.decision_assist ?? {};
  const directCall = view.direct_call_surface ?? {};
  const selfheal = view.catalog_selfheal ?? {};
  const tier2 = budget.tier2 ?? {};
  const dyn = budget.dynamic ?? {};

  const title = t('chat.piObservability.title', {
    cache: cacheKnown ? `${cachePct}%` : t('chat.piObservability.unknown'),
    switches: String(switches.session_count ?? 0),
  });

  return (
    <div
      data-testid="pi-observability-panel"
      className="mx-panel mt-2 rounded-md border border-edge-subtle bg-surface-raised px-2.5 py-1.5"
    >
      <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
        <StatusDot
          tone={cooling > 0 || mismatched > 0 ? 'warn' : 'ok'}
          label={t('chat.piObservability.healthAria', {
            cooling: cooling + mismatched,
          })}
        />
        <button
          type="button"
          className="flex items-center gap-1 text-meta text-ink-muted underline-offset-2 hover:underline"
          aria-expanded={expanded}
          aria-controls="pi-observability-detail"
          onClick={() => setExpanded((v) => !v)}
          data-testid="pi-observability-toggle"
        >
          {title}
        </button>
        <span className="text-meta text-ink-muted" role="status">
          {t('chat.piObservability.strictFallback', {
            n: strict.fallbacks_observed ?? 0,
          })}
        </span>
        <button
          type="button"
          className="ml-auto flex items-center gap-1 text-meta text-ink-muted underline-offset-2 hover:underline disabled:opacity-50"
          onClick={() => load(sessionId)}
          disabled={refreshing}
          aria-label={t('chat.piObservability.refreshAria')}
          data-testid="pi-observability-refresh"
        >
          <svg
            viewBox="0 0 12 12"
            className={`h-3 w-3 ${refreshing ? 'animate-spin' : ''}`}
            aria-hidden
          >
            <path
              d="M10 6a4 4 0 1 1-1.2-2.8M10 1v2.5H7.5"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.4"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          {refreshing
            ? t('chat.piObservability.refreshing')
            : t('chat.piObservability.refresh')}
        </button>
      </div>

      {expanded && (
        <div
          id="pi-observability-detail"
          className="mt-1.5 space-y-1"
          aria-label={t('chat.piObservability.detailAria')}
          data-testid="pi-observability-detail"
        >
          <div>
            <p className="text-meta text-ink-muted">
              {cacheKnown
                ? t('chat.piObservability.cacheLabel', {
                    percent: cachePct ?? 0,
                    read: cache.cache_read ?? 0,
                    denom: (cache.input ?? 0) + (cache.cache_read ?? 0),
                  })
                : t('chat.piObservability.cacheLabelUnknown')}
            </p>
            <CacheBar
              rate={cacheKnown ? (cache.rate as number) : null}
              label={
                cacheKnown
                  ? t('chat.piObservability.cacheLabel', {
                      percent: cachePct ?? 0,
                      read: cache.cache_read ?? 0,
                      denom: (cache.input ?? 0) + (cache.cache_read ?? 0),
                    })
                  : t('chat.piObservability.cacheLabelUnknown')
              }
            />
          </div>
          <p className="text-meta text-ink-muted" role="status">
            {t('chat.piObservability.providerSwitch', {
              n: switches.session_count ?? 0,
              total: switches.total ?? 0,
            })}
          </p>
          {typeof switches.attributed_ratio === 'number' && (
            <p className="text-meta text-ink-muted" role="status">
              {t('chat.piObservability.providerSwitchAttribution', {
                percent: Math.round((switches.attributed_ratio as number) * 100),
                attributed: switches.attributed ?? 0,
                unattributed: switches.unattributed ?? 0,
              })}
            </p>
          )}
          {switches.available !== false &&
            typeof switches.attributed_ratio !== 'number' && (
            <p className="text-meta text-ink-muted" role="status">
              {t('chat.piObservability.providerSwitchAttributionUnknown')}
            </p>
          )}
          {healthEntries.length > 0 && (
            <ul
              className="list-none space-y-0.5"
              aria-label={t('chat.piObservability.healthListAria')}
            >
              {healthEntries.slice(0, 4).map(([key, h]) => {
                const isCooling = (h.cooldown_remaining_s ?? 0) > 0;
                const tone = h.capability_mismatch || isCooling ? 'warn' : h.available === false ? 'muted' : 'ok';
                const stateText = h.capability_mismatch
                  ? t('chat.piObservability.providerMismatch')
                  : isCooling
                    ? t('chat.piObservability.providerCooldown', {
                        seconds: h.cooldown_remaining_s ?? 0,
                      })
                    : t('chat.piObservability.providerOk');
                return (
                  <li
                    key={key}
                    className="flex items-center gap-1 text-meta text-ink-muted"
                  >
                    <StatusDot tone={tone} label={stateText} />
                    <span>
                      {key} — {stateText}
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
          <p className="text-meta text-ink-muted">
            {checkpoint.status === 'ok'
              ? t('chat.piObservability.checkpointOk')
              : checkpoint.status === 'absent'
                ? t('chat.piObservability.checkpointAbsent')
                : t('chat.piObservability.checkpointBlocked', {
                    reason: checkpoint.reason_code ?? checkpoint.status ?? 'unknown',
                  })}
          </p>
          {view.usage_summary?.available && (
            <p className="text-meta text-ink-muted">
              {t('chat.piObservability.turns', {
                n: view.usage_summary.turns_recorded ?? 0,
              })}
            </p>
          )}
          {budgetReady && (
            <div
              className="space-y-1"
              data-testid="pi-observability-budget"
              aria-label={t('chat.piObservability.budgetAria')}
            >
              <p className="text-meta text-ink-muted">
                {t('chat.piObservability.budgetTier2', {
                  used: tier2.used_chars ?? 0,
                  budget: tier2.budget_chars ?? 0,
                  headroom: tier2.headroom_chars ?? 0,
                })}
              </p>
              <BudgetBar
                used={tier2.used_chars ?? 0}
                budget={tier2.budget_chars ?? 1}
                label={t('chat.piObservability.budgetTier2', {
                  used: tier2.used_chars ?? 0,
                  budget: tier2.budget_chars ?? 0,
                  headroom: tier2.headroom_chars ?? 0,
                })}
                testid="pi-observability-budget-tier2"
              />
              <p className="text-meta text-ink-muted">
                {t('chat.piObservability.budgetDynamic', {
                  used: dyn.used_chars ?? 0,
                  budget: dyn.budget_chars ?? 0,
                  headroom: dyn.headroom_chars ?? 0,
                })}
              </p>
              <BudgetBar
                used={dyn.used_chars ?? 0}
                budget={dyn.budget_chars ?? 1}
                label={t('chat.piObservability.budgetDynamic', {
                  used: dyn.used_chars ?? 0,
                  budget: dyn.budget_chars ?? 0,
                  headroom: dyn.headroom_chars ?? 0,
                })}
                testid="pi-observability-budget-dynamic"
              />
              {(budget.tier2_evicted?.length ?? 0) > 0 && (
                <p className="text-meta text-ink-muted" role="status">
                  {t('chat.piObservability.budgetEvicted', {
                    n: tier2.evicted_count ?? 0,
                    names: (budget.tier2_evicted ?? []).slice(0, 4).join(', '),
                  })}
                </p>
              )}
              {(budget.dynamic_dropped?.length ?? 0) > 0 && (
                <p className="text-meta text-ink-muted" role="status">
                  {t('chat.piObservability.budgetDropped', {
                    n: dyn.dropped_count ?? 0,
                    names: (budget.dynamic_dropped ?? []).slice(0, 4).join(', '),
                  })}
                </p>
              )}
            </div>
          )}
          {!budgetReady && budget.available === false && (
            <p className="text-meta text-ink-muted">
              {t('chat.piObservability.budgetUnavailable')}
            </p>
          )}

          {/* ADR-0366：决策辅助触发 / 直呼面 / catalog 自愈（有事实才渲染） */}
          {(decisionAssist.available || directCall.available || selfheal.available) && (
            <div
              className="space-y-1 border-t border-line pt-1.5"
              data-testid="pi-observability-runtime"
              aria-label={t('chat.piObservability.runtimeAria')}
            >
              {decisionAssist.available && (
                <p className="text-meta text-ink-muted" role="status">
                  {t('chat.piObservability.decisionAssist', {
                    total: decisionAssist.totals?.total ?? 0,
                    applied: decisionAssist.totals?.applied ?? 0,
                    session: decisionAssist.session_observations ?? 0,
                    p95: decisionAssist.totals?.latency_p95_ms ?? '—',
                  })}
                  {(Object.entries(decisionAssist.totals?.by_reason ?? {}).length ?? 0) > 0 && (
                    <>
                      {' '}
                      {t('chat.piObservability.decisionReasons', {
                        reasons: Object.entries(decisionAssist.totals?.by_reason ?? {})
                          .sort((a, b) => b[1] - a[1])
                          .slice(0, 3)
                          .map(([k, v]) => `${k}×${v}`)
                          .join(', '),
                      })}
                    </>
                  )}
                </p>
              )}
              {directCall.available && (
                <p className="text-meta text-ink-muted" role="status">
                  {t('chat.piObservability.directCallSurface', {
                    proxied: directCall.counters?.proxy_wrapped ?? 0,
                    direct: directCall.counters?.direct_surface ?? 0,
                    rejected: directCall.counters?.invalid_tool_name ?? 0,
                  })}
                </p>
              )}
              {selfheal.available && (
                <p className="text-meta text-ink-muted" role="status">
                  {t('chat.piObservability.catalogSelfheal', {
                    triggered: selfheal.counters?.catalog_heal_triggered ?? 0,
                    respawned: selfheal.counters?.catalog_heal_respawned ?? 0,
                    failed: selfheal.counters?.catalog_heal_failed ?? 0,
                    cooldown: selfheal.counters?.catalog_heal_cooldown_skipped ?? 0,
                  })}
                </p>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
