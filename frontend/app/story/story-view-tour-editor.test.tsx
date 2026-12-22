/**
 * StoryView × 导览编辑器入口与保存写回（ADR-0360 WP6/WP8）。
 *
 * 编辑入口只对会话属主显示（登录态或 owner 令牌）；匿名回放无入口、
 * 播放器行为零变化；保存成功后回读规格写回播放视图（narrator 跟进）。
 */
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StoryView } from './story-view';
import { useHudStore } from '@/lib/store/useHudStore';
import { clearAuth, setAuth } from '@/lib/auth/tokenStore';
import type { StoryMapSpecDto } from '@/lib/api/storymap';

let mockSessionId = 'spec-ed';
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(`session_id=${mockSessionId}`),
}));
vi.mock('@/components/map/map-panel', () => ({
  MapPanel: () => <div data-testid="map-panel" />,
}));
vi.mock('@/components/chat/story-markdown', () => ({
  default: ({ text }: { text: string }) => <div data-testid="story-md">{text}</div>,
}));
vi.mock('react-map-gl/maplibre', () => ({ useMap: () => ({}) }));
const dispatchActionMock = vi.fn();
vi.mock('@/lib/contexts/map-action-context', () => ({
  useMapAction: () => ({ dispatchAction: dispatchActionMock }),
}));
vi.mock('@/lib/utils/logger', () => ({
  devOnly: { log: vi.fn(), warn: vi.fn(), error: vi.fn() },
  safeError: vi.fn(),
}));
vi.mock('@/lib/api/config', () => ({ API_BASE: 'http://localhost:8000' }));
vi.mock('@/components/chat/chart-core', () => ({
  ChartCore: ({ chart }: { chart: { kind?: string } }) => <div data-testid="chart-core">{chart?.kind ?? 'chart'}</div>,
}));
vi.mock('@/lib/chart-adapter', () => ({ adaptChartData: (raw: unknown) => raw }));
vi.mock('./narrative-export', () => ({
  composeShareCard: vi.fn(),
  downloadBlob: vi.fn(),
  exportNarrativePdf: vi.fn(),
}));

const SPEC: StoryMapSpecDto = {
  schema_version: '1.1',
  metadata: { title: '北京热岛专报' },
  chapters: [
    { id: 'tour-1', title: '引言', narrative: '分析目标', arc_role: 'introduction' },
    { id: 'tour-2', title: '宏观态势', narrative: '全局分布', arc_role: 'macro_situation' },
  ],
  camera_keyframes: [
    { chapter_id: 'tour-1', t: 0, center: [116.4, 39.9], zoom: 5, pitch: 18, bearing: 0 },
  ],
};
const MESSAGES = [
  { id: 'm1', role: 'user', content: '分析北京热岛' },
  { id: 'm2', role: 'assistant', content: '## 结论\n热岛显著' },
];

const jsonOk = (body: unknown) => ({
  ok: true,
  status: 200,
  statusText: 'OK',
  text: () => Promise.resolve(JSON.stringify(body)),
});

const fetchMock = vi.fn();

/** URL+方法路由：会话两条读 + spec 读写（有状态回显；saved 存最近 POST 载荷）。 */
function routeFetch(): void {
  fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === 'string' ? input : (input as URL).toString());
    const path = url.pathname;
    if (path === `/api/v1/chat/sessions/${mockSessionId}`) return jsonOk({ messages: MESSAGES });
    if (path === `/api/v1/chat/sessions/${mockSessionId}/map-state`) return jsonOk({ map_state: null });
    if (path === `/api/v1/storymap/sessions/${mockSessionId}/spec`) {
      if ((init?.method ?? 'GET') === 'POST') {
        const body = JSON.parse(String(init?.body)) as StoryMapSpecDto;
        (routeFetch as unknown as { saved?: StoryMapSpecDto }).saved = body;
        return jsonOk({ saved: true, revision: 2, title: body.metadata?.title ?? 'StoryMap' });
      }
      return jsonOk((routeFetch as unknown as { saved?: StoryMapSpecDto }).saved ?? SPEC);
    }
    return jsonOk({});
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  fetchMock.mockReset();
  mockSessionId = 'spec-ed';
  vi.stubGlobal('fetch', fetchMock);
  useHudStore.getState().clearLayers();
  setAuth({ accessToken: 'jwt-e2e', refreshToken: null }, { id: 'u-owner', username: 'owner' });
});

afterEach(() => {
  clearAuth();
  vi.unstubAllGlobals();
});

describe('StoryView 导览编辑器入口（ADR-0360 WP6）', () => {
  it('登录属主：spec 就绪后编辑入口可见，点击打开抽屉', async () => {
    routeFetch();
    const user = userEvent.setup();
    render(<StoryView />);
    expect(await screen.findByTestId('story-orchestrated')).toBeInTheDocument();
    const toggle = screen.getByTestId('tour-editor-toggle');
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    await user.click(toggle);
    expect(screen.getByTestId('tour-editor-drawer')).toBeInTheDocument();
    expect(screen.getByTestId('tour-editor-add-chapter')).toBeInTheDocument();
  });

  it('匿名观看者（无令牌无登录态）：无编辑入口，播放视图照常只读', async () => {
    clearAuth();
    routeFetch();
    render(<StoryView />);
    expect(await screen.findByTestId('story-orchestrated')).toBeInTheDocument();
    expect(screen.queryByTestId('tour-editor-toggle')).toBeNull();
    // 播放器行为零变化：scrubber / 章节渲染照常
    expect(screen.getByText('1/2')).toBeInTheDocument();
  });

  it('P2-4 清偿：登录但资产仅来自 compile 兜底（无已保存资产实证）→ 无编辑入口', async () => {
    routeFetch();
    const user = userEvent.setup();
    // spec GET 404 → compile 兜底（compile 不产生归属证据）
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === 'string' ? input : (input as URL).toString());
      if (url.pathname === `/api/v1/chat/sessions/${mockSessionId}`) return jsonOk({ messages: MESSAGES });
      if (url.pathname === `/api/v1/chat/sessions/${mockSessionId}/map-state`) return jsonOk({ map_state: null });
      if (url.pathname === `/api/v1/storymap/sessions/${mockSessionId}/spec`) {
        if ((init?.method ?? 'GET') === 'POST') return jsonOk({ saved: true, revision: 1, title: 'x' });
        return { ok: false, status: 404, statusText: 'Not Found', text: () => Promise.resolve(JSON.stringify({ detail: 'story spec not saved' })) };
      }
      if (url.pathname === '/api/v1/storymap/compile') return jsonOk(SPEC);
      return jsonOk({});
    });
    render(<StoryView />);
    // compile 兜底后编排视图照常（数据面不变）
    expect(await screen.findByTestId('story-orchestrated')).toBeInTheDocument();
    expect(screen.queryByTestId('tour-editor-toggle')).toBeNull();
    void user;
  });

  it('编辑保存后回读规格写回播放视图（narrator 跟进新章节）', async () => {
    routeFetch();
    const user = userEvent.setup();
    render(<StoryView />);
    expect(await screen.findByTestId('story-orchestrated')).toBeInTheDocument();
    await user.click(screen.getByTestId('tour-editor-toggle'));
    await user.click(screen.getByTestId('tour-editor-add-chapter'));
    const title = screen.getByTestId('tour-editor-title-input');
    await user.clear(title);
    await user.type(title, '决策建言');
    // 保存：POST 捕获载荷 → GET 回读回显同一载荷
    await user.click(screen.getByTestId('tour-editor-save'));
    await waitFor(() => {
      // 保存后 setStorySpec(readBack)：narrator 章节数 2 → 3
      expect(screen.getByText('1/3')).toBeInTheDocument();
    });
    expect(screen.getAllByText(/决策建言/).length).toBeGreaterThan(0);
    // POST 载荷含新章节与回显来源一致
    const saved = (routeFetch as unknown as { saved?: StoryMapSpecDto }).saved;
    expect(saved?.chapters.map((c) => c.title)).toContain('决策建言');
    expect(saved?.chapters[0].duration_hint_s).toBeDefined();
  });
});
