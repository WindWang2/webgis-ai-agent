import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

import { PublicationReaderView } from './reader-view';
import { useReaderStore } from '@/lib/publication/reader-store';
import type { ReaderDoc } from '@/lib/publication/reader-types';

const mocks = vi.hoisted(() => ({
  fetchReaderDoc: vi.fn(),
  fetchReaderMap: vi.fn(),
  fetchReaderFeatures: vi.fn(),
  fetchReaderSummary: vi.fn(),
  compileMapSpec: vi.fn(),
}));

vi.mock('next/dynamic', () => ({
  default: () => () => <div data-testid="map-error-boundary" />,
}));

vi.mock('react-map-gl/maplibre', () => ({
  Map: ({ children }: { children?: React.ReactNode }) => <div data-testid="reader-map">{children}</div>,
  NavigationControl: () => null,
  useMap: () => ({ current: null }),
}));

vi.mock('@/lib/i18n/useT', () => {
  let cachedT: ((key: string, params?: Record<string, unknown>) => string) | undefined;
  return {
    useT: () => {
      cachedT ??= (key: string, params?: Record<string, unknown>) => {
    const dict: Record<string, string> = {
      loading: '正在加载已发布的地图…',
      unavailable: '该地图链接不可用',
      unavailableDetail: '链接不存在、已被作者撤销、已过期或尚未发布。',
      degradedNotice: '部分内容已按发布范围降级（详见降级披露）。',
      error: '加载失败，请稍后重试。',
      notReady: '发布正在处理中，请稍后刷新。',
      versionBadge: '版本 v{version}',
      title: '只读地图',
      readonlyNotice: '只读视图',
      layers: '图层',
      tabLegend: '图例',
      tabTable: '数据表',
      tabStats: '统计',
      tabAbout: '说明',
      filterTitle: '筛选',
      selectionTitle: '要素详情',
      selectionEmpty: '点击地图上的要素查看白名单内属性。',
      tableTitle: '可访问数据表',
      tablePrev: '上一页',
      tableNext: '下一页',
      tablePage: '第 {page} 页',
      tableEmpty: '当前筛选条件下没有要素。',
      statsTitle: '统计',
      statsField: '统计字段',
      useCurrentExtent: '仅统计当前地图范围',
      aboutTitle: '地图说明',
      webglUnavailable: '当前环境不支持 WebGL',
      filterInvalid: '筛选字段超出公开范围，已阻止',
      filterApplied: '筛选已生效',
      filterClear: '清除筛选',
      selectionAnnounce: '已选中要素',
    };
    let value = dict[key] ?? key;
    for (const [name, replacement] of Object.entries(params ?? {})) {
      value = value.replace(`{${name}}`, String(replacement));
    }
        return value;
      };
      return cachedT;
    },
  };
});

vi.mock('@/lib/publication/reader-api', () => ({
  fetchReaderDoc: mocks.fetchReaderDoc,
  fetchReaderMap: mocks.fetchReaderMap,
  fetchReaderFeatures: mocks.fetchReaderFeatures,
  fetchReaderSummary: mocks.fetchReaderSummary,
}));

vi.mock('@/lib/mapspec-compiler', () => ({
  compileMapSpec: mocks.compileMapSpec,
}));

const readerDoc: ReaderDoc = {
  spec_version: 'publication_snapshot.v1',
  product_id: 'product-1',
  version: 1,
  snapshot_fingerprint: 'fp-doc',
  meta: {
    title: '成都小学只读地图',
    purpose: '公开查阅',
    attribution: '测试来源',
    license: 'CC-BY-4.0',
    missing_values_note: '无',
  },
  scope: {
    crs: 'EPSG:4326',
    bbox: [104, 30, 105, 31],
    time_start: null,
    time_end: null,
    geometry_precision: 6,
  },
  layers: [{
    layer_id: 'schools',
    title: '学校',
    field_whitelist: ['name'],
    feature_count: 1,
    reader_visibility_allowed: true,
  }],
  blockers: [],
  accessibility: {
    dataSources: [{ name: '测试源', attribution: '测试署名' }],
    complete: true,
  },
  qa: {
    spec_validity: 'pass',
    compile_ok: true,
    checks: [],
  },
};

describe('PublicationReaderView map compile failure', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useReaderStore.setState({
      status: 'loading',
      statusDetail: '',
      visibleLayers: {},
      predicates: [],
      selection: null,
      webglUnavailable: false,
      announce: '',
    });
    mocks.fetchReaderDoc.mockResolvedValue(readerDoc);
    mocks.fetchReaderMap.mockResolvedValue({
      spec: { version: 'unsupported-test-version' },
      degradations: [],
      snapshot_fingerprint: 'fp-map',
    });
  });

  it('编译器返回 success=false 且不抛错时进入 degraded，而不是永久显示 loading', async () => {
    mocks.compileMapSpec.mockReturnValue({
      style: undefined,
      html: '',
      legend: [],
      report: {
        success: false,
        errors: [{ code: 'mapspec_version', message: 'unsupported spec version', field: 'version' }],
        warnings: [],
        stats: { sourceCount: 0, layerCount: 0, compiledLayerCount: 0, labelLayerCount: 0 },
      },
    });

    render(<PublicationReaderView code="Abcdef12_-x" />);

    expect(await screen.findByText(/部分内容已按发布范围降级/)).toBeInTheDocument();
    expect(screen.getAllByText(/unsupported spec version/).length).toBeGreaterThan(0);
    expect(screen.queryByText('正在加载已发布的地图…')).not.toBeInTheDocument();
    expect(useReaderStore.getState().status).toBe('degraded');
  });
});
