'use client';

/**
 * 年鉴指标目录（ADR-0340 WP7）：搜索 / 双数据集分类 / 年份范围展示。
 *
 * 目录数据来自 GET /yearbook/indicators（乡镇卷 15 内置指标 + 县域面板
 * 动态词表）。选中指标回调给上层（查询与模板表单共享同一选中态）。
 * 键盘可达：搜索框 + 指标按钮原生可聚焦，无 hover-only 交互。
 */
import { useId, useEffect, useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import {
  getYearbookIndicators,
  type YearbookIndicator,
} from '@/lib/api/yearbook';
import { describeApiError } from '@/lib/api/transport';

/** 目录分组（dataset × 年份范围 × 指标集）。 */
interface DatasetGroup {
  dataset: 'township' | 'county_panel';
  label: string;
  years: number[];
  rows?: number | null;
  indicators: YearbookIndicator[];
}

export function YearbookIndicatorCatalog({
  selected,
  onSelect,
}: {
  selected: string | null;
  onSelect: (indicator: YearbookIndicator) => void;
}) {
  const t = useT('yearbook');
  const searchId = useId();
  const [q, setQ] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [datasets, setDatasets] = useState<DatasetGroup[]>([]);

  async function runSearch(query: string) {
    setLoading(true);
    setError('');
    try {
      const body = await getYearbookIndicators(query);
      if (body.available) {
        setDatasets(body.datasets);
        if (!body.datasets.some((d) => d.indicators.length > 0)) {
          setError(t('catalog.empty'));
        }
      } else {
        setDatasets([]);
        setError(body.correction_hint || body.error || t('error.generic'));
      }
    } catch (err) {
      setError(describeApiError(err, t('error.generic')));
    } finally {
      setLoading(false);
    }
  }

  // 挂载即加载全量目录（搜索框只做收窄；幂等 GET，StrictMode 双触发无害）。
  useEffect(() => {
    void runSearch('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="space-y-2" data-testid="yearbook-catalog">
      <div className="flex items-center gap-2">
        <label htmlFor={searchId} className="text-body text-ink-muted shrink-0">
          {t('catalog.search_label')}
        </label>
        <input
          id={searchId}
          type="search"
          value={q}
          placeholder={t('catalog.search_placeholder')}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              void runSearch(q);
            }
          }}
          className="min-w-0 flex-1 rounded-md border border-edge-subtle bg-surface-sunken px-2 py-1 text-body text-ink focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)]"
        />
        <button
          type="button"
          onClick={() => void runSearch(q)}
          disabled={loading}
          data-testid="yearbook-catalog-search"
          className="rounded-md border border-edge-subtle bg-surface-overlay px-2 py-1 text-body text-ink hover:bg-surface-sunken focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)] disabled:opacity-50"
        >
          {loading ? t('catalog.searching') : t('catalog.search')}
        </button>
      </div>
      {error ? (
        <p className="text-caption text-amber-700" role="status">{error}</p>
      ) : null}
      {datasets.map((ds) => (
        <div key={ds.dataset} className="space-y-1" data-testid={`yearbook-catalog-${ds.dataset}`}>
          <p className="text-caption text-ink-muted">
            {ds.dataset === 'township' ? t('catalog.dataset_township') : t('catalog.dataset_panel')}
            {Array.isArray(ds.years) && ds.years.length > 0
              ? ` · ${t('catalog.years')}: ${ds.years[0]}–${ds.years[ds.years.length - 1]}`
              : ''}
          </p>
          <div className="flex flex-wrap gap-1">
            {ds.indicators.map((ind) => (
              <button
                key={`${ds.dataset}:${ind.name}`}
                type="button"
                onClick={() => onSelect(ind)}
                aria-pressed={selected === ind.name}
                data-testid={`yearbook-indicator-${ds.dataset}`}
                className={`rounded border px-1.5 py-0.5 text-caption focus:outline-none focus:ring-1 focus:ring-[color:var(--agent-accent)] ${
                  selected === ind.name
                    ? 'border-[color:var(--agent-accent)] bg-surface-sunken text-ink'
                    : 'border-edge-subtle bg-surface-overlay text-ink-muted hover:bg-surface-sunken'
                }`}
              >
                {ind.name}
                {ind.unit ? ` (${ind.unit})` : ''}
              </button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
