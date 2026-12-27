// Shared demo data + helpers for the migrated Workbench panels.
// Panels are ES modules; core workbench passes a ctx object to render(container, ctx).

const styleId = 'wb-panel-shared-style';
if (!document.getElementById(styleId)) {
  const style = document.createElement('style');
  style.id = styleId;
  style.textContent = `
    .wb-panel { display: flex; flex-direction: column; gap: 12px; padding-bottom: 18px; }
    .wb-toolbar { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
    .wb-toolbar .grow { flex: 1; min-width: 8px; }
    .wb-search { flex: 1; min-width: 120px; height: 30px; background: var(--surface-raised); border: 1px solid var(--border-default); border-radius: 6px; padding: 0 9px; outline: none; font-size: 12px; color: var(--text-primary); }
    .wb-search:focus { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); }
    .wb-btn { border: 1px solid var(--border-default); background: var(--surface-raised); color: var(--text-primary); border-radius: 5px; padding: 4px 9px; min-height: 28px; font-size: 11.5px; font-weight: 500; cursor: pointer; display: inline-flex; align-items: center; gap: 5px; }
    .wb-btn:hover { background: var(--surface-sunken); }
    .wb-btn.primary { background: var(--accent); border-color: var(--accent); color: var(--text-on-accent); font-weight: 600; }
    .wb-btn.primary:hover { background: var(--accent-strong); border-color: var(--accent-strong); }
    .wb-btn.ghost { background: transparent; border-color: transparent; }
    .wb-btn.ghost:hover { background: var(--surface-hover); }
    .wb-btn.danger { color: var(--critical); }
    .wb-btn.small { padding: 2px 7px; min-height: 24px; font-size: 11px; }
    .wb-btn:disabled { opacity: .45; cursor: not-allowed; }
    .wb-section { display: flex; flex-direction: column; gap: 7px; }
    .wb-section-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
    .wb-section-title { font-size: 11px; font-weight: 600; color: var(--text-muted); letter-spacing: .02em; }
    .wb-card { border: 1px solid var(--border-subtle); background: var(--surface-raised); border-radius: 8px; padding: 9px 10px; box-shadow: var(--elevation-raised); display: flex; flex-direction: column; gap: 5px; }
    .wb-card.clickable { cursor: pointer; }
    .wb-card.clickable:hover { border-color: var(--accent-border); background: var(--surface-overlay); }
    .wb-card.active { border-color: var(--accent-border); background: var(--surface-selected); }
    .wb-card-row { display: flex; align-items: center; gap: 7px; min-width: 0; }
    .wb-card-row .grow { flex: 1; min-width: 0; }
    .wb-card-title { font-size: 12.5px; font-weight: 600; color: var(--text-primary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .wb-card-desc { font-size: 11.5px; color: var(--text-muted); line-height: 1.45; }
    .wb-card-meta { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 10.5px; color: var(--text-muted); }
    .wb-pill { display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border-radius: 999px; font-size: 10px; font-weight: 500; background: var(--surface-sunken); color: var(--text-muted); white-space: nowrap; }
    .wb-pill.green { background: var(--success-soft); color: var(--success); }
    .wb-pill.amber { background: var(--warning-soft); color: var(--warning); }
    .wb-pill.red { background: var(--critical-soft); color: var(--critical); }
    .wb-pill.blue { background: var(--info-soft); color: var(--info); }
    .wb-pill.accent { background: var(--accent-soft); color: var(--accent); }
    .wb-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; }
    .wb-grid.two { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .wb-table { width: 100%; border-collapse: collapse; font-size: 11.5px; }
    .wb-table th { text-align: left; font-size: 10.5px; font-weight: 600; color: var(--text-muted); padding: 6px 6px; border-bottom: 1px solid var(--border-subtle); white-space: nowrap; }
    .wb-table td { padding: 6px 6px; border-bottom: 1px solid var(--border-subtle); color: var(--text-primary); vertical-align: top; }
    .wb-table tr:last-child td { border-bottom: none; }
    .wb-kv { display: flex; justify-content: space-between; gap: 10px; font-size: 11.5px; padding: 2px 0; }
    .wb-kv .k { color: var(--text-muted); }
    .wb-kv .v { color: var(--text-primary); font-family: var(--mono); font-size: 11px; text-align: right; }
    .wb-progress { height: 5px; background: var(--surface-sunken); border-radius: 999px; overflow: hidden; }
    .wb-progress > i { display: block; height: 100%; background: var(--accent-vivid); border-radius: 999px; }
    .wb-empty { color: var(--text-muted); font-size: 11.5px; padding: 10px 0; text-align: center; }
    .wb-code { background: var(--surface-sunken); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 8px; font: 10.5px/1.5 var(--mono); color: var(--text-secondary); white-space: pre-wrap; overflow-x: auto; }
    .wb-tabs { display: flex; gap: 4px; flex-wrap: wrap; }
    .wb-tab { border: 1px solid transparent; background: transparent; color: var(--text-muted); border-radius: 5px; padding: 4px 8px; font-size: 11px; cursor: pointer; }
    .wb-tab:hover { background: var(--surface-hover); color: var(--text-primary); }
    .wb-tab.active { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
    .wb-metric { border: 1px solid var(--border-subtle); background: var(--surface-raised); border-radius: 8px; padding: 8px 9px; }
    .wb-metric .label { font-size: 10.5px; color: var(--text-muted); }
    .wb-metric .value { font-size: 17px; font-weight: 600; margin-top: 2px; color: var(--text-primary); }
    .wb-metric .hint { font-size: 10.5px; color: var(--text-muted); margin-top: 1px; }
    .wb-divider { height: 1px; background: var(--border-subtle); margin: 2px 0; }
    .wb-inline-actions { display: flex; gap: 5px; align-items: center; flex-wrap: wrap; }
    .wb-form { display: flex; flex-direction: column; gap: 7px; }
    .wb-field { display: flex; flex-direction: column; gap: 3px; font-size: 11px; color: var(--text-muted); }
    .wb-field input, .wb-field select, .wb-field textarea { background: var(--surface-raised); border: 1px solid var(--border-default); border-radius: 5px; padding: 5px 7px; font-size: 12px; color: var(--text-primary); outline: none; }
    .wb-field input:focus, .wb-field select:focus, .wb-field textarea:focus { border-color: var(--accent); }
    .wb-split { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 8px; }
    .wb-muted { color: var(--text-muted); }
    .wb-small { font-size: 10.5px; }
    .wb-mono { font-family: var(--mono); font-size: 10.5px; }
  `;
  document.head.appendChild(style);
}

export const DEMO = {
  projects: [
    { id: 'proj-chengdu', name: '成都小学可达性', role: 'owner', datasets: 4, workflows: 2, updated: '刚刚', status: 'active', desc: '围绕成都小学 POI 做 300m 缓冲区、可达性与制图输出。' },
    { id: 'proj-greenway', name: '天府绿道缓冲分析', role: 'editor', datasets: 3, workflows: 1, updated: '2 小时前', status: 'active', desc: '绿道服务范围与周边社区叠加分析。' },
    { id: 'proj-park', name: '公园服务盲区核查', role: 'viewer', datasets: 6, workflows: 3, updated: '昨天', status: 'archived', desc: '公园 15 分钟步行覆盖盲区核查。' },
  ],
  sources: [
    { id: 'src-schools', name: '成都小学 POI', type: 'GeoJSON', rows: 982, crs: 'EPSG:4326', status: 'ready', owner: '当前项目', updated: '刚刚', tags: ['教育', '点位'], desc: '成都小学点位，含名称、地址、区县字段。' },
    { id: 'src-roads', name: '成都路网', type: 'GeoJSON', rows: 18420, crs: 'EPSG:4326', status: 'ready', owner: '公共数据', updated: '昨天', tags: ['交通'], desc: '主干道/次干道/支路分级路网。' },
    { id: 'src-poi', name: '公共服务设施 POI', type: 'CSV', rows: 12680, crs: 'EPSG:4326', status: 'ready', owner: '公共数据', updated: '2 天前', tags: ['设施'], desc: '教育、医疗、商业等公共服务设施。' },
    { id: 'src-pop', name: '街道人口普查', type: 'PostGIS', rows: 316, crs: 'EPSG:4326', status: 'ready', owner: '当前项目', updated: '3 天前', tags: ['人口'], desc: '街道/社区人口与户数统计。' },
    { id: 'src-dem', name: '成都 DEM 30m', type: 'COG', rows: 0, crs: 'EPSG:32648', status: 'ready', owner: '公共数据', updated: '上周', tags: ['地形'], desc: '30m 分辨率数字高程模型。' },
    { id: 'src-rs', name: 'Sentinel-2 2026-11', type: 'STAC', rows: 0, crs: 'EPSG:32648', status: 'indexing', owner: '公共数据', updated: '10 分钟前', tags: ['遥感'], desc: '多光谱影像，正在建立目录索引。' },
  ],
  lakehouse: {
    cubes: [
      { name: 'poi_schools', rows: 982, cols: 8, updated: '刚刚', kind: 'GeoParquet' },
      { name: 'roads_osm', rows: 18420, cols: 12, updated: '昨天', kind: 'GeoParquet' },
      { name: 'pop_census', rows: 316, cols: 22, updated: '3 天前', kind: 'DuckDB' },
    ],
    query: {
      sql: "SELECT name, category, lon, lat FROM poi_schools WHERE category = '小学' LIMIT 10",
      columns: ['name', 'category', 'lon', 'lat'],
      rows: [
        ['泡桐树小学', '小学', 104.061, 30.672],
        ['成都市实验小学', '小学', 104.073, 30.665],
        ['龙江路小学', '小学', 104.052, 30.648],
      ],
    },
    stac: [
      { id: 'S2B_MSIL2A_20261118', datetime: '2026-11-18', cloud: 8, bbox: '103.9–104.2, 30.5–30.8' },
      { id: 'S2A_MSIL2A_20261108', datetime: '2026-11-08', cloud: 12, bbox: '103.9–104.2, 30.5–30.8' },
    ],
  },
  components: [
    { id: 'title', name: '标题', type: 'title', enabled: true, desc: '地图主标题与副标题' },
    { id: 'legend', name: '图例', type: 'legend', enabled: true, desc: '分类 / 分级图例' },
    { id: 'scalebar', name: '比例尺', type: 'scalebar', enabled: true, desc: '米 / 公里比例尺' },
    { id: 'north', name: '指北针', type: 'compass', enabled: false, desc: '方向指示' },
    { id: 'colorbar', name: '连续色带', type: 'continuous_colorbar', enabled: false, desc: '栅格 / 热力连续色带' },
    { id: 'chart', name: '统计图表', type: 'chart_panel', enabled: false, desc: '柱状图 / 折线图 / 饼图' },
    { id: 'inset', name: '附图', type: 'inset_map', enabled: false, desc: '区域位置附图' },
  ],
  analysis: [
    { id: 'buffer', name: '缓冲区分析', icon: '◎', desc: '围绕点位 / 线 / 面生成指定距离缓冲区', params: '距离 300m', prompt: '把成都小学 POI 做 300m 缓冲区' },
    { id: 'zonal', name: '分区统计', icon: '▦', desc: '按行政区 / 网格统计栅格均值、总和', params: '分区 + 栅格', prompt: '按街道统计成都小学 POI 数量' },
    { id: 'hotspot', name: '热点分析', icon: '✦', desc: 'Getis-Ord Gi* 冷热点识别', params: '距离阈值 1000m', prompt: '分析成都小学 POI 的空间热点' },
    { id: 'join', name: '空间连接', icon: '⇄', desc: '按位置把属性从一层带到另一层', params: '最近邻 / 包含', prompt: '把街道人口属性连接到小学 POI 上' },
    { id: 'isochrone', name: '等时圈', icon: '◔', desc: '路网 5 / 10 / 15 分钟可达范围', params: '驾车 5–15 分钟', prompt: '生成成都小学 10 分钟驾车等时圈' },
    { id: 'kriging', name: '克里金插值', icon: '∿', desc: '空间插值并输出不确定性面', params: '普通克里金', prompt: '对成都空气质量做克里金插值' },
  ],
  tasks: [
    { id: 'task-101', name: '300m 缓冲区分析', type: 'buffer', status: 'running', progress: 64, started: '刚刚', session: '当前会话' },
    { id: 'task-102', name: '街道人口空间连接', type: 'join', status: 'queued', progress: 0, started: '刚刚', session: '当前会话' },
    { id: 'task-100', name: '路网等时圈计算', type: 'isochrone', status: 'succeeded', progress: 100, started: '10 分钟前', session: 'sess_6fc9ac75d88e' },
    { id: 'task-099', name: 'DEM 裁剪', type: 'raster', status: 'failed', progress: 38, started: '昨天', session: 'sess_6fc9ac75d88e' },
  ],
  results: [
    { id: 'ref:geojson-buffer-300', name: '300m 缓冲区结果', kind: 'GeoJSON', rows: 982, metric: '982 个要素 · 300m', created: '刚刚', session: '当前会话' },
    { id: 'ref:geojson-schools', name: '成都小学 POI', kind: 'GeoJSON', rows: 982, metric: '982 个点位', created: '刚刚', session: '当前会话' },
    { id: 'ref:raster-ndvi', name: 'NDVI 均值栅格', kind: 'COG', rows: 0, metric: '256×256 · 30m', created: '昨天', session: 'sess_6fc9ac75d88e' },
    { id: 'ref:table-stats', name: '街道汇总表', kind: 'CSV', rows: 316, metric: '316 行 × 6 列', created: '2 天前', session: 'sess_6fc9ac75d88e' },
  ],
  exportLayout: {
    formats: [
      { id: 'png', name: 'PNG 图片', desc: '适合分享与汇报', enabled: true },
      { id: 'pdf', name: 'PDF 出版', desc: '矢量 / 文本可检索', enabled: false },
      { id: 'svg', name: 'SVG 矢量', desc: '可继续编辑', enabled: false },
      { id: 'geojson', name: 'GeoJSON', desc: '数据交付', enabled: false },
    ],
    papers: [
      { id: 'screen', name: '屏幕 16:9' },
      { id: 'a4', name: 'A4 竖版' },
      { id: 'a3', name: 'A3 横版' },
    ],
    dpi: 300,
  },
  market: [
    { id: 'ext-osm', name: 'OSM 路网增强', version: '1.4.2', installed: true, desc: '自动抓取并规范化 OSM 道路 / 水系', category: '数据接入' },
    { id: 'ext-stac', name: 'STAC 遥感目录', version: '2.0.1', installed: true, desc: '浏览 Sentinel / Landsat 影像并叠加', category: '数据接入' },
    { id: 'ext-atlas', name: '图集排版', version: '1.1.0', installed: false, desc: '多页图集与封面模板', category: '制图' },
    { id: 'ext-cartogram', name: 'Dorling 变形图', version: '0.9.3', installed: false, desc: '统计变形地图渲染', category: '制图' },
  ],
  modelops: [
    { id: 'run-201', model: 'school-accessibility', status: 'running', metric: 'F1 0.91', started: '2 分钟前' },
    { id: 'run-200', model: 'ndvi-forecast', status: 'succeeded', metric: 'RMSE 0.08', started: '昨天' },
    { id: 'run-199', model: 'landuse-classifier', status: 'failed', metric: '—', started: '2 天前' },
  ],
  ops: {
    health: [
      { label: 'API', value: '正常', tone: 'green' },
      { label: 'Worker', value: '3 / 3', tone: 'green' },
      { label: 'Redis', value: '正常', tone: 'green' },
      { label: 'PostGIS', value: '正常', tone: 'green' },
    ],
    workers: [
      { id: 'worker-1', status: 'idle', jobs: 0, heartbeat: '刚刚' },
      { id: 'worker-2', status: 'busy', jobs: 1, heartbeat: '2s 前' },
      { id: 'worker-3', status: 'idle', jobs: 0, heartbeat: '刚刚' },
    ],
    breakers: [
      { name: 'StepFun LLM', state: 'closed', failures: '0%' },
      { name: 'Overpass', state: 'half-open', failures: '12%' },
    ],
  },
  cockpit: [
    { id: 'agent-301', name: '成都小学可达性分析', status: 'running', step: '空间分析 · 3/5', tokens: '1,700', duration: '00:18' },
    { id: 'agent-300', name: '绿道缓冲对比', status: 'succeeded', step: '完成', tokens: '3,240', duration: '01:12' },
    { id: 'agent-299', name: '公园盲区核查', status: 'failed', step: '数据校验失败', tokens: '860', duration: '00:09' },
  ],
  models: [
    { id: 'model-1', name: '小学可达性模型', nodes: ['POI 输入', '缓冲区', '空间连接', '制图输出'], status: 'published' },
    { id: 'model-2', name: '绿道服务评估', nodes: ['绿道输入', '等时圈', '叠加分析'], status: 'draft' },
  ],
  survey: [
    { id: 'survey-1', name: '成都小学缓冲区精度核查', samples: 120, completed: 48, accuracy: '92.4%', status: 'running' },
    { id: 'survey-2', name: '路网等时圈抽样核查', samples: 80, completed: 80, accuracy: '88.1%', status: 'completed' },
  ],
  batch: [
    { id: 'batch-1', name: '成都小学 300m/500m/800m 缓冲区', status: 'running', done: 1, total: 3, concurrency: 2 },
    { id: 'batch-2', name: '各街道 NDVI 汇总', status: 'queued', done: 0, total: 12, concurrency: 4 },
  ],
  pythonCells: [
    { id: 'cell-1', code: 'import geopandas as gpd\ngdf = gpd.read_file("schools.geojson")\nprint(len(gdf), gdf.crs)', output: '982 EPSG:4326' },
    { id: 'cell-2', code: 'gdf["buffer_300"] = gdf.geometry.buffer(300)\ngdf[["name", "buffer_300"]].head(3)', output: '泡桐树小学 ...\n成都市实验小学 ...\n龙江路小学 ...' },
  ],
};

export function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

export function pill(text, tone = '') {
  return el('span', `wb-pill ${tone}`.trim(), text);
}

export function btn(label, onClick, opts = {}) {
  const node = el('button', `wb-btn ${opts.tone || ''} ${opts.small ? 'small' : ''}`.trim(), label);
  node.type = 'button';
  node.disabled = Boolean(opts.disabled);
  node.addEventListener('click', (event) => onClick(event));
  return node;
}

export function section(title, rightNode) {
  const wrap = el('div', 'wb-section');
  const head = el('div', 'wb-section-head');
  head.appendChild(el('div', 'wb-section-title', title));
  if (rightNode) head.appendChild(rightNode);
  wrap.appendChild(head);
  return wrap;
}

export function kv(k, v) {
  const row = el('div', 'wb-kv');
  row.appendChild(el('span', 'k', k));
  row.appendChild(el('span', 'v', v));
  return row;
}

export function progress(percent) {
  const bar = el('div', 'wb-progress');
  const fill = el('i');
  fill.style.width = `${Math.max(0, Math.min(100, Number(percent) || 0))}%`;
  bar.appendChild(fill);
  return bar;
}

export function statusTone(status) {
  if (['succeeded', 'completed', 'ready', 'published', 'closed', 'idle'].includes(status)) return 'green';
  if (['running', 'busy', 'active', 'indexing'].includes(status)) return 'blue';
  if (['failed', 'error'].includes(status)) return 'red';
  if (['queued', 'pending', 'half-open', 'draft', 'archived'].includes(status)) return 'amber';
  return '';
}
