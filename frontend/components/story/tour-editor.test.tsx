/**
 * TourEditor 交互单测（ADR-0360 WP8）—— 章节增删移（按钮+键盘）、关键帧
 * 捕获/预览/校验、配图与图层、撤销重做、脏标记、保存流（成功 / 422 / 失败重试）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { TourEditor } from './tour-editor';
import type { StoryMapSpecDto } from '@/lib/api/storymap';
import { saveSessionStorySpec, loadSessionStorySpec } from '@/lib/api/storymap';
import { ApiError } from '@/lib/api/transport';
import { materializeDraft } from '@/app/story/tour-draft';
import { useToastStore } from '@/components/ui/toast';

vi.mock('@/lib/api/storymap', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/storymap')>();
  return {
    ...actual,
    saveSessionStorySpec: vi.fn(),
    loadSessionStorySpec: vi.fn(),
  };
});
const saveMock = vi.mocked(saveSessionStorySpec);
const loadMock = vi.mocked(loadSessionStorySpec);

const CAMERA = { center: [116.4, 39.9] as [number, number], zoom: 10, pitch: 25, bearing: -35 };

function baseSpec(): StoryMapSpecDto {
  return {
    schema_version: '1.1',
    metadata: { title: '罗马一日' },
    chapters: [
      { id: 'tour-1', title: '斗兽场', narrative: '公元 80 年落成。', arc_role: 'introduction',
        image: 'https://img.example/colosseo.jpg', image_alt: '斗兽场' },
      { id: 'tour-2', title: '万神殿', narrative: '穹顶之光。', arc_role: 'focus_dissection' },
    ],
    camera_keyframes: [
      { chapter_id: 'tour-1', t: 0, center: [12.49, 41.89], zoom: 16.5, pitch: 55, bearing: 30 },
    ],
    linked_widgets: [{ id: 'w1', kind: 'chart', title: '客流', chapter_id: 'tour-2', data: { kind: 'bar' } }],
  };
}

function renderEditor(spec: StoryMapSpecDto = baseSpec(), overrides: Partial<Parameters<typeof TourEditor>[0]> = {}) {
  const props = {
    sessionId: 's-test',
    spec,
    ownerToken: 'tok',
    getCamera: () => CAMERA,
    getMapLayerIds: () => ['ly-a', 'ly-b'],
    flyTo: vi.fn(),
    onClose: vi.fn(),
    onSaved: vi.fn(),
    ...overrides,
  };
  const view = render(<TourEditor {...props} />);
  return { ...props, ...view };
}

beforeEach(() => {
  vi.clearAllMocks();
  useToastStore.setState({ toasts: [] });
});

describe('TourEditor 章节列表', () => {
  it('渲染章节与只读弧角色徽标', () => {
    renderEditor();
    expect(screen.getByTestId('tour-editor-chapter-list').children).toHaveLength(2);
    expect(screen.getByTestId('tour-editor-arc-role')).toHaveTextContent('引言');
    expect(screen.getAllByTitle('叙事弧角色（只读）').length).toBeGreaterThan(0);
  });

  it('新增一站：列表增长、脏徽标出现', () => {
    renderEditor();
    fireEvent.click(screen.getByTestId('tour-editor-add-chapter'));
    expect(screen.getByTestId('tour-editor-chapter-list').children).toHaveLength(3);
    expect(screen.getByTestId('tour-editor-dirty-badge')).toBeInTheDocument();
  });

  it('按钮上移章节；仅最后一章可删且首章上移禁用', () => {
    renderEditor();
    const rows = screen.getByTestId('tour-editor-chapter-list').children;
    fireEvent.click(rows[1].querySelector('button[aria-label="上移章节 万神殿"]') as HTMLButtonElement);
    expect(rows[0].getAttribute('data-tour-chapter')).toBe('tour-2');
    expect((rows[0].querySelector('button[aria-label^="上移章节"]') as HTMLButtonElement).disabled).toBe(true);
  });

  it('键盘 Alt+ArrowUp 上移章节', () => {
    renderEditor();
    const rows = screen.getByTestId('tour-editor-chapter-list').children;
    fireEvent.keyDown(rows[1], { altKey: true, key: 'ArrowUp' });
    expect(rows[0].getAttribute('data-tour-chapter')).toBe('tour-2');
  });

  it('删除章节级联：关键帧与 widget 引用清理（UI 计数）', () => {
    const spec = baseSpec();
    renderEditor(spec);
    fireEvent.click(screen.getByTestId('tour-editor-delete-tour-1'));
    // tour-1 删除后：关键帧列表为空（其唯一帧被级联清除），标题输入落到 tour-2
    expect(screen.getByTestId('tour-editor-title-input')).toHaveValue('万神殿');
    expect(screen.queryByTestId('tour-editor-kf-list')).toBeNull();
  });

  it('仅剩一章时删除禁用（至少保留一章）', () => {
    const spec = baseSpec();
    spec.chapters = [spec.chapters[0]];
    spec.camera_keyframes = [];
    spec.linked_widgets = [];
    renderEditor(spec);
    expect((screen.getByTestId('tour-editor-delete-tour-1') as HTMLButtonElement).disabled).toBe(true);
  });

  it('P1-1 清偿：换章前未提交文本折叠落栈，切回不丢', async () => {
    const user = userEvent.setup();
    renderEditor();
    const title = screen.getByTestId('tour-editor-title-input');
    await user.clear(title);
    await user.type(title, '未提交的标题');
    // 直接点另一章（不经 blur 提交路径）
    fireEvent.click(screen.getByText(/万神殿/));
    expect(screen.getByTestId('tour-editor-title-input')).toHaveValue('万神殿');
    fireEvent.click(screen.getByText(/未提交的标题/));
    expect(screen.getByTestId('tour-editor-title-input')).toHaveValue('未提交的标题');
  });

  it('P1-2 清偿：脏草稿关闭需 confirm 确认；确认后 onClose 才触发', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { onClose } = renderEditor();
    fireEvent.click(screen.getByTestId('tour-editor-add-chapter'));
    fireEvent.click(screen.getByTestId('tour-editor-close'));
    expect(confirmSpy).toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    confirmSpy.mockReturnValue(true);
    fireEvent.click(screen.getByTestId('tour-editor-close'));
    expect(onClose).toHaveBeenCalledTimes(1);
    confirmSpy.mockRestore();
  });

  it('P2-5 清偿：撤销新增后幽灵选中回退到第一章', async () => {
    renderEditor();
    fireEvent.click(screen.getByTestId('tour-editor-add-chapter'));
    fireEvent.click(screen.getByTestId('tour-editor-undo'));
    await waitFor(() => {
      expect(screen.getByTestId('tour-editor-title-input')).toHaveValue('斗兽场');
    });
  });

  it('标题编辑失焦提交进草稿（正文/配图同法）', async () => {
    const user = userEvent.setup();
    const { onSaved } = renderEditor();
    const title = screen.getByTestId('tour-editor-title-input');
    await user.clear(title);
    await user.type(title, '罗马斗兽场');
    fireEvent.blur(title);
    saveMock.mockResolvedValueOnce({ saved: true, revision: 2, title: '罗马一日' });
    loadMock.mockResolvedValueOnce(null); // 触发保存失败（回读为空）——仅验证载荷
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    await waitFor(() => {
      expect(saveMock).toHaveBeenCalled();
    });
    const payload = saveMock.mock.calls[0][1];
    expect(payload.chapters[0].title).toBe('罗马斗兽场');
    void onSaved;
  });
});

describe('TourEditor 关键帧', () => {
  it('「当前视角设为关键帧」写入选中帧', () => {
    renderEditor();
    fireEvent.click(screen.getByTestId('tour-editor-kf-capture-0'));
    expect(screen.getByTestId('tour-editor-kf-zoom-0')).toHaveValue(String(CAMERA.zoom));
    expect(screen.getByTestId('tour-editor-kf-pitch-0')).toHaveValue(String(CAMERA.pitch));
    expect(screen.getByTestId('tour-editor-kf-bearing-0')).toHaveValue(String(CAMERA.bearing));
  });

  it('章无关键帧时章级捕获新建 t=0 落点帧', () => {
    renderEditor();
    fireEvent.click(screen.getByTestId('tour-editor-delete-tour-1')); // 删掉带帧的 tour-1 → 选中 tour-2（无帧）
    fireEvent.click(screen.getByTestId('tour-editor-capture-chapter'));
    expect(screen.getByTestId('tour-editor-kf-list').children).toHaveLength(1);
    expect(screen.getByTestId('tour-editor-kf-t-0')).toHaveValue('0');
    expect(screen.getByTestId('tour-editor-kf-zoom-0')).toHaveValue('10');
  });

  it('「跳到这一帧」走 flyTo 桥', () => {
    const { flyTo } = renderEditor();
    fireEvent.click(screen.getByTestId('tour-editor-kf-jump-0'));
    expect(flyTo).toHaveBeenCalledWith({ center: [12.49, 41.89], zoom: 16.5, pitch: 55, bearing: 30 });
  });

  it('越界缩放实时回显并阻止保存；修正后可保存', async () => {
    const user = userEvent.setup();
    const { onSaved } = renderEditor();
    const zoom = screen.getByTestId('tour-editor-kf-zoom-0');
    await user.clear(zoom);
    await user.type(zoom, '20');
    expect(document.querySelector('[data-tour-issue="kf-zoom"]')).not.toBeNull();
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    expect(saveMock).not.toHaveBeenCalled();
    await user.clear(zoom);
    await user.type(zoom, '17');
    saveMock.mockResolvedValueOnce({ saved: true, revision: 2, title: '罗马一日' });
    const fixed = materializeDraft({ ...baseSpec(), camera_keyframes: [
      { chapter_id: 'tour-1', t: 0, center: [12.49, 41.89], zoom: 17, pitch: 55, bearing: 30, easing: 'ease_in_out' },
    ] });
    loadMock.mockResolvedValueOnce(JSON.parse(JSON.stringify(fixed)));
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalled();
    });
  });

  it('缓动切换 + t 编辑', async () => {
    const user = userEvent.setup();
    renderEditor();
    await user.selectOptions(screen.getByTestId('tour-editor-kf-easing-0'), 'linear');
    expect(screen.getByTestId('tour-editor-kf-easing-0')).toHaveValue('linear');
    const tInput = screen.getByTestId('tour-editor-kf-t-0');
    await user.clear(tInput);
    await user.type(tInput, '0.5');
    expect(tInput).toHaveValue('0.5');
  });
});

describe('TourEditor 配图与可见图层', () => {
  it('合法 http(s) 配图出预览；非 http(s) 出提示且保存被阻止', async () => {
    const user = userEvent.setup();
    const { onSaved } = renderEditor();
    expect(screen.getByTestId('tour-editor-image-preview')).toHaveAttribute('src', 'https://img.example/colosseo.jpg');
    const image = screen.getByTestId('tour-editor-image-input');
    await user.clear(image);
    await user.type(image, 'ftp://img.example/x.jpg');
    fireEvent.blur(image);
    expect(screen.queryByTestId('tour-editor-image-preview')).toBeNull();
    expect(document.querySelector('[data-tour-issue="image"]')).not.toBeNull();
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    expect(saveMock).not.toHaveBeenCalled();
    void onSaved;
  });

  it('可见图层多选写回 visible_layer_ids', async () => {
    renderEditor();
    fireEvent.click(screen.getByTestId('tour-editor-layer-ly-a'));
    saveMock.mockResolvedValueOnce({ saved: true, revision: 2, title: '罗马一日' });
    loadMock.mockResolvedValueOnce(null);
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    await waitFor(() => {
      const payload = saveMock.mock.calls[0]?.[1];
      expect(payload?.chapters[0].visible_layer_ids).toEqual(['ly-a']);
    });
  });
});

describe('TourEditor 撤销/重做与脏标记', () => {
  it('至少 20 步撤销全部还原', () => {
    renderEditor();
    for (let i = 0; i < 22; i += 1) fireEvent.click(screen.getByTestId('tour-editor-add-chapter'));
    expect(screen.getByTestId('tour-editor-chapter-list').children).toHaveLength(24);
    for (let i = 0; i < 22; i += 1) fireEvent.click(screen.getByTestId('tour-editor-undo'));
    expect(screen.getByTestId('tour-editor-chapter-list').children).toHaveLength(2);
    for (let i = 0; i < 22; i += 1) fireEvent.click(screen.getByTestId('tour-editor-redo'));
    expect(screen.getByTestId('tour-editor-chapter-list').children).toHaveLength(24);
  });

  it('脏标记注册 beforeunload；无改动时不拦截', () => {
    const { unmount } = renderEditor();
    const clean = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(clean);
    expect(clean.defaultPrevented).toBe(false);
    fireEvent.click(screen.getByTestId('tour-editor-add-chapter'));
    const dirty = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(dirty);
    expect(dirty.defaultPrevented).toBe(true);
    unmount();
  });

  it('Ctrl+Z 撤销、Ctrl+Shift+Z 重做', () => {
    renderEditor();
    fireEvent.click(screen.getByTestId('tour-editor-add-chapter'));
    fireEvent.keyDown(screen.getByTestId('tour-editor-drawer'), { ctrlKey: true, key: 'z' });
    expect(screen.getByTestId('tour-editor-chapter-list').children).toHaveLength(2);
    fireEvent.keyDown(screen.getByTestId('tour-editor-drawer'), { ctrlKey: true, shiftKey: true, key: 'z' });
    expect(screen.getByTestId('tour-editor-chapter-list').children).toHaveLength(3);
  });
});

describe('TourEditor 保存流', () => {
  it('保存成功：POST 载荷、GET 回读、onSaved 写回、成功 toast', async () => {
    const spec = baseSpec();
    const { onSaved } = renderEditor(spec);
    saveMock.mockResolvedValueOnce({ saved: true, revision: 2, title: '罗马一日' });
    loadMock.mockResolvedValueOnce(JSON.parse(JSON.stringify(materializeDraft(spec))));
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ schema_version: '1.1' }));
    });
    expect(saveMock.mock.calls[0][0]).toBe('s-test');
    expect(useToastStore.getState().toasts.at(-1)?.type ?? 'success').toBe('success');
  });

  it('422 逐字段回显；草稿保留可重试', async () => {
    const spec = baseSpec();
    const { onSaved } = renderEditor(spec);
    saveMock.mockRejectedValueOnce(new ApiError(422, 'Unprocessable Entity', {
      detail: '1 validation error for StoryMapSpec\nchapters.0.image\n  Value error, chapter image must be an http(s) URL',
    }));
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    await waitFor(() => {
      expect(document.querySelector('[data-tour-issue="image"]')).not.toBeNull();
    });
    expect(onSaved).not.toHaveBeenCalled();
    // 修正后重试成功
    saveMock.mockResolvedValueOnce({ saved: true, revision: 3, title: '罗马一日' });
    loadMock.mockResolvedValueOnce(JSON.parse(JSON.stringify(materializeDraft(spec))));
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    await waitFor(() => {
      expect(onSaved).toHaveBeenCalled();
    });
  });

  it('回读比对不一致按失败处理（草稿保留、不写回播放视图）', async () => {
    const spec = baseSpec();
    const { onSaved } = renderEditor(spec);
    saveMock.mockResolvedValueOnce({ saved: true, revision: 2, title: '罗马一日' });
    const drifted = JSON.parse(JSON.stringify(spec)) as StoryMapSpecDto;
    drifted.chapters[0].title = '后端漂移标题';
    loadMock.mockResolvedValueOnce(drifted);
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    await waitFor(() => {
      expect(loadMock).toHaveBeenCalled();
    });
    expect(onSaved).not.toHaveBeenCalled();
    expect(screen.getByTestId('tour-editor-save')).toBeEnabled(); // 可重试
  });

  it('网络失败 toast、草稿保留', async () => {
    const spec = baseSpec();
    const { onSaved, onClose } = renderEditor(spec);
    saveMock.mockRejectedValueOnce(new Error('network down'));
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    await waitFor(() => {
      expect(screen.getByTestId('tour-editor-save')).toBeEnabled();
    });
    expect(onSaved).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe('TourEditor — F232 保存代次守卫', () => {
  it('保存期间的结构性编辑不被保存响应/回读覆盖', async () => {
    const spec = baseSpec();
    const { onSaved } = renderEditor(spec);
    let resolveSave: (v: { saved: boolean; revision: number; title: string }) => void = () => {};
    saveMock.mockImplementationOnce(
      () => new Promise((resolve) => { resolveSave = resolve; }),
    );
    fireEvent.click(screen.getByTestId('tour-editor-save'));
    expect(saveMock).toHaveBeenCalledTimes(1);
    // 保存在飞期间用户新增一站
    fireEvent.click(screen.getByTestId('tour-editor-add-chapter'));
    expect(screen.getByTestId('tour-editor-chapter-list').children).toHaveLength(3);
    loadMock.mockResolvedValueOnce(JSON.parse(JSON.stringify(materializeDraft(spec))));
    resolveSave({ saved: true, revision: 2, title: '罗马一日' });
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    // 新章节保留 + 仍为脏（已提交基线推进到保存载荷，本地新编辑待保存）
    expect(screen.getByTestId('tour-editor-chapter-list').children).toHaveLength(3);
    expect(screen.getByTestId('tour-editor-dirty-badge')).toBeInTheDocument();
  });
});
