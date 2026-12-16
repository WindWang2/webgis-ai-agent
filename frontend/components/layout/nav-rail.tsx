'use client';

/**
 * NavRail — 主导航竖排图标栏（UI V3 → Workbench V4）。
 *
 * 取代 7 个等宽水平 tab（330px 宽下每个仅 ~47px，标签折行挤压）。
 * - role=tablist + aria-orientation=vertical，roving tabindex；
 * - ArrowUp/Down/Home/End 键盘导航（自动激活）；
 * - 点击 inactive tab → 激活并打开 context panel；点击 active tab → 折叠面板（地图优先）；
 * - 徽标：图层数 / 导出数（无永久 animate-pulse）；
 * - 底部工具区：模板库（drawer，非 tab）+ 面板折叠。
 *
 * Workbench V4（Wave 3）：顶部三模式切换（Explore/Analyze/Compose）——
 * 模式只改变 tab 组合（MODE_TABS 词表），不复制地图状态；每个模式记忆
 * 自己的 active tab；agent 经 set_mode 命令切换时 modeOrigin='agent'，
 * rail 显示一键返回控件（不丢用户上下文）。
 */
import { useCallback, useEffect, useMemo, useRef } from 'react';
import {
  MessageCircle,
  Folder,
  Boxes,
  Database,
  Layers,
  Triangle,
  ListChecks,
  Printer,
  LayoutTemplate,
  PanelLeftClose,
  PanelLeftOpen,
  ClipboardList,
  Compass,
  FlaskConical,
  PenTool,
  Undo2,
  Activity,
  Store,
  Radar,
  Cpu,
  Workflow,
  Target,
  Layers3,
  Braces,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import clsx from 'clsx';
import { useHudStore } from '@/lib/store/useHudStore';
import { useT } from '@/lib/i18n/useT';
import { useHydrated } from '@/lib/hooks/use-hydrated';
import { LayoutDashboard } from 'lucide-react';
import type { LeftTab } from '@/lib/store/hud-types';
import {
  MODE_TABS,
  WORKBENCH_MODES,
  type WorkbenchMode,
} from '@/lib/store/slices/workbenchSlice';

interface RailTabDef {
  key: LeftTab;
  icon: LucideIcon;
}

/** 分组顺序即渲染顺序；null = 分隔线 */
const RAIL_GROUPS: Array<Array<RailTabDef>> = [
  [{ key: 'chat', icon: MessageCircle }],
  [
    { key: 'project', icon: Folder },
    { key: 'data_sources', icon: Database },
    { key: 'lakehouse', icon: Boxes },
    { key: 'layers', icon: Layers },
    { key: 'components', icon: LayoutDashboard },
  ],
  [
    { key: 'analysis', icon: Triangle },
    { key: 'tasks', icon: ListChecks },
    // 批量生产工作台（GOAL-20261130-05 WP4b）—— append-only 注册行，紧随 tasks。
    { key: 'batch', icon: Layers3 },
    // Python 执行工作台（GOAL-20261215-P3/ADR-0345）—— append-only 注册行，居词表尾。
    { key: 'python', icon: Braces },
    { key: 'results', icon: ClipboardList },
  ],
  [{ key: 'export_layout', icon: Printer }],
  // V9（ADR-0145）：智能资产面板（append-only 追加，不重排既有组）。
  [
    { key: 'market', icon: Store },
    { key: 'modelops', icon: Cpu },
  ],
  // ADR-0142：运维控制台（ops-console-v9）—— append-only 注册行，与 D/F/H/J 同规则。
  [{ key: 'ops', icon: Activity }],
  // Agent 运行控制台（cockpit.v1）—— append-only 注册行，居词表尾。
  [{ key: 'cockpit', icon: Radar }],
  // 可视化 GIS 模型构建器 —— append-only 注册行，居词表尾。
  [{ key: 'model', icon: Workflow }],
  // 概率抽样调查与精度核查工作台 —— append-only 注册行，居词表尾。
  [{ key: 'survey', icon: Target }],
];

const RAIL_TABS: RailTabDef[] = RAIL_GROUPS.flat();

const MODE_META: Record<WorkbenchMode, { icon: LucideIcon }> = {
  explore: { icon: Compass },
  analyze: { icon: FlaskConical },
  compose: { icon: PenTool },
};

/** 'exports' tab 无 rail 图标（export_layout 别名），模式词表内过滤。 */
function modeRailTabs(mode: WorkbenchMode): RailTabDef[] {
  const allowed = new Set(MODE_TABS[mode]);
  return RAIL_TABS.filter((tab) => allowed.has(tab.key));
}

export function NavRail({ variant = 'vertical' }: { variant?: 'vertical' | 'bottom' }) {
  const t = useT('layout');
  const activeTab = useHudStore((s) => s.activeLeftTab);
  const setActiveTab = useHudStore((s) => s.setActiveLeftTab);
  // 与 TopBar 同：hydrate 前按 SSR 默认（展开）渲染，避免窄屏 hydration 分叉。
  const hydrated = useHydrated();
  const storeLeftPanelOpen = useHudStore((s) => s.leftPanelOpen);
  const leftPanelOpen = hydrated ? storeLeftPanelOpen : true;
  const toggleLeftPanel = useHudStore((s) => s.toggleLeftPanel);
  const setTemplatesOpen = useHudStore((s) => s.setTemplatesOpen);
  const layerCount = useHudStore((s) => s.layers.length);
  const exportCount = useHudStore((s) => s.exports.length);
  const resultCount = useHudStore((s) => s.results.length);
  // Workbench V4：模式词表 + agent 切换回执。
  const mode = useHudStore((s) => s.mode);
  const modeOrigin = useHudStore((s) => s.modeOrigin);
  const setWorkbenchMode = useHudStore((s) => s.setWorkbenchMode);

  const badges: Partial<Record<LeftTab, number | undefined>> = {
    layers: layerCount > 0 ? layerCount : undefined,
    export_layout: exportCount > 0 ? exportCount : undefined,
    results: resultCount > 0 ? resultCount : undefined,
  };

  // 模式只改变 tab 组合；'exports' 无 rail 图标，已由 modeRailTabs 过滤。
  // rail 顺序保持 RAIL_GROUPS 稳定序（空间记忆不随模式重排）。
  const visibleTabs = useMemo(() => modeRailTabs(mode), [mode]);

  const tabRefs = useRef<Map<string, HTMLButtonElement>>(new Map());

  const isTabActive = useCallback(
    (key: LeftTab) =>
      activeTab === key || (key === 'export_layout' && activeTab === 'exports'),
    [activeTab]
  );

  const activateTab = useCallback(
    (key: LeftTab) => {
      if (isTabActive(key)) {
        // 点击当前 tab → 折叠/展开面板（地图优先）
        toggleLeftPanel();
      } else {
        setActiveTab(key); // store：切 tab 即打开面板
      }
    },
    [isTabActive, setActiveTab, toggleLeftPanel]
  );

  // Review R1（MAJOR-3）：tab 协调已上收 setWorkbenchMode（store 内落
  // activeLeftTab）—— 用户与 agent 路径共享同一协调，rail 不再重复。
  const switchMode = useCallback(
    (next: WorkbenchMode) => {
      if (next === mode) return;
      setWorkbenchMode(next, 'user');
    },
    [mode, setWorkbenchMode],
  );

  /** agent 切换模式的一键返回：恢复 agent 切换前用户所在模式（store 记录）。 */
  const revertAgentMode = useCallback(() => {
    const target = useHudStore.getState().userModeBeforeAgent ?? 'explore';
    setWorkbenchMode(target, 'user');
  }, [setWorkbenchMode]);

  // Review R1（a11y MAJOR-2）：模式切换会卸载不在新词表内的 tab —— 若焦点
  // 在被卸载的 tab 上，activeElement 落到 body。effect 把焦点收回当前
  // active tab。
  const prevModeRef = useRef(mode);
  useEffect(() => {
    if (prevModeRef.current !== mode) {
      prevModeRef.current = mode;
      if (document.activeElement === document.body) tabRefs.current.get(activeTab)?.focus();
    }
  }, [mode, activeTab]);

  function onModeKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    const radios = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="radio"]'));
    const focusedIndex = radios.indexOf(document.activeElement as HTMLButtonElement);
    const index = focusedIndex >= 0 ? focusedIndex : WORKBENCH_MODES.indexOf(mode);
    let next: WorkbenchMode;
    switch (e.key) {
      case 'ArrowRight':
      case 'ArrowDown':
        next = WORKBENCH_MODES[(index + 1) % WORKBENCH_MODES.length];
        break;
      case 'ArrowLeft':
      case 'ArrowUp':
        next = WORKBENCH_MODES[(index + WORKBENCH_MODES.length - 1) % WORKBENCH_MODES.length];
        break;
      case 'Home':
        next = WORKBENCH_MODES[0];
        break;
      case 'End':
        next = WORKBENCH_MODES[WORKBENCH_MODES.length - 1];
        break;
      default:
        return;
    }
    e.preventDefault();
    e.currentTarget.querySelector<HTMLButtonElement>('button[value="' + next + '"]')?.focus();
    // Arrowing between modes must not open a modal sheet and trap keyboard focus.
    if (next !== mode) setWorkbenchMode(next, 'user', variant !== 'bottom' || leftPanelOpen);
  }

  const onTablistKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      const currentIndex = visibleTabs.findIndex((t) => isTabActive(t.key));
      // #1666：方向键跟随 aria-orientation —— 底部档 horizontal 用
      // ArrowLeft/ArrowRight，竖排档 vertical 用 ArrowUp/ArrowDown（修复前
      // 底部档只认 Up/Down，与声明的 horizontal 语义矛盾）。
      const prevKey = variant === 'bottom' ? 'ArrowLeft' : 'ArrowUp';
      const nextKey = variant === 'bottom' ? 'ArrowRight' : 'ArrowDown';
      let nextIndex: number | null = null;
      if (e.key === nextKey) nextIndex = ((currentIndex < 0 ? 0 : currentIndex) + 1) % visibleTabs.length;
      else if (e.key === prevKey)
        nextIndex = ((currentIndex < 0 ? 0 : currentIndex) - 1 + visibleTabs.length) % visibleTabs.length;
      else if (e.key === 'Home') nextIndex = 0;
      else if (e.key === 'End') nextIndex = visibleTabs.length - 1;
      if (nextIndex === null) return;
      e.preventDefault();
      const next = visibleTabs[nextIndex];
      // 自动激活语义（WAI-APG tabs, activation-on-focus）
      if (!isTabActive(next.key)) setActiveTab(next.key);
      else if (!leftPanelOpen) toggleLeftPanel();
      tabRefs.current.get(next.key)?.focus();
    },
    [variant, visibleTabs, isTabActive, leftPanelOpen, setActiveTab, toggleLeftPanel]
  );

  return (
    <nav
      aria-label={t('nav.main')}
      data-rail-variant={variant}
      // V4：宽度/顶距改用 --railW / --topH token；背景改为不透明 surface-panel，
      // 去掉 blur(28px) —— 面板压在持续重绘的地图画布上，backdrop-filter 是最贵
      // 的那一类，而且半透明面板会让底下的地图干扰图标可读性。
      className={
        variant === 'bottom'
          ? 'fixed inset-x-0 bottom-0 z-40 flex h-rail flex-row items-center gap-1 overflow-x-auto border-t border-edge-subtle bg-surface-panel px-1'
          : 'fixed left-0 top-topbar z-40 flex w-rail flex-col items-center border-r border-edge-subtle bg-surface-panel'
      }
      style={{
        bottom: 'var(--workspace-hud-edge, var(--stH))',
        transition: 'bottom 0.3s cubic-bezier(0.4, 0, 0.2, 1)',
        ...(variant === 'bottom' && {
          paddingLeft: 'max(4px, env(safe-area-inset-left, 0px))',
          paddingRight: 'max(4px, env(safe-area-inset-right, 0px))',
        }),
      }}
    >
      {/* Workbench V4：模式切换（只改面板组合，不复制地图状态） */}
      {/* Review R1（a11y MINOR-7）：radiogroup 的必需子元素只能是 radio ——
          agent 回执按钮移出分组容器；roving tabindex + 方向键按 APG radio。 */}
      <div className={variant === 'bottom' ? "flex shrink-0 flex-row items-center gap-1 border-b-0 px-1" : "flex w-full flex-col items-center gap-1 border-b border-edge-subtle py-2"}>
        {/* #1666：模式 radiogroup 方向随 variant 切换 —— 底部档 horizontal
            横向排布（修复前恒 flex-col，3 个模式按钮在 48px 底栏内纵向堆叠
            被裁剪）。竖排档维持 w-full 纵列。 */}
        <div
          role="radiogroup"
          aria-label={t('nav.workbenchMode')}
          aria-orientation={variant === 'bottom' ? 'horizontal' : 'vertical'}
          className={variant === 'bottom' ? "flex flex-row items-center gap-1" : "flex w-full flex-col items-center gap-1"}
          onKeyDown={onModeKeyDown}
        >
        {WORKBENCH_MODES.map((m) => {
          const ModeIcon = MODE_META[m].icon;
          const modeLabel = t(`modes.${m}`);
          const active = mode === m;
          return (
            <button
              key={m}
              role="radio"
              type="button"
              value={m}
              aria-checked={active}
              tabIndex={active ? 0 : -1}
              aria-label={t('nav.modeSuffix', { name: modeLabel })}
              title={t('nav.modeSuffix', { name: modeLabel })}
              data-testid={`mode-${m}`}
              onClick={() => switchMode(m)}
              className={clsx(
                'touch-target relative flex h-11 w-11 shrink-0 flex-col items-center justify-center gap-0.5 rounded-md px-0.5 transition-colors',
                active
                  // --accent-strong：--accent 直接叠 accent-soft 只剩 4.29:1
                  // （axe 冒烟 P2 2026-12-03），激活态文字走深一档令牌。
                  ? 'bg-status-accent-soft text-status-accent-strong'
                  : 'text-ink-secondary hover:bg-surface-hover hover:text-ink'
              )}
            >
              {active && (
                <span
                  aria-hidden
                  className={clsx('absolute rounded-pill bg-status-accent-vivid', variant === 'bottom'
                    ? 'bottom-0 left-1/2 h-0.5 w-4 -translate-x-1/2'
                    : 'left-0 top-1/2 h-5 w-0.5 -translate-y-1/2')}
                />
              )}
              <ModeIcon size={variant === 'bottom' ? 16 : 15} strokeWidth={active ? 2.1 : 1.6} aria-hidden />
              <span aria-hidden className={clsx('max-w-full truncate text-micro leading-none', active && 'font-semibold')}>
                {modeLabel}
              </span>
            </button>
          );
        })}
        </div>
        {modeOrigin === 'agent' && (
          <button
            type="button"
            data-testid="mode-agent-revert"
            aria-label={t('nav.agentRevertAria')}
            title={t('nav.agentRevertTitle')}
            onClick={revertAgentMode}
            className="touch-target flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-status-warning transition-colors hover:bg-surface-hover"
          >
            <Undo2 size={15} aria-hidden />
          </button>
        )}
      </div>

      <div
        role="tablist"
        aria-label={t('nav.workspacePanels')}
        aria-orientation={variant === 'bottom' ? 'horizontal' : 'vertical'}
        onKeyDown={onTablistKeyDown}
        // #1666：tablist 排列方向必须随 variant 切换，与 aria-orientation
        // 一致。修复前恒 flex-col：底部档 14 个 tab 纵向堆叠、被 h-rail
        // (48px) 底栏裁剪，chat tab 命中被地图 canvas 拦截、实际不可点。
        // 底部档改 flex-row + flex-1/min-w-0 收进剩余宽度，超宽时由自身
        // overflow-x-auto 横向滚动（chat 居首恒可见可点）；竖向 padding 去掉
        // —— 触屏 .touch-target 已把 tab 提到 44px，48px 底栏内不留余量。
        className={
          variant === 'bottom'
            ? 'flex flex-1 min-w-11 flex-row items-center gap-1 overflow-x-auto'
            : 'flex w-full flex-1 flex-col items-center gap-1 overflow-y-auto py-2'
        }
      >
        {visibleTabs.map(({ key, icon: Icon }) => {
          const label = t(`tabs.${key}`);
          const active = isTabActive(key);
          const badge = badges[key];
          return (
            <button
              key={key}
              ref={(el) => {
                if (el) tabRefs.current.set(key, el);
                else tabRefs.current.delete(key);
              }}
              role="tab"
              id={`rail-tab-${key}`}
              // aria-selected 只表达“当前 tab”（APG）；面板开合由 panel
              // 自身 aria-hidden 与折叠按钮 aria-expanded 传达。
              aria-selected={active}
              aria-controls="workspace-panel"
              aria-label={label}
              title={label}
              tabIndex={active ? 0 : -1}
              onClick={() => activateTab(key)}
              // 审计修复：active 用的底色类与 hover 完全相同，于是
              // hover 当前 tab 时毫无反馈，"已选中" 与 "指针在上面" 视觉同源。
              // 现在 selected = accent 软底 + accent 图标 + 左侧指示条，
              // hover 只是中性底色，两者不再混淆。
              className={clsx(
                'touch-target relative flex h-9 w-9 shrink-0 items-center justify-center rounded-md transition-colors',
                active
                  ? 'bg-status-accent-soft text-status-accent'
                  : 'text-ink-secondary hover:bg-surface-hover hover:text-ink'
              )}
            >
              {active && leftPanelOpen && (
                <span
                  aria-hidden
                  className={clsx('absolute rounded-pill bg-status-accent-vivid', variant === 'bottom'
                    ? 'bottom-0 left-1/2 h-0.5 w-4 -translate-x-1/2'
                    : 'left-0 top-1/2 h-5 w-0.5 -translate-y-1/2')}
                />
              )}
              <Icon size={17} strokeWidth={active ? 2.1 : 1.6} aria-hidden />
              {badge !== undefined && (
                <span
                  aria-hidden
                  // 计数徽标是中性信息，不是交互重点 —— 之前用满饱和品牌绿，
                  // 与 active 指示条抢同一个视觉权重。
                  className="absolute right-0 top-0 inline-flex h-3.5 min-w-[14px] items-center justify-center rounded-pill bg-surface-sunken px-0.5 text-micro font-semibold tabular-nums text-ink-secondary ring-1 ring-edge-subtle"
                >
                  {badge}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {/* 工具区：模板库（drawer）+ 面板折叠 */}
      <div className={variant === 'bottom' ? "flex shrink-0 flex-row items-center gap-1 border-t-0 px-1" : "flex w-full flex-col items-center gap-1 border-t border-edge-subtle py-2"}>
        <button
          type="button"
          aria-label={t('nav.templates')}
          title={t('nav.templates')}
          onClick={() => setTemplatesOpen(true)}
          className="touch-target flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink"
        >
          <LayoutTemplate size={17} strokeWidth={1.6} aria-hidden />
        </button>
        <button
          type="button"
          aria-label={leftPanelOpen ? t('nav.collapsePanel') : t('nav.expandPanel')}
          aria-expanded={leftPanelOpen}
          aria-controls="workspace-panel"
          title={leftPanelOpen ? t('nav.collapsePanel') : t('nav.expandPanel')}
          onClick={toggleLeftPanel}
          className="touch-target flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink"
        >
          {leftPanelOpen ? (
            <PanelLeftClose size={17} strokeWidth={1.6} aria-hidden />
          ) : (
            <PanelLeftOpen size={17} strokeWidth={1.6} aria-hidden />
          )}
        </button>
      </div>
    </nav>
  );
}

export default NavRail;
