'use client';

/**
 * StoryMap 导览编辑器（ADR-0360）—— 会话属主专用的抽屉编辑面。
 *
 * 编辑范围见 planning/GOAL-20261222-P3-STORYMAP-TOUR-EDITOR/PLAN.md：
 * 章节顺序/标题/正文/时长/配图/可见图层/关键帧（t + 相机 + easing）；
 * linked_widgets 数据、audio_narrative、metadata、arc_role、scene 只读。
 * 保存走既有 POST /storymap/sessions/{id}/spec（覆盖式、revision 单调 +1），
 * 不新增 mutating 端点；成功后 GET 回读逐字段比对（compareSpecDraft）。
 * 撤销/重做为有界快照栈（≥20 步，帽 50）；脏标记 + beforeunload 提示。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown, ArrowUp, Camera, Crosshair, ImageOff, Layers, ListOrdered, Redo2, Trash2, Undo2, X } from 'lucide-react';
import { useT } from '@/lib/i18n/useT';
import { useToastStore } from '@/components/ui/toast';
import { describeApiError, isApiError } from '@/lib/api/transport';
import { loadSessionStorySpec, saveSessionStorySpec, type CameraKeyframeDto, type StoryMapSpecDto } from '@/lib/api/storymap';
import {
  addChapter,
  addKeyframeFromCamera,
  chapterKeyframes,
  compareSpecDraft,
  deleteChapter,
  deleteKeyframe,
  EASINGS,
  historyDraft,
  initHistory,
  materializeDraft,
  moveChapter,
  newChapterTemplate,
  parseSpecValidationError,
  pushHistory,
  redoHistory,
  setKeyframeCamera,
  undoHistory,
  updateChapter,
  updateKeyframe,
  validateDraft,
  type DraftIssue,
  type MapCamera,
  type UndoHistory,
} from '@/app/story/tour-draft';

export interface TourEditorProps {
  sessionId: string;
  spec: StoryMapSpecDto;
  ownerToken: string | null;
  /** 当前内嵌地图相机（「当前视角设为关键帧」数据源）；地图未就绪返回 null。 */
  getCamera: () => MapCamera | null;
  /** 当前地图图层列表（可见图层多选数据源）。 */
  getMapLayerIds: () => string[];
  /** 「跳到这一帧」预览（复用既有 fly_to 命令通道）。 */
  flyTo: (camera: MapCamera) => void;
  onClose: () => void;
  /** 保存成功且回读比对一致后，把回读规格写回播放视图。 */
  onSaved: (spec: StoryMapSpecDto) => void;
}

interface TextEdits {
  title: string;
  narrative: string;
  image: string;
  imageAlt: string;
}

function editsOf(chapter: StoryMapSpecDto['chapters'][number] | undefined): TextEdits {
  return {
    title: chapter?.title ?? '',
    narrative: chapter?.narrative ?? '',
    image: chapter?.image ?? '',
    imageAlt: chapter?.image_alt ?? '',
  };
}

function chapterOf(draft: StoryMapSpecDto, id: string | null): StoryMapSpecDto['chapters'][number] | undefined {
  return id ? draft.chapters.find((c) => c.id === id) : undefined;
}

/**
 * 数值输入框（草稿值 + 本地原始串双轨）：受控直写会在「0.」等中间态被
 * React 受控复原吃掉字符，这里本地串跟随键入、可解析才提交，外部草稿
 * 变化（撤销/捕获相机/换章）以渲染期同步覆盖回本地串。
 */
function NumberField(props: {
  testid: string;
  ariaLabel: string;
  value: number | undefined;
  onCommit: (n: number) => void;
  onClear?: () => void;
  className?: string;
}): React.ReactElement {
  const { value, onCommit } = props;
  const [raw, setRaw] = useState(() => (value === undefined ? '' : String(value)));
  const [synced, setSynced] = useState(value);
  if (value !== synced) {
    setRaw(value === undefined ? '' : String(value));
    setSynced(value);
  }
  return (
    <input
      data-testid={props.testid}
      inputMode="decimal"
      aria-label={props.ariaLabel}
      value={raw}
      onChange={(e) => {
        const next = e.target.value;
        setRaw(next);
        if (next.trim() === '') {
          // 无 onClear 语义的必填数值（t/zoom/pitch/bearing）：清空为「待编辑」
          // 中间态，草稿仍持最后合法值；失焦时回显草稿值（rest 态视觉/数据一致，
          // 且不打断全选重输——review P3-5）。
          if (props.onClear) props.onClear();
          return;
        }
        const num = parseFloat(next);
        if (!Number.isNaN(num)) onCommit(num);
      }}
      onBlur={() => setRaw(value === undefined ? '' : String(value))}
      className={props.className ?? 'w-16 rounded-sm border border-edge-subtle bg-surface-raised px-1 py-0.5 text-body-sm text-ink outline-none'}
    />
  );
}

export function TourEditor(props: TourEditorProps): React.ReactElement {
  const { sessionId, spec, ownerToken, getCamera, getMapLayerIds, flyTo, onClose, onSaved } = props;
  const t = useT('story');

  /** arc_role → 静态 i18n 键（全字面量；i18n 动态键棘轮零拼接点）。 */
  const arcLabel = useCallback((arc: string): string => {
    switch (arc) {
      case 'introduction': return t('editorArcintroduction');
      case 'macro_situation': return t('editorArcmacro_situation');
      case 'focus_dissection': return t('editorArcfocus_dissection');
      case 'dynamic_simulation': return t('editorArcdynamic_simulation');
      case 'recommendation': return t('editorArcrecommendation');
      default: return arc;
    }
  }, [t]);

  const [history, setHistory] = useState<UndoHistory>(() => initHistory(spec));
  const draft = useMemo(() => historyDraft(history), [history]);
  // 文本输入的未提交编辑（提交点 = 换章 / 保存 / 撤销重做 / 结构操作 / 失焦）。
  const [edits, setEdits] = useState<TextEdits>(() => editsOf(spec.chapters[0]));
  const [selectedId, setSelectedId] = useState<string | null>(spec.chapters[0]?.id ?? null);
  const [selectedKf, setSelectedKf] = useState(0);
  const [savedSnapshot, setSavedSnapshot] = useState(() => JSON.stringify(spec));
  const [saving, setSaving] = useState(false);
  const [serverIssues, setServerIssues] = useState<DraftIssue[]>([]);
  const [layerIds, setLayerIds] = useState<string[]>(() => getMapLayerIds());
  /** F232：保存代次守卫 —— 保存在飞期间的最新生效草稿（回读落地前比对）。 */
  const latestEffectiveJsonRef = useRef('');

  /** 生效草稿 = 历史栈草稿 + 未提交文本编辑（单一事实源，避免闭包陈旧）。 */
  const effective = useMemo(() => {
    const chapter = chapterOf(draft, selectedId);
    if (!chapter) return draft;
    const base = editsOf(chapter);
    if (
      base.title === edits.title &&
      base.narrative === edits.narrative &&
      base.image === edits.image &&
      base.imageAlt === edits.imageAlt
    ) {
      return draft;
    }
    return updateChapter(draft, chapter.id, {
      title: edits.title,
      narrative: edits.narrative,
      image: edits.image.trim() === '' ? undefined : edits.image.trim(),
      image_alt: edits.imageAlt.trim() === '' ? undefined : edits.imageAlt.trim(),
    });
  }, [draft, edits, selectedId]);

  const dirty = JSON.stringify(effective) !== savedSnapshot;
  latestEffectiveJsonRef.current = JSON.stringify(effective);
  const selectedChapter = chapterOf(effective, selectedId);
  const keyframes = useMemo(
    () => (selectedId ? chapterKeyframes(effective, selectedId) : []),
    [effective, selectedId],
  );
  const kfIndex = Math.min(selectedKf, Math.max(0, keyframes.length - 1));
  const liveIssues = useMemo(() => validateDraft(effective), [effective]);
  const allIssues = useMemo(() => [...liveIssues, ...serverIssues], [liveIssues, serverIssues]);

  useEffect(() => {
    setLayerIds(getMapLayerIds());
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 图层列表随选中章节刷新；地图样式变化由「刷新」兜底
  }, [selectedId]);

  // P2-5（review 清偿）：撤销/重做跨结构操作后 selectedId 可能指向已不存在的
  // 章节（幽灵选中）——回退到第一章，避免以幽灵 id 造出「引用未知章节」的关键帧。
  useEffect(() => {
    if (selectedId && !draft.chapters.some((c) => c.id === selectedId)) {
      const fallback = draft.chapters[0]?.id ?? null;
      setSelectedId(fallback);
      setSelectedKf(0);
      // 同步复位待提交文本：否则被删章的 pending 编辑会折到回退章节上
      setEdits(editsOf(chapterOf(draft, fallback)));
    }
  }, [draft, selectedId]);

  // 脏标记：离开页面前提示（刷新 / 关闭 / 外链）。
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent): void => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  /** 结构变更加一步历史（待提交文本一并折叠落栈）。 */
  const apply = useCallback(
    (mutate: (base: StoryMapSpecDto) => StoryMapSpecDto): void => {
      setHistory((h) => pushHistory(h, mutate(effective)));
      setServerIssues([]);
    },
    [effective],
  );

  const resetEdits = useCallback((next: StoryMapSpecDto, id: string | null): void => {
    setEdits(editsOf(chapterOf(next, id)));
  }, []);

  const undo = useCallback((): void => {
    setHistory((h) => {
      const next = undoHistory(h);
      if (next !== h) resetEdits(historyDraft(next), selectedId);
      return next;
    });
    setServerIssues([]);
  }, [resetEdits, selectedId]);

  const redo = useCallback((): void => {
    setHistory((h) => {
      const next = redoHistory(h);
      if (next !== h) resetEdits(historyDraft(next), selectedId);
      return next;
    });
    setServerIssues([]);
  }, [resetEdits, selectedId]);

  const selectChapter = useCallback(
    (id: string): void => {
      // P1-1（review 清偿）：切换前把旧章未提交文本折叠落栈（identity 变更才进栈），
      // 否则切走再切回会静默丢失输入。
      if (id !== selectedId) apply((base) => base);
      setSelectedId(id);
      setSelectedKf(0);
      setEdits(editsOf(chapterOf(effective, id)));
    },
    [apply, effective, selectedId],
  );

  const addStop = useCallback((): void => {
    const existing = new Set(effective.chapters.map((c) => c.id));
    let id = `chapter-${Date.now().toString(36)}`;
    let n = 1;
    while (existing.has(id)) id = `chapter-${Date.now().toString(36)}-${n++}`;
    const chapter = newChapterTemplate(id, t('editorNewChapterTitle'));
    apply((base) => addChapter(base, chapter));
    setSelectedId(id);
    setSelectedKf(0);
    setEdits(editsOf(chapter));
  }, [apply, effective.chapters, t]);

  const removeStop = useCallback(
    (id: string): void => {
      if (effective.chapters.length <= 1) return; // 至少保留一章
      const fallbackId = effective.chapters.find((c) => c.id !== id)?.id ?? null;
      apply((base) => deleteChapter(base, id));
      if (selectedId === id) {
        setSelectedId(fallbackId);
        setSelectedKf(0);
        setEdits(editsOf(chapterOf(effective, fallbackId)));
      }
    },
    [apply, effective, selectedId],
  );

  const moveStop = useCallback(
    (id: string, delta: -1 | 1): void => {
      apply((base) => moveChapter(base, id, delta));
    },
    [apply],
  );

  /** 章级「当前视角设为关键帧」：有帧写选中帧，无帧新建 t=0 落点帧。 */
  const captureCamera = useCallback(
    (kfAt: number | null): void => {
      if (!selectedId) return;
      const camera = getCamera();
      if (!camera) {
        useToastStore.getState().addToast(t('editorMapNotReady'), 'warning');
        return;
      }
      apply((base) => {
        const kfs = chapterKeyframes(base, selectedId);
        return kfAt === null || kfs.length === 0
          ? addKeyframeFromCamera(base, selectedId, camera)
          : setKeyframeCamera(base, selectedId, Math.min(kfAt, kfs.length - 1), camera);
      });
    },
    [apply, getCamera, selectedId, t],
  );

  const jumpToFrame = useCallback(
    (kf: CameraKeyframeDto): void => {
      flyTo({ center: [kf.center[0], kf.center[1]], zoom: kf.zoom, pitch: kf.pitch, bearing: kf.bearing });
    },
    [flyTo],
  );

  const toggleLayer = useCallback(
    (layerId: string): void => {
      if (!selectedChapter) return;
      const current = selectedChapter.visible_layer_ids ?? [];
      const next = current.includes(layerId) ? current.filter((l) => l !== layerId) : [...current, layerId];
      apply((base) => updateChapter(base, selectedChapter.id, { visible_layer_ids: next }));
    },
    [apply, selectedChapter],
  );

  /** 保存：先行校验 → 既有 POST → GET 回读逐字段比对 → 同步播放视图。 */
  const handleSave = useCallback(async (): Promise<void> => {
    if (saving) return;
    const base = effective; // 未提交文本一并折叠进保存载荷
    const baseJson = JSON.stringify(base);
    const issuesNow = validateDraft(base);
    if (issuesNow.length > 0) {
      setServerIssues([]);
      return; // 活动校验问题已实时回显；直接阻止保存
    }
    const payload = materializeDraft(base);
    setSaving(true);
    setServerIssues([]);
    try {
      await saveSessionStorySpec(sessionId, payload, { ownerToken });
      const readBack = await loadSessionStorySpec(sessionId, { ownerToken });
      if (!readBack) {
        useToastStore.getState().addToast(t('editorSaveFailed'), 'error');
        return;
      }
      const mismatch = compareSpecDraft(payload, readBack);
      if (mismatch) {
        useToastStore.getState().addToast(t('editorSaveMismatch', { detail: mismatch }), 'error');
        return; // 回读不一致按保存失败处理：草稿保留
      }
      const synced = JSON.stringify(payload);
      // F232：保存代次守卫 —— 保存期间用户继续编辑时，回读/保存基线绝不覆盖
      // 新草稿（否则编辑被静默回滚）；仅推进已提交基线，脏标记保持。
      const editedDuringSave = latestEffectiveJsonRef.current !== baseJson;
      if (!editedDuringSave) {
        setHistory((h) => ({ ...h, present: synced, future: [] }));
      }
      setSavedSnapshot(synced);
      useToastStore.getState().addToast(t('editorSavedToast'), 'success');
      onSaved(readBack);
    } catch (err) {
      if (isApiError(err) && err.status === 422) {
        const body = err.body as { detail?: unknown; message?: unknown } | null;
        const text = body?.detail ?? body?.message;
        const parsed = parseSpecValidationError(text, base.chapters.map((c) => c.id));
        // 422：草稿保留、逐字段回显，可修正后重试
        setServerIssues(parsed.length > 0 ? parsed : [{ scope: 'general', message: String(text ?? '422') }]);
        return;
      }
      useToastStore.getState().addToast(describeApiError(err, t('editorSaveFailed')), 'error');
    } finally {
      setSaving(false);
    }
  }, [effective, onSaved, ownerToken, saving, sessionId, t]);

  const close = useCallback((): void => {
    // D9（review P1-2 清偿）：脏草稿关闭前确认——未提交编辑不静默丢弃。
    if (dirty && typeof window !== 'undefined' && !window.confirm(t('editorCloseDirtyConfirm'))) return;
    onClose();
  }, [dirty, onClose, t]);

  const issuesFor = useCallback(
    (pred: (i: DraftIssue) => boolean): string[] => allIssues.filter(pred).map((i) => i.message),
    [allIssues],
  );

  const chapterIssues = useCallback(
    (field: string): string[] =>
      issuesFor((i) => i.scope === 'chapter' && i.chapterId === selectedId && i.field === field),
    [issuesFor, selectedId],
  );

  const kfIssues = useCallback(
    (field: string): string[] =>
      issuesFor((i) => i.scope === 'keyframe' && i.chapterId === selectedId && i.keyframeIndex === kfIndex && i.field === field),
    [issuesFor, kfIndex, selectedId],
  );

  const generalIssues = allIssues.filter((i) => i.scope === 'general');
  const layerCapReached = (selectedChapter?.visible_layer_ids?.length ?? 0) >= 32;

  return (
    <div
      data-testid="tour-editor-drawer"
      role="dialog"
      aria-label={t('editorTitle')}
      className="absolute inset-y-0 right-0 z-40 flex w-[360px] max-w-[100vw] flex-col border-l border-edge-subtle bg-surface-panel shadow-[-20px_0_40px_rgba(0,0,0,0.5)] xl:w-[420px]"
      onKeyDown={(e) => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.shiftKey) {
          e.preventDefault();
          undo();
        } else if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'y' || (e.key.toLowerCase() === 'z' && e.shiftKey))) {
          e.preventDefault();
          redo();
        }
      }}
    >
      <div className="flex items-center justify-between border-b border-edge-subtle px-3 py-2">
        <h2 className="text-caption font-semibold uppercase tracking-wide text-status-info">{t('editorTitle')}</h2>
        <div className="flex items-center gap-1">
          {dirty ? (
            <span data-testid="tour-editor-dirty-badge" className="rounded-full border border-status-warning-border px-2 py-0.5 text-meta text-status-warning">
              {t('editorDirtyBadge')}
            </span>
          ) : null}
          <button
            type="button"
            data-testid="tour-editor-undo"
            aria-label={t('editorUndo')}
            title={t('editorUndo')}
            onClick={undo}
            disabled={history.past.length === 0}
            className="touch-target rounded-md p-1.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-status-info disabled:opacity-30"
          >
            <Undo2 className="h-4 w-4" />
          </button>
          <button
            type="button"
            data-testid="tour-editor-redo"
            aria-label={t('editorRedo')}
            title={t('editorRedo')}
            onClick={redo}
            disabled={history.future.length === 0}
            className="touch-target rounded-md p-1.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-status-info disabled:opacity-30"
          >
            <Redo2 className="h-4 w-4" />
          </button>
          <button
            type="button"
            data-testid="tour-editor-save"
            aria-label={t('editorSave')}
            title={t('editorSave')}
            onClick={() => void handleSave()}
            disabled={saving}
            className="touch-target rounded-md border border-status-info-border px-2 py-1 text-meta text-status-info transition-colors hover:bg-surface-hover disabled:opacity-40"
          >
            {saving ? t('editorSaving') : t('editorSave')}
          </button>
          <button
            type="button"
            data-testid="tour-editor-close"
            aria-label={t('editorCloseAria')}
            title={t('editorCloseAria')}
            onClick={close}
            className="touch-target rounded-md p-1.5 text-ink-muted transition-colors hover:bg-surface-hover hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {generalIssues.length > 0 ? (
        <div role="alert" aria-label={t('editorIssuesTitle')} data-testid="tour-editor-general-issues" className="border-b border-status-critical-border bg-status-critical-soft px-3 py-2">
          {generalIssues.map((i, idx) => (
            <p key={idx} className="text-meta text-status-critical">{i.message}</p>
          ))}
        </div>
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {/* 章节列表 */}
        <section aria-label={t('editorChapterListAria')} className="pb-3">
          <div className="flex items-center justify-between pb-1">
            <h3 className="flex items-center gap-1 text-meta font-medium uppercase tracking-wide text-ink-muted">
              <ListOrdered className="h-3.5 w-3.5" /> {t('editorChapterListAria')}
            </h3>
            <button
              type="button"
              data-testid="tour-editor-add-chapter"
              onClick={addStop}
              className="touch-target rounded-md border border-edge-subtle px-2 py-0.5 text-meta text-status-info transition-colors hover:bg-surface-hover"
            >
              + {t('editorAddChapter')}
            </button>
          </div>
          <ul data-testid="tour-editor-chapter-list" className="space-y-1">
            {effective.chapters.map((ch, index) => (
              <li
                key={ch.id}
                data-tour-chapter={ch.id}
                tabIndex={0}
                aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
                onClick={() => selectChapter(ch.id)}
                onKeyDown={(e) => {
                  if (e.altKey && e.key === 'ArrowUp') {
                    e.preventDefault();
                    moveStop(ch.id, -1);
                  } else if (e.altKey && e.key === 'ArrowDown') {
                    e.preventDefault();
                    moveStop(ch.id, 1);
                  }
                }}
                className={`flex cursor-pointer items-center gap-1 rounded-md px-1.5 py-1 ${
                  ch.id === selectedId ? 'bg-surface-hover text-ink' : 'text-ink-secondary hover:bg-surface-hover'
                }`}
              >
                <span className="min-w-0 flex-1 truncate text-body-sm">
                  {index + 1}. {ch.title}
                </span>
                <span className="rounded-full border border-edge-subtle px-1.5 py-0 text-meta text-ink-muted" title={t('editorArcRoleReadonly')}>
                  {arcLabel(ch.arc_role)}
                </span>
                <button
                  type="button"
                  aria-label={t('editorMoveUpAria', { title: ch.title })}
                  disabled={index === 0}
                  onClick={(e) => {
                    e.stopPropagation();
                    moveStop(ch.id, -1);
                  }}
                  className="touch-target rounded-sm p-1 text-ink-muted hover:text-ink disabled:opacity-30"
                >
                  <ArrowUp size={12} aria-hidden />
                </button>
                <button
                  type="button"
                  aria-label={t('editorMoveDownAria', { title: ch.title })}
                  disabled={index === effective.chapters.length - 1}
                  onClick={(e) => {
                    e.stopPropagation();
                    moveStop(ch.id, 1);
                  }}
                  className="touch-target rounded-sm p-1 text-ink-muted hover:text-ink disabled:opacity-30"
                >
                  <ArrowDown size={12} aria-hidden />
                </button>
                <button
                  type="button"
                  data-testid={`tour-editor-delete-${ch.id}`}
                  aria-label={t('editorDeleteChapterAria', { title: ch.title })}
                  disabled={effective.chapters.length <= 1}
                  onClick={(e) => {
                    e.stopPropagation();
                    removeStop(ch.id);
                  }}
                  className="touch-target rounded-sm p-1 text-ink-muted hover:text-status-critical disabled:opacity-30"
                >
                  <Trash2 size={12} aria-hidden />
                </button>
              </li>
            ))}
          </ul>
        </section>

        {/* 选中章节表单 */}
        {selectedChapter ? (
          <section aria-label={t('editorSectionChapter')} className="space-y-2 border-t border-edge-subtle pt-3">
            <label className="block">
              <span className="text-meta text-ink-muted">{t('editorTitleField')}</span>
              <input
                data-testid="tour-editor-title-input"
                value={edits.title}
                onChange={(e) => setEdits((cur) => ({ ...cur, title: e.target.value }))}
                onBlur={() => setEdits((cur) => ({ ...cur, title: cur.title }))}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
                }}
                className="mt-0.5 w-full rounded-md border border-edge-subtle bg-surface-raised px-2 py-1 text-body-sm text-ink outline-none focus:border-status-info"
              />
              {chapterIssues('title').map((msg, idx) => (
                <p key={idx} data-tour-issue="title" className="text-meta text-status-critical">{msg}</p>
              ))}
            </label>
            <label className="block">
              <span className="text-meta text-ink-muted">{t('editorNarrativeField')}</span>
              <textarea
                data-testid="tour-editor-narrative-input"
                rows={4}
                value={edits.narrative}
                onChange={(e) => setEdits((cur) => ({ ...cur, narrative: e.target.value }))}
                className="mt-0.5 w-full rounded-md border border-edge-subtle bg-surface-raised px-2 py-1 text-body-sm text-ink outline-none focus:border-status-info"
              />
            </label>
            <div>
              <span className="text-meta text-ink-muted">{t('editorDurationField')}</span>
              <NumberField
                testid="tour-editor-duration-input"
                ariaLabel={t('editorDurationField')}
                value={selectedChapter.duration_hint_s}
                onCommit={(n) => apply((base) => updateChapter(base, selectedChapter.id, { duration_hint_s: n }))}
                onClear={() => apply((base) => updateChapter(base, selectedChapter.id, { duration_hint_s: undefined }))}
                className="mt-0.5 w-full rounded-md border border-edge-subtle bg-surface-raised px-2 py-1 text-body-sm text-ink outline-none focus:border-status-info"
              />
              <span className="mt-0.5 block text-meta text-ink-muted">{t('editorDurationAuto')}</span>
              {chapterIssues('duration_hint_s').map((msg, idx) => (
                <p key={idx} data-tour-issue="duration_hint_s" className="text-meta text-status-critical">{msg}</p>
              ))}
            </div>
            <p className="text-meta text-ink-muted">
              {t('editorArcRoleReadonly')}: <span data-testid="tour-editor-arc-role">{arcLabel(selectedChapter.arc_role)}</span>
            </p>

            {/* 配图（http(s) + 长度上限与后端同门）+ 预览 */}
            <label className="block">
              <span className="text-meta text-ink-muted">{t('editorImageField')}</span>
              <input
                data-testid="tour-editor-image-input"
                value={edits.image}
                onChange={(e) => setEdits((cur) => ({ ...cur, image: e.target.value }))}
                placeholder="https://…"
                className="mt-0.5 w-full rounded-md border border-edge-subtle bg-surface-raised px-2 py-1 text-body-sm text-ink outline-none focus:border-status-info"
              />
              {chapterIssues('image').map((msg, idx) => (
                <p key={idx} data-tour-issue="image" className="text-meta text-status-critical">{msg}</p>
              ))}
            </label>
            {edits.image.trim() !== '' && /^https?:\/\//i.test(edits.image.trim()) ? (
              // eslint-disable-next-line @next/next/no-img-element -- 外部公开图源直取（与播放视图同口径）
              <img
                data-testid="tour-editor-image-preview"
                src={edits.image.trim()}
                alt={edits.imageAlt || selectedChapter.title}
                className="max-h-32 w-full rounded-md border border-edge-subtle object-cover"
              />
            ) : null}
            {edits.image.trim() !== '' && !/^https?:\/\//i.test(edits.image.trim()) ? (
              <p data-tour-image-fallback className="flex items-center gap-1 text-meta text-status-warning">
                <ImageOff className="h-3.5 w-3.5" /> {t('editorImageInvalidHint')}
              </p>
            ) : null}
            <label className="block">
              <span className="text-meta text-ink-muted">{t('editorImageAltField')}</span>
              <input
                data-testid="tour-editor-image-alt-input"
                value={edits.imageAlt}
                onChange={(e) => setEdits((cur) => ({ ...cur, imageAlt: e.target.value }))}
                className="mt-0.5 w-full rounded-md border border-edge-subtle bg-surface-raised px-2 py-1 text-body-sm text-ink outline-none focus:border-status-info"
              />
              {chapterIssues('image_alt').map((msg, idx) => (
                <p key={idx} data-tour-issue="image_alt" className="text-meta text-status-critical">{msg}</p>
              ))}
            </label>

            {/* 可见图层（当前地图图层列表多选） */}
            <div>
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1 text-meta text-ink-muted">
                  <Layers className="h-3.5 w-3.5" /> {t('editorLayersField')}
                </span>
                <button
                  type="button"
                  data-testid="tour-editor-layers-refresh"
                  onClick={() => setLayerIds(getMapLayerIds())}
                  className="touch-target rounded-sm px-1.5 py-0.5 text-meta text-ink-muted hover:bg-surface-hover hover:text-ink"
                >
                  {t('editorLayersRefresh')}
                </button>
              </div>
              {layerIds.length === 0 ? (
                <p className="text-meta text-ink-muted">{t('editorLayersEmpty')}</p>
              ) : (
                <ul className="mt-1 max-h-32 space-y-0.5 overflow-y-auto rounded-md border border-edge-subtle p-1">
                  {layerIds.map((layerId) => {
                    const checked = (selectedChapter.visible_layer_ids ?? []).includes(layerId);
                    return (
                      <li key={layerId}>
                        <label className="flex items-center gap-1.5 rounded-sm px-1 py-0.5 text-body-sm text-ink-secondary hover:bg-surface-hover">
                          <input
                            type="checkbox"
                            data-testid={`tour-editor-layer-${layerId}`}
                            checked={checked}
                            disabled={!checked && layerCapReached}
                            onChange={() => toggleLayer(layerId)}
                          />
                          <span className="min-w-0 truncate">{layerId}</span>
                        </label>
                      </li>
                    );
                  })}
                </ul>
              )}
              {layerCapReached ? <p className="text-meta text-status-warning">{t('editorLayersCap')}</p> : null}
              {chapterIssues('visible_layer_ids').map((msg, idx) => (
                <p key={idx} data-tour-issue="visible_layer_ids" className="text-meta text-status-critical">{msg}</p>
              ))}
            </div>
          </section>
        ) : null}

        {/* 相机关键帧 */}
        {selectedId ? (
          <section aria-label={t('editorKeyframesTitle')} className="space-y-2 border-t border-edge-subtle pt-3">
            <div className="flex items-center justify-between">
              <h3 className="text-meta font-medium uppercase tracking-wide text-ink-muted">{t('editorKeyframesTitle')}</h3>
              <button
                type="button"
                data-testid="tour-editor-capture-chapter"
                onClick={() => captureCamera(null)}
                className="touch-target flex items-center gap-1 rounded-md border border-edge-subtle px-2 py-0.5 text-meta text-status-info transition-colors hover:bg-surface-hover"
              >
                <Camera className="h-3.5 w-3.5" /> {t('editorKfCaptureChapter')}
              </button>
            </div>
            {keyframes.length === 0 ? (
              <p className="text-meta text-ink-muted">{t('editorKfNone')}</p>
            ) : (
              <ul data-testid="tour-editor-kf-list" className="space-y-2">
                {keyframes.map((kf, idx) => (
                  <li
                    key={`${kf.chapter_id}-${idx}`}
                    data-tour-kf={idx}
                    tabIndex={0}
                    onClick={() => setSelectedKf(idx)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setSelectedKf(idx);
                      }
                    }}
                    className={`cursor-pointer rounded-md border px-2 py-1.5 ${
                      idx === kfIndex ? 'border-status-info-border bg-surface-hover' : 'border-edge-subtle'
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-1.5 pb-1">
                      <span className="text-meta text-ink-muted">#{idx + 1}</span>
                      <span className="flex items-center gap-1 text-meta text-ink-muted">
                        t
                        <NumberField
                          testid={`tour-editor-kf-t-${idx}`}
                          ariaLabel={t('editorFieldT')}
                          value={kf.t}
                          onCommit={(n) => {
                            if (!selectedId) return;
                            apply((base) => updateKeyframe(base, selectedId, idx, { t: n }));
                          }}
                          className="w-14 rounded-sm border border-edge-subtle bg-surface-raised px-1 py-0.5 text-body-sm text-ink outline-none"
                        />
                      </span>
                      <select
                        data-testid={`tour-editor-kf-easing-${idx}`}
                        aria-label={t('editorFieldEasing')}
                        value={kf.easing ?? 'ease_in_out'}
                        onChange={(e) => {
                          if (!selectedId) return;
                          apply((base) => updateKeyframe(base, selectedId, idx, { easing: e.target.value as CameraKeyframeDto['easing'] }));
                        }}
                        className="rounded-sm border border-edge-subtle bg-surface-raised px-1 py-0.5 text-body-sm text-ink outline-none"
                      >
                        {EASINGS.map((value) => (
                          <option key={value} value={value}>{value}</option>
                        ))}
                      </select>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {(
                        [
                          ['zoom', 'editorFieldZoom'],
                          ['pitch', 'editorFieldPitch'],
                          ['bearing', 'editorFieldBearing'],
                        ] as Array<['zoom' | 'pitch' | 'bearing', string]>
                      ).map(([field, label]) => (
                        <span key={field} className="flex items-center gap-1 text-meta text-ink-muted">
                          {t(label)}
                          <NumberField
                            testid={`tour-editor-kf-${field}-${idx}`}
                            ariaLabel={t(label)}
                            value={kf[field]}
                            onCommit={(n) => {
                              if (!selectedId) return;
                              apply((base) => updateKeyframe(base, selectedId, idx, { [field]: n }));
                            }}
                          />
                        </span>
                      ))}
                    </div>
                    {(['t', 'zoom', 'pitch', 'bearing', 'easing'] as const).map((field) =>
                      kfIssues(field).map((msg, mi) => (
                        <p key={`${field}-${mi}`} data-tour-issue={`kf-${field}`} className="text-meta text-status-critical">{msg}</p>
                      )),
                    )}
                    <div className="flex items-center gap-1 pt-1">
                      <button
                        type="button"
                        data-testid={`tour-editor-kf-capture-${idx}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          captureCamera(idx);
                        }}
                        className="touch-target rounded-sm border border-edge-subtle px-1.5 py-0.5 text-meta text-status-info hover:bg-surface-hover"
                      >
                        <Crosshair className="mr-0.5 inline h-3 w-3" />{t('editorKfCapture')}
                      </button>
                      <button
                        type="button"
                        data-testid={`tour-editor-kf-jump-${idx}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          jumpToFrame(kf);
                        }}
                        className="touch-target rounded-sm border border-edge-subtle px-1.5 py-0.5 text-meta text-ink-secondary hover:bg-surface-hover"
                      >
                        {t('editorKfJump')}
                      </button>
                      <button
                        type="button"
                        aria-label={t('editorKfDeleteAria', { index: idx + 1 })}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (!selectedId) return;
                          apply((base) => deleteKeyframe(base, selectedId, idx));
                          setSelectedKf(0);
                        }}
                        className="touch-target rounded-sm p-1 text-ink-muted hover:text-status-critical"
                      >
                        <Trash2 size={12} aria-hidden />
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
        ) : null}
      </div>
    </div>
  );
}
