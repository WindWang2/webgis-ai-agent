'use client';

import { Download, Eye, Info, Table2 } from 'lucide-react';
import type { CatalogItem } from '@/lib/api/data-fabric';
import { StatusBadge } from '@/components/shared/status-badge';
import { useT } from '@/lib/i18n/useT';
import { TileMetadataDisclosure } from './tile-metadata-disclosure';

export interface CatalogItemCardProps {
  item: CatalogItem;
  /** 该条目标识正在实例化（按钮转 loading 文案并禁用） */
  materializing: boolean;
  onShowDescriptor: (itemId: string) => void;
  onPreview: (itemId: string) => void;
  onMaterialize: (item: CatalogItem) => void;
  /** V2 数据工作台：打开数据集检视器（契约 + 查询构建器）。 */
  onInspect: (item: CatalogItem) => void;
}

/**
 * 空间目录单条卡片：标题/描述 + 几何类型徽标 + 可用性徽标（V2：sync 后
 * 数据集消失 → availability='unavailable'，元数据保留）+ 契约/预览/数据集/
 * 加载至地图操作。瓦片数据集（feature_type='tile'，如 PMTiles）附元数据
 * 披露区（范围/缩放级/图层与字段数/归属说明，ADR-0352 WP4）。
 */
export function CatalogItemCard({
  item,
  materializing,
  onShowDescriptor,
  onPreview,
  onMaterialize,
  onInspect,
}: CatalogItemCardProps) {
const t = useT();
  // 列表 summary 载荷未携带 availability 时视为可用（向后兼容）。
  const unavailable = (item.availability ?? 'available') === 'unavailable';
  const isTileDataset = item.feature_type === 'tile' || item.geometry_type === 'TilePyramid';
  return (
    /* 与 layers-tab 行同款交互配方：hover 底色 + 左侧 accent 指示条位
       （border-l-2 border-l-transparent）；垂直内边距收一步更密。 */
    <div className="rounded-md border border-l-2 border-edge-subtle border-l-transparent bg-surface-overlay px-panel py-2 transition-colors hover:bg-surface-hover">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <h4 className="truncate text-body font-semibold text-ink">
            {item.title || item.name}
          </h4>
          <p className="mt-0.5 line-clamp-1 text-caption text-ink-muted">
            {item.description || item.name}
          </p>
          {isTileDataset && <TileMetadataDisclosure item={item} />}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {unavailable && <StatusBadge status="stale" label={t('sidebar.ds.filterRetired')} />}
          <span className="rounded-sm bg-surface-sunken px-1.5 py-0.5 font-mono text-micro text-ink-secondary">
            {item.geometry_type || 'Vector'}
          </span>
        </div>
      </div>

      {/* 操作行：按钮文案不换行（旧版在 280–330px 下「数据集」「加载至地图」
          被折成两行竖排）；空间不足时整行 wrap，主操作保持右对齐。 */}
      <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-edge-subtle pt-2 text-caption [&>button]:whitespace-nowrap">
        <button
          type="button"
          onClick={() => onInspect(item)}
          className="flex items-center gap-1 rounded-sm bg-surface-sunken px-2 py-1 text-ink-secondary transition-colors hover:bg-surface-hover"
        >
          <Table2 size={12} aria-hidden />
          <span>{t('sidebar.ds.dataset')}</span>
        </button>
        <button
          type="button"
          onClick={() => onShowDescriptor(item.id)}
          className="flex items-center gap-1 rounded-sm bg-surface-sunken px-2 py-1 text-ink-secondary transition-colors hover:bg-surface-hover"
        >
          <Info size={12} aria-hidden />
          <span>{t('sidebar.ds.contract')}</span>
        </button>
        <button
          type="button"
          onClick={() => onPreview(item.id)}
          className="flex items-center gap-1 rounded-sm bg-surface-sunken px-2 py-1 text-ink-secondary transition-colors hover:bg-surface-hover"
        >
          <Eye size={12} aria-hidden />
          <span>{t('sidebar.ds.preview')}</span>
        </button>
        <button
          type="button"
          onClick={() => onMaterialize(item)}
          disabled={materializing}
          className="ml-auto flex items-center gap-1 rounded-sm bg-status-accent px-2.5 py-1 font-medium text-ink-on-accent transition-opacity hover:opacity-85 disabled:opacity-50"
        >
          <Download size={12} aria-hidden />
          <span>{materializing ? t('sidebar.inspector.materializing') : t('sidebar.ds.loadToMap')}</span>
        </button>
      </div>
    </div>
  );
}
