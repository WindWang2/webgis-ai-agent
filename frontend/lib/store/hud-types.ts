import type { Layer } from '@/lib/types/layer';
import type { GeoJSONFeatureCollection } from '@/lib/types';
import type { ExplorerTask } from '@/lib/types/explorer';
import type { AnalysisResult, LayerDescriptor, StepResultEvent } from '@/lib/results/types';
import type { WorkbenchSlice } from './slices/workbenchSlice';

export interface SelectedFeatureInfo {
  layerId: string;          // 渲染层 id (含 custom- 前缀)
  layerName?: string;       // 用户可读名 / 别名
  refId?: string;           // 数据 ref:xxx，方便后端关联 session 数据
  point: [number, number];  // 鼠标点击的 [lng, lat]
  properties: Record<string, unknown>;
  selectedAt: number;       // epoch ms
  // FE-4 (design §7)：稳定要素标识（id 属性或内容哈希）；缺省时由快照构造器回退
  featureId?: string | number;
  // FE-4 (design §7)：要素外接矩形 [W,S,E,N]，可算时给出（prompt 路径有界）
  bbox?: [number, number, number, number] | null;
  // #668: MVT selection truthfulness — tile-derived attributes are simplified/clipped.
  // When true the card and LLM context must not present tile geometry as source truth.
  isApproximate?: boolean;
}

export type AiStatus = 'idle' | 'thinking' | 'acting' | 'done' | 'error';
// 新增 v2 类型
export interface OpLogEntry {
  id: string;
  /** V5 journal 词表（封闭）：组织/图层操作 + undo/redo + typed 冲突审计。
   *  V7 增补 'sketch'：草图绘制/顶点编辑/删除（可逆，undo 粒度 = 单手势）。 */
  type:
    | 'add'
    | 'remove'
    | 'toggle'
    | 'flyto'
    | 'style'
    | 'sketch'
    | 'undo'
    | 'redo'
    | 'lock'
    | 'group'
    | 'reorder'
    | 'lock_conflict'
    | 'feature_edit';
  label: string;
  time: string;
  detail?: string;
  /** 操作来源（who：user=用户面板/键盘，agent=工具/收口通道）。 */
  actor?: 'user' | 'agent';
  /** V5 可逆性元数据：reversible=false 的操作不进 undo 栈（如删除落账）。 */
  reversible?: boolean;
}

export interface RagResult {
  id: string;
  source: string;
  score: string;
  chunks: number;
  excerpts: string[];
}

export interface ExportItem {
  id: string;
  name: string;
  type: 'png' | 'pdf' | 'svg' | 'geojson';
  size: string;
  date: string;
  filename?: string;
}

export interface ExportSettings {
  isExportMode: boolean;
  title: string;
  subtitle: string;
  author: string;
  dataSource: string;
  showWatermark: boolean;
  showCompass: boolean;
  showScale: boolean;
  showLegend: boolean;
  showMetadata: boolean;
  showGraticules: boolean;
  paperSize: 'screen' | 'A4' | 'A3';
  orientation: 'landscape' | 'portrait';
  dpi: number;
  format: 'png' | 'pdf' | 'svg' | 'geojson' | 'vector-pdf';
  /** C14：atlas 分页策略（仅 format = 'vector-pdf' 时参与导出请求；
   *  optional = 旧 fixture/持久化态缺省安全，运行时默认值在 uiSlice）。 */
  atlasEnabled?: boolean;
  atlasDriver?: 'frames' | 'category' | 'feature';
  atlasCategoryProperty?: string;
  atlasLayerId?: string;
  atlasIncludeCover?: boolean;
  atlasTitle?: string;
  atlasBatch?: boolean;
}

export interface CausalEntry {
  id: string;
  tool: string;
  mapAction?: string;
  time: string;
  toolInput?: string;
  mapEffect?: string;
  mapState?: Record<string, unknown>;
}

// V9（ADR-0145）：'market' / 'modelops' 为智能资产面板追加的 rail tab
// （append-only，见 nav-rail RAIL_GROUPS 末组）；'lakehouse' 来自 lakehouse-ui
// （ADR-0141），与二者并集共存。
// ADR-0142：'ops' 为运维控制台追加的 rail tab（append-only，居词表尾）。
// 'cockpit' 为 Agent 运行控制台追加的 rail tab（append-only，居词表尾）。
// 'model' 为可视化 GIS 模型构建器追加的 rail tab（append-only，居词表尾）。
// 'survey' 为概率抽样调查与精度核查工作台追加的 rail tab（append-only，居词表尾）。
// 'batch' 为批量生产工作台（GOAL-20261130-05 WP4b）追加的 rail tab（append-only，
// 紧随 'tasks'；仅 analyze 模式可见，见 workbenchSlice MODE_TABS）。
export type LeftTab = 'chat' | 'project' | 'layers' | 'components' | 'analysis' | 'exports' | 'export_layout' | 'data_sources' | 'tasks' | 'batch' | 'results' | 'lakehouse' | 'market' | 'modelops' | 'ops' | 'cockpit' | 'model' | 'survey' | 'python';
// 'python' 为 Python 执行工作台（GOAL-20261215-P3/ADR-0345）追加的 rail tab（append-only，居词表尾）。
export type SettingsTab = 'llm' | 'skills' | 'rag' | 'map' | 'system' | 'account';

// Workspace V2（Goal C5）：dock 基座 —— 工作区 UI 状态，与语义组件状态分离。
export type { DockSlice, DockRegion, DockRegionState } from './slices/dockSlice';

export type SystemMessage = string | { text: string; level: 'info' | 'success' | 'error' };

export interface SkillEntry {
  id: string;
  name: string;
  desc: string;
  category: string;
}

export interface RagSpatialDoc {
  id: string;
  name: string;
  type: string;
  features: number | null;
  indexed: boolean;
  size: string;
}

export interface RagConfig {
  vectorDb: string;
  collection: string;
}

export interface AnalysisAsset {
  id: number | string;
  filename?: string;
  original_name?: string;
  name?: string;
  geometry_type?: string | null;
  type?: string;
  created_at?: string | null;
  uploaded_at?: string | null;
  file_size?: number | string | null;
  size?: number | string | null;
}

export interface LlmConfig {
  baseUrl: string;
  apiKey: string;
  model: string;
  caching: boolean;
}

export interface SessionSummary {
  id: string;
  title: string;
  time: string;
  msgs: number;
  tags: string[];
}

export interface HudState extends WorkbenchSlice {
  /* ─── Layers ─── */
  layers: Layer[];
  layerIntentGeneration: number;
  addLayer: (layer: Layer) => void;
  removeLayer: (id: string) => void;
  toggleLayer: (id: string) => void;
  /** opts.source='server'：服务端回灌 —— 保留认证标签（B3 修复），不当作本地编辑。 */
  updateLayer: (id: string, updates: Partial<Layer>, opts?: { source?: 'user' | 'server' }) => void;
  reorderLayers: (layers: Layer[]) => void;
  setLayers: (layers: Layer[]) => void;
  clearLayers: () => void;

  /* ─── Annotations ─── */
  annotations: Record<string, unknown>[];
  addAnnotation: (feature: Record<string, unknown>) => void;
  clearAnnotations: () => void;

  /* ─── Layer Editing ─── */
  editingLayerId: string | null;
  setEditingLayerId: (id: string | null) => void;

  /* ─── Process Layers (temporary WS layers) ─── */
  processLayers: Record<string, GeoJSONFeatureCollection>;
  addProcessLayer: (stepId: string, geojson: GeoJSONFeatureCollection) => void;
  removeProcessLayer: (stepId: string) => void;
  clearProcessLayers: () => void;

  /* ─── Map View State (Real-time Perception) ─── */
  viewport: { center: [number, number]; zoom: number; bearing: number; pitch: number; bounds?: [number, number, number, number] };
  setViewport: (center: [number, number], zoom: number, bearing?: number, pitch?: number, bounds?: [number, number, number, number]) => void;
  baseLayer: string;
  setBaseLayer: (name: string) => void;
  /** 底图压饱和强度 0~1（0=原样）：底图之上、全部专题层之下的中性薄纱。 */
  baseLayerMute: number;
  setBaseLayerMute: (mute: number) => void;
  is3D: boolean;
  setIs3D: (v: boolean) => void;

  /* ─── Map Load State ─── */
  mapLoaded: boolean;
  setMapLoaded: (v: boolean) => void;

  /* ─── Selected Feature (set by map click, consumed by chat mapState payload) ─── */
  selectedFeature: SelectedFeatureInfo | null;
  setSelectedFeature: (f: SelectedFeatureInfo | null) => void;

  /* ─── Perception Buffer ── 已废弃（useWebSocket hook 删除后无生产消费者）── */

  /* ─── HUD Panel Visibility (legacy compat during migration) ─── */
  leftPanelOpen: boolean;
  rightPanelOpen: boolean;
  toggleLeftPanel: () => void;
  toggleRightPanel: () => void;

  /* ─── RAG Insight ─── */
  ragInsight: { title: string; content: string; source?: string } | null;
  setRagInsight: (insight: { title: string; content: string; source?: string } | null) => void;

  /* ─── System Callback ─── */
  // 审计 F35：pendingSystemMessage 现在是队列 -- rapid back-to-back 调用
  // 不再互相覆盖。consumer 调 drainSystemMessage 取下一条。
  pendingSystemMessage: SystemMessage | null;
  _systemMessageQueue: SystemMessage[];
  setPendingSystemMessage: (msg: string | null, level?: 'info' | 'success' | 'error') => void;
  drainSystemMessage: () => void;

  /* ─── Analysis Assets ─── */
  analysisAssets: AnalysisAsset[];
  fetchAnalysisAssets: (sessionId?: string) => Promise<void>;
  updateAsset: (assetId: number | string, updates: Partial<AnalysisAsset>) => void;
  deleteAsset: (assetId: number | string) => void;

  /* ─── System Settings ─── */
  settingsOpen: boolean;
  setSettingsOpen: (open: boolean) => void;
  llmConfig: Record<string, unknown>;
  setLlmConfig: (config: Record<string, unknown>) => void;
  availableSkills: SkillEntry[];
  setAvailableSkills: (skills: SkillEntry[]) => void;

  /* ─── Agent UI State ─── */
  aiStatus: AiStatus;
  setAiStatus: (status: AiStatus) => void;
  activeLeftTab: LeftTab;
  setActiveLeftTab: (tab: LeftTab) => void;
  activeTool: string | null;
  setActiveTool: (tool: string | null) => void;
  historyOpen: boolean;
  setHistoryOpen: (open: boolean) => void;
  /** 模板库 V2 drawer（UI V3：与 history/settings 互斥的 overlay 之一） */
  templatesOpen: boolean;
  setTemplatesOpen: (open: boolean) => void;
  /* ─── Dock（Workspace V2：工作区停靠，与语义组件状态分离；V7 布局系统）─── */
  dockPlacements: import('./slices/dockSlice').DockSlice['dockPlacements'];
  rightDock: import('./slices/dockSlice').DockSlice['rightDock'];
  bottomDock: import('./slices/dockSlice').DockSlice['bottomDock'];
  rightDockWidth: import('./slices/dockSlice').DockSlice['rightDockWidth'];
  bottomDockHeight: import('./slices/dockSlice').DockSlice['bottomDockHeight'];
  setRightDockWidth: import('./slices/dockSlice').DockSlice['setRightDockWidth'];
  setBottomDockHeight: import('./slices/dockSlice').DockSlice['setBottomDockHeight'];
  resetDockSizes: import('./slices/dockSlice').DockSlice['resetDockSizes'];
  dockPanel: import('./slices/dockSlice').DockSlice['dockPanel'];
  toggleDock: import('./slices/dockSlice').DockSlice['toggleDock'];
  undockRegion: import('./slices/dockSlice').DockSlice['undockRegion'];
  setActiveDockPanel: import('./slices/dockSlice').DockSlice['setActiveDockPanel'];
  attributeTableLayerId: import('./slices/dockSlice').DockSlice['attributeTableLayerId'];
  setAttributeTableLayerId: import('./slices/dockSlice').DockSlice['setAttributeTableLayerId'];
  resetDockState: import('./slices/dockSlice').DockSlice['resetDockState'];
  resetWorkbenchLayout: import('./slices/dockSlice').DockSlice['resetWorkbenchLayout'];
  pruneDockPanels: import('./slices/dockSlice').DockSlice['pruneDockPanels'];
  settingsTab: SettingsTab;
  setSettingsTab: (tab: SettingsTab) => void;
  sessions: SessionSummary[];
  setSessions: (sessions: SessionSummary[]) => void;

  /* --- Active Project Workspace (#558) --- */
  // 用户当前选中的项目（项目 tab 的 selectedProjectId 镜像），聊天请求借此
  // 携带 project_id，后端 context assembler 渲染项目摘要块。workspace 级状态：
  // 跨会话存活（项目 tab 的选择不因新会话而清空，清空会造成 UI 与请求不一致）。
  activeProjectId: string | null;
  setActiveProjectId: (projectId: string | null) => void;

  /* ─── Workflow editor bridge (ADR-0317，一次性消费；ADR-0324 P3-2 + issuedAt TTL) ─── */
  // chat 卡片「固化为工作流」编译成功后请求项目 tab 打开编辑器。
  workflowEditorRequest: { projectId: string; workflowId: string; issuedAt: number } | null;
  setWorkflowEditorRequest: (
    request: { projectId: string; workflowId: string; issuedAt: number } | null,
  ) => void;

  /* ─── Tool（V7：全局地图工具唯一真相，单字段互斥）─── */
  activeMapTool: import('./slices/toolSlice').ToolSlice['activeMapTool'];
  setActiveMapTool: import('./slices/toolSlice').ToolSlice['setActiveMapTool'];
  snappingEnabled: import('./slices/toolSlice').ToolSlice['snappingEnabled'];
  toggleSnapping: import('./slices/toolSlice').ToolSlice['toggleSnapping'];
  sketchDirty: import('./slices/toolSlice').ToolSlice['sketchDirty'];
  setSketchDirty: import('./slices/toolSlice').ToolSlice['setSketchDirty'];
  clearToolState: import('./slices/toolSlice').ToolSlice['clearToolState'];
  /* ─── G14：真实图层编辑目标 ─── */
  editTarget: import('./slices/toolSlice').ToolSlice['editTarget'];
  setEditTarget: import('./slices/toolSlice').ToolSlice['setEditTarget'];

  /* ─── Copilot（ADR-0194：画布意图工具 / 高亮 / 生成式微 UI / 上报遥测）─── */
  copilotTool: import('./slices/copilotSlice').CopilotSlice['copilotTool'];
  setCopilotTool: import('./slices/copilotSlice').CopilotSlice['setCopilotTool'];
  copilotHighlight: import('./slices/copilotSlice').CopilotSlice['copilotHighlight'];
  setCopilotHighlight: import('./slices/copilotSlice').CopilotSlice['setCopilotHighlight'];
  copilotWidgets: import('./slices/copilotSlice').CopilotSlice['copilotWidgets'];
  pushCopilotWidget: import('./slices/copilotSlice').CopilotSlice['pushCopilotWidget'];
  dismissCopilotWidget: import('./slices/copilotSlice').CopilotSlice['dismissCopilotWidget'];
  stagedCopilotEnvelope: import('./slices/copilotSlice').CopilotSlice['stagedCopilotEnvelope'];
  stageCopilotEnvelope: import('./slices/copilotSlice').CopilotSlice['stageCopilotEnvelope'];
  consumeStagedCopilotEnvelope: import('./slices/copilotSlice').CopilotSlice['consumeStagedCopilotEnvelope'];
  copilotReportLatencyMs: import('./slices/copilotSlice').CopilotSlice['copilotReportLatencyMs'];
  recordCopilotReportLatency: import('./slices/copilotSlice').CopilotSlice['recordCopilotReportLatency'];
  clearCopilotState: import('./slices/copilotSlice').CopilotSlice['clearCopilotState'];

  /* ─── v2 Panel Visibility ─── */
  hudOpen: boolean;
  setHudOpen: (open: boolean) => void;
  ragPanelOpen: boolean;
  setRagPanelOpen: (open: boolean) => void;
  tweaksOpen: boolean;
  setTweaksOpen: (open: boolean) => void;

  /* ─── 知识库 citation 注入（ADR-0145）─── */
  // 非空时 ChatTab 把该文本拼入输入框草稿并立即 clear（对象/字符串身份
  // 变化即触发消费，无需额外序号）。chat API 的 message 是纯字符串、无
  // 结构化附件字段 —— 注入走草稿由用户确认发送，不静默代发。
  pendingChatInjection: string | null;
  setPendingChatInjection: (text: string) => void;
  clearPendingChatInjection: () => void;

  /* ─── v2 UI Tweaks ─── */
  accentColor: string;
  setAccentColor: (color: string) => void;
  theme: 'light' | 'dark';
  setTheme: (theme: 'light' | 'dark') => void;
  fontSize: number;
  setFontSize: (size: number) => void;
  sidebarWidth: number;
  setSidebarWidth: (width: number) => void;
  /** 面板「展开为宽视图」：数据密集页签（运维/驾驶舱/数据湖/结果表格）
   *  临时加宽到视口约一半，不改写用户拖拽的 sidebarWidth。 */
  panelExpanded: boolean;
  setPanelExpanded: (expanded: boolean) => void;

  /* ─── v2 Feature Data ─── */
  opsLog: OpLogEntry[];
  pushOpLog: (entry: OpLogEntry) => void;
  clearOpsLog: () => void;
  ragResults: RagResult[];
  setRagResults: (results: RagResult[]) => void;
  exports: ExportItem[];
  setExports: (items: ExportItem[]) => void;
  addExport: (item: ExportItem) => void;
  causalChain: CausalEntry[];
  pushCausalEntry: (entry: CausalEntry) => void;
  clearCausalChain: () => void;

  /* ─── Demo Mode ─── */
  demoMode: boolean;
  setDemoMode: (enabled: boolean) => void;

  /* ─── Settings Data ─── */
  skills: SkillEntry[];
  setSkills: (skills: SkillEntry[]) => void;
  ragConfig: RagConfig;
  setRagConfig: (config: Partial<RagConfig>) => void;
  llmConfigFull: LlmConfig;
  setLlmConfigFull: (config: Partial<LlmConfig>) => void;

  /* ─── Cartography Live Context ─── */
  cartographyTitle: string | null;
  setCartographyTitle: (title: string | null) => void;
  focusLayerId: string | null;
  /**
   * 聚焦请求的来源：`'user'` = 用户点击（缺省）；`'agent'` = Agent 图层挂载后
   * 的自动取景。地图面板据此决定取景后是否以用户通道提交 `set_view`。
   */
  focusLayerOrigin: 'user' | 'agent' | null;
  focusLayer: (layerId: string | null, options?: { source?: 'user' | 'agent' }) => void;

  /* --- Explorer Tasks --- */
  explorerTasks: ExplorerTask[];
  addExplorerTask: (task: ExplorerTask) => void;
  updateExplorerTask: (taskId: string, updates: Partial<ExplorerTask>) => void;
  removeExplorerTask: (taskId: string) => void;
  /** #548: session-scoped — cleared on session switch / new session. */
  clearExplorerTasks: () => void;
  /** #548 polish: 已关闭卡片的 task_id 记忆（有界）—— 进度事件继续到达时
   * 不得复活已关闭的卡片。 */
  dismissedExplorerTaskIds: string[];
  dismissExplorerTask: (taskId: string) => void;

  /* ─── Analysis Results Workbench (session-scoped, bounded, non-persisted) ─── */
  results: AnalysisResult[];
  selectedResultId: string | null;
  /** Stash preceding tool_call args (best-effort input evidence). */
  captureToolCallArgs: (tool: string, argsStr: string) => void;
  /** Discard the oldest queued args for a tool (its call failed or was cancelled). */
  discardPendingToolArgs: (tool: string) => void;
  /**
   * #466: drop every queued tool-arg entry (turn boundary / stream death) —
   * pending evidence is TURN-scoped, never carried into the next turn.
   */
  resetPendingToolArgs: () => void;
  /** Normalize + record a step_result event; returns the result id (or undefined if ignored). */
  captureStepResult: (step: StepResultEvent) => string | undefined;
  /** Merge lazy /layers/descriptor metadata into a result's output (no CRS fabrication). */
  enrichResultOutput: (resultId: string, ref: string, descriptor: LayerDescriptor) => void;
  selectResult: (id: string | null) => void;
  removeResult: (id: string) => void;
  clearResults: () => void;

  /* ─── Export Layout ─── */
  exportSettings: ExportSettings;
  updateExportSettings: (updates: Partial<ExportSettings>) => void;
}

export interface ToolCallEntry {
  id: string;
  tool: string;
  arguments?: string;
  status: 'running' | 'completed' | 'failed';
  result?: any;
  hasGeojson?: boolean;
  error?: string;
  startedAt?: number;
  completedAt?: number;
  /** Bound map layer id derived from the step_result payload (geojson_ref). Empty when no layer was mounted. */
  layerId?: string;
  /** V7：后端 step_id（tool_call/step_result 载荷在场时捕获）。终态匹配
   *  优先按 stepId（同 turn 两次同名工具不再错配），缺席回落工具名。 */
  stepId?: string;
  /** ADR-0288：嵌套调用（如 codemode 脚本内的 GIS 调用）的父 step_id。
   * 在场时该行渲染为父工具行下的子行；顶层调用缺席（零漂移）。 */
  parentStepId?: string;
  /** GOAL-20261201-01：组合嵌套深度（1 = 第一层；顶层缺席）。 */
  depth?: number;
}

export type PlanProposalStatus = 'pending' | 'approved' | 'rejected' | 'revising';

export interface PlanProposalPayload {
  plan_id: string;
  title: string;
  summary?: string;
  step_count: number;
  destructive_steps?: string[];
  steps_preview?: Array<{ id: string; tool: string; purpose?: string; destructive?: boolean }>;
  status: PlanProposalStatus;
}

/* ─── Workbench V4（Goal C Wave 1）：统一工作区投影 ───
 * UI projection / transient state（模式 / 选择 / 分组树 / 对比），
 * 不承载地图语义真相 —— 见 slices/workbenchSlice.ts 模块头注释。 */
export type {
  WorkbenchSlice,
  WorkbenchMode,
  WorkbenchModeOrigin,
  LayerGroupEntity,
  ComparisonState,
  ComparisonKind,
} from './slices/workbenchSlice';
