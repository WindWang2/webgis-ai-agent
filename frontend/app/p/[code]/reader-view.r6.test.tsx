/**
 * F362 回归：公开出版物阅读页切换 code / 筛选时的状态重置与请求代次。
 *
 * - 从出版物 A 导航到 B：B 标题下不得残留 A 的地图（B 的地图未返回期间
 *   也不显示 A 的）；页面壳按 code 重挂阅读视图；
 * - 表格 / 统计请求携带 AbortSignal + 代次：A（或旧筛选）的迟到响应不得
 *   覆盖 B（或新筛选）的结果。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import { PublicationReaderView } from './reader-view';
import PublicationReaderPage from './page';
import { useReaderStore } from '@/lib/publication/reader-store';
import type { ReaderDoc } from '@/lib/publication/reader-types';

const mocks = vi.hoisted(() => ({
  fetchReaderDoc: vi.fn(),
  fetchReaderMap: vi.fn(),
  fetchReaderFeatures: vi.fn(),
  fetchReaderSummary: vi.fn(),
  compileMapSpec: vi.fn(),
}));

// 本文件需要观测地图是否渲染：dynamic 包装的边界必须透传 children
//（既有 reader-view.test 的 mock 只渲染边界占位）。
vi.mock('next/dynamic', () => ({
  default: () => ({ children }: { children?: React.ReactNode }) => (
    <div data-testid="map-error-boundary">{children}</div>
  ),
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

const CODE_A = 'PubAaaaaaaaa1';
const CODE_B = 'PubBbbbbbbbb2';

function doc(title: string): ReaderDoc {
  return {
    spec_version: 'publication_snapshot.v1',
    product_id: `product-${title}`,
    version: 1,
    snapshot_fingerprint: `fp-${title}`,
    meta: {
      title,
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
      field_whitelist: ['name', 'score'],
      feature_count: 1,
      reader_visibility_allowed: true,
    }],
    blockers: [],
    accessibility: {
      dataSources: [{ name: '测试源', attribution: '测试署名' }],
      complete: true,
    },
    qa: { spec_validity: 'pass', compile_ok: true, checks: [] },
  } as ReaderDoc;
}

const DOC_A = doc('出版物 A');
const DOC_B = doc('出版物 B');

function page(rows: Array<Record<string, unknown>>) {
  return { cursor: null, features: rows.map((properties, i) => ({ id: i, properties, geometry: null })) } as never;
}

function summary(count: number) {
  return {
    stats: { count, sum: count * 2, min: 1, max: 9, null_count: 0 },
    denominator: { total_features: count, matching_features: count, numeric_count: count, null_or_non_numeric: 0 },
  } as never;
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const mapPayload = (title: string) => ({
  spec: { version: '1.0', layers: [], sources: {} },
  degradations: [],
  snapshot_fingerprint: `fp-map-${title}`,
});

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
  // jsdom 无 WebGL：伪造上下文让 detectWebGl() 通过，地图分支才可观测。
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({} as never);
  mocks.compileMapSpec.mockReturnValue({
    style: { version: 8, sources: {}, layers: [] },
    html: '',
    legend: [],
    report: {
      success: true,
      errors: [],
      warnings: [],
      stats: { sourceCount: 0, layerCount: 0, compiledLayerCount: 0, labelLayerCount: 0 },
    },
  } as never);
  mocks.fetchReaderMap.mockResolvedValue(mapPayload('x'));
  mocks.fetchReaderFeatures.mockResolvedValue(page([]));
  mocks.fetchReaderSummary.mockResolvedValue(summary(0));
});

afterEach(() => {
  vi.restoreAllMocks();
});

const flush = async () => { await act(async () => { await Promise.resolve(); }); };

describe('F362 · 切换出版物 code：状态重置', () => {
  it('B 的标题下不残留 A 的地图（B 的地图返回前显示加载，返回后显示 B）', async () => {
    const mapB = deferred<unknown>();
    mocks.fetchReaderDoc.mockImplementation(async (code: string) => (code === CODE_A ? DOC_A : DOC_B));
    mocks.fetchReaderMap.mockImplementation(async (code: string) => (code === CODE_A ? mapPayload('A') : mapB.promise));

    const { rerender } = render(<PublicationReaderView code={CODE_A} />);
    await screen.findByText('出版物 A');
    expect(await screen.findByTestId('reader-map')).toBeInTheDocument();

    rerender(<PublicationReaderView code={CODE_B} />);
    expect(await screen.findByText('出版物 B')).toBeInTheDocument();
    // 旧实现：A 的 mapStyle 保留到 B 的地图返回 —— B 标题下显示 A 的地图。
    expect(screen.queryByTestId('reader-map')).toBeNull();

    await act(async () => { mapB.resolve(mapPayload('B')); });
    expect(await screen.findByTestId('reader-map')).toBeInTheDocument();
  });

  it('切换 code 时表格/统计/筛选态一并清空（不把 A 的行与筛选带到 B）', async () => {
    mocks.fetchReaderDoc.mockImplementation(async (code: string) => (code === CODE_A ? DOC_A : DOC_B));
    mocks.fetchReaderFeatures.mockImplementation(async (code: string) =>
      page(code === CODE_A ? [{ name: 'A-row', score: 1 }] : [{ name: 'B-row', score: 2 }]));

    const { rerender } = render(<PublicationReaderView code={CODE_A} />);
    await screen.findByText('出版物 A');
    useReaderStore.getState().setPredicates([{ field: 'name', op: 'eq', value: 'A-filter' }]);
    fireEvent.click(screen.getByRole('tab', { name: '数据表' }));
    expect(await screen.findByText('A-row')).toBeInTheDocument();
    expect(useReaderStore.getState().predicates).toHaveLength(1);

    rerender(<PublicationReaderView code={CODE_B} />);
    await screen.findByText('出版物 B');
    await flush();
    expect(useReaderStore.getState().predicates).toHaveLength(0);
    expect(screen.queryByText('A-row')).toBeNull();
    // 回到图例页签（A 时停在数据表）。
    expect(screen.getByRole('tab', { name: '图例' })).toHaveAttribute('aria-selected', 'true');
  });

  it('页面壳按 share_code 给阅读视图设 key（客户端导航 A→B 强制重挂）', async () => {
    const element = (await PublicationReaderPage({ params: Promise.resolve({ code: CODE_B }) })) as unknown as {
      props: { children: { key: string | null; props: { code: string } } };
    };
    const view = element.props.children;
    expect(view.props.code).toBe(CODE_B);
    expect(view.key).toBe(CODE_B);
  });
});

describe('F362 · 表格/统计请求代次：迟到响应不覆盖新结果', () => {
  it('A 的表格迟到响应不会覆盖 B 已展示的行', async () => {
    const tableA = deferred<unknown>();
    mocks.fetchReaderDoc.mockImplementation(async (code: string) => (code === CODE_A ? DOC_A : DOC_B));
    mocks.fetchReaderFeatures.mockImplementation(async (code: string) =>
      (code === CODE_A ? tableA.promise : Promise.resolve(page([{ name: 'B-row', score: 2 }]))));

    const { rerender } = render(<PublicationReaderView code={CODE_A} />);
    await screen.findByText('出版物 A');
    fireEvent.click(screen.getByRole('tab', { name: '数据表' }));
    expect(mocks.fetchReaderFeatures).toHaveBeenCalledTimes(1);

    rerender(<PublicationReaderView code={CODE_B} />);
    await screen.findByText('出版物 B');
    fireEvent.click(screen.getByRole('tab', { name: '数据表' }));
    expect(await screen.findByText('B-row')).toBeInTheDocument();

    await act(async () => { tableA.resolve(page([{ name: 'A-row-late', score: 1 }])); });
    await flush();
    expect(screen.queryByText('A-row-late')).toBeNull();
    expect(screen.getByText('B-row')).toBeInTheDocument();
  });

  it('快速切换筛选：旧筛选的迟到响应被丢弃（代次 + AbortSignal）', async () => {
    const slowFirst = deferred<unknown>();
    let call = 0;
    mocks.fetchReaderDoc.mockResolvedValue(DOC_A);
    mocks.fetchReaderFeatures.mockImplementation(async (_code: string, _layer: string, opts: { signal?: AbortSignal }) => {
      call += 1;
      if (call === 1) {
        // 记录首个请求的 signal，稍后验证它已被中止。
        slowFirstSignal = opts.signal ?? null;
        return slowFirst.promise;
      }
      return page([{ name: `row-filter-${call}`, score: 2 }]);
    });
    let slowFirstSignal: AbortSignal | null = null;

    render(<PublicationReaderView code={CODE_A} />);
    await screen.findByText('出版物 A');
    fireEvent.click(screen.getByRole('tab', { name: '数据表' }));
    fireEvent.click(screen.getByRole('tab', { name: '图例' }));

    act(() => {
      useReaderStore.getState().setPredicates([{ field: 'name', op: 'eq', value: 'second' }]);
    });
    fireEvent.click(screen.getByRole('tab', { name: '数据表' }));
    expect(await screen.findByText(/row-filter-/)).toBeInTheDocument();

    await act(async () => { slowFirst.resolve(page([{ name: 'row-stale-first', score: 1 }])); });
    await flush();
    expect(screen.queryByText('row-stale-first')).toBeNull();
    // 首个（旧筛选）请求的 signal 已被中止 —— 迟到响应即使到达也不会写回。
    // （赋值发生在 mock 闭包内，读取处需还原声明类型。）
    expect((slowFirstSignal as AbortSignal | null)?.aborted).toBe(true);
  });

  it('A 的统计迟到响应不会覆盖 B 的统计；请求携带 AbortSignal', async () => {
    const summaryA = deferred<unknown>();
    mocks.fetchReaderDoc.mockImplementation(async (code: string) => (code === CODE_A ? DOC_A : DOC_B));
    mocks.fetchReaderSummary.mockImplementation(async (code: string, _layer: string, _field: string, opts: { signal?: AbortSignal }) => {
      expect(opts.signal).toBeInstanceOf(AbortSignal);
      return code === CODE_A ? summaryA.promise : Promise.resolve(summary(222));
    });

    const { rerender } = render(<PublicationReaderView code={CODE_A} />);
    await screen.findByText('出版物 A');
    fireEvent.click(screen.getByRole('tab', { name: '统计' }));
    await waitFor(() => expect(mocks.fetchReaderSummary).toHaveBeenCalled());

    rerender(<PublicationReaderView code={CODE_B} />);
    await screen.findByText('出版物 B');
    fireEvent.click(screen.getByRole('tab', { name: '统计' }));
    const statsPanel = () => document.querySelector('div[aria-label="统计"]') as HTMLElement;
    await waitFor(() => expect(within(statsPanel()).getByText('222')).toBeInTheDocument());

    await act(async () => { summaryA.resolve(summary(111)); });
    await flush();
    expect(within(statsPanel()).queryByText('111')).toBeNull();
    expect(within(statsPanel()).getByText('222')).toBeInTheDocument();
  });

  it('筛选变更后新统计请求发出期间旧统计被清空（不显示上一组条件的数字）', async () => {
    let call = 0;
    const slowAfterFilter = deferred<unknown>();
    mocks.fetchReaderDoc.mockResolvedValue(DOC_A);
    mocks.fetchReaderSummary.mockImplementation(async () => {
      call += 1;
      // 调用 1：初始 effect 首跑（随 summaryField 落定被中止丢弃）；调用 2：
      // 初始有效请求 → 7；调用 3：筛选变更后的请求（慢）。
      if (call <= 2) return Promise.resolve(summary(7));
      return slowAfterFilter.promise;
    });

    render(<PublicationReaderView code={CODE_A} />);
    await screen.findByText('出版物 A');
    fireEvent.click(screen.getByRole('tab', { name: '统计' }));
    expect(await screen.findByText('7', { selector: 'span' })).toBeInTheDocument();

    act(() => {
      useReaderStore.getState().setPredicates([{ field: 'name', op: 'eq', value: 'x' }]);
    });
    await waitFor(() => expect(mocks.fetchReaderSummary).toHaveBeenCalledTimes(3));
    expect(screen.queryByText('7', { selector: 'span' })).toBeNull();
    await act(async () => { slowAfterFilter.resolve(summary(5)); });
    expect(await screen.findByText('5', { selector: 'span' })).toBeInTheDocument();
  });
});
