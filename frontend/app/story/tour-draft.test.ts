/**
 * 导览编辑器草稿模型单测（ADR-0360 WP8）—— 纯函数层：结构操作 / 级联 /
 * 校验（后端规格上下限）/ 422 解析 / 回读比对 / 撤销栈 / 时长估算。
 */
import { describe, expect, it } from 'vitest';
import type { StoryMapSpecDto } from '@/lib/api/storymap';
import {
  addChapter,
  addKeyframeFromCamera,
  chapterKeyframes,
  compareSpecDraft,
  deleteChapter,
  deleteKeyframe,
  estimateNarrationDuration,
  historyDraft,
  initHistory,
  materializeDraft,
  moveChapter,
  narrationText,
  newChapterTemplate,
  parseSpecValidationError,
  pushHistory,
  redoHistory,
  setKeyframeCamera,
  undoHistory,
  UNDO_HISTORY_CAP,
  updateChapter,
  updateKeyframe,
  validateDraft,
} from './tour-draft';

function baseSpec(): StoryMapSpecDto {
  return {
    schema_version: '1.1',
    metadata: { title: '罗马一日', session_id: 's1' },
    chapters: [
      { id: 'tour-1', title: '斗兽场', narrative: '公元 80 年落成。', arc_role: 'introduction',
        image: 'https://img.example/colosseo.jpg', image_alt: '斗兽场' },
      { id: 'tour-2', title: '万神殿', narrative: '穹顶之光。', arc_role: 'focus_dissection' },
      { id: 'tour-3', title: '许愿池', narrative: '一枚硬币一个愿望。', arc_role: 'recommendation' },
    ],
    camera_keyframes: [
      { chapter_id: 'tour-1', t: 0, center: [12.4922, 41.8902], zoom: 16.5, pitch: 55, bearing: 30, easing: 'linear' },
      { chapter_id: 'tour-2', t: 0.5, center: [12.4768, 41.8986], zoom: 17, pitch: 50, bearing: -20 },
    ],
    linked_widgets: [
      { id: 'w1', kind: 'chart', title: '客流', chapter_id: 'tour-2', data: { kind: 'bar' } },
    ],
  };
}

describe('章节结构操作', () => {
  it('addChapter 追加且不影响既有章节', () => {
    const next = addChapter(baseSpec(), newChapterTemplate('tour-4', '新站点'));
    expect(next.chapters).toHaveLength(4);
    expect(next.chapters[3].id).toBe('tour-4');
    expect(next.chapters[0].title).toBe('斗兽场');
  });

  it('deleteChapter 级联：删章 + 删其关键帧 + 摘除指向它的 widget 引用（数据保留）', () => {
    const next = deleteChapter(baseSpec(), 'tour-2');
    expect(next.chapters.map((c) => c.id)).toEqual(['tour-1', 'tour-3']);
    expect(next.camera_keyframes?.map((k) => k.chapter_id)).toEqual(['tour-1']);
    expect(next.linked_widgets).toHaveLength(1);
    expect(next.linked_widgets?.[0].id).toBe('w1');
    expect(next.linked_widgets?.[0].chapter_id).toBe('');
    expect(next.linked_widgets?.[0].data).toEqual({ kind: 'bar' });
  });

  it('deleteChapter 同删该章解说词条（audio_narrative 级联），他章词条保留', () => {
    const spec = baseSpec() as StoryMapSpecDto & { audio_narrative?: Array<{ chapter_id: string; text: string }> };
    spec.audio_narrative = [
      { chapter_id: 'tour-1', text: '斗兽场解说' },
      { chapter_id: 'tour-2', text: '万神殿解说' },
    ];
    const next = deleteChapter(spec, 'tour-2') as typeof spec;
    expect(next.audio_narrative?.map((a) => a.chapter_id)).toEqual(['tour-1']);
  });

  it('estimateNarrationDuration 按码点计数（与后端 Python len 同口径）', () => {
    // 8 个扩展 B 汉字 = 8 码点 = 16 UTF-16 码元；ceil(8/4)=2（码点口径）
    expect(estimateNarrationDuration('𠀀𠀀𠀀𠀀𠀀𠀀𠀀𠀀')).toBe(2);
  });

  it('deleteChapter 不碰其他章节的 widget 引用', () => {
    const spec = baseSpec();
    spec.linked_widgets = [
      { id: 'w1', kind: 'chart', chapter_id: 'tour-2', data: {} },
      { id: 'w2', kind: 'kpi', chapter_id: 'tour-3', data: {} },
    ];
    const next = deleteChapter(spec, 'tour-2');
    expect(next.linked_widgets?.[0].chapter_id).toBe('');
    expect(next.linked_widgets?.[1].chapter_id).toBe('tour-3');
  });

  it('moveChapter 上移/下移且越界为恒等', () => {
    const moved = moveChapter(baseSpec(), 'tour-2', -1);
    expect(moved.chapters.map((c) => c.id)).toEqual(['tour-2', 'tour-1', 'tour-3']);
    expect(moveChapter(baseSpec(), 'tour-1', -1).chapters[0].id).toBe('tour-1');
    expect(moveChapter(baseSpec(), 'tour-3', 1).chapters[2].id).toBe('tour-3');
  });

  it('updateChapter 局部补丁', () => {
    const next = updateChapter(baseSpec(), 'tour-1', { title: '斗兽场遗迹' });
    expect(next.chapters[0].title).toBe('斗兽场遗迹');
    expect(next.chapters[1].title).toBe('万神殿');
  });
});

describe('关键帧操作', () => {
  it('chapterKeyframes 按章过滤并保持顺序', () => {
    const spec = baseSpec();
    spec.camera_keyframes = [
      { chapter_id: 'tour-1', t: 0, center: [1, 2], zoom: 5, pitch: 0, bearing: 0 },
      { chapter_id: 'tour-2', t: 0, center: [3, 4], zoom: 6, pitch: 0, bearing: 0 },
      { chapter_id: 'tour-1', t: 1, center: [5, 6], zoom: 7, pitch: 0, bearing: 0 },
    ];
    expect(chapterKeyframes(spec, 'tour-1')).toHaveLength(2);
    expect(chapterKeyframes(spec, 'tour-1')[1].t).toBe(1);
  });

  it('updateKeyframe 以章内序定位（跨章帧不串位）', () => {
    const next = updateKeyframe(baseSpec(), 'tour-2', 0, { zoom: 12 });
    expect(next.camera_keyframes?.[1].zoom).toBe(12);
    expect(next.camera_keyframes?.[0].zoom).toBe(16.5);
  });

  it('setKeyframeCamera 写入四相机参数', () => {
    const next = setKeyframeCamera(baseSpec(), 'tour-1', 0, {
      center: [116.4, 39.9], zoom: 10, pitch: 30, bearing: -90,
    });
    expect(next.camera_keyframes?.[0]).toMatchObject({
      center: [116.4, 39.9], zoom: 10, pitch: 30, bearing: -90,
    });
  });

  it('addKeyframeFromCamera 新建 t=0 落点帧（默认缓动）', () => {
    const spec = baseSpec();
    spec.chapters = spec.chapters.slice(0, 1);
    spec.camera_keyframes = [];
    const next = addKeyframeFromCamera(spec, 'tour-1', {
      center: [12.5, 41.9], zoom: 15, pitch: 45, bearing: 0,
    });
    expect(next.camera_keyframes).toHaveLength(1);
    expect(next.camera_keyframes?.[0]).toMatchObject({
      chapter_id: 'tour-1', t: 0, zoom: 15, pitch: 45, easing: 'ease_in_out',
    });
  });

  it('deleteKeyframe 以章内序删除', () => {
    const spec = baseSpec();
    spec.camera_keyframes = [
      { chapter_id: 'tour-1', t: 0, center: [1, 2], zoom: 5, pitch: 0, bearing: 0 },
      { chapter_id: 'tour-1', t: 1, center: [3, 4], zoom: 6, pitch: 0, bearing: 0 },
    ];
    const next = deleteKeyframe(spec, 'tour-1', 1);
    expect(next.camera_keyframes).toHaveLength(1);
    expect(next.camera_keyframes?.[0].center).toEqual([1, 2]);
  });
});

describe('validateDraft（后端规格上下限）', () => {
  it('合法规格零问题', () => {
    expect(validateDraft(baseSpec())).toEqual([]);
  });

  it('章节清空（<1）报问题', () => {
    const spec = baseSpec();
    spec.chapters = [];
    const issues = validateDraft(spec);
    expect(issues.some((i) => i.field === 'chapters')).toBe(true);
  });

  it('重复章节 id 报问题', () => {
    const spec = baseSpec();
    spec.chapters[1].id = 'tour-1';
    expect(validateDraft(spec).some((i) => i.field === 'id')).toBe(true);
  });

  it.each([
    ['zoom', 18.1, 'zoom'],
    ['zoom', -0.5, 'zoom'],
    ['pitch', 60.1, 'pitch'],
    ['bearing', 180.5, 'bearing'],
    ['t', 1.5, 't'],
  ] as Array<[string, number, string]>)('%s 越界 %j 报问题', (_label, value, field) => {
    const spec = baseSpec();
    (spec.camera_keyframes![0] as unknown as Record<string, unknown>)[field] = value;
    expect(validateDraft(spec).some((i) => i.field === field)).toBe(true);
  });

  it('关键帧引用未知章节报问题', () => {
    const spec = baseSpec();
    spec.camera_keyframes = [
      { chapter_id: 'ghost', t: 0, center: [1, 2], zoom: 5, pitch: 0, bearing: 0 },
    ];
    const issues = validateDraft(spec);
    expect(issues.some((i) => i.scope === 'general' && i.field === 'camera_keyframes')).toBe(true);
  });

  it('配图非 http(s) 报问题；https 放行', () => {
    const spec = baseSpec();
    spec.chapters[1].image = 'ftp://img.example/x.jpg';
    expect(validateDraft(spec).some((i) => i.field === 'image')).toBe(true);
    spec.chapters[1].image = 'HTTPS://img.example/x.jpg';
    expect(validateDraft(spec).some((i) => i.field === 'image')).toBe(false);
  });

  it('配图超长（>2048）报问题', () => {
    const spec = baseSpec();
    spec.chapters[1].image = `https://img.example/${'a'.repeat(2048)}`;
    expect(validateDraft(spec).some((i) => i.field === 'image')).toBe(true);
  });

  it('替代文本超长（>512）报问题', () => {
    const spec = baseSpec();
    spec.chapters[1].image_alt = 'x'.repeat(513);
    expect(validateDraft(spec).some((i) => i.field === 'image_alt')).toBe(true);
  });

  it('可见图层超 32 报问题', () => {
    const spec = baseSpec();
    spec.chapters[1].visible_layer_ids = Array.from({ length: 33 }, (_, i) => `ly-${i}`);
    expect(validateDraft(spec).some((i) => i.field === 'visible_layer_ids')).toBe(true);
  });

  it('时长为负报问题；空缺不报', () => {
    const spec = baseSpec();
    spec.chapters[1].duration_hint_s = -1;
    expect(validateDraft(spec).some((i) => i.field === 'duration_hint_s')).toBe(true);
    delete spec.chapters[1].duration_hint_s;
    expect(validateDraft(spec).some((i) => i.field === 'duration_hint_s')).toBe(false);
  });

  it('非法缓动报问题', () => {
    const spec = baseSpec();
    (spec.camera_keyframes![0] as unknown as Record<string, unknown>).easing = 'bounce';
    expect(validateDraft(spec).some((i) => i.field === 'easing')).toBe(true);
  });
});

describe('parseSpecValidationError（422 逐字段解析）', () => {
  it('chapters.<i>.<field> 定位回章节 id', () => {
    const issues = parseSpecValidationError(
      '1 validation error for StoryMapSpec\nchapters.0.image\n  Value error, chapter image must be an http(s) URL [type=value_error]',
      ['tour-1', 'tour-2'],
    );
    expect(issues).toHaveLength(1);
    expect(issues[0]).toMatchObject({ scope: 'chapter', chapterId: 'tour-1', field: 'image' });
    expect(issues[0].message).toContain('http(s) URL');
  });

  it('camera_keyframes.<i>.<field> 定位关键帧', () => {
    const issues = parseSpecValidationError(
      '1 validation error for StoryMapSpec\ncamera_keyframes.1.zoom\n  Input should be less than or equal to 18',
      [],
    );
    expect(issues[0]).toMatchObject({ scope: 'keyframe', keyframeIndex: 1, field: 'zoom' });
  });

  it('顶层 loc 进 general；无 loc 结构文本不解析（编辑器层兜底原样展示）', () => {
    expect(parseSpecValidationError('chapters\n  List should have at least 1 item', [])).toMatchObject([
      { scope: 'general' },
    ]);
    expect(parseSpecValidationError('story spec exceeds 524288 bytes budget', [])).toEqual([]);
    expect(parseSpecValidationError(undefined)).toEqual([]);
    expect(parseSpecValidationError('')).toEqual([]);
  });
});

describe('compareSpecDraft（保存后回读比对）', () => {
  it('逐字段一致 → null', () => {
    expect(compareSpecDraft(baseSpec(), baseSpec())).toBeNull();
  });

  it('回读注入 asset_revision 与空缺默认值不误报', () => {
    const sent = baseSpec();
    delete sent.camera_keyframes![1].easing;
    const received = JSON.parse(JSON.stringify(sent)) as StoryMapSpecDto;
    (received as unknown as Record<string, unknown>).asset_revision = 7;
    received.camera_keyframes![1].easing = 'ease_in_out';
    expect(compareSpecDraft(sent, received)).toBeNull();
  });

  it('null 与字段缺失等价（后端 exclude_none=False）', () => {
    const sent = baseSpec();
    delete sent.chapters[0].image;
    delete sent.chapters[0].image_alt;
    const received = JSON.parse(JSON.stringify(sent)) as unknown as {
      chapters: Array<Record<string, unknown>>;
      camera_keyframes: Array<Record<string, unknown>>;
    };
    received.chapters[0].image = null;
    received.chapters[0].image_alt = null;
    received.camera_keyframes = received.camera_keyframes.map((kf) => ({ ...kf, scene: null }));
    expect(compareSpecDraft(sent, received as unknown as StoryMapSpecDto)).toBeNull();
  });

  it('章节顺序变化被定位', () => {
    const received = baseSpec();
    const first = received.chapters[0];
    received.chapters[0] = received.chapters[1];
    received.chapters[1] = first;
    const mismatch = compareSpecDraft(baseSpec(), received);
    expect(mismatch).toContain('chapters');
  });

  it('回读为 null / 内容被改 → 不一致', () => {
    expect(compareSpecDraft(baseSpec(), null)).not.toBeNull();
    const received = baseSpec();
    received.chapters[0].title = '改过的标题';
    expect(compareSpecDraft(baseSpec(), received)).not.toBeNull();
  });
});

describe('时长估算（与后端 estimate_duration 同式）', () => {
  it('narrationText 剥 markdown 语法', () => {
    expect(narrationText('## 标题\n\n**加粗** 与 `代码`')).toBe('标题 加粗 与 代码');
  });

  it('estimateNarrationDuration 上下限 [2,120]', () => {
    expect(estimateNarrationDuration('')).toBe(2);
    expect(estimateNarrationDuration('x'.repeat(1000))).toBe(120);
    expect(estimateNarrationDuration('一二三四五六七八九十一二')).toBe(3); // 12 字 / 4 → ceil 3
  });

  it('materializeDraft 补空缺时长、保留显式值', () => {
    const spec = baseSpec();
    delete spec.chapters[0].duration_hint_s;
    spec.chapters[1].duration_hint_s = 7;
    const next = materializeDraft(spec);
    expect(next.chapters[0].duration_hint_s).toBe(3); // 「公元 80 年落成。」9 字 → ceil(9/4)=3
    expect(next.chapters[1].duration_hint_s).toBe(7);
  });
});

describe('撤销栈（有界快照）', () => {
  it('push/undo/redo 往返', () => {
    let h = initHistory(baseSpec());
    const v2 = addChapter(historyDraft(h), newChapterTemplate('x1', 'X1'));
    h = pushHistory(h, v2);
    const v3 = moveChapter(historyDraft(h), 'x1', -1);
    h = pushHistory(h, v3);
    expect(h.past).toHaveLength(2);
    h = undoHistory(h);
    expect(historyDraft(h).chapters[3].id).toBe('x1');
    h = undoHistory(h);
    expect(historyDraft(h).chapters).toHaveLength(3);
    expect(h.future).toHaveLength(2);
    h = redoHistory(h);
    expect(historyDraft(h).chapters).toHaveLength(4);
  });

  it('相同内容不重复进栈', () => {
    let h = initHistory(baseSpec());
    h = pushHistory(h, historyDraft(h));
    expect(h.past).toHaveLength(0);
  });

  it(`栈深帽 ${UNDO_HISTORY_CAP}（≥20 步要求）`, () => {
    let h = initHistory(baseSpec());
    for (let i = 0; i < UNDO_HISTORY_CAP + 10; i += 1) {
      h = pushHistory(h, addChapter(historyDraft(h), newChapterTemplate(`n${i}`, `N${i}`)));
    }
    expect(h.past).toHaveLength(UNDO_HISTORY_CAP);
    expect(h.past[0] !== h.present).toBe(true);
  });
});
