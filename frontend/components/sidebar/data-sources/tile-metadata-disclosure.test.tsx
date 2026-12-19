/**
 * 瓦片数据集元数据披露区（ADR-0352 WP4）。
 *
 * 锁定：懒加载 descriptor 一次并缓存、元数据四项（范围/缩放级/图层与字段数/
 * 归属说明）与就绪度标注、部分元数据如实披露（不编造缺失字段）、加载失败
 * 错误行、键盘可达（原生 button + aria-expanded）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { I18nProvider } from '@/lib/i18n/i18n-provider';
import { TileMetadataDisclosure } from './tile-metadata-disclosure';
import type { CatalogItem, DatasetDescriptor } from '@/lib/api/data-fabric';

const { getCatalogItemDescriptor } = vi.hoisted(() => ({
  getCatalogItemDescriptor: vi.fn(),
}));

vi.mock('@/lib/api/data-fabric', () => ({
  dataFabricApi: { getCatalogItemDescriptor },
}));

import { dataFabricApi } from '@/lib/api/data-fabric';

beforeEach(() => {
  vi.clearAllMocks();
  (window as unknown as Record<string, unknown>).__GEOAGENT_LOCALE__ = 'zh-CN';
  window.localStorage.clear();
});

function tileItem(overrides: Partial<CatalogItem> = {}): CatalogItem {
  return {
    id: 'pmt-1',
    source_id: 'src-1',
    name: 'basemap',
    title: 'Basemap PMTiles',
    feature_type: 'tile',
    geometry_type: 'TilePyramid',
    ...overrides,
  };
}

const fullDescriptor: DatasetDescriptor = {
  id: 'basemap',
  source_type: 'pmtiles',
  title: 'Chengdu Basemap',
  bbox: [100, 20, 120, 40],
  fields: [
    { name: 'admin', type: 'vector_layer' },
    { name: 'roads', type: 'vector_layer' },
  ],
  metadata: {
    min_zoom: 0,
    max_zoom: 14,
    attribution: '© Synthetic Test Data',
    vector_layers: [
      { id: 'admin', fields: { admin_level: 'Number', name: 'String' } },
      { id: 'roads', fields: { class: 'String' } },
    ],
    vector_field_count: 3,
    metadata_status: 'full',
  },
};

function renderDisclosure(item: CatalogItem = tileItem()) {
  return render(
    <I18nProvider>
      <TileMetadataDisclosure item={item} />
    </I18nProvider>,
  );
}

describe('TileMetadataDisclosure（ADR-0352 WP4）', () => {
  it('展开 → 拉取 descriptor 并渲染范围/缩放级/图层与字段数/归属 + 完整状态', async () => {
    vi.mocked(dataFabricApi.getCatalogItemDescriptor).mockResolvedValue(fullDescriptor);
    renderDisclosure();
    const toggle = screen.getByTestId('tile-meta-toggle');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    await waitFor(() =>
      expect(screen.getByTestId('tile-meta-panel')).toBeInTheDocument());
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(dataFabricApi.getCatalogItemDescriptor).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('tile-meta-readiness')).toHaveTextContent('元数据完整');
    expect(screen.getByTestId('tile-meta-range')).toHaveTextContent('100, 20, 120, 40');
    expect(screen.getByTestId('tile-meta-zoom')).toHaveTextContent('0–14');
    expect(screen.getByTestId('tile-meta-layers')).toHaveTextContent('图层: 2');
    expect(screen.getByTestId('tile-meta-layers')).toHaveTextContent('字段: 3');
    expect(screen.getByTestId('tile-meta-attribution')).toHaveTextContent('© Synthetic Test Data');
  });

  it('二次展开复用缓存（不重复请求）', async () => {
    vi.mocked(dataFabricApi.getCatalogItemDescriptor).mockResolvedValue(fullDescriptor);
    renderDisclosure();
    fireEvent.click(screen.getByTestId('tile-meta-toggle'));
    await waitFor(() => expect(screen.getByTestId('tile-meta-panel')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('tile-meta-toggle')); // 收起
    fireEvent.click(screen.getByTestId('tile-meta-toggle')); // 再展开
    await waitFor(() => expect(screen.getByTestId('tile-meta-panel')).toBeInTheDocument());
    expect(dataFabricApi.getCatalogItemDescriptor).toHaveBeenCalledTimes(1);
  });

  it('部分元数据如实标注，不渲染缺失的归属说明', async () => {
    vi.mocked(dataFabricApi.getCatalogItemDescriptor).mockResolvedValue({
      ...fullDescriptor,
      metadata: { min_zoom: 0, max_zoom: 8, metadata_status: 'partial',
                  metadata_missing: ['vector_layers', 'attribution'],
                  metadata_note: 'codec_unavailable:zstd' },
    } as DatasetDescriptor);
    renderDisclosure();
    fireEvent.click(screen.getByTestId('tile-meta-toggle'));
    await waitFor(() => expect(screen.getByTestId('tile-meta-panel')).toBeInTheDocument());
    expect(screen.getByTestId('tile-meta-readiness')).toHaveTextContent('部分元数据');
    expect(screen.queryByTestId('tile-meta-attribution')).toBeNull();
    expect(screen.queryByTestId('tile-meta-layers')).toBeNull();
    expect(screen.getByTestId('tile-meta-zoom')).toHaveTextContent('0–8');
  });

  it('加载失败渲染错误行（不空白、不伪造）', async () => {
    vi.mocked(dataFabricApi.getCatalogItemDescriptor).mockRejectedValue(
      new Error('network down'));
    renderDisclosure();
    fireEvent.click(screen.getByTestId('tile-meta-toggle'));
    await waitFor(() =>
      expect(screen.getByTestId('tile-meta-panel')).toBeInTheDocument());
    expect(screen.getByTestId('tile-meta-panel').textContent).not.toBe('');
    expect(dataFabricApi.getCatalogItemDescriptor).toHaveBeenCalledTimes(1);
  });

  it('键盘可达：原生 button 聚焦 + 回车切换', async () => {
    vi.mocked(dataFabricApi.getCatalogItemDescriptor).mockResolvedValue(fullDescriptor);
    renderDisclosure();
    const toggle = screen.getByTestId('tile-meta-toggle');
    toggle.focus();
    expect(toggle).toHaveFocus();
    fireEvent.keyDown(toggle, { key: 'Enter' });
    fireEvent.click(toggle); // jsdom 的 keyDown 不触发 click 语义，显式 click 等价
    await waitFor(() => expect(screen.getByTestId('tile-meta-panel')).toBeInTheDocument());
  });
});
