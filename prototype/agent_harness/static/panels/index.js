// Panel registry for the migrated original Web workbench tabs.
// Built-in panels (chat/layers/artifacts) live in workbench.html; the rest
// are lazy-loaded ES modules under /static/panels/.

const ICON_ATTRS = 'viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"';

const icon = (body) => `<svg ${ICON_ATTRS}>${body}</svg>`;

export const PANELS = [
  {
    id: 'chat',
    title: '对话',
    subtitle: '自然语言驱动地图',
    icon: icon('<path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/>'),
  },
  {
    id: 'project',
    title: '项目',
    subtitle: '项目空间与工作流',
    icon: icon('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'),
    loader: () => import('./project.js'),
  },
  {
    id: 'data_sources',
    title: '数据',
    subtitle: '数据源接入与管理',
    icon: icon('<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>'),
    loader: () => import('./data_sources.js'),
  },
  {
    id: 'lakehouse',
    title: '数据湖',
    subtitle: '空间表、SQL 与 STAC',
    icon: icon('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18"/><path d="M7 15h.01M11 15h.01"/>'),
    loader: () => import('./lakehouse.js'),
  },
  {
    id: 'layers',
    title: '图层',
    subtitle: '地图图层与分支',
    icon: icon('<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>'),
  },
  {
    id: 'artifacts',
    title: '产物',
    subtitle: '引用、上下文与用量',
    icon: icon('<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/>'),
  },
  {
    id: 'components',
    title: '组件',
    subtitle: '地图组件与图面元素',
    icon: icon('<rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/>'),
    loader: () => import('./components.js'),
  },
  {
    id: 'analysis',
    title: '分析',
    subtitle: '空间分析工具',
    icon: icon('<path d="M3 12h4l3-8 4 16 3-8h4"/>'),
    loader: () => import('./analysis.js'),
  },
  {
    id: 'tasks',
    title: '任务',
    subtitle: '异步任务与执行进度',
    icon: icon('<path d="M3 6l2 2 3-3"/><path d="M3 13l2 2 3-3"/><path d="M12 6h9M12 13h9M12 20h9"/><path d="M3 20h4"/>'),
    loader: () => import('./tasks.js'),
  },
  {
    id: 'results',
    title: '结果',
    subtitle: '分析结果与数据引用',
    icon: icon('<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>'),
    loader: () => import('./results.js'),
  },
  {
    id: 'export_layout',
    title: '制图',
    subtitle: '地图版面与导出布局',
    icon: icon('<polygon points="3 6 9 3 15 6 21 3 21 18 15 21 9 18 3 21"/><path d="M9 3v15M15 6v15"/>'),
    loader: () => import('./export_layout.js'),
  },
  {
    id: 'exports',
    title: '导出',
    subtitle: '导出记录与文件',
    icon: icon('<path d="M12 3v12"/><path d="M7 10l5 5 5-5"/><path d="M4 21h16"/>'),
    loader: () => import('./exports.js'),
  },
  {
    id: 'market',
    title: '市场',
    subtitle: '扩展与插件',
    icon: icon('<path d="M4 4h16l1 5H3z"/><path d="M5 9v11h14V9"/><path d="M9 20v-6h6v6"/>'),
    loader: () => import('./market.js'),
  },
  {
    id: 'modelops',
    title: 'ModelOps',
    subtitle: '模型运行与指标',
    icon: icon('<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>'),
    loader: () => import('./modelops.js'),
  },
  {
    id: 'ops',
    title: '运维',
    subtitle: '服务健康与队列',
    icon: icon('<path d="M2 12h4l3-9 6 18 3-9h4"/>'),
    loader: () => import('./ops.js'),
  },
  {
    id: 'cockpit',
    title: '控制台',
    subtitle: 'Agent 运行总览',
    icon: icon('<path d="M12 14l4-4"/><path d="M4 18a9 9 0 1 1 16 0"/><circle cx="12" cy="14" r="2"/>'),
    loader: () => import('./cockpit.js'),
  },
  {
    id: 'model',
    title: '建模',
    subtitle: '可视化模型编排',
    icon: icon('<circle cx="6" cy="6" r="2"/><circle cx="18" cy="6" r="2"/><circle cx="12" cy="18" r="2"/><path d="M6 8v2a4 4 0 0 0 4 4h2M18 8v2a4 4 0 0 1-4 4h-2"/>'),
    loader: () => import('./model.js'),
  },
  {
    id: 'survey',
    title: '精度核查',
    subtitle: '抽样核查与质量评估',
    icon: icon('<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V2h6v2"/><path d="M9 12l2 2 4-4"/>'),
    loader: () => import('./survey.js'),
  },
  {
    id: 'batch',
    title: '批量生产',
    subtitle: '批量任务与并发控制',
    icon: icon('<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>'),
    loader: () => import('./batch.js'),
  },
  {
    id: 'python',
    title: 'Python 工作台',
    subtitle: '交互式 Notebook',
    icon: icon('<path d="M4 17l6-5-6-5"/><path d="M12 19h8"/>'),
    loader: () => import('./python.js'),
  },
];

export const PANEL_BY_ID = Object.fromEntries(PANELS.map((p) => [p.id, p]));
