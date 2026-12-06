/**
 * GOAL-20261201-01：组合（codemode 等）嵌套子调用的父行徽标。
 *
 * 父工具行按 parentStepId 聚合直接子调用，渲染「N 个子调用」徽标
 * （aria-label 带上计数）；子行缩进（ADR-0288）保持不变。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { ToolCallChain, type ToolCallEntry } from './tool-call-card';
import { I18nProvider } from '@/lib/i18n/i18n-provider';
import { useLanguageStore } from '@/lib/i18n/language-store';

vi.mock('@/lib/store/useHudStore', () => ({
  useHudStore: (selector: (s: Record<string, unknown>) => unknown) =>
    selector({
      focusLayer: vi.fn(),
      layers: [],
    }),
}));

const CALLS: ToolCallEntry[] = [
  { id: 'tc-1', tool: 'codemode', stepId: 'parent-1', status: 'completed' },
  { id: 'tc-2', tool: 'geocode', stepId: 'child-1', parentStepId: 'parent-1', status: 'completed', depth: 1 },
  { id: 'tc-3', tool: 'buffer_analysis', stepId: 'child-2', parentStepId: 'parent-1', status: 'completed', depth: 1 },
  { id: 'tc-4', tool: 'codemode', stepId: 'parent-2', status: 'completed' },
  { id: 'tc-5', tool: 'heatmap_data', stepId: 'child-3', parentStepId: 'parent-2', status: 'completed', depth: 1 },
];

async function expandChain() {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', {
      name: /工具调用链|个工具调用完成|Tool call chain|tool calls completed/,
    }));
  });
}

describe('ToolCallChain — composition nested-call badge (GOAL-20261201-01)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    useLanguageStore.setState({ locale: 'zh-CN' });
  });

  afterEach(() => {
    // 组件仍在挂载时重置 store：包 act 避免 provider 的卸载前状态更新告警。
    act(() => useLanguageStore.setState({ locale: 'zh-CN' }));
    window.localStorage.clear();
  });

  it('renders a bounded "N nested calls" badge on rows that are parents', async () => {
    const { container } = render(<ToolCallChain calls={CALLS} />);
    await expandChain();

    const twoChildBadge = screen.getByText('2 个子调用');
    expect(twoChildBadge).toHaveAttribute('aria-label', '包含 2 个嵌套子调用');
    const oneChildBadge = screen.getByText('1 个子调用');
    expect(oneChildBadge).toHaveAttribute('aria-label', '包含 1 个嵌套子调用');

    // 子行缩进保持（ADR-0288）：三条子调用各有一个缩进容器
    expect(container.querySelectorAll('.ml-4').length).toBe(3);
  });

  it('does not render a badge for rows without direct children', async () => {
    render(<ToolCallChain calls={[
      { id: 'tc-1', tool: 'geocode', stepId: 'solo', status: 'completed' },
      { id: 'tc-2', tool: 'buffer_analysis', stepId: 'solo-child', parentStepId: 'solo', status: 'completed', depth: 1 },
    ]} />);
    await expandChain();

    // 只有父行一个徽标；子行自身无子调用，不再出现第二个徽标
    const badges = screen.getAllByText(/个子调用/);
    expect(badges.length).toBe(1);
    expect(badges[0]).toHaveAttribute('aria-label', '包含 1 个嵌套子调用');
  });

  it('renders the english badge copy under en-US locale', async () => {
    useLanguageStore.setState({ locale: 'en-US' });
    render(
      <I18nProvider>
        <ToolCallChain calls={CALLS} />
      </I18nProvider>,
    );
    // I18nProvider mount 的异步 rehydrate 可能晚一拍更新 store：先冲掉。
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    await expandChain();

    expect(screen.getByText('2 nested calls'))
      .toHaveAttribute('aria-label', 'Contains 2 nested calls');
    expect(screen.getByText('1 nested calls'))
      .toHaveAttribute('aria-label', 'Contains 1 nested calls');
  });
});
