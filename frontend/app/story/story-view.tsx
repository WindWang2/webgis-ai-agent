'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import dynamic from 'next/dynamic';
import { useSearchParams } from 'next/navigation';
import { useMap } from 'react-map-gl/maplibre';
import type { Map as MaplibreMap } from 'maplibre-gl';
import {
  ArrowDown,
  ArrowUp,
  ClipboardCheck,
  Eye,
  EyeOff,
  FileDown,
  ImageDown,
  ListTree,
  Maximize2,
  Minimize2,
  HardDriveDownload,
  Pencil,
  Share2,
  X, Save } from 'lucide-react';

const MapPanel = dynamic(
  () => import('@/components/map/map-panel').then((m) => ({ default: m.MapPanel })),
  { ssr: false, loading: () => <div className="w-full h-full bg-surface-canvas animate-pulse" /> },
);

const StoryMarkdown = dynamic(() => import('@/components/chat/story-markdown'), { ssr: false });

import { devOnly } from '@/lib/utils/logger';
import { useHudStore } from '@/lib/store/useHudStore';
import { apiFetch, describeApiError } from '@/lib/api/transport';
import { requestStoryOwnerToken } from '@/lib/session/story-token-handoff';
import { getAccessToken, subscribeAuth } from '@/lib/auth/tokenStore';
import { useMapAction } from '@/lib/contexts/map-action-context';
// #552: 地图还原（视口 + 底图 + 图层）在 lib/session/map-state-restore ——
// helper 不得作为页面导出（CI `next build` 拒绝非 Page 导出字段）。
import { applyStoryMapState, type SessionMapState } from '@/lib/session/map-state-restore';
import { commitUserScene, mergeSceneRotary } from '@/lib/mapspec/scene-mutation';
import { getCommittedMapSpec, getMapSpecSessionCursor, setMapSpecSessionCursor } from '@/lib/mapspec/session-cursor';
import {
  loadSessionStorySpec,
  saveSessionStorySpec,
} from '@/lib/api/storymap';
import { useToastStore } from '@/components/ui/toast';
import { MapErrorBoundary } from '@/components/map/map-error-boundary';
import { useT } from '@/lib/i18n/useT';
import { usePrefersReducedMotion } from '@/lib/hooks/use-prefers-reduced-motion';
import { captureMapCanvas } from '@/lib/map-kit/exporter';
import type { ChapterCamera } from './chapters';
import {
  applyOrchestration,
  assignChapterArtifacts,
  deriveChapters,
  extractChapterCameras,
  loadOrchestration,
  saveOrchestration,
  type ChapterOrchestration,
  type StoryChapter,
} from './chapters';
import { ChapterArtifact } from './chapter-artifact';
import { ChapterScrubber } from './chapter-scrubber';
import { composeShareCard, downloadBlob, exportNarrativePdf } from './narrative-export';
// ADR-0196：后端编排优先、本地派生兜底 —— 编排器给出的 StoryMapSpec 驱动
// 滚动叙事列（StoryNarrator）、联动看板（StoryDashboard）与全参相机漫游。
import {
  compileStorySpec,
  exportStoryBundle,
  isValidStorySpecDto,
  specToNarratorView,
  type StoryMapSpecDto,
} from '@/lib/api/storymap';
import { StoryNarrator } from '@/components/story/story-narrator';
import { StoryDashboard } from '@/components/story/story-dashboard';
// G11（ADR-0298）：证据化地图简报 —— 草稿/编辑/证据/预检/发布/分享面板
import { BriefPanel } from '@/components/story/brief-panel';
// ADR-0360：导览编辑器（属主专用抽屉）与草稿模型
import { TourEditor } from '@/components/story/tour-editor';
import type { MapCamera } from './tour-draft';

/** 播放模式下逐章节推进的间隔（ms）；PDF 逐章定位等待同源。 */
const PLAY_INTERVAL_MS = 2500;
const PDF_SETTLE_MS = 900;

/** 叙事列/看板像素契约（#2140 F4）：宽度与看板偏移必须同源，改一处不致漂移。 */
const NARRATIVE_SPLIT_CLASS = 'w-[400px] xl:w-[500px]';
const NARRATIVE_IMMERSIVE_CLASS = 'w-[400px] xl:w-[440px]';
const DASHBOARD_RIGHT_CLASS = 'right-[calc(400px+1rem)] xl:right-[calc(440px+1rem)]';

/** 移动端（≤767px）降级：叙事列/看板/简报占满宽度的底部浮层（#2162）。 */
const NARRATIVE_MOBILE_CLASS =
  'max-md:absolute max-md:inset-x-0 max-md:bottom-0 max-md:top-auto max-md:h-[58dvh] max-md:w-full max-md:rounded-t-2xl max-md:border-t max-md:shadow-[0_-12px_40px_rgba(0,0,0,0.45)]';
const MAP_MOBILE_CLASS = 'max-md:absolute max-md:inset-0';
const DASHBOARD_MOBILE_CLASS =
  'max-md:left-2 max-md:right-2 max-md:w-auto max-md:bottom-[calc(58dvh+0.75rem)] max-md:max-h-[30dvh]';

interface StoryMessage {
  role: 'user' | 'assistant' | 'system' | string;
  content: string;
}

export function StoryView(): React.ReactElement {
  // master 的 story.* i18n 键化（ADR-0144）移植进章节模型视图；无 provider
  // 时（单测裸渲染）useT 回落 zh 默认，既有中文断言零改造。
  const t = useT('story');
  // 会话装载 effect 只依赖 sessionId（避免切语言重复拉会话）；error 文案经
  // ref 取最新 translator，行为与直接调 t() 一致且不引入重取依赖。
  const tRef = useRef(t);
  tRef.current = t;
  const layers = useHudStore((s) => s.layers);
  const removeLayer = useHudStore((s) => s.removeLayer);
  const toggleLayer = useHudStore((s) => s.toggleLayer);
  const { dispatchAction } = useMapAction();
  const reducedMotion = usePrefersReducedMotion();
  const mapRefs = useMap();
  const searchParams = useSearchParams();
  const sessionId = searchParams.get('session_id');

  // 会话数据（#552 语义不变）
  const [messages, setMessages] = useState<StoryMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [mapState, setMapState] = useState<SessionMapState | null>(null);

  // 章节编排
  const [chapterState, setChapterState] = useState<StoryChapter[] | null>(null);
  const [orchPanelOpen, setOrchPanelOpen] = useState(false);
  const [renamingId, setRenamingId] = useState<string | null>(null);

  // ADR-0196：后端编排 spec（null = 本地派生兜底）与排版模式
  const [storySpec, setStorySpec] = useState<StoryMapSpecDto | null>(null);
  const [briefPanelOpen, setBriefPanelOpen] = useState(false);
  // ADR-0360：导览编辑器入口（仅会话属主可见——owner 令牌，或登录态且
  // 当前凭证成功读取到已保存资产：GET spec 与 POST 同挂 require_owned_session，
  // 读取成功即属主实证；compile 兜底路径不产生归属证据）
  const [tourEditorOpen, setTourEditorOpen] = useState(false);
  const [sessionOwnerToken, setSessionOwnerToken] = useState<string | null>(null);
  const [authedForTour, setAuthedForTour] = useState(() => Boolean(getAccessToken()));
  const [specFromSaved, setSpecFromSaved] = useState(false);
  const [immersive, setImmersive] = useState(false);
  const [bundleExporting, setBundleExporting] = useState(false);
  // #2158：分享卡 pending 防重入（状态化 —— 按钮 disabled 需要响应式）。
  const [shareCardPending, setShareCardPending] = useState(false);

  // 播放器
  const [activeId, setActiveId] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  // G3D05：用户接管相机暂停标记（区别于自然播完/手动暂停 —— 恢复按钮提示）
  const [takeoverPaused, setTakeoverPaused] = useState(false);
  const [pdfProgress, setPdfProgress] = useState<string | null>(null);
  const [mapFade, setMapFade] = useState(false);
  // #2158：统一导出互斥 —— PDF/离线包/资产保存任一在途，播放/seek/分享卡/
  // 排版切换一律禁用（导出逐章 setActiveId 与用户导航互相抢相机的根因）。
  const exportInFlight = Boolean(pdfProgress) || bundleExporting || shareCardPending;

  const containerRef = useRef<HTMLDivElement>(null);
  // #2158：关闭编排 / 取消重命名后焦点归还触发按钮（否则落到 body）。
  const orchToggleRef = useRef<HTMLButtonElement>(null);
  const renameTriggerRef = useRef<HTMLButtonElement | null>(null);
  const sessionIdRef = useRef<string | null>(sessionId);
  sessionIdRef.current = sessionId;
  // 用户是否已主动导航（seek/播放）；spec 迟到落位不得覆盖用户选择
  const userNavigatedRef = useRef(false);

  const derived = useMemo(() => deriveChapters(messages), [messages]);
  const chapters = useMemo(
    () => chapterState ?? applyOrchestration(derived, loadOrchestration(sessionId)),
    [chapterState, derived, sessionId],
  );
  const visibleChapters = useMemo(() => chapters.filter((c) => c.visible), [chapters]);
  const activePos = useMemo(() => {
    const idx = visibleChapters.findIndex((c) => c.id === activeId);
    return idx >= 0 ? idx : 0;
  }, [visibleChapters, activeId]);
  const activeChapter = visibleChapters[activePos] ?? null;

  const cameras = useMemo<Record<string, ChapterCamera | null>>(
    () => extractChapterCameras(messages),
    [messages],
  );
  const artifactsByChapter = useMemo(
    () => assignChapterArtifacts(messages, mapState, visibleChapters.map((c) => c.id)),
    [messages, mapState, visibleChapters],
  );

  // ADR-0196：编排视图模型 —— spec 形状合法才启用编排模式，否则本地派生兜底。
  // try/catch 双保险：门卫之外任何映射期异常都降级本地派生，绝不把 /story 渲染打崩。
  const specView = useMemo(() => {
    if (!storySpec || !isValidStorySpecDto(storySpec)) return null;
    try {
      return specToNarratorView(storySpec);
    } catch {
      return null;
    }
  }, [storySpec]);
  const specChapters = useMemo(() => specView?.chapters ?? [], [specView]);
  const specWidgets = specView?.widgets ?? [];
  const specActiveId = useMemo(() => {
    if (specChapters.some((c) => c.id === activeId)) return activeId;
    // 用户已 seek/播放且其本地章节 id 不在 spec 中时，不能把迟到 spec 的
    // 第 0 章当作当前位置 —— 那会立刻触发一次相机 fly_to 劫持。
    return userNavigatedRef.current ? null : specChapters[0]?.id ?? null;
  }, [specChapters, activeId]);
  const activeWidgetIds = useMemo(
    () => specChapters.find((c) => c.id === specActiveId)?.widgetIds ?? [],
    [specChapters, specActiveId],
  );
  // 统一播放/定位序列：编排模式用 spec 章节，本地模式用可见消息章节
  const playlist = useMemo(
    () => (specView ? specChapters.map((c) => c.id) : visibleChapters.map((c) => c.id)),
    [specView, specChapters, visibleChapters],
  );
  const playPos = specView ? playlist.indexOf(specActiveId ?? '') : activePos;

  const persist = useCallback((next: StoryChapter[]) => {
    const sid = sessionIdRef.current;
    if (!sid) return;
    const overrides: ChapterOrchestration['overrides'] = {};
    next.forEach((ch, order) => {
      overrides[ch.id] = { title: ch.title, visible: ch.visible, order };
    });
    saveOrchestration(sid, { version: 1, overrides });
  }, []);

  const mutateChapters = useCallback(
    (mutator: (list: StoryChapter[]) => StoryChapter[]) => {
      setChapterState((prev) => {
        const base = prev ?? applyOrchestration(derived, loadOrchestration(sessionIdRef.current));
        const next = mutator([...base]);
        persist(next);
        return next;
      });
    },
    [derived, persist],
  );

  const seek = useCallback(
    (pos: number) => {
      const target = playlist[pos];
      if (target) {
        userNavigatedRef.current = true;
        setActiveId(target);
      }
    },
    [playlist],
  );

  // 播放：自续期 timeout 逐章节推进（#552 续播语义保留）；到头自停。
  useEffect(() => {
    if (!playing) return;
    // A late spec can make the current local chapter absent from the spec
    // playlist. Do not reinterpret index -1 as chapter 0 and jump the camera.
    if (playPos < 0) { setPlaying(false); return; }
    if (playlist.length === 0 || playPos >= playlist.length - 1) {
      setPlaying(false);
      return;
    }
    const t = setTimeout(() => setActiveId(playlist[playPos + 1]), PLAY_INTERVAL_MS);
    return () => clearTimeout(t);
  }, [playing, playPos, playlist]);

  // 章节切换：编排模式 → spec 相机全参 fly_to（center/zoom/pitch/bearing，
  // 滚动定位由 StoryNarrator 自持）；本地模式保持 scrollIntoView + 缓动 +
  // 图层容器轻淡入（reduced-motion 只做定位级跳切）。
  useEffect(() => {
    if (specView) {
      const cam = specActiveId ? specView.cameras[specActiveId] : undefined;
      if (cam) {
        dispatchAction({
          command: 'fly_to',
          params: {
            center: cam.center,
            ...(cam.zoom !== undefined ? { zoom: cam.zoom } : {}),
            ...(cam.pitch !== undefined ? { pitch: cam.pitch } : {}),
            ...(cam.bearing !== undefined ? { bearing: cam.bearing } : {}),
          },
        });
      }
      return;
    }
    const active = visibleChapters[activePos];
    if (!active) return;
    const nodes = containerRef.current?.querySelectorAll<HTMLElement>('[data-story-chapter]');
    nodes?.forEach((n) => {
      if (n.getAttribute('data-story-chapter') === active.id) {
        n.scrollIntoView?.({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' });
      }
    });
    const cam = cameras[active.id];
    if (cam) {
      dispatchAction({
        command: 'fly_to',
        params: { center: cam.center, ...(cam.zoom !== undefined ? { zoom: cam.zoom } : {}) },
      });
    }
    if (!reducedMotion) {
      setMapFade(true);
      const raf = requestAnimationFrame(() => setMapFade(false));
      return () => cancelAnimationFrame(raf);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- cameras/visibleChapters 由 activePos 驱动即可
  }, [activePos, reducedMotion, specView, specActiveId]);

  // G3D05（ADR-0275 D6）：章节场景档应用 —— v1.1 keyframe.scene 携带
  // mode/exaggeration 时经用户场景通道写入会话 spec（与场景控制器/Agent
  // 同一 SetSceneIntent 管线；播放端不是第二真相源）。null/缺省 = 沿用
  // 当前场景（不写）。连带 hud is3D 联动（地形效果闸门）。
  // R1-P1a（评审修复）：与 committed scene **合并**后提交 —— SetSceneIntent
  // 整笔替换，keyframe 只带两旋钮：缺 terrain.source 的载荷必 422，且
  // mode=2d 章节会把会话 terrain（源/垂直基准）整块抹掉。合并保留既有
  // terrain 块、仅覆盖声明过的旋钮；失败（非 committed）toast 提示。
  useEffect(() => {
    if (!specView || !specActiveId) return;
    const scene = specView.scenes[specActiveId];
    if (!scene || (!scene.mode && scene.exaggeration === undefined)) return;
    const { is3D, setIs3D } = useHudStore.getState();
    const next3D = scene.mode === '3d' || scene.mode === '2.5d';
    if (next3D && !is3D) setIs3D(true);
    const committed = getCommittedMapSpec() as
      | { scene?: Parameters<typeof mergeSceneRotary>[1] }
      | null;
    // R2-1（评审残余清偿）：committed scene 无 terrain 块时解析 raster-dem
    // 源 id 兜底（keyframe 只带 exaggeration 也能合法落库，不再 422 空转）。
    const sources = (
      getCommittedMapSpec() as
        | { sources?: Record<string, { type?: string }> }
        | null
    )?.sources;
    const demSourceId =
      sources && typeof sources === 'object'
        ? Object.entries(sources).find(([, src]) => src?.type === 'raster-dem')?.[0] ?? null
        : null;
    const payload = mergeSceneRotary(scene, committed?.scene, demSourceId);
    void commitUserScene(payload).then((outcome) => {
      if (outcome.outcome === 'failed') {
        useToastStore.getState().addToast(t('sceneApplyFailed'), 'warning');
      }
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 章节切换驱动；合并读当前 committed
  }, [specView, specActiveId]);


  // 会话装载（#552：错误可见、清残留、匿名引导 —— 契约与测试锁定）
  useEffect(() => {
    const controller = new AbortController();
    useHudStore.getState().clearLayers();
    setLoadError(null);
    setMessages([]);
    setPlaying(false);
    setTakeoverPaused(false);
    setActiveId(null);
    setChapterState(null);
    setMapState(null);
    setStorySpec(null);
    // 会话级残留（评审 P2-2）：重命名态 / PDF 进度 / 淡入残留 / 导航标记
    setRenamingId(null);
    setPdfProgress(null);
    setMapFade(false);
    setTourEditorOpen(false);
    setSessionOwnerToken(null);
    setSpecFromSaved(false);
    userNavigatedRef.current = false;

    // 首章落位在装载路径内同步完成（派生+编排为纯函数，可在此直接计算）。
    // 不用 effect 事后落位——它会与用户 seek 竞争提交顺序（flaky 源）。
    const landFirstChapter = (msgs: StoryMessage[]) => {
      const firstVisible = applyOrchestration(deriveChapters(msgs), loadOrchestration(sessionId)).find(
        (c) => c.visible,
      );
      setActiveId(firstVisible?.id ?? null);
    };

    if (!sessionId) {
      setLoading(false);
      const intro: StoryMessage[] = [
        { role: 'assistant', content: tRef.current('introTitle') },
        { role: 'assistant', content: tRef.current('introHint') },
      ];
      setMessages(intro);
      landFirstChapter(intro);
      return () => controller.abort();
    }

    setLoading(true);
    (async () => {
      try {
        // F-09: anonymous sessions need the owner token, which only the
        // opener tab holds (never put in the URL) — ask it via postMessage.
        const ownerToken = await requestStoryOwnerToken(sessionId);
        if (controller.signal.aborted) return;
        setSessionOwnerToken(ownerToken);
        const data = await apiFetch<{ messages?: StoryMessage[] }>(
          `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}`,
          { signal: controller.signal, label: 'Story session error', ownerToken },
        );
        if (controller.signal.aborted) return;
        setMapSpecSessionCursor(sessionId, 0, ownerToken);
        const msgs = data.messages && data.messages.length > 0 ? data.messages : [];
        setMessages(msgs);
        landFirstChapter(msgs);

        const stateData = await apiFetch<{ map_state?: SessionMapState }>(
          `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/map-state`,
          { signal: controller.signal, label: 'Story map state error', ownerToken },
        );
        if (controller.signal.aborted) return;
        setMapState(stateData?.map_state ?? null);
        if (stateData?.map_state) {
          await applyStoryMapState(stateData.map_state, sessionId, controller.signal, dispatchAction, ownerToken);
        }

        // ADR-0196：编排编译严格排在既有两次请求之后，且独立吞错 —— 失败
        // （旧后端/断网/非 JSON）静默降级本地派生，绝不进外层 catch 把
        // 「无编排能力」误报成会话加载失败。先释放装载态：spec 允许迟到，
        // 用户在此期间 seek/播放必须被视为有效导航。
        if (msgs.length > 0 && !controller.signal.aborted) {
          setLoading(false);
          // G3D05（ADR-0275 D6）：会话已保存的 StoryMap 资产优先（可恢复的
          // 项目资产）；无资产/损坏（422）→ 现场编译（既有语义）。
          let specApplied = false;
          try {
            const saved = await loadSessionStorySpec(
              sessionId, { signal: controller.signal, ownerToken });
            if (!controller.signal.aborted && isValidStorySpecDto(saved)) {
              setStorySpec(saved);
              setSpecFromSaved(true);
              if (!userNavigatedRef.current) {
                setActiveId(saved.chapters[0]?.id ?? null);
              }
              specApplied = true;
            }
          } catch {
            /* 无资产（404）或旧后端：编译路径兜底 */
          }
          if (!specApplied && !controller.signal.aborted) {
            try {
              // #2140 F2：匿名会话的 spec 编译同样需要 owner token（与会话/
              // 资产读取同凭证面）——此前缺省导致匿名会话编译 401 被静默吞掉。
              const spec = await compileStorySpec(
                {
                  session_id: sessionId,
                  messages: msgs.map((m) => ({ role: m.role, content: m.content })),
                },
                { signal: controller.signal, ownerToken },
              );
              if (!controller.signal.aborted && isValidStorySpecDto(spec)) {
                setStorySpec(spec);
                // 迟到落位（评审 P2-3）：慢后端响应不得覆盖用户已进行的 seek/播放
                if (!userNavigatedRef.current) {
                  setActiveId(spec.chapters[0]?.id ?? null);
                }
              }
            } catch {
              /* 编排降级：回放主链路不受影响 */
            }
          }
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setLoadError(describeApiError(err, tRef.current('sessionLoadFailed')));
        devOnly.error('Story session load failed:', err);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();

    return () => {
      controller.abort();
      if (getMapSpecSessionCursor().sessionId === sessionId) setMapSpecSessionCursor(undefined, 0, null);
    };
  }, [sessionId, dispatchAction]);

  const togglePlay = useCallback(() => {
    if (playing) {
      setPlaying(false);
      return;
    }
    // 用户启动播放与显式 seek 同级：spec 迟到落位不得重写到当前位置。
    userNavigatedRef.current = true;
    setActiveId((cur) => {
      // 迟到 spec 生效后 cur 可能仍是不在 playlist 里的本地章节 id（playPos=-1，
      // 播放 effect 会立即自停）—— 显式播放时从 playlist 首章重启。
      if (cur === null || !playlist.includes(cur)) return playlist[0] ?? null;
      const atEnd = playlist.length > 0 && playlist[playlist.length - 1] === cur;
      return atEnd ? playlist[0] : cur;
    });
    setPlaying(true);
    setTakeoverPaused(false);
  }, [playing, playlist]);

  const handleShare = useCallback(() => {
    const url = typeof window !== 'undefined' ? window.location.href : '';
    if (!url) return;
    const report = (ok: boolean) => {
      useToastStore
        .getState()
        .addToast(ok ? t('shareCopied') : t('shareCopyFailed'), ok ? 'success' : 'error');
    };
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(url).then(() => report(true)).catch(() => report(false));
    } else {
      report(false);
    }
  }, [t]);

  const getMapInstance = useCallback(() => {
    const mapRef = Object.values(mapRefs ?? {})[0];
    try {
      return mapRef?.getMap() ?? null;
    } catch {
      return null;
    }
  }, [mapRefs]);

  // ADR-0360：导览编辑器的地图桥 —— 相机读取 / 图层列表 / 相机飞行（复用 fly_to 命令通道）。
  const getTourCamera = useCallback((): MapCamera | null => {
    const map = getMapInstance();
    if (!map) return null;
    try {
      const center = map.getCenter();
      return {
        center: [center.lng, center.lat],
        zoom: map.getZoom(),
        pitch: map.getPitch(),
        bearing: map.getBearing(),
      };
    } catch {
      return null;
    }
  }, [getMapInstance]);

  const getTourLayerIds = useCallback((): string[] => {
    const map = getMapInstance();
    if (!map) return [];
    try {
      const style = map.getStyle();
      return (style?.layers ?? [])
        .filter((layer) => layer.type !== 'background')
        .map((layer) => layer.id);
    } catch {
      return [];
    }
  }, [getMapInstance]);

  const flyTourCamera = useCallback(
    (camera: MapCamera): void => {
      dispatchAction({
        command: 'fly_to',
        params: {
          center: camera.center,
          ...(camera.zoom !== undefined ? { zoom: camera.zoom } : {}),
          ...(camera.pitch !== undefined ? { pitch: camera.pitch } : {}),
          ...(camera.bearing !== undefined ? { bearing: camera.bearing } : {}),
        },
      });
    },
    [dispatchAction],
  );

  // 登录态订阅（编辑入口用；tokenStore 是普通模块 + subscribeAuth）。
  useEffect(() => subscribeAuth(() => setAuthedForTour(Boolean(getAccessToken()))), []);
  const isSessionOwner = Boolean(
    sessionOwnerToken || (authedForTour && specFromSaved),
  );

  const handleShareCard = useCallback(async () => {
    const map = getMapInstance();
    if (!map) {
      useToastStore.getState().addToast(t('mapNotReadyShareCard'), 'error');
      return;
    }
    if (shareCardPending) return; // #2158：idempotent pending 防重入
    setShareCardPending(true);
    try {
      // 编排模式：位置/标题/总数取 spec 章节（activePos 是本地派生序，与 spec id 不同源）。
      const specSharePos = specView ? playPos : -1;
      const shareChapter = specSharePos >= 0 ? specChapters[specSharePos] : activeChapter;
      const shareCurrent = specSharePos >= 0 ? specSharePos + 1 : activePos + 1;
      const shareTotal = specSharePos >= 0 ? specChapters.length : visibleChapters.length;
      const blob = await composeShareCard(map, {
        title: shareChapter?.title ?? 'StoryMap',
        subtitle: t('shareCardSubtitle', { current: shareCurrent, total: shareTotal }),
      });
      downloadBlob(blob, `storymap-card-${Date.now()}.png`);
      useToastStore.getState().addToast(t('shareCardGenerated'), 'success');
    } catch (err) {
      devOnly.error('share card failed:', err);
      useToastStore.getState().addToast(describeApiError(err, t('shareCardFailed')), 'error');
    } finally {
      setShareCardPending(false);
    }
  }, [getMapInstance, specView, playPos, specChapters, activeChapter, activePos, visibleChapters.length, t, shareCardPending]);
  // G3D05：用户接管相机 → 暂停自动播放（Pause & Resume，用户控制优先）。
  // 手势判定用 dragstart/pitchstart/rotatestart（非程序化 easeTo）。
  useEffect(() => {
    if (!playing) return;
    let map: MaplibreMap | null = null;
    try {
      map = getMapInstance();
    } catch {
      return;
    }
    if (!map) return;
    // R1-P1b（评审修复）：pitchstart/rotatestart 在 maplibre 相机渲染环
    // 对**任何** pitch/bearing 变化都触发（含程序化 flyTo/jumpTo，无
    // originalEvent）—— autoplay 的章节 fly_to 会自暂停。手势事件带
    // originalEvent（map-panel 手势仲裁同款门控），仅其到场才判接管。
    const takeOver = (e?: { originalEvent?: unknown }) => {
      if (!e || !e.originalEvent) return;
      setPlaying(false);
      setTakeoverPaused(true);
    };
    map.on('dragstart', takeOver);
    map.on('pitchstart', takeOver);
    map.on('rotatestart', takeOver);
    // R2-3：滚轮/双指缩放同为用户接管（map-panel 手势仲裁含 zoomstart，
    // 此前不一致 —— 缩放不打断播放）。
    map.on('zoomstart', takeOver);
    return () => {
      map?.off('dragstart', takeOver);
      map?.off('pitchstart', takeOver);
      map?.off('rotatestart', takeOver);
      map?.off('zoomstart', takeOver);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- getMapInstance 经 ref 稳定
  }, [playing]);

  const handleNarrativePdf = useCallback(async () => {
    if (exportInFlight) return; // #2158：统一导出互斥，防重入
    const map = getMapInstance();
    if (!map) {
      useToastStore.getState().addToast(t('mapNotReadyPdf'), 'error');
      return;
    }
    const exportChapters = specView
      ? specChapters.map((c) => ({ id: c.id, title: c.title }))
      : visibleChapters.map((c) => ({ id: c.id, title: c.title }));
    if (exportChapters.length === 0) {
      useToastStore.getState().addToast(t('noExportableChapters'), 'error');
      return;
    }
    // 会话快照（评审 P2-2）：逐章渲染期间切会话即中止，不向新会话写旧章节状态
    const sid = sessionIdRef.current;
    setPlaying(false);
    setPdfProgress(t('pdfPreparing'));
    try {
      const blob = await exportNarrativePdf(
        exportChapters,
        async (chapter) => {
          if (sessionIdRef.current !== sid) throw new Error('session switched');
          setActiveId(chapter.id);
          // 等待 fly_to 相机与图层渲染稳定（经验窗；GL 渲染无完成事件可等）
          await new Promise((r) => setTimeout(r, PDF_SETTLE_MS));
          return captureMapCanvas(map);
        },
        t('narrativeExportTitle'),
        (p) => {
          if (sessionIdRef.current === sid) {
            setPdfProgress(t('pdfRenderProgress', { current: p.current, total: p.total, title: p.chapterTitle }));
          }
        },
      );
      if (sessionIdRef.current !== sid) return;
      downloadBlob(blob, `storymap-narrative-${Date.now()}.pdf`);
      useToastStore.getState().addToast(t('narrativePdfExported', { count: exportChapters.length }), 'success');
    } catch (err) {
      if (sessionIdRef.current !== sid) return; // 切会话导致的中止静默
      devOnly.error('narrative pdf failed:', err);
      useToastStore.getState().addToast(describeApiError(err, t('narrativePdfFailed')), 'error');
    } finally {
      if (sessionIdRef.current === sid) setPdfProgress(null);
    }
  }, [getMapInstance, specView, specChapters, visibleChapters, t, exportInFlight]);

  // ADR-0196：一键导出自包含离线交互专报（后端脱敏打包 → HTML 单文件）
  const handleExportBundle = useCallback(async () => {
    if (!storySpec || exportInFlight) return;
    const sid = sessionIdRef.current;
    setBundleExporting(true);
    try {
      const { blob } = await exportStoryBundle(storySpec);
      if (sessionIdRef.current !== sid) return;
      downloadBlob(blob, `storymap-bundle-${Date.now()}.html`);
      useToastStore.getState().addToast(t('bundleExported'), 'success');
    } catch (err) {
        if (sessionIdRef.current !== sid) return;
        devOnly.error('story bundle export failed:', err);
        useToastStore.getState().addToast(describeApiError(err, t('bundleFailed')), 'error');
      } finally {
        setBundleExporting(false);
      }
    }, [storySpec, t, exportInFlight]);

  // G3D05（ADR-0275 D6）：保存会话 StoryMap 资产（可恢复项目资产；
  // POST /storymap/sessions/{id}/spec，revision 单调 +1）。
  const handleSaveAsset = useCallback(async () => {
    if (!storySpec || exportInFlight) return;
    const sid = sessionIdRef.current;
    if (!sid) {
      useToastStore.getState().addToast(t('assetSaveNoSession'), 'warning');
      return;
    }
    setBundleExporting(true);
    try {
      const ownerToken = await requestStoryOwnerToken(sid);
      const res = await saveSessionStorySpec(sid, storySpec, { ownerToken });
      if (sessionIdRef.current !== sid) return;
      useToastStore.getState().addToast(t('assetSaved', { revision: res.revision }), 'success');
    } catch (err) {
      if (sessionIdRef.current !== sid) return;
      devOnly.error('story asset save failed:', err);
      useToastStore.getState().addToast(describeApiError(err, t('assetSaveFailed')), 'error');
    } finally {
      setBundleExporting(false);
    }
  }, [storySpec, t, exportInFlight]);

  if (loading) {
    return (
      <div className="h-screen w-screen bg-surface-canvas flex items-center justify-center text-status-info font-mono relative">
        <div className="absolute inset-0 z-[1] opacity-[0.015] bg-grid-agent bg-[size:60px_60px]"></div>
        {/* #2140 F3：加载文案走 i18n（此前硬编码英文）。 */}
        <div className="animate-pulse" role="status">{t('storyLoading')}</div>
      </div>
    );
  }

  return (
    <div className="h-screen w-screen overflow-hidden bg-surface-canvas relative flex">
      <div className="absolute inset-0 pointer-events-none z-[1] opacity-[0.015] bg-grid-agent bg-[size:60px_60px]" />

      {/* Narrative Panel (Left) — ADR-0196 双排版：split 左图右文 / immersive 全屏地图 + 右浮叙事列。
          position 必须整体进分支：relative 与 absolute 同类并存时 CSS 声明序判 relative 胜（Tailwind 顺序）。
          #2162：≤767px 降级为占满宽度的底部浮层（max-md 变体覆盖基准类），immersive 的固定
          right offset 不再把手机面板推出视口。宽度契约见模块顶部常量（#2140 F4 同源）。 */}
      <div
        ref={containerRef}
        data-testid="story-narrative-panel"
        className={`z-20 bg-surface-panel border-edge-subtle flex flex-col ${NARRATIVE_MOBILE_CLASS} ${
          immersive
            ? `absolute right-0 top-0 h-full ${NARRATIVE_IMMERSIVE_CLASS} border-l bg-surface-panel/90 backdrop-blur-sm max-md:border-l-0`
            : `relative ${NARRATIVE_SPLIT_CLASS} h-full border-r max-md:border-r-0`
        }`}
      >
        <div className="sticky top-0 p-4 bg-surface-panel border-b border-edge-subtle z-10">
          <div className="flex justify-between items-center">
            <div className="flex items-center gap-2">
              <h1 className="text-status-info font-semibold tracking-widest text-heading flex items-center gap-2">
                STORY<span className="text-ink-muted">MAP</span>
              </h1>
              {specView ? (
                <span
                  data-testid="story-orchestrated"
                  className="rounded-full border border-status-info-border px-2 py-0.5 text-meta text-status-info whitespace-nowrap"
                >
                  {t('orchestrated')}
                </span>
              ) : null}
            </div>
            {/* #2162：窄屏允许换行 —— 7 个图标按钮不再被 overflow-hidden 裁掉。 */}
            <div className="flex flex-wrap justify-end gap-1">
              <button
                aria-label={t('share')}
                title={t('shareTitle')}
                onClick={handleShare}
                className="touch-target rounded-md p-2 text-ink-muted transition-colors hover:bg-surface-hover hover:text-status-info"
              >
                <Share2 className="h-4 w-4" />
              </button>
              <button
                aria-label={t('shareCardAria')}
                title={t('shareCardTitle')}
                onClick={() => void handleShareCard()}
                disabled={exportInFlight}
                className="touch-target rounded-md p-2 text-ink-muted transition-colors hover:bg-surface-hover hover:text-status-info disabled:opacity-40"
              >
                <ImageDown className="h-4 w-4" />
              </button>
              <button
                aria-label={t('exportPdfAria')}
                title={t('exportPdfTitle')}
                onClick={() => void handleNarrativePdf()}
                disabled={exportInFlight}
                className="touch-target rounded-md p-2 text-ink-muted transition-colors hover:bg-surface-hover hover:text-status-info disabled:opacity-40"
              >
                <FileDown className="h-4 w-4" />
              </button>
              {specView ? (
                <>
                  <button
                    aria-label={t('saveAsset')}
                    title={t('saveAssetTitle')}
                    onClick={() => void handleSaveAsset()}
                    disabled={exportInFlight}
                    className="touch-target rounded-md p-2 text-ink-muted transition-colors hover:bg-surface-hover hover:text-status-info disabled:opacity-40"
                  >
                    <Save className="h-4 w-4" />
                  </button>
                  <button
                    aria-label={t('exportBundle')}
                    title={t('exportBundleTitle')}
                    onClick={() => void handleExportBundle()}
                    disabled={exportInFlight}
                    className="touch-target rounded-md p-2 text-ink-muted transition-colors hover:bg-surface-hover hover:text-status-info disabled:opacity-40"
                  >
                    <HardDriveDownload className="h-4 w-4" />
                  </button>
                </>
              ) : null}
              <button
                aria-label={t('immersive')}
                title={t('immersiveTitle')}
                aria-pressed={immersive}
                onClick={() => setImmersive((v) => !v)}
                disabled={exportInFlight}
                className={`touch-target rounded-md p-2 transition-colors hover:bg-surface-hover disabled:opacity-40 ${
                  immersive ? 'text-status-info' : 'text-ink-muted hover:text-status-info'
                }`}
              >
                {immersive ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
              </button>
              {/* G11：证据化地图简报（草稿/编辑/证据/预检/发布/分享） */}
              <button
                aria-label={t('briefPanelAria')}
                title={t('briefPanelTitleBtn')}
                aria-pressed={briefPanelOpen}
                data-testid="brief-panel-toggle"
                onClick={() => setBriefPanelOpen((v) => !v)}
                disabled={exportInFlight}
                className={`touch-target rounded-md p-2 transition-colors hover:bg-surface-hover disabled:opacity-40 ${
                  briefPanelOpen ? 'text-status-info' : 'text-ink-muted hover:text-status-info'
                }`}
              >
                <ClipboardCheck className="h-4 w-4" />
              </button>
              {/* ADR-0360：导览编辑器（仅会话属主 + 编排视图可见；匿名回放保持只读） */}
              {specView && isSessionOwner ? (
                <button
                  aria-label={t('editorToggleAria')}
                  title={t('editorToggleTitle')}
                  aria-pressed={tourEditorOpen}
                  data-testid="tour-editor-toggle"
                  onClick={() => setTourEditorOpen((v) => !v)}
                  disabled={exportInFlight}
                  className={`touch-target rounded-md p-2 transition-colors hover:bg-surface-hover disabled:opacity-40 ${
                    tourEditorOpen ? 'text-status-info' : 'text-ink-muted hover:text-status-info'
                  }`}
                >
                  <Pencil className="h-4 w-4" />
                </button>
              ) : null}
              {!specView ? (
                <button
                  ref={orchToggleRef}
                  aria-label={t('orchAria')}
                  title={t('orchTitle')}
                  aria-expanded={orchPanelOpen}
                  onClick={() => setOrchPanelOpen((v) => !v)}
                  className={`touch-target rounded-md p-2 transition-colors hover:bg-surface-hover ${
                    orchPanelOpen ? 'text-status-info' : 'text-ink-muted hover:text-status-info'
                  }`}
                >
                  <ListTree className="h-4 w-4" />
                </button>
              ) : null}
            </div>
          </div>
          <ChapterScrubber
            total={playlist.length}
            activeIndex={playPos}
            titles={
              specView
                ? specChapters.map((c) => c.title)
                : visibleChapters.map((c) => c.title)
            }
            playing={playing}
            disabled={exportInFlight}
            onSeek={(pos) => {
              setPlaying(false);
              seek(pos);
            }}
            onTogglePlay={togglePlay}
            onPrev={() => {
              setPlaying(false);
              seek(Math.max(0, playPos - 1));
            }}
            onNext={() => {
              setPlaying(false);
              seek(Math.min(playlist.length - 1, playPos + 1));
            }}
          />
          {pdfProgress ? (
            <p role="status" className="px-1 pb-1 text-caption text-status-info" data-testid="story-pdf-progress">
              {pdfProgress}
            </p>
          ) : null}
          {/* #2158：bundle/save 在途同样要有 live-region 忙碌反馈。 */}
          {!pdfProgress && bundleExporting ? (
            <p role="status" className="px-1 pb-1 text-caption text-status-info" data-testid="story-export-status">
              {t('exportBusy')}
            </p>
          ) : null}
          {takeoverPaused && !playing ? (
            <p role="status" data-testid="story-takeover-paused" className="px-1 pb-1 text-caption text-status-warning">
              {t('takeoverPaused')}
              <button
                type="button"
                className="ml-2 underline hover:text-ink"
                onClick={() => {
                  setTakeoverPaused(false);
                  setPlaying(true);
                }}
              >
                {t('takeoverResume')}
              </button>
            </p>
          ) : null}
        </div>

        {/* 章节编排面板（本地派生模式限定；编排模式下章节结构由后端权威给出） */}
        {!specView && orchPanelOpen ? (
          <div className="border-b border-edge-subtle bg-surface-sunken p-3" data-testid="story-orchestration">
            <div className="flex items-center justify-between pb-2">
              <h2 className="text-caption font-medium uppercase tracking-wide text-ink-muted">{t('orchPanelTitle')}</h2>
              <button
                type="button"
                aria-label={t('orchCloseAria')}
                onClick={() => {
                  setOrchPanelOpen(false);
                  // #2158：关闭后焦点归还触发按钮（被卸载节点不落到 body）。
                  orchToggleRef.current?.focus();
                }}
                className="touch-target rounded-sm p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
              >
                <X size={13} aria-hidden />
              </button>
            </div>
            {/* #2158：长列表（48 章）独立滚动区 —— 不再被根容器 overflow-hidden 裁掉。 */}
            <ul className="max-h-[38vh] space-y-1 overflow-y-auto pr-1" data-testid="story-orchestration-list">
              {chapters.map((ch, index) => (
                <li key={ch.id} className="flex items-center gap-1 rounded-md px-1.5 py-1 hover:bg-surface-hover">
                  {renamingId === ch.id ? (
                    <input
                      data-autofocus
                      defaultValue={ch.title}
                      aria-label={t('chapterNameAria')}
                      className="min-w-0 flex-1 rounded-sm border border-edge-subtle bg-surface-raised px-1.5 py-0.5 text-body-sm text-ink outline-none"
                      onBlur={(e) => {
                        const title = e.target.value.trim() || ch.title;
                        mutateChapters((list) => list.map((c) => (c.id === ch.id ? { ...c, title } : c)));
                        setRenamingId(null);
                        renameTriggerRef.current?.focus();
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
                        if (e.key === 'Escape') {
                          // #2158：Escape 取消重命名 = 无提交，焦点回触发按钮。
                          e.stopPropagation();
                          setRenamingId(null);
                          renameTriggerRef.current?.focus();
                        }
                      }}
                    />
                  ) : (
                    <span className={`min-w-0 flex-1 truncate text-body-sm ${ch.visible ? 'text-ink-secondary' : 'text-ink-muted line-through'}`}>
                      {index + 1}. {ch.title}
                    </span>
                  )}
                  <button
                    type="button"
                    aria-label={t('renameChapterAria', { title: ch.title })}
                    onClick={(e) => {
                      renameTriggerRef.current = e.currentTarget;
                      setRenamingId(ch.id);
                      // jsx-a11y/no-autofocus：重命名渲染后手动聚焦等价物
                      requestAnimationFrame(() => {
                        containerRef.current
                          ?.querySelector<HTMLInputElement>('input[data-autofocus]')
                          ?.focus();
                      });
                    }}
                    className="touch-target rounded-sm p-1 text-ink-muted hover:text-ink"
                  >
                    <Pencil size={12} aria-hidden />
                  </button>
                  <button
                    type="button"
                    aria-label={ch.visible ? t('hideChapterAria', { title: ch.title }) : t('showChapterAria', { title: ch.title })}
                    onClick={() => mutateChapters((list) => list.map((c) => (c.id === ch.id ? { ...c, visible: !c.visible } : c)))}
                    className="touch-target rounded-sm p-1 text-ink-muted hover:text-ink"
                  >
                    {ch.visible ? <Eye size={12} aria-hidden /> : <EyeOff size={12} aria-hidden />}
                  </button>
                  <button
                    type="button"
                    aria-label={t('moveChapterUpAria', { title: ch.title })}
                    disabled={index === 0}
                    onClick={() =>
                      mutateChapters((list) => {
                        const next = [...list];
                        [next[index - 1], next[index]] = [next[index], next[index - 1]];
                        return next;
                      })
                    }
                    className="touch-target rounded-sm p-1 text-ink-muted hover:text-ink disabled:opacity-30"
                  >
                    <ArrowUp size={12} aria-hidden />
                  </button>
                  <button
                    type="button"
                    aria-label={t('moveChapterDownAria', { title: ch.title })}
                    disabled={index === chapters.length - 1}
                    onClick={() =>
                      mutateChapters((list) => {
                        const next = [...list];
                        [next[index + 1], next[index]] = [next[index], next[index + 1]];
                        return next;
                      })
                    }
                    className="touch-target rounded-sm p-1 text-ink-muted hover:text-ink disabled:opacity-30"
                  >
                    <ArrowDown size={12} aria-hidden />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {!specView ? (
          <div className="p-8 pb-32 flex flex-col gap-12 font-sans overflow-y-auto overflow-x-hidden flex-1">
            {loadError ? (
              <div role="alert" className="rounded-md border border-status-critical-border bg-status-critical-soft p-5">
                <p className="text-body font-semibold text-status-critical">{t('loadFailed')}</p>
                <p className="mt-2 text-meta text-ink-secondary">{loadError}</p>
                <p className="mt-2 text-meta text-ink-muted">
                  {t('anonShare')}
                </p>
              </div>
            ) : visibleChapters.length === 0 ? (
              <p className="text-body text-ink-muted">{t('empty')}</p>
            ) : (
              visibleChapters.map((ch) => {
                const isActive = ch.id === activeChapter?.id;
                const refs = artifactsByChapter[ch.id] ?? [];
                // 自动派生标题与正文首行重复，不重复渲染；用户改名后才出现 chip。
                const renamed = derived[ch.messageIndex]?.title !== ch.title;
                return (
                  <div key={ch.id}>
                    {/* #2158：非活跃正文不再降 opacity（文字对比同步跌破 AA），
                        用户消息用独立文字色 + 边框表达弱化。 */}
                    <article
                      data-story-chapter={ch.id}
                      data-story-active={isActive ? 'true' : undefined}
                      data-story-message
                      className={`prose prose-agent prose-headings:text-status-info prose-a:text-status-info max-w-none transition-opacity duration-700
                        ${ch.role === 'user' ? 'border-l-2 border-edge-subtle pl-4 italic text-body text-ink-muted' : ''}
                        ${isActive ? 'story-message-active' : 'story-message-idle'}`}
                    >
                      {renamed ? (
                        <p className="text-meta font-medium tracking-wide text-ink-muted uppercase">◈ {ch.title}</p>
                      ) : null}
                      {ch.role === 'user' ? (
                        <p className="m-0 font-mono">USER: {messages[ch.messageIndex]?.content}</p>
                      ) : (
                        <StoryMarkdown text={messages[ch.messageIndex]?.content ?? ''} />
                      )}
                    </article>
                    {refs.length > 0 ? (
                      <div className="mt-2 space-y-2" data-testid="chapter-artifacts">
                        {refs.map((ref) => (
                          <ChapterArtifact key={ref} ref={ref} />
                        ))}
                      </div>
                    ) : null}
                  </div>
                );
              })
            )}
          </div>
        ) : (
          // ADR-0196 编排模式：滚动驱动叙事列（滚动 → 活跃章节 → 相机漫游 + 看板高亮）
          <StoryNarrator
            chapters={specChapters}
            activeId={specActiveId}
            onActiveChange={setActiveId}
            ariaLabel={t('narratorLabel')}
            renderBody={(ch) => <StoryMarkdown text={ch.text} />}
            className="min-h-0"
          />
        )}
      </div>

      {/* Map Panel (Right) — 章节缓动：容器透明度过渡；reduced-motion 直接跳切。
          immersive 排版：地图铺满全屏（position 进分支，避免 relative/absolute 并存被 CSS 序判负）。 */}
      <div
        className={`flex-1 h-full z-0 shadow-[-20px_0_40px_rgba(0,0,0,0.8)] ${MAP_MOBILE_CLASS} ${
          immersive ? 'absolute inset-0' : 'relative'
        } ${reducedMotion ? '' : 'transition-opacity duration-500'} ${
          mapFade && !reducedMotion ? 'opacity-70' : 'opacity-100'
        }`}
        data-testid="story-map-container"
      >
        <div className="absolute inset-y-0 left-0 w-32 bg-gradient-to-r from-surface-canvas to-transparent z-10 pointer-events-none" />
        <MapErrorBoundary>
          <MapPanel layers={layers} onRemoveLayer={removeLayer} onToggleLayer={toggleLayer} />
        </MapErrorBoundary>
        {specView ? (
          <div
            data-testid="story-dashboard-mount"
            className={`absolute bottom-4 z-20 w-[320px] max-h-[52%] overflow-y-auto pointer-events-auto ${DASHBOARD_MOBILE_CLASS} ${
              immersive ? DASHBOARD_RIGHT_CLASS : 'right-4 max-md:right-2'
            }`}
          >
            <StoryDashboard widgets={specWidgets} highlightedIds={activeWidgetIds} />
          </div>
        ) : null}
      </div>

      {/* G11：证据化地图简报抽屉（右侧；与叙事列/地图独立的数据面）。
          #2162：窄屏占满宽度（w-[360px] 固定抽屉会覆盖手机整屏）。 */}
      {briefPanelOpen && sessionIdRef.current ? (
        <div className="absolute inset-y-0 right-0 z-40 w-[360px] max-w-[100vw] xl:w-[400px] border-l border-edge-subtle bg-surface-panel shadow-[-20px_0_40px_rgba(0,0,0,0.5)]">
          <BriefPanel
            sessionId={sessionIdRef.current}
            onRequestOwnerToken={requestStoryOwnerToken}
            onClose={() => setBriefPanelOpen(false)}
          />
        </div>
      ) : null}

      {/* ADR-0360：导览编辑器抽屉（属主专用；保存成功后回读规格写回播放视图） */}
      {tourEditorOpen && specView && sessionIdRef.current ? (
        <TourEditor
          sessionId={sessionIdRef.current}
          spec={storySpec as StoryMapSpecDto}
          ownerToken={sessionOwnerToken}
          getCamera={getTourCamera}
          getMapLayerIds={getTourLayerIds}
          flyTo={flyTourCamera}
          onClose={() => setTourEditorOpen(false)}
          onSaved={(saved) => setStorySpec(saved)}
        />
      ) : null}
    </div>
  );
}
