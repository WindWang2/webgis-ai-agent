/**
 * 统一瓦片供应商注册表
 *
 * 替代原来的 constants.ts MAP_STYLES 和 map-styles.ts 的底层瓦片定义。
 * 所有 AI 命令的 BASE_LAYER_CHANGE 匹配也走此表的关键字索引。
 */

export type ProviderId =
  | "openfreemap-libre"
  | "openfreemap-positron"
  | "openfreemap-bright"
  | "carto-light"
  | "carto-dark"
  | "carto-positron"
  | "carto-dark-vec"
  | "osm"
  | "esri-img"
  | "esri-topo"
  | "esri-dark"
  | "opentopomap"
  | "amap-vec"
  | "amap-img"
  | "tianditu-vec"
  | "tianditu-img"
  | "local-xyz";

export interface TileProvider {
  /** 唯一标识，如 "amap-vec" */
  id: ProviderId;
  /** 中文展示名，同时也是 AI 指令中的自然语言目标 */
  name: string;
  /** XYZ / WMTS 瓦片 URL 模板或 GL style JSON URL */
  url: string;
  /** 图层类型: raster 瓦片 或 vector 矢量 */
  type: "raster" | "vector";
  /**
   * 瓦片署名（Review R2 MINOR-5）：对比副视图等无法复用 MapLibre 内建
   * attributionControl 的宿主必须可见地展示（OSM/厂商条款红线）。
   */
  attribution: string;
  /**
   * AI 关键字索引 —— BASE_LAYER_CHANGE 处理器通过这些词命中本条目。
   * 如搜索关键词含 "dark" 则命中 carto-dark，含 "卫星"/"影像" 则命中 esri-img。
   */
  keywords: string[];
}

// audit ISSUE-032（#1348）：token 为空时此前仍注册天地图条目，URL 带
// `tk=` 空参 → 瓦片静默 403、底图空白且无任何提示。与下方 local-xyz
// 同款的「诚实缺席」：未配置 token 就不进注册表，切换器里也不出现
// 必然失败的选项。
// #2389 F-FE-R4: browser-side keys (NEXT_PUBLIC_*) are extractable from the
// bundle and tile URLs — configure referrer/domain-restricted browser keys
// in production and monitor quota; never place server secrets here.
const _TIANDITU_TOKEN = process.env.NEXT_PUBLIC_TIANDITU_TOKEN || "";
const _CARTO_KEY = (process.env.NEXT_PUBLIC_CARTO_BASEMAP_KEY || "").trim();

const _REMOTE_PROVIDERS: TileProvider[] = [
  // G3D01：OpenFreeMap 开源矢量样式（MIT 样式 / OSM 数据 ODbL / 免 key、
  // 无请求上限、商用允许 —— 许可事实 2026-10-26 核验 openfreemap.org）。
  // 治理画像（license/tos/缓存策略）在 basemap-profiles.generated.ts，
  // 由 lib/basemap-profiles.contract.test.ts 与后端目录锁定。
  {
    id: "openfreemap-libre",
    name: "OpenFreeMap Libre",
    attribution: "© OpenFreeMap © OpenMapTiles Data from OpenStreetMap",
    url: "https://tiles.openfreemap.org/styles/liberty",
    type: "vector",
    keywords: ["openfreemap", "libre", "开源矢量", "开源底图", "free"],
  },
  {
    id: "openfreemap-positron",
    name: "OpenFreeMap Positron",
    attribution: "© OpenFreeMap © OpenMapTiles Data from OpenStreetMap",
    url: "https://tiles.openfreemap.org/styles/positron",
    type: "vector",
    keywords: ["openfreemap", "positron", "开源浅色", "浅色矢量", "学术", "极简", "灰白", "简约", "minimal", "grey", "gray"],
  },
  {
    id: "openfreemap-bright",
    name: "OpenFreeMap Bright",
    attribution: "© OpenFreeMap © OpenMapTiles Data from OpenStreetMap",
    url: "https://tiles.openfreemap.org/styles/bright",
    type: "vector",
    keywords: ["openfreemap", "bright", "开源彩色", "彩色矢量"],
  },
  {
    id: "carto-positron",
    name: "Carto Positron 矢量",
    attribution: "© OpenStreetMap contributors © CARTO",
    url: "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
    type: "vector",
    keywords: ["carto-positron", "positron", "浅色矢量", "学术", "矢量底图"],
  },
  {
    id: "carto-dark-vec",
    name: "Carto Dark Matter 矢量",
    attribution: "© OpenStreetMap contributors © CARTO",
    url: "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
    type: "vector",
    keywords: ["carto-dark-vec", "dark-matter", "深色矢量", "夜间矢量", "大屏"],
  },
  {
    id: "carto-light",
    name: "Carto 浅色",
    attribution: "© OpenStreetMap contributors © CARTO",
    url: "https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}@2x.png",
    type: "raster",
    keywords: ["浅色", "light", "白色", "亮色"],
  },
  {
    id: "carto-dark",
    name: "Carto 深色",
    attribution: "© OpenStreetMap contributors © CARTO",
    url: "https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png",
    type: "raster",
    keywords: ["深色", "dark", "黑色", "暗色"],
  },
  {
    id: "osm",
    name: "OSM 地图",
    attribution: "© OpenStreetMap contributors",
    url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    type: "raster",
    keywords: ["osm", "街道", "地图", "street"],
  },
  {
    id: "esri-img",
    name: "ESRI 影像",
    attribution: "Esri, Maxar, Earthstar Geographics",
    url: "https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    type: "raster",
    keywords: ["影像", "卫星", "satellite", "航拍", "鸟瞰"],
  },
  {
    id: "esri-topo",
    name: "ESRI 地形",
    attribution: "Esri, USGS, NOAA | Esri, HERE, Garmin",
    url: "https://services.arcgisonline.com/arcgis/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
    type: "raster",
    keywords: ["地形", "topo", "晕渲", "terrain"],
  },
  // [NEW_FEATURE] 免 Key 的深色底图（World Dark Gray Canvas Base）：未配置
  // CARTO Key 的部署里「切换为深色底图」此前无任何可渲染目标。与 esri-img /
  // esri-topo 同一公共瓦片主机与治理口径（署名必现，见 basemap-profiles）。
  {
    id: "esri-dark",
    name: "ESRI 深灰",
    attribution: "Esri, HERE, Garmin, © OpenStreetMap contributors, GIS user community",
    url: "https://services.arcgisonline.com/arcgis/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    type: "raster",
    keywords: ["深色", "深灰", "暗色", "夜间", "dark", "dark-gray"],
  },
  {
    id: "opentopomap",
    name: "OpenTopoMap",
    attribution: "© OpenStreetMap contributors, SRTM | © OpenTopoMap (CC-BY-SA)",
    // #536: `{s}`（Leaflet 时代子域占位符）MapLibre 不展开 —— 其
    // CanonicalTileID.url() 只处理 {prefix}/{z}/{x}/{y}/{ratio}/{quadkey}/
    // {bbox-epsg-3857}；`{s}` 会原样进 hostname → DNS 失败 → 底图空白且无
    // 可见错误。展开为具体子域（保留 CDN 分布）。
    url: "https://a.tile.opentopomap.org/{z}/{x}/{y}.png",
    type: "raster",
    keywords: ["opentopomap", "山体", "等高线"],
  },
  {
    id: "amap-img",
    name: "高德影像",
    attribution: "© 高德地图 AutoNavi",
    url: "https://webst02.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
    type: "raster",
    keywords: ["高德影像", "amap img", "高德卫"],
  },
  {
    id: "amap-vec",
    name: "高德矢量",
    attribution: "© 高德地图 AutoNavi",
    url: "https://webrd01.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}",
    type: "raster",
    keywords: ["高德矢量", "amap vec", "高德街"],
  },
  // ISSUE-032：token 缺席时两个天地图条目整体不注册（见上方注释）。
  ...(_TIANDITU_TOKEN
    ? [
        {
          id: "tianditu-vec" as const,
          name: "天地图矢量",
          attribution: "© 国家地理信息公共服务平台 天地图",
          url: `https://t0.tianditu.gov.cn/vec_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=vec&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles&TILECOL={x}&TILEROW={y}&TILEMATRIX={z}&tk=${_TIANDITU_TOKEN}`,
          type: "raster" as const,
          keywords: ["天地图矢量", "天地图", "tianditu vec", "tianditu"],
        },
        {
          id: "tianditu-img" as const,
          name: "天地图影像",
          attribution: "© 国家地理信息公共服务平台 天地图",
          url: `https://t0.tianditu.gov.cn/img_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=img&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles&TILECOL={x}&TILEROW={y}&TILEMATRIX={z}&tk=${_TIANDITU_TOKEN}`,
          type: "raster" as const,
          keywords: ["天地图影像", "天地图卫星", "天地图卫", "tianditu img", "tianditu satellite"],
        },
      ]
    : []),
];

/**
 * 离线/内网部署底图（ADR-0197）：NEXT_PUBLIC_LOCAL_BASEMAP_URL 指向内网
 * XYZ 模板（如 http://tiles.intranet/{z}/{x}/{y}.png 或本地 PMTiles 派生
 * XYZ 服务）时注册 local-xyz 条目；未配置则不进注册表（空值模板会产生
 * 必然失败的瓦片请求——诚实缺席，不伪造可用底图）。
 */
const _LOCAL_BASEMAP_URL = process.env.NEXT_PUBLIC_LOCAL_BASEMAP_URL || "";

const _LOCAL_PROVIDERS: TileProvider[] = _LOCAL_BASEMAP_URL
  ? [
      {
        id: "local-xyz",
        name: "本地底图",
        attribution: "内网/本地瓦片服务",
        url: _LOCAL_BASEMAP_URL,
        type: "raster",
        keywords: ["本地底图", "内网底图", "local", "offline", "local-xyz"],
      },
    ]
  : [];

/** 全量注册表 = 远程供应商 + 环境注入的本地供应商。 */
const ALL_TILE_PROVIDERS: TileProvider[] = [
  ..._REMOTE_PROVIDERS.filter((provider) => !provider.id.startsWith("carto-") || _CARTO_KEY)
    .map((provider) => provider.id.startsWith("carto-")
      ? { ...provider, url: `${provider.url}?key=${encodeURIComponent(_CARTO_KEY)}` }
      : provider),
  ..._LOCAL_PROVIDERS,
];

/**
 * 部署 profile（ADR-0197）：air_gapped = 离线/内网部署，浏览器侧只应
 * 使用本地/内网底图。NEXT_PUBLIC_DEPLOYMENT_PROFILE 由部署 env 注入，
 * 与后端 DEPLOYMENT_PROFILE 对应（构建期 inline，与 NEXT_PUBLIC_* 惯例一致）。
 */
export const DEPLOYMENT_PROFILE: "cloud" | "air_gapped" =
  process.env.NEXT_PUBLIC_DEPLOYMENT_PROFILE === "air_gapped"
    ? "air_gapped"
    : "cloud";

/**
 * 当前 profile 下可用的供应商：air_gapped 只返回 local-xyz（未配置时
 * 为空数组——UI 应呈现"无可用底图"，而不是让用户点击必败的远程源）。
 * cloud 默认 = 全量注册表，行为与引入本函数前一致。
 */
export function getAvailableTileProviders(): TileProvider[] {
  if (DEPLOYMENT_PROFILE !== "air_gapped") return ALL_TILE_PROVIDERS;
  return ALL_TILE_PROVIDERS.filter((p) => p.id === "local-xyz");
}

/** Runtime catalogue: every consumer respects the deployment boundary. */
export const TILE_PROVIDERS: TileProvider[] = getAvailableTileProviders();
