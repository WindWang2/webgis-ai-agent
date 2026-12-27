/**
 * F367（D01#3）回归：ContextPanel 的两处 ModelBuilderTab 按项目 key 重挂。
 *
 * 组件复用时，A 项目的异步回包（验证刷新/保存）会把 A 草稿灌进 B 的面板
 * 并随 B 的保存覆盖 B 草稿；key=activeProjectId 让切项目即重置全部本地态。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import React from 'react';
import { render, screen } from '@testing-library/react';

const counters = vi.hoisted(() => ({ modelMounts: 0 }));

const store: Record<string, unknown> = {
  activeLeftTab: 'model',
  activeProjectId: 'proj-a',
  leftPanelOpen: true,
  toggleLeftPanel: vi.fn(),
  sidebarWidth: 320,
  setSidebarWidth: vi.fn(),
  layers: [],
  exports: [],
  results: [],
};

vi.mock('@/lib/store/useHudStore', () => ({
  useHudStore: (selector: (s: unknown) => unknown) => selector(store),
}));
vi.mock('@/components/sidebar/chat-tab', () => ({ ChatTab: () => <div data-testid="tab-chat" /> }));
vi.mock('@/components/sidebar/project-tab', () => ({ ProjectTab: () => <div data-testid="tab-project" /> }));
vi.mock('@/components/sidebar/layers-tab', () => ({ LayersTab: () => <div data-testid="tab-layers" /> }));
vi.mock('@/components/hud/raster-authoring-panel', () => ({
  RasterAuthoringLauncher: () => <div data-testid="raster-authoring-launcher" />,
}));
vi.mock('@/components/sidebar/analysis-tab', () => ({ AnalysisTab: () => <div data-testid="tab-analysis" /> }));
vi.mock('@/components/sidebar/data-sources-tab', () => ({ DataSourcesTab: () => <div data-testid="tab-data-sources" /> }));
vi.mock('@/components/sidebar/map-studio-tab', () => ({ MapStudioTab: () => <div data-testid="tab-map-studio" /> }));
vi.mock('@/components/sidebar/tasks-tab', () => ({ TasksTab: () => <div data-testid="tab-tasks" /> }));
vi.mock('@/components/sidebar/results-tab', () => ({ ResultsTab: () => <div data-testid="tab-results" /> }));
vi.mock('@/components/sidebar/market/market-tab', () => ({ MarketTab: () => <div data-testid="tab-market" /> }));
vi.mock('@/components/sidebar/modelops/modelops-tab', () => ({ ModelOpsTab: () => <div data-testid="tab-modelops" /> }));
vi.mock('@/components/model-builder/model-builder-tab', () => ({
  ModelBuilderTab: () => {
    // 只计挂载（useEffect []），重渲染不计 —— key 变化才会重挂。
    React.useEffect(() => {
      counters.modelMounts += 1;
    }, []);
    return <div data-testid="tab-model" />;
  },
}));

// Import AFTER the mocks are registered.
import { ContextPanel } from './context-panel';

const baseProps = { messages: [], aiStatus: 'idle' as const, onSend: vi.fn() };

describe('F367 D01#3 · ContextPanel 按项目 key 重挂 ModelBuilderTab', () => {
  beforeEach(() => {
    counters.modelMounts = 0;
    store.activeLeftTab = 'model';
    store.activeProjectId = 'proj-a';
    store.leftPanelOpen = true;
  });

  it('切换项目 → ModelBuilderTab 重挂（本地草稿态不跨项目复用）', () => {
    const { rerender } = render(<ContextPanel {...baseProps} />);
    expect(screen.getByTestId('tab-model')).toBeInTheDocument();
    const mounts = counters.modelMounts;

    store.activeProjectId = 'proj-b';
    rerender(<ContextPanel {...baseProps} />);
    expect(counters.modelMounts).toBeGreaterThan(mounts);
  });

  it('同项目重渲染不重挂（key 稳定）', () => {
    const { rerender } = render(<ContextPanel {...baseProps} />);
    const mounts = counters.modelMounts;
    rerender(<ContextPanel {...baseProps} />);
    rerender(<ContextPanel {...baseProps} />);
    expect(counters.modelMounts).toBe(mounts);
  });
});
