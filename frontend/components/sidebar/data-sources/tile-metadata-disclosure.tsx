'use client';

import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import type { CatalogItem, DatasetDescriptor } from '@/lib/api/data-fabric';
import { dataFabricApi } from '@/lib/api/data-fabric';
import { describeApiError } from '@/lib/api/transport';
import { useT } from '@/lib/i18n/useT';

/**
 * 瓦片数据集（PMTiles）元数据披露区（ADR-0352 WP4）。
 *
 * 目录列表 summary 载荷剥离 descriptor（重 JSON），瓦片元数据（范围/缩放级/
 * 图层与字段数/归属说明）按需懒加载一次并缓存于组件态；键盘可达（原生
 * button + aria-expanded/aria-controls）。部分元数据（解码不可用/段缺失）
 * 如实标注，绝不编造缺失字段。
 */

type TileMetadata = Record<string, unknown>;

function formatBbox(bbox: number[] | null | undefined): string | null {
  if (!bbox || bbox.length !== 4) return null;
  const [w, s, e, n] = bbox;
  const fmt = (v: number) => (Math.round(v * 1e4) / 1e4).toString();
  return `${fmt(w)}, ${fmt(s)}, ${fmt(e)}, ${fmt(n)}`;
}

function asString(v: unknown): string | null {
  return typeof v === 'string' && v.trim() ? v : null;
}

function layersOf(meta: TileMetadata): Array<{ id: string; fields: Record<string, string> }> {
  const raw = meta.vector_layers;
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (l): l is { id: string; fields: Record<string, string> } =>
      !!l && typeof l === 'object' && typeof (l as { id?: unknown }).id === 'string',
  );
}

export function TileMetadataDisclosure({ item }: { item: CatalogItem }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [descriptor, setDescriptor] = useState<DatasetDescriptor | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const toggle = async () => {
    const next = !open;
    setOpen(next);
    if (next && !descriptor && !error && !loading) {
      setLoading(true);
      try {
        setDescriptor(await dataFabricApi.getCatalogItemDescriptor(item.id));
      } catch (err) {
        setError(describeApiError(err, t('sidebar.ds.tileMetaLoadFailed')));
      } finally {
        setLoading(false);
      }
    }
  };

  const meta = (descriptor?.metadata ?? {}) as TileMetadata;
  const bbox = formatBbox(descriptor?.bbox ?? item.bbox ?? null);
  const minZoom = typeof meta.min_zoom === 'number' ? meta.min_zoom : null;
  const maxZoom = typeof meta.max_zoom === 'number' ? meta.max_zoom : null;
  const layers = layersOf(meta);
  const fieldCount = typeof meta.vector_field_count === 'number' ? meta.vector_field_count : null;
  const attribution = asString(meta.attribution);
  const status = asString(meta.metadata_status);
  const ready = status === 'full' && !!bbox;
  const panelId = `tile-meta-panel-${item.id}`;

  return (
    <div className="mt-1.5 border-t border-edge-subtle pt-1.5" data-testid="tile-meta-disclosure">
      <button
        type="button"
        onClick={() => void toggle()}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        data-testid="tile-meta-toggle"
        className="flex w-full items-center gap-1 rounded-sm py-0.5 text-left text-caption text-ink-secondary transition-colors hover:text-ink"
      >
        <ChevronDown
          size={12}
          aria-hidden
          className={`transition-transform ${open ? 'rotate-180' : ''}`}
        />
        <span>{t('sidebar.ds.tileMetaToggle')}</span>
      </button>
      {open && (
        <div id={panelId} className="mt-1 space-y-1 text-caption text-ink-muted" data-testid="tile-meta-panel">
          {loading && <p>{t('sidebar.ds.tileMetaLoading')}</p>}
          {error && <p className="text-status-error">{error}</p>}
          {!loading && !error && (
            <>
              <p data-testid="tile-meta-readiness">
                {ready ? t('sidebar.ds.tileMetaStatusFull') : t('sidebar.ds.tileMetaStatusPartial')}
              </p>
              {bbox && (
                <p data-testid="tile-meta-range">
                  {t('sidebar.ds.tileMetaRange')}: {bbox}
                </p>
              )}
              {minZoom !== null && maxZoom !== null && (
                <p data-testid="tile-meta-zoom">
                  {t('sidebar.ds.tileMetaZoom')}: {minZoom}–{maxZoom}
                </p>
              )}
              {layers.length > 0 && (
                <p data-testid="tile-meta-layers">
                  {t('sidebar.ds.tileMetaLayers')}: {layers.length}
                  {fieldCount !== null ? ` · ${t('sidebar.ds.tileMetaFields')}: ${fieldCount}` : ''}
                </p>
              )}
              {attribution && (
                <p data-testid="tile-meta-attribution">
                  {t('sidebar.ds.tileMetaAttribution')}: {attribution}
                </p>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}

export default TileMetadataDisclosure;
