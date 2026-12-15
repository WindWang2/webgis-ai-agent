import { act } from '@testing-library/react';
import { afterEach, describe, it, expect, vi } from 'vitest';
import { ChatTab } from './chat-tab';
import { renderWithStore } from '@/test/test-utils';

function getScrollEl(container: HTMLElement): HTMLElement {
  // The scroll container is the only .overflow-y-auto inside ChatTab
  const el = container.querySelector('.overflow-y-auto') as HTMLElement;
  if (!el) throw new Error('scroll container not found');
  return el;
}

function setScrollMetrics(el: HTMLElement, { scrollHeight, clientHeight, scrollTop }: { scrollHeight: number; clientHeight: number; scrollTop: number }) {
  Object.defineProperty(el, 'scrollHeight', { value: scrollHeight, configurable: true });
  Object.defineProperty(el, 'clientHeight', { value: clientHeight, configurable: true });
  Object.defineProperty(el, 'scrollTop', { value: scrollTop, writable: true, configurable: true });
}

/**
 * 用户滚动 = 位置变化 + scroll 事件（浏览器行为）。意图只由 scroll 事件
 * 改写：直接改几何值而不派发事件，等价于「内容变高/视口变小」，不是用户上翻。
 */
function userScrolls(el: HTMLElement): void {
  el.dispatchEvent(new Event('scroll'));
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('ChatTab — streaming scroll hijack (#689 fix 1)', () => {
  const baseMessages = [
    { id: 'u1', role: 'user' as const, content: 'hello', timestamp: new Date() },
    { id: 'a1', role: 'assistant' as const, content: 'first chunk', timestamp: new Date() },
  ];

  it('does NOT auto-scroll when user has scrolled away from bottom (>80px)', async () => {
    const { container, rerender } = renderWithStore(
      <ChatTab messages={baseMessages} aiStatus="acting" onSend={() => {}} />,
    );
    const el = getScrollEl(container);
    // User is reading history: 700px away from bottom (far >80)
    setScrollMetrics(el, { scrollHeight: 1000, clientHeight: 300, scrollTop: 0 });
    userScrolls(el);
    // Spy on scrollTop setter by defining getter/setter tracking
    let scrolledTo: number | null = null;
    Object.defineProperty(el, 'scrollTop', {
      get() { return 0; },
      set(v: number) { scrolledTo = v; },
      configurable: true,
    });

    const nextMessages = [
      ...baseMessages,
      { id: 'a2', role: 'assistant' as const, content: 'streamed token batch', timestamp: new Date() },
    ];

    await act(async () => {
      rerender(<ChatTab messages={nextMessages as any} aiStatus="acting" onSend={() => {}} />);
      // flush effects
      await new Promise((r) => setTimeout(r, 0));
    });

    // Near-bottom guard should prevent scroll
    expect(scrolledTo).toBeNull();
  });

  it('auto-scrolls when already near bottom (<80px)', async () => {
    const { container, rerender } = renderWithStore(
      <ChatTab messages={baseMessages} aiStatus="acting" onSend={() => {}} />,
    );
    const el = getScrollEl(container);
    // Near bottom: 50px from bottom (<80), clientHeight 300, scrollHeight 1000 => scrollTop 650
    setScrollMetrics(el, { scrollHeight: 1000, clientHeight: 300, scrollTop: 650 });
    userScrolls(el);

    const nextMessages = [
      ...baseMessages,
      { id: 'a3', role: 'assistant' as const, content: 'next token', timestamp: new Date() },
    ];

    // Track setter
    let scrolledTo: number | null = null;
    // Need to redefine scrollTop as writable to capture assignment
    // and keep scrollHeight/clientHeight readable
    const height = 1000;
    Object.defineProperty(el, 'scrollHeight', { value: height, configurable: true });
    Object.defineProperty(el, 'clientHeight', { value: 300, configurable: true });
    // scrollTop currently 650; capture next write
    Object.defineProperty(el, 'scrollTop', {
      get() { return 650; },
      set(v: number) { scrolledTo = v; },
      configurable: true,
    });
    // Also need to allow reading scrollHeight during effect — getter above preserves height

    await act(async () => {
      rerender(<ChatTab messages={nextMessages as any} aiStatus="acting" onSend={() => {}} />);
      await new Promise((r) => setTimeout(r, 0));
    });

    // When near bottom, it should scroll to bottom (scrollHeight)
    expect(scrolledTo).not.toBeNull();
  });

  // 视觉闭环 QA Case 1 实测：工具链一次增长 > 80px 且视口只有 200px 出头时，
  // 旧实现在内容变高之后测量「离底距离」，把增长误判成「用户上翻」并不再跟随
  // —— 模型给出的答复停在折叠线以下，用户只看到图层芯片。
  it('keeps following when content grows by more than 80px and the user has not scrolled', async () => {
    const { container, rerender } = renderWithStore(
      <ChatTab messages={baseMessages} aiStatus="acting" onSend={() => {}} />,
    );
    const el = getScrollEl(container);
    // 贴底状态：scrollHeight 300 / clientHeight 212 / scrollTop 88（离底 0）
    setScrollMetrics(el, { scrollHeight: 300, clientHeight: 212, scrollTop: 88 });
    userScrolls(el);

    let scrolledTo: number | null = null;
    let top = 88;
    // 下一帧内容一次性长高 900px（工具链展开），scrollTop 未动 —— 不是用户滚动
    Object.defineProperty(el, 'scrollHeight', { value: 1200, configurable: true });
    Object.defineProperty(el, 'scrollTop', {
      get() { return top; },
      set(v: number) { top = v; scrolledTo = v; },
      configurable: true,
    });

    await act(async () => {
      rerender(
        <ChatTab
          messages={[...baseMessages, { id: 'a4', role: 'assistant' as const, content: 'x'.repeat(4000), timestamp: new Date() }] as any}
          aiStatus="acting"
          onSend={() => {}}
        />,
      );
      await new Promise((r) => setTimeout(r, 0));
    });

    expect(scrolledTo).toBe(1200);
  });

  it('resumes following once the user scrolls back to the bottom', async () => {
    const { container, rerender } = renderWithStore(
      <ChatTab messages={baseMessages} aiStatus="acting" onSend={() => {}} />,
    );
    const el = getScrollEl(container);
    setScrollMetrics(el, { scrollHeight: 1000, clientHeight: 300, scrollTop: 0 });
    userScrolls(el); // 上翻 → 停止跟随

    let top = 980;
    let writes = 0;
    Object.defineProperty(el, 'scrollHeight', { value: 1300, configurable: true });
    Object.defineProperty(el, 'scrollTop', {
      get() { return top; },
      set(v: number) { top = v; writes += 1; },
      configurable: true,
    });
    userScrolls(el); // 用户自己滚回底部（离底 20px < 80）→ 恢复跟随

    await act(async () => {
      rerender(
        <ChatTab
          messages={[...baseMessages, { id: 'a5', role: 'assistant' as const, content: 'tail', timestamp: new Date() }] as any}
          aiStatus="acting"
          onSend={() => {}}
        />,
      );
      await new Promise((r) => setTimeout(r, 0));
    });

    expect(writes).toBeGreaterThan(0);
    expect(top).toBe(1300);
  });

  // 回合收尾：气泡里答复正文排在工具链之前，工具链（有失败行时自动展开）
  // 往往比消息视口还高 —— 贴底时看到的只是链尾。回合结束把答复滚到视口顶部。
  it('turn end: scrolls the last answer body to the top of the viewport', async () => {
    vi.stubGlobal('requestAnimationFrame', (cb: () => void) => { cb(); return 1; });
    vi.stubGlobal('cancelAnimationFrame', () => {});
    const answered = [
      ...baseMessages,
      { id: 'a6', role: 'assistant' as const, content: '已完成热力图', timestamp: new Date() },
    ];
    const { container, rerender } = renderWithStore(
      <ChatTab messages={answered} aiStatus="acting" onSend={() => {}} />,
    );
    const el = getScrollEl(container);
    let top = 1549; // 贴底：scrollHeight 1761 - clientHeight 212
    Object.defineProperty(el, 'scrollHeight', { value: 1761, configurable: true });
    Object.defineProperty(el, 'clientHeight', { value: 212, configurable: true });
    Object.defineProperty(el, 'scrollTop', {
      get() { return top; },
      set(v: number) { top = v; },
      configurable: true,
    });
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (
      this: HTMLElement,
    ) {
      // 列表顶 469；答复在列表坐标系 +900（贴底后位于视口上方）
      const isAnswer = this.hasAttribute('data-chat-answer');
      return { top: isAnswer ? 469 + 900 : 469, bottom: 0, left: 0, right: 0, width: 0, height: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });
    userScrolls(el); // 贴底

    await act(async () => {
      rerender(<ChatTab messages={answered} aiStatus="idle" onSend={() => {}} />);
      await new Promise((r) => setTimeout(r, 0));
    });

    // 先贴底（scrollTop = scrollHeight），再把答复滚到距视口顶 8px
    expect(top).toBe(1761 + 900 - 8);
    vi.unstubAllGlobals();
  });

  it('turn end: does not move the list when the user scrolled up to read', async () => {
    vi.stubGlobal('requestAnimationFrame', (cb: () => void) => { cb(); return 1; });
    vi.stubGlobal('cancelAnimationFrame', () => {});
    const answered = [
      ...baseMessages,
      { id: 'a7', role: 'assistant' as const, content: '已完成热力图', timestamp: new Date() },
    ];
    const { container, rerender } = renderWithStore(
      <ChatTab messages={answered} aiStatus="acting" onSend={() => {}} />,
    );
    const el = getScrollEl(container);
    let top = 0;
    let writes = 0;
    Object.defineProperty(el, 'scrollHeight', { value: 1761, configurable: true });
    Object.defineProperty(el, 'clientHeight', { value: 212, configurable: true });
    Object.defineProperty(el, 'scrollTop', {
      get() { return top; },
      set(v: number) { top = v; writes += 1; },
      configurable: true,
    });
    setScrollMetrics(el, { scrollHeight: 1761, clientHeight: 212, scrollTop: 0 });
    userScrolls(el); // 用户上翻阅读
    writes = 0;

    await act(async () => {
      rerender(<ChatTab messages={answered} aiStatus="idle" onSend={() => {}} />);
      await new Promise((r) => setTimeout(r, 0));
    });

    expect(writes).toBe(0);
    vi.unstubAllGlobals();
  });
});
