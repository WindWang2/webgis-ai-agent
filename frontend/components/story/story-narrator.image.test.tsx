/**
 * StoryNarrator 章节配图渲染回归（Open-10 前置）。
 *
 * AC：故事卡片内真实缩略图成功加载、排版清晰、无破图占位符。
 * - imageUrl 存在 → 卡片渲染 <img>（lazy、正确 src/alt）；
 * - 缺省 → 无 img 节点；
 * - 加载失败（onError）→ 整图隐藏（浏览器原生破图占位零容忍）。
 */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render } from '@testing-library/react';
import React from 'react';

import { StoryNarrator, type NarratorChapter } from './story-narrator';

vi.mock('@/lib/utils/logger', () => ({
  devOnly: { log: vi.fn(), warn: vi.fn(), error: vi.fn() },
  safeError: vi.fn(),
}));

function renderNarrator(chapters: NarratorChapter[]) {
  return render(
    <StoryNarrator
      chapters={chapters}
      activeId={chapters[0]?.id ?? null}
      onActiveChange={() => {}}
      ariaLabel="故事章节"
    />,
  );
}

describe('StoryNarrator chapter images', () => {
  it('renders an img with src/alt when imageUrl is present', () => {
    const { container } = renderNarrator([
      {
        id: 'ch-1',
        title: '罗马斗兽场',
        text: '正文',
        imageUrl: 'https://upload.wikimedia.org/wikipedia/commons/thumb/x/320px-Colosseo.jpg',
        imageAlt: '罗马斗兽场外观',
      },
    ]);
    const img = container.querySelector('img[data-story-image]') as HTMLImageElement | null;
    expect(img).not.toBeNull();
    expect(img?.getAttribute('src')).toContain('320px-Colosseo.jpg');
    expect(img?.getAttribute('alt')).toBe('罗马斗兽场外观');
    expect(img?.getAttribute('loading')).toBe('lazy');
  });

  it('renders no img when imageUrl is absent', () => {
    const { container } = renderNarrator([
      { id: 'ch-1', title: '无图章', text: '正文' },
    ]);
    expect(container.querySelector('img[data-story-image]')).toBeNull();
  });

  it('hides the image entirely on load error (no broken placeholder)', () => {
    const { container } = renderNarrator([
      {
        id: 'ch-1',
        title: '裂图章',
        text: '正文',
        imageUrl: 'https://example.com/broken.jpg',
      },
    ]);
    const img = container.querySelector('img[data-story-image]') as HTMLImageElement;
    expect(img).not.toBeNull();
    fireEvent.error(img);
    expect(container.querySelector('img[data-story-image]')).toBeNull();
  });

  it('falls back to chapter title as alt when imageAlt absent', () => {
    const { container } = renderNarrator([
      {
        id: 'ch-1',
        title: '万神殿',
        text: '正文',
        imageUrl: 'https://upload.wikimedia.org/x.jpg',
      },
    ]);
    const img = container.querySelector('img[data-story-image]');
    expect(img?.getAttribute('alt')).toBe('万神殿');
  });
});
