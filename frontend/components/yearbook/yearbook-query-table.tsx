'use client';

/**
 * 年鉴批量查询结果表（ADR-0340 WP7）：region/year/指标 → 行表格 +
 * 原生 SVG 迷你条形图预览。
 *
 * 空过滤由服务端 typed 400 拒绝（面板如实透传错误码，不本地放行）。
 * 表格语义：th scope / caption；行数有界（服务端 limit 兜底）。
 */
import { useId, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  queryYearbook,
  type YearbookRow,
} from '@/lib/api/yearbook';
import { describeApiError } from '@/lib/api/transport';
import { YearbookMiniChart } from './yearbook-mini-chart';

function rowName(row: YearbookRow): string {
  return String(row.county ?? row.name ?? row.township ?? row.adcode ?? '');
}

function rowValue(row: YearbookRow, indicator: string): number | null {
  const indicators = (row.indicators ?? {}) as Record<string, unknown>;
  const direct = indicators[indicator];
  const numeric = Number(direct);
  if (Number.isFinite(numeric)) return numeric;
  // 大小写不敏感子串回退（与服务端 _pick_indicator_value 同口径）
  const needle = indicator.trim().toLowerCase();
  for (const [key, value] of Object.entries(indicators)) {
    if (needle && key.toLowerCase().includes(needle)) {
      const n = Number(value);
      if (Number.isFinite(n)) return n;
    }
  }
  return null;
}

export function YearbookQueryTable({
  indicator,
}: {
  indicator: string | null;
}) {
  const t = useT('yearbook');
  const regionId = useId();
  const yearId = useId();
  const [region, setRegion] = useState('');
  const [year, setYear] = useState('2020');
  const [rows, setRows] = useState<YearbookRow[] | null>(null);
  const [count, setCount] = useState(0);
  const [truncated, setTruncated] = useState(false);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  async function runQuery() {
    if (!indicator) {
      setError(t('query.no_indicator'));
      return;
    }
    setLoading(true);
    setError('');
    try {
      const yearNum = year.trim() ? Number(year.trim()) : null;
      const body = await queryYearbook({
        dataset: 'county_panel',
        region: region.trim(),
        year: yearNum != null && Number.isFinite(yearNum) ? yearNum : null,
        indicators: [indicator],
        limit: 200,
      });
      setRows(body.rows);
      setCount(body.count);
      setTruncated(body.truncated);
      if (body.count === 0) setError(t('query.empty'));
    } catch (err) {
      setError(describeApiError(err, t('error.generic')));
    } finally {
      setLoading(false);
    }
  }

  const points = (rows ?? [])
    .map((row) => ({ name: rowName(row), value: rowValue(row, indicator ?? '') }))
    .filter((p): p is { name: string; value: number } => p.value != null && p.name !== '');

  return (
    <div className="space-y-2" data-testid="yearbook-query">
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={regionId} className="text-body text-ink-muted shrink-0">
          {t('query.region_label')}
        </label>
        <input
          id={regionId}
          value={region}
          placeholder={t('query.region_placeholder')}
          onChange={(e) => setRegion(e.target.value)}
          data-testid="yearbook-query-region"
          className="w-36 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        />
        <label htmlFor={yearId} className="text-body text-ink-muted shrink-0">
          {t('query.year_label')}
        </label>
        <input
          id={yearId}
          type="number"
          value={year}
          onChange={(e) => setYear(e.target.value)}
          className="w-20 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        />
        <button
          type="button"
          onClick={() => void runQuery()}
          disabled={loading}
          data-testid="yearbook-query-run"
          className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-body text-ink hover:bg-surface-sunken focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)] disabled:opacity-50"
        >
          {loading ? t('query.running') : t('query.run')}
        </button>
        {count > 0 ? (
          <span className="text-caption text-ink-muted" data-testid="yearbook-query-count">
            {t('query.count', { count })}
            {truncated ? ` · ${t('query.truncated')}` : ''}
          </span>
        ) : null}
      </div>
      {error ? (
        <p className="text-caption text-amber-700" role="status">{error}</p>
      ) : null}
      {points.length > 0 && indicator ? (
        <YearbookMiniChart points={points} title={indicator} />
      ) : null}
      {rows && rows.length > 0 ? (
        <table className="w-full text-caption" data-testid="yearbook-query-table">
          <caption className="sr-only">{t('query.caption')}</caption>
          <thead>
            <tr className="text-left text-ink-muted">
              <th scope="col" className="py-1 pr-2">{t('query.columns.region')}</th>
              <th scope="col" className="py-1 pr-2">{t('query.columns.adcode')}</th>
              <th scope="col" className="py-1">{indicator ?? ''}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={`${rowName(row)}:${row.adcode ?? ''}:${i}`} className="border-t border-edge-subtle">
                <td className="py-1 pr-2 text-ink">{rowName(row)}</td>
                <td className="py-1 pr-2 text-ink-muted">{String(row.adcode ?? '')}</td>
                <td className="py-1 text-ink">
                  {indicator ? (rowValue(row, indicator) ?? '—') : ''}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
    </div>
  );
}
