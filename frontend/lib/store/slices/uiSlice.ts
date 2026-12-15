/**
 * UI slice — viewport / 面板可见性 / 主题色 / 操作日志 / 感知队列 / 导出布局 等。
 *
 * 关注点：所有"运行时的临时 UI 状态"。基本不持久化（baseLayer 例外，
 * 因为用户的底图偏好需要重启保留 — 由 useHudStore 的 partialize 决定）。
 */
import type { StateCreator } from 'zustand';
import { TILE_PROVIDERS } from '@/lib/providers';
import { MODE_TABS } from './workbenchSlice';
import type { HudState, AiStatus, LeftTab, SettingsTab, ExportItem, SystemMessage } from '../hud-types';

/**
 * FE-3: 操作日志队列上限（队首最新，超限丢最旧）。
 */
export const MAX_OPS_LOG = 200;
/** Same bound as the ops log: export receipts and causal entries are recent-activity UI. */
export const MAX_UI_FEED = 200;
/**
 * FE-3: system-message queue cap. When a message is pending and nothing calls
 * drainSystemMessage (consumer unmounted), every further callback enqueues
 * forever — bound it like the other UI feeds, dropping the oldest.
 */
export const MAX_SYSTEM_MESSAGE_QUEUE = 200;
export const SIDEBAR_MIN_WIDTH = 280;
/** Floor so existing 280–420 layouts stay valid; wide viewports may go higher. */
export const SIDEBAR_MAX_WIDTH_FLOOR = 420;

/** Sidebar drag cap. Small viewports keep the historical 420px ceiling. */
export function sidebarWidthLimit(viewportWidth?: number): { min: number; max: number } {
  const viewport = viewportWidth ?? (typeof window === 'undefined' ? 1280 : window.innerWidth);
  const proportional = Math.floor(viewport * 0.4);
  const room = Math.max(SIDEBAR_MIN_WIDTH, viewport - 320);
  const max = Math.max(SIDEBAR_MAX_WIDTH_FLOOR, Math.min(proportional, room));
  return { min: SIDEBAR_MIN_WIDTH, max: Math.max(SIDEBAR_MIN_WIDTH, max) };
}

/**
 * #999（最小版小屏适配）：ContextPanel 的初始开合由视口宽度决定。
 * 主工作台布局是桌面像素常量（rail 48 + 面板 280–420px），窄视口
 * （平板竖屏/手机，<768px）上展开的左栏会占满视口宽度。仅影响初始态；
 * 用户随后的开合（toggleLeftPanel / setLeftPanelOpen）不受约束。
 * SSR 与客户端首帧均保持展开，挂载后再应用视口默认值及保存的偏好。
 */
export const LEFT_PANEL_MIN_VIEWPORT_PX = 768;

export function defaultLeftPanelOpen(): boolean {
  if (typeof window === 'undefined') return true;
  return window.innerWidth >= LEFT_PANEL_MIN_VIEWPORT_PX;
}

export const createUiSlice: StateCreator<HudState, [], [], Partial<HudState>> = (set) => ({
  /* ─── HUD Panels (legacy compat) ─── */
  // SSR and the first client snapshot must match. Apply the viewport default
  // after mount, before persisted user preferences are restored.
  leftPanelOpen: true,
  rightPanelOpen: true,
  toggleLeftPanel: () => set((s) => ({ leftPanelOpen: !s.leftPanelOpen })),
  toggleRightPanel: () => set((s) => ({ rightPanelOpen: !s.rightPanelOpen })),

  /* ─── Viewport / Base / 3D ─── */
  viewport: { center: [116.4074, 39.9042], zoom: 4, bearing: 0, pitch: 0, bounds: undefined },
  // 审计 F30：之前 setViewport 替换整个 viewport 对象 -- 当调用方只传 4 个参数
  // （不传 bounds）时，bounds 会被设为 undefined，依赖 bounds 的代码（如 chat
  // map_state payload）会读到 undefined。改为 merge，保留未传字段的旧值。
  setViewport: (center, zoom, bearing, pitch, bounds) =>
    set((s) => {
      const cur = s.viewport;
      const nextBearing = bearing ?? cur.bearing ?? 0;
      const nextPitch = pitch ?? cur.pitch ?? 0;
      const nextBounds = bounds ?? cur.bounds;
      if (
        cur &&
        cur.center[0] === center[0] &&
        cur.center[1] === center[1] &&
        cur.zoom === zoom &&
        cur.bearing === nextBearing &&
        cur.pitch === nextPitch &&
        (cur.bounds === nextBounds ||
          (Array.isArray(cur.bounds) &&
            Array.isArray(nextBounds) &&
            cur.bounds[0] === nextBounds[0] &&
            cur.bounds[1] === nextBounds[1] &&
            cur.bounds[2] === nextBounds[2] &&
            cur.bounds[3] === nextBounds[3]))
      ) {
        return s;
      }
      return {
        viewport: {
          center,
          zoom,
          bearing: nextBearing,
          pitch: nextPitch,
          bounds: nextBounds,
        },
      };
    }),
  baseLayer: TILE_PROVIDERS[0]?.name ?? '',
  setBaseLayer: (name) => set({ baseLayer: name }),
  baseLayerMute: 0,
  setBaseLayerMute: (mute) => set({ baseLayerMute: Math.min(1, Math.max(0, mute)) }),
  is3D: false,
  setIs3D: (v: boolean) => set({ is3D: v }),

  /* ─── Map Load State ─── */
  mapLoaded: false,
  setMapLoaded: (v: boolean) => set({ mapLoaded: v }),

  /* ─── Selected Feature ─── */
  selectedFeature: null,
  setSelectedFeature: (f) => set({ selectedFeature: f }),

  /* ─── Perception Buffer（已废弃）───
   * 原本由 use-websocket.ts 推送实时感知事件，但该 hook 从未在任何组件挂载，
   * 整个 perception 通道一直处于"安静失效"状态。useWebSocket hook 在审计
   * PR 4 中被删除，这里同步删除残留 state。如未来恢复实时感知，应改走
   * SSE 单一通道（与 chat 流统一），不再单独维护 WS perception 队列。
   */

  /* ─── System Callback ─── */
  // 审计 F35：之前 pendingSystemMessage 是单字符串，rapid back-to-back 调用
  // 互相覆盖。改为队列：setPendingSystemMessage 入队，consumer 调用
  // clearPendingSystemMessage 取出最早的。
  pendingSystemMessage: null as SystemMessage | null,
  _systemMessageQueue: [] as SystemMessage[],
  setPendingSystemMessage: (msg: string | null, level?: 'info' | 'success' | 'error') =>
    set((s) => {
      if (msg === null) {
        // null = 清空信号（向后兼容）
        return { pendingSystemMessage: null, _systemMessageQueue: [] };
      }
      const payload = level ? { text: msg, level } : msg;
      // 入队；如果当前 pendingSystemMessage 为空则立即激活
      if (s.pendingSystemMessage === null) {
        return { pendingSystemMessage: payload, _systemMessageQueue: [] };
      }
      // 上限（与其它 UI feed 同档）：无人 drain 时队列不得无界增长，超限丢最旧。
      const next = [...s._systemMessageQueue, payload];
      return {
        _systemMessageQueue:
          next.length > MAX_SYSTEM_MESSAGE_QUEUE
            ? next.slice(next.length - MAX_SYSTEM_MESSAGE_QUEUE)
            : next,
      };
    }),
  // consumer 调用：取出并激活下一条（无下一条则置 null）
  drainSystemMessage: () =>
    set((s) => {
      if (s._systemMessageQueue.length > 0) {
        const [next, ...rest] = s._systemMessageQueue;
        return { pendingSystemMessage: next, _systemMessageQueue: rest };
      }
      return { pendingSystemMessage: null, _systemMessageQueue: [] };
    }),

  /* ─── Agent UI ─── */
  aiStatus: 'idle' as AiStatus,
  setAiStatus: (status: AiStatus) => set({ aiStatus: status }),
  activeLeftTab: 'chat' as LeftTab,
  // UI V3：选择 tab 即打开 context panel（nav rail 语义）；折叠由
  // toggleLeftPanel / setLeftPanelOpen 或再次点击 active rail item 完成。
  // Workbench V4（Wave 3）：tab 切换同时记入当前模式的记忆槽 —— 模式切换
  // 时不丢各模式自己的上下文（面板组合不复制地图状态）。
  setActiveLeftTab: (tab: LeftTab) =>
    set((s) => ({
      activeLeftTab: tab,
      leftPanelOpen: true,
      // R1 不变式：只有属于当前模式词表的 tab 才写入模式记忆槽 —— 否则
      // setWorkbenchMode 切回该模式时会恢复成界外 tab（如 explore 模式
      // 记住 'analysis'）。
      modeActiveTab: MODE_TABS[s.mode]?.includes(tab)
        ? { ...s.modeActiveTab, [s.mode]: tab }
        : s.modeActiveTab,
    })),
  activeTool: null,
  setActiveTool: (tool: string | null) => set({ activeTool: tool }),
  // UI V3 overlay 互斥：history / settings / templates 同时最多打开一个，
  // 避免多层 drawer 互相遮挡（审计：7 个独立可见性布尔值无协调）。
  historyOpen: false,
  setHistoryOpen: (open: boolean) =>
    set(open ? { historyOpen: true, settingsOpen: false, templatesOpen: false } : { historyOpen: false }),
  templatesOpen: false,
  setTemplatesOpen: (open: boolean) =>
    set(open ? { templatesOpen: true, settingsOpen: false, historyOpen: false } : { templatesOpen: false }),
  settingsTab: 'llm' as SettingsTab,
  setSettingsTab: (tab: SettingsTab) => set({ settingsTab: tab }),
  sessions: [],
  setSessions: (sessions) => set({ sessions }),
  // #558: 项目 tab 选择的镜像（chat 请求携带 project_id 的 producer）。
  activeProjectId: null as string | null,
  setActiveProjectId: (projectId) => set({ activeProjectId: projectId }),
  // ADR-0317: 「固化为工作流」桥（一次性消费，workspace hook 读后即清）。
  // ADR-0324 P3-2: 请求带 issuedAt，消费方对超龄请求只清不消费（TTL 15s）。
  workflowEditorRequest: null as {
    projectId: string;
    workflowId: string;
    issuedAt: number;
  } | null,
  setWorkflowEditorRequest: (request) => set({ workflowEditorRequest: request }),

  /* ─── v2 Panel Visibility ─── */
  hudOpen: false,
  setHudOpen: (open) => set({ hudOpen: open }),
  // ragPanel 与 settings 同层 drawer（z-[101]），打开时互斥（同上 UI V3 overlay 互斥）。
  ragPanelOpen: false,
  setRagPanelOpen: (open) =>
    set(open ? { ragPanelOpen: true, settingsOpen: false } : { ragPanelOpen: false }),
  tweaksOpen: false,
  setTweaksOpen: (open) => set({ tweaksOpen: open }),

  /* ─── 知识库 citation 注入（ADR-0145）─── */
  pendingChatInjection: null,
  setPendingChatInjection: (text) => set({ pendingChatInjection: text }),
  clearPendingChatInjection: () => set({ pendingChatInjection: null }),

  /* ─── v2 UI Tweaks ─── */
  // 与 --accent 同值：accent 底 + 白字需达 AA（旧的 #16a34a 只有 3.3:1）。
  accentColor: '#15803d',
  setAccentColor: (color) => set({ accentColor: color }),
  theme: 'light' as const,
  setTheme: (theme) => set({ theme }),
  fontSize: 15,
  setFontSize: (size) => set({ fontSize: size }),
  sidebarWidth: 330,
  // UI V3 review：280–420 clamp 收敛到 setter（之前只在 context panel 的拖拽
  // 手柄处 clamp，tweaks 滑杆 240–480 可绕过并使 separator 的 aria-min/max 失真）。
  setSidebarWidth: (width) => {
    const { min, max } = sidebarWidthLimit();
    set({ sidebarWidth: Math.min(max, Math.max(min, Math.round(width))) });
  },
  // 宽视图是临时视图态（不持久化）：刷新回到用户自己的 sidebarWidth。
  panelExpanded: false,
  setPanelExpanded: (expanded) => set({ panelExpanded: expanded }),

  /* ─── v2 Feature Data ─── */
  opsLog: [],
  // FE-3: 上限 200 —— 操作日志只做近期活动展示，长会话无界增长无意义
  // （findings E4）。超限丢最旧的（队首是最新，保留前 200）。
  pushOpLog: (entry) => set((s) => {
    const next = [entry, ...s.opsLog];
    return { opsLog: next.length > MAX_OPS_LOG ? next.slice(0, MAX_OPS_LOG) : next };
  }),
  clearOpsLog: () => set({ opsLog: [] }),
  ragResults: [],
  setRagResults: (results) => set({ ragResults: results }),
  exports: [],
  setExports: (items) => set({ exports: items }),
  addExport: (item: ExportItem) => set((s) => {
    const next = [item, ...s.exports];
    return { exports: next.length > MAX_UI_FEED ? next.slice(0, MAX_UI_FEED) : next };
  }),
  causalChain: [],
  pushCausalEntry: (entry) => set((s) => {
    const next = [entry, ...s.causalChain];
    return { causalChain: next.length > MAX_UI_FEED ? next.slice(0, MAX_UI_FEED) : next };
  }),
  clearCausalChain: () => set({ causalChain: [] }),

  /* ─── Demo Mode ─── */
  demoMode: false,
  setDemoMode: (enabled) => set({ demoMode: enabled }),

  /* ─── Cartography Live Context ─── */
  cartographyTitle: null,
  setCartographyTitle: (title) => set({ cartographyTitle: title }),
  focusLayerId: null,
  focusLayerOrigin: null,
  focusLayer: (layerId, options) => set(
    layerId
      ? { focusLayerId: layerId, focusLayerOrigin: options?.source ?? 'user' }
      : { focusLayerId: null, focusLayerOrigin: null },
  ),

  /* ─── Export Layout ─── */
  exportSettings: {
    isExportMode: false,
    title: '',
    subtitle: '',
    author: '',
    dataSource: '',
    showWatermark: true,
    showCompass: true,
    showScale: true,
    showLegend: true,
    showMetadata: true,
    showGraticules: false,
    paperSize: 'screen',
    orientation: 'landscape',
    dpi: 96,
    format: 'png',
    atlasEnabled: false,
    atlasDriver: 'category',
    atlasCategoryProperty: '',
    atlasLayerId: '',
    atlasIncludeCover: true,
    atlasTitle: '',
    atlasBatch: false,
  },
  updateExportSettings: (updates) =>
    set((s) => ({
      exportSettings: { ...s.exportSettings, ...updates },
    })),
});
