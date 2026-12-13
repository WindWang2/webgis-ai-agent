'use client';

/**
 * 年鉴与本地制图工作台容器（ADR-0340 WP7）：指标目录 → 批量查询 →
 * 批量出图（模板 / QA / 审批 / 发布 / 回滚）。
 *
 * 选中指标在目录与查询 / 出图三处共享（单一选中态）；各子面板可独立
 * 使用（props 注入 indicator 便于测试与复用）。
 */
import { useState } from 'react';
import { useT } from '@/lib/i18n/useT';
import type { YearbookIndicator } from '@/lib/api/yearbook';
import { YearbookIndicatorCatalog } from './yearbook-indicator-catalog';
import { YearbookQueryTable } from './yearbook-query-table';
import { YearbookBatchPanel } from './yearbook-batch-panel';

export function YearbookWorkbench() {
  const t = useT('yearbook');
  const [indicator, setIndicator] = useState<string | null>(null);

  function handleSelect(ind: YearbookIndicator) {
    setIndicator(ind.name);
  }

  return (
    <div className="space-y-3 text-body" data-testid="yearbook-workbench">
      <section aria-label={t('catalog.title')} className="space-y-2">
        <p className="text-micro font-semibold text-ink">{t('catalog.title')}</p>
        <YearbookIndicatorCatalog selected={indicator} onSelect={handleSelect} />
      </section>
      <section aria-label={t('query.title')} className="space-y-2 border-t border-edge-subtle pt-2">
        <p className="text-micro font-semibold text-ink">{t('query.title')}</p>
        <YearbookQueryTable indicator={indicator} />
      </section>
      <section aria-label={t('form.title')} className="space-y-2 border-t border-edge-subtle pt-2">
        <p className="text-micro font-semibold text-ink">{t('form.title')}</p>
        <YearbookBatchPanel indicator={indicator} />
      </section>
    </div>
  );
}
