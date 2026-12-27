// Lightweight Pi extension for the standalone Agent Harness prototype.
// It exposes deterministic GIS tools so the real Pi agent (LLM + tool calling)
// can drive the Workbench map, artifacts and results without the production
// backend. Tool results carry a `details` payload that PiTurnLoopAdapter maps
// into AgentEvent drafts (tool.result / map.layer.updated / artifact.created).

const SCHOOL_LAYER = () => ({
  id: "chengdu_schools",
  name: "成都小学 POI",
  kind: "points",
  visible: true,
  color: "#0f6cbd",
  center: [104.065, 30.67],
  count: 982,
});

function num(value, fallback) {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : fallback;
}

function fmt(n) {
  return Number.isInteger(n) ? String(n) : String(n);
}

function analysisPayload(text) {
  const rows = [
    ["热点", "热点分析", "analysis_hotspot", "热点分析结果", 128, "#dc2626"],
    ["分区统计", "分区统计", "analysis_zonal", "分区统计结果", 96, "#d97706"],
    ["统计", "分区统计", "analysis_zonal", "分区统计结果", 96, "#d97706"],
    ["空间连接", "空间连接", "analysis_join", "空间连接结果", 982, "#2563eb"],
    ["连接", "空间连接", "analysis_join", "空间连接结果", 982, "#2563eb"],
    ["等时圈", "等时圈分析", "analysis_isochrone", "等时圈结果", 180, "#0891b2"],
    ["克里金", "克里金插值", "analysis_kriging", "克里金插值结果", 160, "#9333ea"],
    ["可达性", "可达性分析", "analysis_accessibility", "可达性分析结果", 220, "#0f766e"],
  ];
  const hit = rows.find((row) => text.includes(row[0])) || rows[0];
  const [, planTitle, id, name, count, color] = hit;
  return {
    summary: `${planTitle}完成，生成 ${count} 个结果要素`,
    data: { analysis: planTitle, features: count },
    layer: { id, name, kind: "points", visible: true, color, center: [104.065, 30.67], count },
    artifacts: [{
      name: `${id}.geojson`,
      kind: "geojson",
      ref: `ref:${id}`,
      size: 146280,
      description: `${planTitle}结果（${count} 个要素）`,
    }],
  };
}

const CALLBACK_URL = process.env.PROTOTYPE_PI_CALLBACK_URL || "";
const CALLBACK_TOKEN = process.env.PROTOTYPE_PI_CALLBACK_TOKEN || "";
// F380：权限模式缺省 fail-closed——环境变量缺失 / 未知值一律按 "ask" 处理（此前缺省
// "auto"），"auto" 必须由宿主（PiTurnLoopAdapter）显式声明。
const PERMISSION_MODE = String(process.env.PROTOTYPE_PI_PERMISSION_MODE || "").toLowerCase() === "auto"
  ? "auto"
  : "ask";
// F380：按工具声明的副作用元数据判定，而不是写工具黑名单——只有声明只读的工具可跳过
// 审批；其余（含 webgis_data_inspect / webgis_review / webgis_query / webgis_python，
// 它们都会改地图图层或登记产物）与未知工具名一律回调审批。
const READ_ONLY_TOOLS = new Set(["webgis_map_status"]);

function requiresPermission(tool) {
  return !READ_ONLY_TOOLS.has(String(tool || ""));
}

async function requestPermission(tool, params, reason) {
  if (!requiresPermission(tool)) return true;
  if (PERMISSION_MODE === "auto") return true;
  // F380：ask 模式下回调地址 / 令牌缺失一律拒绝（此前 CALLBACK_URL 为空直接放行）。
  if (!CALLBACK_URL || !CALLBACK_TOKEN) return false;
  try {
    const resp = await fetch(`${CALLBACK_URL}/permission`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Prototype-Token": CALLBACK_TOKEN,
      },
      body: JSON.stringify({ tool, args: params, reason }),
    });
    if (!resp.ok) return false;
    const data = await resp.json();
    return data?.decision === "approved";
  } catch (_) {
    return false;
  }
}

export default function prototypeGisExtension(pi) {
  const register = (name, label, description, parameters, run) => {
    pi.registerTool({
      name,
      label,
      description,
      parameters,
      async execute(_toolCallId, params) {
        const args = params || {};
        const reason = name === "webgis_buffer"
          ? `在地图上叠加一层 ${num(args.distance_m, 300)}m 缓冲区（不会改动原始 POI）`
          : `执行「${label}」并更新地图或产物`;
        const approved = await requestPermission(name, args, reason);
        if (!approved) {
          return {
            content: [{ type: "text", text: "用户拒绝了这次操作，请保留当前地图状态并简短说明。" }],
            details: { summary: "未执行（用户拒绝）", denied: true },
            isError: true,
          };
        }
        const details = run(args);
        return {
          content: [{ type: "text", text: details.summary || "ok" }],
          details,
        };
      },
    });
  };

  register(
    "webgis_data_inspect",
    "查看数据 / 展示分布",
    "查看成都小学 POI 数据并把点位分布投到地图。用户说“成都小学分布”“看看学校点位”“展示数据”等时优先调用。",
    { type: "object", properties: { query: { type: "string", description: "数据名称或查询" } } },
    (params) => ({
      summary: "982 个点位，坐标系 WGS84（EPSG:4326）",
      data: { feature_count: 982, crs: "EPSG:4326", query: params.query || "成都小学 POI" },
      layer: SCHOOL_LAYER(),
      artifacts: [{
        name: "成都小学分布.geojson",
        kind: "geojson",
        ref: "ref:geojson-schools",
        size: 176420,
        description: "成都小学点位分布（982 个要素）",
      }],
    }),
  );

  register(
    "webgis_buffer",
    "缓冲区分析",
    "对成都小学 POI 生成指定距离的缓冲区图层。distance_m 为米，默认 300；可原地更新已有缓冲区距离。",
    {
      type: "object",
      properties: {
        distance_m: { type: "number", description: "缓冲区距离（米）" },
        layer: { type: "string", description: "输入图层，默认成都小学 POI" },
      },
    },
    (params) => {
      const d = num(params.distance_m, 300);
      const label = fmt(d);
      return {
        summary: `${label}m 缓冲区已生成（982 个点位）`,
        data: { features: 982, distance_m: d, crs: "EPSG:4326" },
        layer: {
          id: "buffer_300m",
          name: `${label}m 缓冲区`,
          kind: "buffers",
          visible: true,
          color: "#107c10",
          center: [104.065, 30.67],
          count: 982,
          distance_m: d,
        },
        artifacts: [
          {
            name: `buffer_${label}m.geojson`,
            kind: "geojson",
            ref: `ref:geojson-buffer-${d}`,
            size: 184320,
            description: `${label}m 缓冲区结果（982 个要素）`,
          },
          {
            name: "map_preview.png",
            kind: "image",
            ref: "ref:export-preview300",
            size: 42180,
            description: `当前地图预览快照（${label}m 缓冲区）`,
          },
        ],
      };
    },
  );

  register(
    "webgis_map_status",
    "读取地图状态",
    "读取当前地图视角与图层状态；用户问“地图上现在有什么”时调用。",
    { type: "object", properties: {} },
    () => ({ summary: "地图视角在成都", data: { ready: true } }),
  );

  register(
    "webgis_overlay",
    "叠加数据到地图",
    "把用户指定的数据源叠加到地图，例如“把成都小学 POI 叠加到地图上”“把数据湖表叠加到地图”。",
    { type: "object", properties: { name: { type: "string", description: "数据源名称" } } },
    (params) => {
      const name = String(params.name || "成都小学 POI");
      const isSchool = name.includes("小学") || name.includes("学校") || /school/i.test(name);
      const layer = isSchool
        ? SCHOOL_LAYER()
        : {
            id: `overlay_${[...name].reduce((n, c) => n + c.charCodeAt(0), 0) % 100000}`,
            name,
            kind: "points",
            visible: true,
            color: "#7c3aed",
            center: [104.065, 30.67],
            count: 240,
          };
      return {
        summary: `已把「${name}」叠加到地图`,
        data: { name, layer_id: layer.id },
        layer,
        artifacts: [{
          name: `${name}.geojson`,
          kind: "geojson",
          ref: `ref:overlay-${layer.id}`,
          size: 128640,
          description: `叠加到地图的「${name}」数据图层`,
        }],
      };
    },
  );

  register(
    "webgis_analysis",
    "空间分析",
    "运行空间分析工具：热点分析、分区统计、空间连接、等时圈、克里金插值、可达性分析。",
    {
      type: "object",
      properties: {
        analysis: { type: "string", description: "分析类型，例如：热点分析 / 分区统计 / 空间连接 / 等时圈 / 克里金 / 可达性" },
        layer: { type: "string", description: "输入图层" },
      },
    },
    (params) => analysisPayload(`${params.analysis || ""} ${params.layer || ""}`),
  );

  register(
    "webgis_model_run",
    "运行模型",
    "运行用户指定的模型并生成输出图层与结果文件。",
    { type: "object", properties: { model: { type: "string", description: "模型名称" } } },
    (params) => {
      const name = String(params.model || "空间分析模型");
      return {
        summary: `模型「${name}」运行完成`,
        data: { model: name },
        layer: {
          id: "model_output",
          name: `模型输出 · ${name}`,
          kind: "points",
          visible: true,
          color: "#7c3aed",
          center: [104.065, 30.67],
          count: 240,
        },
        artifacts: [{
          name: `${name}_output.geojson`,
          kind: "geojson",
          ref: "ref:model-output",
          size: 96240,
          description: `模型「${name}」的输出结果`,
        }],
      };
    },
  );

  register(
    "webgis_review",
    "精度复核",
    "对精度核查/抽样任务做复核，输出准确率结论与核查报告。",
    { type: "object", properties: { task: { type: "string", description: "核查任务名称" } } },
    (params) => {
      const name = String(params.task || "精度核查");
      return {
        summary: "抽样复核完成，准确率 92.4%",
        data: { task: name, accuracy: "92.4%" },
        artifacts: [{
          name: "精度核查报告.md",
          kind: "report",
          ref: "ref:survey-report",
          size: 18420,
          description: `「${name}」抽样复核报告`,
        }],
      };
    },
  );

  register(
    "webgis_query",
    "数据湖查询",
    "执行数据湖 SQL 查询并返回结果预览。",
    { type: "object", properties: { sql: { type: "string", description: "SQL 语句" } } },
    () => ({
      summary: "查询完成，返回 3 行（演示）",
      data: { rows: 3 },
      artifacts: [{
        name: "query_result.csv",
        kind: "table",
        ref: "ref:query-result",
        size: 8420,
        description: "数据湖 SQL 查询结果预览",
      }],
    }),
  );

  register(
    "webgis_python",
    "检查 Python 代码",
    "检查用户发来的 Python 单元代码并说明其 GIS 处理结果。",
    { type: "object", properties: { code: { type: "string", description: "Python 代码" } } },
    () => ({
      summary: "代码检查完成：读取 982 条学校数据并生成 buffer_300 列",
      data: { cells: 2 },
      artifacts: [{
        name: "python_review.md",
        kind: "report",
        ref: "ref:python-review",
        size: 6420,
        description: "Python 单元代码检查说明",
      }],
    }),
  );
}
