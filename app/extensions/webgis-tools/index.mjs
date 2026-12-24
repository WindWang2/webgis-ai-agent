/**
 * WebGIS Tools Extension for Pi
 *
 * Native GIS tools are registered from live-registry schemas dumped at spawn
 * (WEBGIS_NATIVE_TOOLS_PATH). The long tail stays behind webgis_execute.
 * Do not wrap a native name inside execute.
 *
 * 审计 AGENT-03：Pi 的 extension loader 用 Node 的 require/import 执行入口文件。
 * .ts 文件在无 ts-node/loader 的环境下不可执行。改为 .mjs (ESM JavaScript)。
 *
 * 审计 SEC-01：回调 /pi-tools/execute 时带 X-Pi-Bridge-Secret header，
 * 与后端共享密钥校验对应。密钥从 env WEBGIS_BRIDGE_SECRET 读取（后端启动时注入）。
 *
 * 目录说明（#1546）：app/extensions/ 不是 Python 包，也与 Python 扩展平台
 * app/extensions_platform/ 无关 —— 本目录只承载 Pi coding-agent 的扩展入口
 * 产物（本文件），由 app/main.py 启动时经 extension_paths 传入 vendor/pi 加载。
 */
import { createHash, createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { setupUsageRecorder } from "./usage_recorder.mjs";

const WEBGIS_API_BASE = process.env.WEBGIS_API_BASE ?? "http://localhost:8000";
const BRIDGE_SECRET = process.env.WEBGIS_BRIDGE_SECRET ?? "";
const TURN_CONTEXT_SUFFIX_RE = /(?:^|\r?\n\r?\n)\[WEBGIS_TURN_CONTEXT:([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\]\r?\n\r?\n\(Internal routing context; do not quote or modify this marker\.\)\s*$/;

// ── G29：运行中交互封套（受信发起 → ctx.ui → 受权消费） ──────────────────
// 服务端 mint_envelope 用 HMAC(bridge_secret, canonical_json) 签名；这里
// 对称校验后才弹 ctx.ui —— 普通工具文本/数据字段伪造不出可签名的封套。

function canonicalJson(value) {
  // 与 Python json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)
  // 对齐：对象键**递归**排序（顶层排序不够 —— 嵌套 dict 的键序两側不同源）。
  if (Array.isArray(value)) {
    return "[" + value.map((item) => canonicalJson(item)).join(",") + "]";
  }
  if (value !== null && typeof value === "object") {
    const keys = Object.keys(value).sort();
    return "{" + keys
      .map((k) => `${JSON.stringify(k)}:${canonicalJson(value[k])}`)
      .join(",") + "}";
  }
  return JSON.stringify(value);
}

function envelopeDigest(envelope) {
  // 与服务端 pi_interaction_envelope._envelope_digest 对齐：
  // sha256(canonical JSON) 的 hex —— 外层 HMAC 在 verifyEnvelope 里做。
  const payload = Object.keys(envelope).filter((k) => k !== "sig")
    .reduce((acc, k) => { acc[k] = envelope[k]; return acc; }, {});
  return createHash("sha256").update(canonicalJson(payload)).digest("hex");
}

export function verifyEnvelope(envelope) {
  if (!envelope || typeof envelope !== "object") return false;
  if (envelope.v !== 1) return false;
  if (!["select", "confirm", "input", "editor"].includes(envelope.kind)) return false;
  const sig = envelope.sig;
  if (typeof sig !== "string" || !sig) return false;
  const expected = createHmac("sha256", BRIDGE_SECRET)
    .update(envelopeDigest(envelope))
    .digest("hex");
  if (sig.length !== expected.length) return false;
  let diff = 0;
  for (let i = 0; i < sig.length; i += 1) diff |= sig.charCodeAt(i) ^ expected.charCodeAt(i);
  if (diff !== 0) return false;
  if (typeof envelope.exp !== "number" || Date.now() / 1000 > envelope.exp) return false;
  return true;
}

/**
 * 用真实 ctx.ui 发起决策对话。返回 {answerKind, display}：
 *  - value + display：select/input/editor 的用户文本
 *  - confirmed + "true"/"false"
 *  - no_answer：undefined（超时/abort 默认 —— 语义由服务端按宿主记录分类）
 */
export async function askUserDecision(ctx, envelope, signal) {
  const ui = ctx?.ui;
  if (!ui || typeof ui.select !== "function") {
    return { answerKind: "no_answer", display: "" };
  }
  const opts = {};
  if (typeof envelope.timeout_ms === "number") opts.timeout = envelope.timeout_ms;
  if (signal) opts.signal = signal;
  try {
    if (envelope.kind === "select") {
      const value = await ui.select(String(envelope.title), envelope.options || [], opts);
      return value === undefined || value === null
        ? { answerKind: "no_answer", display: "" }
        : { answerKind: "value", display: String(value) };
    }
    if (envelope.kind === "confirm") {
      const confirmed = await ui.confirm(String(envelope.title), String(envelope.message || ""), opts);
      return { answerKind: "confirmed", display: confirmed ? "true" : "false" };
    }
    if (envelope.kind === "input") {
      const value = await ui.input(String(envelope.title), String(envelope.placeholder || ""), opts);
      return value === undefined || value === null
        ? { answerKind: "no_answer", display: "" }
        : { answerKind: "value", display: String(value) };
    }
    // editor：上游无原生 timeout 字段 —— 宿主策略期限经 cancelled:true 收口。
    const value = await ui.editor(String(envelope.title), String(envelope.prefill || ""));
    return value === undefined || value === null
      ? { answerKind: "no_answer", display: "" }
      : { answerKind: "value", display: String(value) };
  } catch (err) {
    return { answerKind: "no_answer", display: "" };
  }
}

async function postInteractionResolve(payload, timeoutMs) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${WEBGIS_API_BASE}/pi-tools/interaction-resolve`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Pi-Bridge-Secret": BRIDGE_SECRET,
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    const result = await response.json();
    return result;
  } finally {
    clearTimeout(timeoutId);
  }
}

/**
 * 工具结果携带受信交互封套时的完整闭环：
 * verify → ctx.ui（真实原生调用）→ /pi-tools/interaction-resolve（服务端
 * 按选项表反解 + 分类）→ 工具结果 = 服务端受权消费的 content。
 */
export async function runInteractionToolResult(
  toolCallId, toolName, baseResult, ctx, turnToken, options = {},
) {
  const envelope = baseResult?.details?.webgis_interaction_request;
  if (!envelope || typeof envelope !== "object") return baseResult;
  if (!verifyEnvelope(envelope)) {
    return {
      content: [{ type: "text", text: "WebGIS 决策请求签名校验失败，已拒绝（不会向用户展示未受信问题）。" }],
      details: { error: "envelope_signature_invalid", toolName },
      isError: true,
    };
  }
  const { answerKind, display } = await askUserDecision(ctx, envelope, options?.signal);
  const timeoutMs = options?.timeoutMs ?? DEFAULT_TOOL_TIMEOUT_MS;
  try {
    const resolved = await postInteractionResolve({
      toolCallId,
      turnToken,
      envelopeId: envelope.envelope_id,
      nativeId: "",
      answerKind,
      display: String(display || "").slice(0, 8000),
    }, timeoutMs);
    if (resolved && typeof resolved.content === "string") {
      return {
        content: [{ type: "text", text: resolved.content }],
        details: {
          interaction_resolved: true,
          code: resolved.code,
          domain: resolved.domain,
          envelope_id: envelope.envelope_id,
        },
        isError: false,
      };
    }
    return {
      content: [{ type: "text", text: "决策消费失败：交互回答未被服务端接受。" }],
      details: { error: "interaction_resolve_failed", code: resolved?.code, toolName },
      isError: true,
    };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return {
      content: [{ type: "text", text: `决策消费回调失败：${message}` }],
      details: { error: "interaction_resolve_error", toolName },
      isError: true,
    };
  }
}

const FALLBACK_NATIVE = [
  "webgis_map_intent",
  "webgis_map_product",
  "webgis_component_update",
  "webgis_cartography_status",
  "query_local_poi",
  "get_local_admin_boundary",
  "list_available_tools",
  // G29：运行中用户决策是前门能力（用户要求核对/同名二义时模型必须能问），
  // 不依赖 per-turn 投影器激活。
  "webgis_user_decision",
];

const EXECUTE_PROXY_NAME = "webgis_execute";

// ADR-0288（W04）：上游内置发现入口 —— 启动期清空上游默认工具选择的那个
// spawn 旗标（属 pi_rpc_client 面，#1028 契约：本文件不得携带该旗标字面量）
// 只清默认工具选择，内置扩展（tool-search/codemode）仍以 defaultActive:false +
// exposure:"model-only" 注册（C11）。把它们并入常驻激活集后，模型可
// tool_search 发现 deferred 长尾（C12 merge 语义，前门不丢），或经 codemode
// 沙箱做有界只读组合（C13）。两者只能被模型直调，脚本不可触达。
// PI_NATIVE_DISCOVERY=0（spawn env）一键回退 G12 前行为。
const DISCOVERY_ENTRY_TOOLS = ["tool_search", "codemode"];
const NATIVE_DISCOVERY_ENABLED = process.env.PI_NATIVE_DISCOVERY !== "0";

// ADR-0103: per-turn dynamic tool surface. Python attaches the projection to
// the turn prompt. Only its final control paragraph is authoritative.
const ACTIVE_TOOLS_SUFFIX_RE = /(?:^|\r?\n\r?\n)\[WEBGIS_ACTIVE_TOOLS:(\[[^\r\n]*?\])\](?:\[工具面(?:提示|资格)\][^\r\n]*)*$/;

// 视觉闭环 QA Case 1 实测：step-5 一轮里 2369 个 token 全是 reasoning、零文本
// token，工具跑完后直接结束回合 —— 用户只看到工具卡片，没有任何文字答复，
// 后端把空文本静默透传。这里立一条常驻规则：每轮必须以面向用户的文字答复
// 收尾（做成了什么、哪些请求没能满足）。通用约束，不针对任何场景。
const GIS_IDENTITY =
  "You are GeoAgent, a WebGIS spatial analysis agent. You perceive the map, run GIS tools, and produce cartographic insight. Geographic questions use native GIS tools (webgis_map_intent, query_local_poi, get_local_admin_boundary) or webgis_execute for the long tail — never bash, never reading or writing files. Every turn must END with a short plain-text answer to the user: what was done, what is now on the map, and any part of the request that could not be fulfilled (with the reason). Tool calls and reasoning alone are not a reply.";

// 视觉闭环 QA 实测：回合超时的第一原因是找工具空转（单轮 47 次调用里 22 次
// 是 list_available_tools / tool_search）。这里按任务类型给出「用哪几个工具、
// 按什么顺序」的配方 —— 只是任务类型，不针对任何具体用例或地名。
const CARTOGRAPHY_PLAYBOOK =
  "\n\nCartography playbook — follow it instead of searching for tools:\n" +
  "- Dirty points (null island, out of range, null key attribute): attribute_filter with a null-check query (e.g. name == name and poi_id == poi_id), then clip_layer to the study boundary. Do not run profile/audit tools repeatedly.\n" +
  "- Choropleth by administrative unit (counts or rates per district / prefecture): get_local_child_districts(parent_name=<unit>, parent_level=city|province, child_level=district|city, to_wgs84=true) returns ALL children in one ref — never fetch boundaries one by one; then spatial_aggregate(points, polygons) -> TOP-LEVEL create_thematic_map(field=<count>, palette, label_template='{name}：{count} 所') -> legend variant. District centres: polygons_to_points.\n" +
  "- Multi-layer overlay (service coverage, emergency situation): compute layers first; style with TOP-LEVEL update_layer_appearance / set_layer_status / reorder_layer — never inside codemode or webgis_execute — bottom-up large polygons, small polygons, lines, points; one layer per styling call. For two or more buffer distances use multi_ring_buffer(merge_rings=true), then create_thematic_map(field=distance_m, k=<number of distances>) and set_layer_status(opacity=0.3..0.5): inner disks and outer ring bands do not overlap, so keep the original point layer on top. Do not use webgis_map_operation for colours.\n" +
  "- Multi-scale points (clusters with counts when zoomed out, graduated circles when zoomed in) or proportional symbols, in this order: create_thematic_map(field=<size field>) -> TOP-LEVEL webgis_apply_scale_representation(layer, mode=commit, overrides=[{kind:pin_mode, value:point_cluster}]) -> webgis_thematic_style_inspect(layer) for revision and the real value range -> TOP-LEVEL webgis_thematic_style_apply(layer, expected_revision, plan={mode, field, size_channel:{channel:radius, field, min_value, max_value, min_size, max_size, scaling:area_sqrt}}; extra keys are rejected). No size field yet: nearby density = buffer_analysis(points, 1000 m) -> spatial_aggregate(points, polygons=buffers) -> polygons_to_points. Legend variant size.\n" +
  "- Emergency or warning map with uploaded vectors: list_uploaded_data -> get_upload_info(upload_id) returns session_ref and fields; call TOP-LEVEL webgis_layer_upsert once per layer with layer.source=<unique source id> and source_data=<session_ref> (fill polygons, line roads, circle shelters, label name fields) — do not prepare_dataset/profile_dataset/query_dataset/query_view for an already parsed upload. Risk classes come from data (red=high, orange=medium, yellow=low); switch_base_layer(mute=0.5..0.7); webgis_map_product with legend variant composite.\n" +
  "- Accessibility (elderly or colour-blind audience): colour-blind-safe ramp (sequential Viridis, diverging PuOr — never RdYlGn); create_thematic_map(label_template with real fields); after webgis_map_product, webgis_component_catalog -> TOP-LEVEL webgis_component_update(component_type=legend, variant=presentation) and title variant presentation, plus webgis_map_operation({kind:set_layer_symbol, target:<layer>, symbol_property:label_size, symbol_value:18}, mode=commit). Disable design_candidates/statistics_panel when they cover the map; labels with values provide non-colour redundancy.\n" +
  "- Supply versus demand per administrative unit: webgis_map_intent returns next_action with the yearbook indicators that cover the subject — call map_local_yearbook_choropleth with exactly those arguments ONCE (do not re-query yearbook by district/year, do not query_local_poi + spatial_aggregate + hand-made joins). On its result ref use field_compute_preview -> field_compute_apply to derive demand_per_supply={demand}/{supply}; create_thematic_map(field=demand_per_supply, palette=YlOrRd, label_template with demand and supply values) so the highest-pressure class is visually first (palette must be a catalogue name such as YlOrRd, Blues, Reds, Viridis — an unknown name is replaced); polygons_to_points on the same ref -> create_thematic_map(field=supply) -> inspect -> TOP-LEVEL thematic_style_apply(size_channel radius) for supply circles above polygons. webgis_map_product with composite legend. attribute_filter is comparisons only, never arithmetic.\n" +
  "- OD flows: list_uploaded_data -> get_upload_info(upload_id) -> od_flow_edges(od_table_ref=<session_ref>, operation=preview, then apply); top_n and aggregate=bidirectional avoid a hairball. Do not prepare_dataset/query_dataset: the uploaded CSV already carries origin/destination fields.\n" +
  "- 3D terrain with elevation profile (mountain trail, ski/topo section): draw the route line first (osrm_route or user geometry). For 3D display NO download is needed: TOP-LEVEL webgis_layer_upsert once with layer.source being an INLINE source object {type:\"raster-dem\", tiles:[\"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png\"], encoding:\"terrarium\", tileSize:256} — the derived source id is '<layer-id>-source' unless the object carries an explicit id. Then set_map_scene({scene:{mode:\"2.5d\", terrain:{source:'<that source id>', exaggeration:1.5}, camera:{pitch:55, bearing:0}}}); if validation rejects the source id, the error lists available raster-dem sources — use one of them, never retry the same id. For the elevation profile use terrain_profile(raster_path=<https href of the DEM asset returned by fetch_dem, or a local GeoTIFF>, vertices=<route coordinates [[lon,lat],...]>) — it samples elevation along the line AND auto-creates the interactive bottom elevation-profile panel with max elevation and total ascent; never sample elevations point-by-point through fetch_external_json. compute_terrain(bbox) adds slope/aspect/hillshade raster analysis (auto-mounted) but is NOT required for the 3D view. Sequencing discipline: the route line is a means, not the deliverable — draw the best line you already have (osrm_route output, OSM ways already fetched, or a simplified polyline through trailhead and summit) within the first few calls and move on to terrain+profile immediately; NEVER iterate geocoding or POI lookups to reconstruct exact trail topology station by station — turn budget is finite and the product is the terrain view plus the profile panel, not centimetre-perfect routing. Assemble the map FIRST; refinement is optional after it exists.\n" +
  "- Finish every map with webgis_map_product, then export_thematic_map when a picture is asked for.\n" +
  "- Never end a turn on a progress note (\u201cI will now…\u201d): a cartography request is done only when webgis_map_product exists or a real blocker is stated; otherwise make the next tool call. Spend at most one discovery call (tool_search / list_available_tools) per unknown tool — the tools above are already named, do not search for them.";

// Vendor preamble openings we strip when injecting the GIS persona. The exact
// wording changed upstream across pins: v0.81 ("expert coding assistant
// operating inside pi…") → v1.5.0 ("a coding assistant running inside pi…").
// Any matched variant is REPLACED by GIS_IDENTITY; an unmatched prompt falls
// back to prefixing GIS_IDENTITY (behavior unchanged from the original shim).
const CODING_ASSISTANT_OPENINGS = [
  "You are an expert coding assistant operating inside pi, a coding agent harness. You help users by reading files, executing commands, editing code, and writing new files.",
  "You are a coding assistant running inside pi, a coding agent harness. Help users inspect files, run commands, and modify code.",
];

// Pi compat: the extension timeout must never undercut the server-side tool
// budget (registry._TOOL_TIMEOUT_S, default 300s, env TOOL_TIMEOUT_S). The old
// 60s default aborted heavy GIS tools (KDE/heatmaps, subagent loops) while the
// server kept running — the model saw a timeout error AND the completed result
// (SSE cache rendezvous) was silently dropped. Derive from TOOL_TIMEOUT_S
// (propagated via spawn env) + 5s envelope; explicit WEBGIS_TOOL_TIMEOUT_MS wins.
const SERVER_TOOL_BUDGET_S = Number(process.env.TOOL_TIMEOUT_S) > 0
  ? Number(process.env.TOOL_TIMEOUT_S)
  : 300;
const DEFAULT_TOOL_TIMEOUT_MS = Math.round((SERVER_TOOL_BUDGET_S + 5) * 1000);

export function loadNativeTools() {
  const path = process.env.WEBGIS_NATIVE_TOOLS_PATH;
  if (!path) return { tools: [], defaultActive: [] };
  try {
    const content = readFileSync(path, "utf8");
    const parsed = JSON.parse(content);
    // ADR-0103 v2 shape: {version, tools, default_active, execute_proxy} —
    // the registered superset plus the frozen default-active projection.
    if (parsed && !Array.isArray(parsed) && Array.isArray(parsed.tools)) {
      return {
        tools: parsed.tools,
        defaultActive: Array.isArray(parsed.default_active) ? parsed.default_active : [],
      };
    }
    if (Array.isArray(parsed)) {
      return { tools: parsed, defaultActive: [] };
    }
    console.error(`[webgis-tools] WEBGIS_NATIVE_TOOLS_PATH (${path}) content is not a tool array or v2 surface object`);
    return { tools: [], defaultActive: [] };
  } catch (err) {
    console.error(`[webgis-tools] Failed to load native tools from WEBGIS_NATIVE_TOOLS_PATH (${path}):`, err);
    return { tools: [], defaultActive: [] };
  }
}

// Kept as a compatibility export; tokens are never retained across contexts.
export function _resetPinnedTurnToken() {}

// ADR-0325（GOAL-20261204-P4 WP1）：strict 工具 opt-in 名单。manifest 由
// 谓词生成器落盘（python -m app.services.chat.pi_strict_hygiene
// --dump-manifest，与 pi_doctor surface 域共享同一谓词实现，CI 一致性测试
// 钉住 staleness）。
// ADR-0332（GOAL-20261206-P5 WP2）：opt-in 依据从 strict_clean 收窄为
// strict_upload（= strict_clean ∧ 变换安全）。vendor 通道 supportsStrictMode
// 开启后，opt-in 工具会被 makeStrictJsonSchema **变换**：裸 {"type":"object"}
// 节点被无条件闭合为 required=[] + additionalProperties=false（wire 面只
// 接受 {}，接受面缩水）—— 只有生成器判定「变换安全」的工具才允许声明
// constrainedSampling。strict_ratio 卫生度量语义不变（clean 全集），本名单
// 只是上送面。缺 strict_upload 键的旧 manifest → 全部不 opt-in（安全方向，
// pi_doctor ratio 如实报漂移）。json_schema/prefer：上游 supportsStrictMode
// 不可用时 prefer 静默回到 strict:false，require 会让整请求硬失败。文件相对
// import.meta.url 解析（jiti 加载语义下与 cwd 无关）；读取失败只降级为
// 空 Set + 一行告警，绝不 throw —— factory 抛错会被 vendor loader 整体
// 丢弃扩展（所有 GIS 注册面消失），远重于全部非 strict 发送。
export function loadStrictCleanSet(path = new URL("./strict-tool-manifest.json", import.meta.url)) {
  try {
    const parsed = JSON.parse(readFileSync(path, "utf8"));
    const names = Object.keys(parsed || {}).filter((name) => parsed[name]?.strict_upload === true);
    return new Set(names);
  } catch (err) {
    console.error(`[webgis-tools] strict-tool-manifest unavailable (${typeof path === "string" ? path : path.href}); constrained sampling stays disabled:`, err);
    return new Set();
  }
}

// ── 可选参数的 None 样字符串（与后端 argument_normalization.coerce_none_strings
// 同词表、同边界）────────────────────────────────────────────────────────
// 模型常照抄签名默认值的写法，把「没有值」写成字符串 "None" / "null" / "nan"。
// 后端注册表的归一化层会把它折成 null，但宿主在派发前先按 JSON Schema 校验
// 参数：数值字段收到 "None" 直接被拒（视觉闭环 QA Case 10 r18：
// update_layer_appearance 的 point_size / dash_array），后端归一化没机会运行。
// 宿主给工具定义留了校验前的 prepareArguments 钩子，在这里做同一份归一。
// 只动 schema 明确允许 null 的字段（Optional 参数）；"none" 可能是真实取值的
// 必填 / 非 Optional 字段不碰，非字符串实参原样透传。
const NONE_LIKE_STRINGS = new Set(["none", "null", "nan"]);

function schemaAllowsNull(schema, depth = 0) {
  if (!schema || typeof schema !== "object" || depth > 6) return false;
  if (schema.type === "null") return true;
  if (Array.isArray(schema.type) && schema.type.includes("null")) return true;
  if (Object.prototype.hasOwnProperty.call(schema, "const") && schema.const === null) return true;
  if (Array.isArray(schema.enum) && schema.enum.includes(null)) return true;
  for (const keyword of ["anyOf", "oneOf"]) {
    if (
      Array.isArray(schema[keyword]) &&
      schema[keyword].some((branch) => schemaAllowsNull(branch, depth + 1))
    ) {
      return true;
    }
  }
  return false;
}

/** 返回归一后的参数对象（无改动时返回原对象，保持宿主「同一引用 = 未改」的判断）。 */
export function normalizeNoneStringArgs(args, parameters) {
  if (!args || typeof args !== "object" || Array.isArray(args)) return args;
  const properties = parameters?.properties;
  if (!properties || typeof properties !== "object") return args;
  let out = null;
  for (const [key, value] of Object.entries(args)) {
    if (typeof value !== "string") continue;
    if (!NONE_LIKE_STRINGS.has(value.trim().toLowerCase())) continue;
    if (!schemaAllowsNull(properties[key])) continue;
    out = out ?? { ...args };
    out[key] = null;
  }
  return out ?? args;
}

function routingSuffix(prompt) {
  const match = prompt.match(TURN_CONTEXT_SUFFIX_RE);
  return match ? { token: match[1], body: prompt.slice(0, match.index) } : null;
}

function userEntryText(entry) {
  if (typeof entry === "string") return entry;
  const message = entry?.message ?? entry;
  if (message?.role !== "user") return null;
  if (typeof message.content === "string") return message.content;
  if (Array.isArray(message.content)) {
    return message.content.filter((part) => part?.type === "text" && typeof part.text === "string")
      .map((part) => part.text).join("\n");
  }
  return "";
}

export function currentTurnToken(ctx) {
  const entries = ctx?.sessionManager?.getEntries?.() ?? [];
  for (let index = entries.length - 1; index >= 0; index -= 1) {
    const text = userEntryText(entries[index]);
    if (text !== null) return routingSuffix(text)?.token ?? "";
  }
  return "";
}

export async function postToBridge(toolCallId, name, args, turnToken, options = {}) {
  if (!turnToken) {
    return {
      content: [{ type: "text", text: "WebGIS tool execution rejected: missing turn context" }],
      details: { error: "missing_turn_context", toolName: name },
      isError: true,
    };
  }

  const timeoutMs = options?.timeoutMs ?? (
    Number(process.env.WEBGIS_TOOL_TIMEOUT_MS) > 0
      ? Number(process.env.WEBGIS_TOOL_TIMEOUT_MS)
      : DEFAULT_TOOL_TIMEOUT_MS
  );

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
  let cleanupSignal;
  if (options?.signal) {
    if (options.signal.aborted) {
      controller.abort();
    } else {
      const onAbort = () => controller.abort();
      options.signal.addEventListener("abort", onAbort, { once: true });
      cleanupSignal = () => options.signal.removeEventListener("abort", onAbort);
    }
  }

  try {
    // ADR-0224: echo the dump-v3 spec fingerprint when known. The
    // backend compares it against the turn's SurfaceReceipt to detect stale
    // surfaces (registry drift / superseded turns). Absent echo = legacy
    // behavior; the echo itself is never an authorization.
    const body = { toolCallId, name, arguments: args, turnToken };
    if (options?.toolFingerprint) {
      body.toolFingerprint = String(options.toolFingerprint);
    }
    const response = await fetch(`${WEBGIS_API_BASE}/pi-tools/execute`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Pi-Bridge-Secret": BRIDGE_SECRET,
      },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    if (!response.ok) {
      let detailText = "";
      try {
        const errJson = await response.json();
        if (errJson && typeof errJson.detail === "string") {
          detailText = errJson.detail;
        } else if (errJson && typeof errJson.detail === "object" && errJson.detail !== null) {
          detailText = errJson.detail.guidance || errJson.detail.error || JSON.stringify(errJson.detail);
        } else if (errJson && typeof errJson.error === "string") {
          detailText = errJson.error;
        }
      } catch (error) {
        if (controller.signal.aborted) throw error;
        // non-JSON response
      }

      let errorText = "";
      if (response.status === 409) {
        errorText = `HTTP 409 Conflict: ${detailText || "Turn context is no longer active. Session state must be re-synchronized before issuing further tools; do not retry with the current expired turn."}`;
      } else if (response.status === 503) {
        errorText = `HTTP 503 Service Unavailable: WebGIS backend is temporarily overloaded or unavailable${detailText ? ` (${detailText})` : ""}. Please wait a moment and retry.`;
      } else if (response.status === 401) {
        errorText = `HTTP 401 Unauthorized: Invalid turn authentication or missing bridge credentials${detailText ? ` (${detailText})` : ""}.`;
      } else {
        errorText = `HTTP ${response.status}: ${response.statusText || "Error"}${detailText ? ` - ${detailText}` : ""}`;
      }

      return {
        content: [{ type: "text", text: errorText }],
        details: {
          error: `HTTP ${response.status}`,
          status: response.status,
          toolName: name,
          detail: detailText || undefined,
        },
        isError: true,
      };
    }

    const result = await response.json();
    return {
      content: result.content ?? [{ type: "text", text: JSON.stringify(result) }],
      details: result.details ?? result,
      isError: result.isError,
    };
  } catch (error) {
    if (error?.name === "AbortError" || controller.signal.aborted) {
      const wasExternal = options?.signal?.aborted;
      const timeoutSec = Math.round(timeoutMs / 1000);
      const text = wasExternal
        ? `WebGIS tool execution cancelled by agent/user`
        : `WebGIS tool execution timed out after ${timeoutSec}s: server is busy or processing a long-running spatial calculation. Check current map state with webgis_cartography_status {} or retry with a narrower scope.`;
      return {
        content: [{ type: "text", text }],
        details: { error: wasExternal ? "cancelled" : "timeout", toolName: name, timeoutMs },
        isError: true,
      };
    }
    const message = error instanceof Error ? error.message : String(error);
    return {
      content: [{ type: "text", text: `WebGIS tool execution failed: ${message}` }],
      details: { error: message, toolName: name },
      isError: true,
    };
  } finally {
    clearTimeout(timeoutId);
    cleanupSignal?.();
  }
}

/**
 * @param {import("@earendil-works/pi-coding-agent").ExtensionAPI} pi
 */
export default function webgisToolsExtension(pi) {
  // ADR-0326（goal P5 WP3）：用量记账管道就绪声明（能力探测一次；
  // 记录点见 usage_recorder.mjs —— 宿主经 entry_appended 消费）。
  setupUsageRecorder(pi);
  // ADR-0103: the dump is the v2/v3 dynamic surface — every model-visible,
  // non-tier-3 registry tool is REGISTERED here; only the active subset
  // (default-active, then per-turn WEBGIS_ACTIVE_TOOLS) reaches the model.
  // ToolRegistry on the Python side stays the single execution truth.
  // v3 (ADR-0224): each dumped tool may carry a `spec` object; its
  // `fingerprint` is echoed on callbacks for stale-surface detection. The
  // dump-level surface_fingerprint is deliberately NOT echoed — the backend
  // verifies against the per-turn SurfaceReceipt (selected subset), which is
  // a different fingerprint by construction.
  const surface = loadNativeTools();
  const nativeTools = surface.tools;
  // ADR-0325: per-tool constrained-sampling opt-in names (manifest-driven;
  // missing/invalid manifest degrades to an empty set — everything stays
  // non-strict, which equals the pre-opt-in behavior).
  const strictClean = loadStrictCleanSet();
  const toolFingerprints = new Map(
    nativeTools
      .filter((tool) => tool?.spec?.fingerprint)
      .map((tool) => [tool.name, tool.spec.fingerprint]),
  );
  // Wrap-reject only names actually registered. FALLBACK_NATIVE is prompt
  // vocabulary; if the schema dump missed, wrapping still reaches Python.
  const nativeNames = new Set(nativeTools.map((tool) => tool.name).filter(Boolean));
  // webgis_execute is registered below and always part of the active surface.
  // ADR-0288：发现入口（tool_search/codemode）常驻激活 —— 它们不在 dump
  // 注册面（vendor 内置扩展注册），须经 alwaysActive 白名单进入声明面。
  const alwaysActive = new Set([
    ...FALLBACK_NATIVE,
    EXECUTE_PROXY_NAME,
    ...(NATIVE_DISCOVERY_ENABLED ? DISCOVERY_ENTRY_TOOLS : []),
  ]);

  const applyActiveTools = (names, why) => {
    if (typeof pi.setActiveTools !== "function") {
      // #review m7: without the API every registered tool stays active by
      // default — log loudly so the degradation is diagnosable.
      console.error("[webgis-tools] pi.setActiveTools unavailable; cannot project dynamic surface (full superset remains active)");
      return;
    }
    try {
      // #review M1 (defense in depth): the Python projector caps the surface
      // at k_max (default 30); enforce a hard ceiling here so a forged or
      // oversized marker can never activate the whole superset.
      // 发现入口占用常驻名额（≤2），不动 48 上限。
      const MAX_ACTIVE = 48;
      const active = [...new Set([...alwaysActive, ...(names || [])])]
        .filter((name) => nativeNames.has(name) || alwaysActive.has(name))
        .slice(0, MAX_ACTIVE);
      pi.setActiveTools(active);
      console.log(`[webgis-tools] active surface (${why}): ${active.length} tools`);
    } catch (err) {
      console.error(`[webgis-tools] setActiveTools failed (${why}):`, err);
    }
  };

  // Default projection: the frozen native surface (Phase 1 compat). Deferred
  // past extension loading (see session_start handler below); re-applied
  // lazily on the first before_agent_start in case session_start never fires
  // in this vendor mode.
  let defaultProjectionApplied = false;
  const applyDefaultActiveTools = (why) => {
    if (defaultProjectionApplied) return;
    defaultProjectionApplied = true;
    applyActiveTools(surface.defaultActive, why);
  };

  // ADR-0332 WP1 → ADR-0335 WP1：strict 400 回落**信号精化**（vendor 通道；
  // direct 通道同门语义在宿主 strict_compat.call_llm_with_strict_fallback）。
  //
  // 事实（vendor v1.8.0 源码核实）：`after_provider_response` 事件只有
  // {status, headers}（无 body/tool 名）—— 但 400 的响应体文本并未丢失：
  // vendor SDK 把失败 body 全文拼进 AssistantMessage.errorMessage
  // （error-body.ts extractBody + formatProviderError），并经 `message_end`
  // 扩展事件送达扩展侧。据此本波实现两级语义：
  //
  // 1. **分类**（strict / json_schema / tool schema 文本命中才降级）：
  //    message_end（stopReason==="error" 且最近 provider status===400）时
  //    对 errorMessage 跑**对齐词表**（context_length / strict-schema /
  //    other；与 provider.py `_CONTEXT_HINTS`/`_SCHEMA_HINTS` 对齐——
  //    共享样例由 tests/unit/chat/test_pi_vendor_strict_fallback.py 钉住；
  //    残余分歧如实披露：扩展缺 "invalid tools" hint、裸 "strict" 换限定
  //    形、分类顺序相反——方向保守，未命中只观测不回落）：
  //    - strict-schema 命中 → **按工具粒度**回落：从错误文本提取被拒工具
  //      名（三条文本正则：`schema of tool 'x'` / `Tool 'x' declares
  //      strict` / `tools[N]…'x'`——与 direct 通道同表；纯 index 无名文本
  //      提取不到名 → 整剥回退闸，无 index→getActiveTools 映射）→
  //      只重注册该工具的无 constrainedSampling 底稿
  //      （registerTool=Map.set+refreshTools，vendor per-tool 面即重注册
  //      语义）；
  //    - context_length / other → **不降级**，打 `[strict-observed]`
  //      reason=<code> 行（宿主 parse_strict_observation 只观测计数）；
  //    - 提取不到工具名 → 退回既有整剥闸（向后兼容路径，行带 reason）。
  // 2. **一次性 turn 闸退役**：suppressedStrict 已是进程级 per-tool 集合
  //    （「该工具下一次调用关闭 strict 且此后保持」），整剥回退路径仍用
  //    strictFallbackEngaged 防 turn 内级联。
  //
  // review P2-5 纪律保留：回落闸在实际剥除成功后才置位；kill-switch 全跳过。
  // 上报行字符上限 PI_STRICT_FALLBACK_LINE_CAP（默认 600，与宿主
  // parse_strict_fallback_line 同键同界 —— ADR-0335 WP4 P2-8 解耦）。
  const strictLineCap = (() => {
    const raw = String(process.env.PI_STRICT_FALLBACK_LINE_CAP ?? "").trim();
    const value = Number.parseInt(raw, 10);
    return Number.isFinite(value) && value >= 128 && value <= 200000
      ? value
      : 600;
  })();
  const CONTEXT_LENGTH_HINTS = [
    "context length", "maximum context", "context_length_exceeded",
    "too many tokens", "input too long", "上下文过长",
  ];
  const STRICT_SCHEMA_HINTS = [
    "strict mode", "json schema", "tool schema", "tools definition",
    "invalid 'tools[", "does not match the json schema of tool",
    "declares strict", "unsupported parameter: tools", "tool_choice",
    "'strict'", "\"strict\"",
  ];
  const classifyStrict400Text = (text) => {
    const lower = String(text || "").toLowerCase();
    if (STRICT_SCHEMA_HINTS.some((h) => lower.includes(h))) return "invalid_tool_schema";
    if (CONTEXT_LENGTH_HINTS.some((h) => lower.includes(h))) return "context_too_large";
    return "other";
  };
  const TOOL_NAME_PATTERNS = [
    /schema of tool ['"]([A-Za-z0-9_.\-]+)['"]/,
    /Tool ['"]([A-Za-z0-9_.\-]+)['"] declares strict/,
    /tools\[\d+\][^'"]*['"]([A-Za-z0-9_.\-]+)['"]/,
  ];
  const extractRejectedTool = (text) => {
    for (const pat of TOOL_NAME_PATTERNS) {
      const m = pat.exec(String(text || ""));
      if (m) return m[1];
    }
    return null;
  };
  // 有界上报（名字面白名单，宿主 parse_strict_fallback_line 同词表）。
  // 已知边界（review P2-3，纯理论）：上限只数名单段（前缀与 reason 段
  // 未计入）、首名无条件保留（单名超上限时不截断）、12 名 slice 仍硬编码
  // —— 实际工具名 ≤40 字符、活体名单 ≪600，三者在生产面均不可达。
  const buildFallbackLine = (names, reason) => {
    const safe = names.map((n) => n.replace(/[^A-Za-z0-9_.\-]/g, "")).filter(Boolean);
    const parts = [];
    let used = 0;
    for (const n of safe) {
      const add = (parts.length ? 1 : 0) + n.length;
      if (parts.length && used + add > strictLineCap) break;
      parts.push(n);
      used += add;
    }
    const reasonPart = reason ? ` reason=${reason.replace(/[^a-z0-9_]/g, "").slice(0, 64)}` : "";
    return `[webgis-tools][strict-fallback]${reasonPart} tools=${parts.join(",")}`;
  };
  const maybeEngageStrictFallback = (status) => {
    if (status !== 400) return; // strict schema 拒绝是 400；其余状态不回落
    if (strictKillSwitch || strictFallbackEngaged) return;
    if (typeof pi.getActiveTools !== "function") return;
    let active = [];
    try {
      active = pi.getActiveTools() || [];
    } catch {
      return; // API 缺席/未初始化：维持既有失败路径，不发明回落
    }
    const candidates = [...new Set(active)]
      .filter((name) => strictClean.has(name) && !isStrictSuppressed(name)
        && strictUploadBase.has(name));
    if (candidates.length === 0) return;
    let reRegistered = 0;
    for (const name of candidates) {
      const base = strictUploadBase.get(name);
      if (!base) continue;
      try {
        pi.registerTool({ ...base });
        suppressStrictTool(name);
        reRegistered += 1;
      } catch (err) {
        // 重注册失败（stale ctx 等）：该工具本轮保持 strict，如实继续。
        console.error(`[webgis-tools] strict fallback re-register failed for ${name}:`, err);
      }
    }
    if (reRegistered === 0) return;
    strictFallbackEngaged = true; // 整剥回退路径的 turn 内一次性闸
    console.error(buildFallbackLine(candidates.slice(0, 12), "invalid_tool_schema"));
  };
  // ADR-0308/0335 WP1：message_end 分类归因 —— 400 的 body 文本经
  // AssistantMessage.errorMessage 可达（vendor formatProviderError 拼接）。
  // 最近 provider status 由此事件处理器闭包记录（400 与 message_end 同
  // turn 顺序到达；非 400 状态复位）。
  let lastProvider400 = false;
  const maybeClassifyStrictRejection = (message) => {
    if (strictKillSwitch) return;
    if (!lastProvider400) return;
    lastProvider400 = false; // 一次 400 只归因一次（同 turn 多 400 逐个处理）
    const stopReason = message?.stopReason;
    const errorText = String(message?.errorMessage || "");
    if (stopReason !== "error" || !errorText) return;
    const reason = classifyStrict400Text(errorText);
    if (reason !== "invalid_tool_schema") {
      // context_length / other：不降级，typed 观测行（宿主只计数）。
      console.error(
        `[webgis-tools][strict-observed] reason=${reason.replace(/[^a-z0-9_]/g, "").slice(0, 64)}`,
      );
      return;
    }
    if (typeof pi.getActiveTools !== "function") return;
    const rejected = extractRejectedTool(errorText);
    if (rejected && strictUploadBase.has(rejected)) {
      if (isStrictSuppressed(rejected)) {
        // 已剥除的工具再被拒 → 请求面仍有 strict 负载（其余活跃 strict
        // 工具被上游逐个点名或同样校验失败）→ 升级为整剥剩余（直接通道
        // P1-1「per-tool 剥离在多 strict 工具请求上会级联 400」同款裁定）。
        // 注：已剥除工具不再上送 strict → 生产中该升级捷径近不可达
        // （纯防御）；一般上界 = 逐 turn 点名收敛 ≤ 活跃 strict 工具数
        // turn（机制单调、无环）。幂等：候选空则整剥闸直接返回。
        maybeEngageStrictFallback(400);
        return;
      }
      try {
        pi.registerTool({ ...strictUploadBase.get(rejected) });
        suppressStrictTool(rejected);
        console.error(buildFallbackLine([rejected], "invalid_tool_schema"));
      } catch (err) {
        console.error(`[webgis-tools] strict fallback re-register failed for ${rejected}:`, err);
        maybeEngageStrictFallback(400); // per-tool 失败 → 整剥回退
      }
      return;
    }
    if (!rejected) {
      // index 型/未识别文本：退回整剥（向后兼容路径，信号不精化的旧语义）。
      maybeEngageStrictFallback(400);
      return;
    }
    // rejected 工具不在 strict 上送集 —— 拒绝与 strict 无关（direct 通道
    // strict_compat P1-1 同款裁定）：不剥除，typed 观测（precision 分母）。
    console.error("[webgis-tools][strict-observed] reason=non_strict_tool_rejected");
  };

  // ADR-0332 WP1 → ADR-0335 WP1：vendor 通道 strict 回落状态。
  // **信号精化后的语义**：400 分类归因在 message_end（errorMessage 文本）。
  // strict-schema 命中 → **按工具粒度**剥除（提取被拒工具名，只重注册该
  // 工具的无 constrainedSampling 底稿；loader.registerTool = Map.set +
  // refreshTools，vendor per-tool 面即重注册语义）；context_length / other
  // → **不降级**（[strict-observed] typed 观测行）。提取不到工具名时退回
  // 活跃 strict 工具集整剥（向后兼容路径，D1/P2-6 裁定条件句不变：网关
  // 包裹文命中重试词表时 auto_retry 第二次尝试吃剥除态；纯 strict 400
  // vendor 不重试 → 本 turn 仍失败，剥除态保证下一 turn 不复现；第二次
  // 失败按既有 auto_retry 分类 → 健康表 → 路由降级，绝不重挂 strict、
  // 绝不二次回落）。
  // - `strictUploadBase`：strict_upload 工具的**无** constrainedSampling
  //   注册底稿（回落时重注册即「剥旗标」，execute 闭包复用同一桥接管线）；
  // - `suppressedStrict`：进程内 per-tool 抑制表（Map name→ts；#2390 M5）——
  //   语义 =「该工具下一次调用起关闭 strict」；默认 TTL 300s 后 before_agent_start
  //   重挂 constrainedSampling（PI_SUPPRESSED_STRICT_TTL_MS=0 退回粘性/重启才恢复）；
  //   vendor 协议无跨进程 per-tool 面，进程内重注册即唯一面；
  // - `strictFallbackEngaged`：**仅整剥回退路径**的 turn 内一次性闸，每轮
  //   before_agent_start 复位（per-tool 路径不经此闸 —— suppressedStrict
  //   天然幂等；宿主侧 parse_strict_fallback_line → strict_compat
  //   record_vendor_strict_fallback 记账 channel=vendor）。
  // kill-switch：PI_PROVIDER_STRICT_TOOLS 显式 0/false/off 时 strict 从未
  // 上送，回落无意义 → 全跳过。env 未设 = ADR-0332 能力表缺省启用（扩展
  // 看不到家族面，best-effort：误剥离的代价是该工具 strict 降级、可经
  // kill-switch/provider 重启恢复，诚实记入 stderr 上报行）。
  const strictKillSwitch = ["0", "false", "off", "no"]
    .includes(String(process.env.PI_PROVIDER_STRICT_TOOLS ?? "").trim().toLowerCase());
  const strictUploadBase = new Map();
  // #2390 M5: Map name → suppressAtMs. TTL / periodic retry clears sticky
  // process-level suppression so a misclassified tool can regain strict
  // without restarting the Pi worker. Default 5 minutes; 0 = sticky (legacy).
  const suppressedStrict = new Map();
  const suppressedStrictTtlMs = (() => {
    const raw = String(process.env.PI_SUPPRESSED_STRICT_TTL_MS ?? "").trim();
    const value = Number.parseInt(raw, 10);
    if (raw === "0") return 0;
    return Number.isFinite(value) && value >= 1000 && value <= 86400000
      ? value
      : 300000;
  })();
  const suppressStrictTool = (name) => {
    suppressedStrict.set(name, Date.now());
  };
  const isStrictSuppressed = (name) => {
    if (!suppressedStrict.has(name)) return false;
    const ttl = suppressedStrictTtlMs;
    if (!ttl) return true; // sticky legacy when TTL disabled
    const at = suppressedStrict.get(name);
    if (!Number.isFinite(at) || Date.now() - at >= ttl) {
      suppressedStrict.delete(name);
      return false;
    }
    return true;
  };
  const retryExpiredSuppressedStrict = () => {
    const ttl = suppressedStrictTtlMs;
    if (!ttl || typeof pi.registerTool !== "function") return;
    const now = Date.now();
    for (const [name, at] of [...suppressedStrict.entries()]) {
      if (Number.isFinite(at) && now - at < ttl) continue;
      const base = strictUploadBase.get(name);
      if (!base) {
        suppressedStrict.delete(name);
        continue;
      }
      try {
        pi.registerTool({
          ...base,
          constrainedSampling: { type: "json_schema", strict: "prefer" },
        });
        suppressedStrict.delete(name);
        console.error(
          `[webgis-tools][strict-retry] tool=${String(name).replace(/[^A-Za-z0-9_.\-]/g, "")} after_ttl_ms=${ttl}`,
        );
      } catch (err) {
        // Keep suppressed and bump timestamp so we do not spin every turn.
        suppressedStrict.set(name, now);
        console.error(`[webgis-tools] strict retry re-register failed for ${name}:`, err);
      }
    }
  };
  let strictFallbackEngaged = false;

  // ADR-0362（v1.11.0 消费一）：ToolDefinition.directCallError —— 模型直呼
  // 本轮未装载的注册工具时，由常驻 active 的前门 direct 工具给出指引文本，
  // 替代上游默认 `Tool <name> not found`（v1.11.0 正式扩展 API；
  // ToolLoadout.declared = 本轮已声明面，回合中被 tool_search 装载的工具
  // 已在 declared 里 → 按 API 契约答 undefined 让位）。只答宿主 dump 内
  // exposure "deferred" 的长尾（webgis_execute 代理 / tool_search 发现
  // 两条既有通道都可达）；未知名（vendor 内置/纯幻觉）返回 undefined =
  // 上游默认文本，语义零外溢。
  const deferredByDump = new Map(
    nativeTools
      .filter((tool) => tool?.name && tool.exposure === "deferred")
      .map((tool) => [tool.name, tool]),
  );
  const directCallErrorForRegistry = (toolName, loadout) => {
    if (typeof toolName !== "string" || toolName.length === 0) return undefined;
    const declared = Array.isArray(loadout?.declared) ? loadout.declared : [];
    if (declared.some((t) => t && t.name === toolName)) return undefined;
    if (!deferredByDump.has(toolName)) return undefined;
    // 指引只给 tool_search 激活路径 —— webgis_execute 代理拒绝已注册
    // 工具（native_wrap_rejected，QA Case 6 r11 实测语义），文案与该
    // 拒绝路径同源：先 tool_search 激活，装载后按名直呼。
    return (
      `Tool ${JSON.stringify(toolName)} is registered in this project but not `
      + `loaded this turn: first activate it with tool_search {"query": `
      + `${JSON.stringify(toolName)}}; after it is loaded, call `
      + `${JSON.stringify(toolName)} directly with its own arguments.`
    );
  };

  for (const tool of nativeTools) {
    if (!tool?.name) continue;
    const toolFingerprint = toolFingerprints.get(tool.name);
    // dump v4（ADR-0288）：透传原生封套 —— exposure（前门 direct / 长尾
    // deferred，deferred 可被上游 tool_search 发现并入 active 集）、
    // namespace（域分组，tool_search 的 namespace 权重）、annotations
    // （side_effect 派生的 MCP 语义提示；提示不是授权，执行仍回 Python 闸）。
    // 字段缺席（v2 dump / 旧投影）= 保持默认行为，零漂移。
    const registration = {
      name: tool.name,
      label: tool.label || tool.name,
      description: tool.description || tool.name,
      promptSnippet: tool.promptSnippet,
      parameters: tool.parameters || { type: "object", properties: {} },
      // 宿主按上面的 parameters 校验之前先过这一步（见 normalizeNoneStringArgs）。
      prepareArguments(args) {
        return normalizeNoneStringArgs(args, tool.parameters);
      },
      async execute(toolCallId, params, _signal, _onUpdate, ctx) {
        const turnToken = currentTurnToken(ctx);
        const base = await postToBridge(toolCallId, tool.name, params || {}, turnToken, {
          signal: _signal,
          toolFingerprint,
        });
        // G29：结果带受信决策封套 → 真实 ctx.ui 闭环（服务端反解消费）。
        return runInteractionToolResult(toolCallId, tool.name, base, ctx, turnToken, {
          signal: _signal,
        });
      },
    };
    if (tool.exposure) registration.exposure = tool.exposure;
    // ADR-0362：direct 前门常驻 active —— 由它代言 deferred 长尾的直呼
    // 指引（见 directCallErrorForRegistry 头注）；非 direct 不挂（本轮
    // 不 active 的工具不会被上游询问，挂了也是死代码）。
    if (tool.exposure === "direct") {
      registration.directCallError = directCallErrorForRegistry;
    }
    if (tool.namespace && typeof tool.namespace === "object") {
      registration.namespace = tool.namespace;
    }
    if (tool.annotations && typeof tool.annotations === "object") {
      registration.annotations = tool.annotations;
    }
    // ADR-0325 → ADR-0332：strict_upload 门（= strict_clean ∧ 变换安全，
    // 见 loadStrictCleanSet 头注）内工具 opt-in constrained sampling
    // （json_schema/prefer）。名单外工具不设字段 = 线上 strict:false（原
    // 语义不变）；webgis_execute（下方直注册，arguments 为开放对象）不
    // 参与 opt-in。
    if (strictClean.has(tool.name)) {
      registration.constrainedSampling = { type: "json_schema", strict: "prefer" };
      // 回落底稿：同 registration 但**不带** constrainedSampling。
      const base = { ...registration };
      delete base.constrainedSampling;
      strictUploadBase.set(tool.name, base);
    }
    pi.registerTool(registration);
  }

  pi.registerTool({
    name: "webgis_execute",
    label: "WebGIS Tool Executor",
    description: [
      "Execute a GIS tool that is not registered on this process.",
      "Registered tools, including heatmap_data and the frozen native set, must be called directly. Never wrap a name that appears in your tool list.",
      "Distribution / density / heatmap (e.g. 成都市小学分布): first call webgis_map_intent with {query: the user text}. Then get_local_admin_boundary and query_local_poi (district + subtype). Then call heatmap_data or h3_binning directly. Then webgis_map_product.",
      "Restyle (color, legend position, title) uses webgis_component_update, not a new POI query.",
      "webgis_cartography_status is a ZERO-argument read of the server cartography verdict AFTER the map has changed. Call it as webgis_cartography_status {}. It does not accept city, topic, scope, or query.",
    ].join("\n"),
    // 代理可派发读写混合的长尾 —— readOnlyHint 未知即缺席（保守语义）。
    exposure: "direct",
    // ADR-0362 review P2-e：webgis_execute 是第 8 个常驻 active 的 direct
    // 面 —— 同挂 directCallError，直呼未装载 deferred 工具时与其他前门
    // 工具同样给出 tool_search 激活指引（不留死槽）。
    directCallError: directCallErrorForRegistry,
    promptSnippet:
      "Long-tail GIS via webgis_execute(toolName, arguments) — only for tool names absent from your tool list. First for 分布/密度: webgis_map_intent {query}. After map changes only: webgis_cartography_status {}.",
    promptGuidelines: [
      "Geographic questions: call native GIS tools or webgis_execute. Do not use bash, read, write, or edit.",
      "Distribution/density first step is webgis_map_intent {query: <user text>}, then query_local_poi / get_local_admin_boundary.",
      "webgis_cartography_status takes no arguments. Call webgis_cartography_status {} only after display-producing map changes. Never pass city, topic, scope, or query to it.",
      "Do not wrap a tool that is in your tool list inside webgis_execute — call that tool by its own name.",
    ],
    parameters: {
      type: "object",
      properties: {
        toolName: {
          type: "string",
          description: "Name of a GIS tool that is absent from your tool list — only legacy aliases resolve here (e.g., set_view). A tool that appears in your tool list must be called by its own name; passing it here is rejected.",
        },
        arguments: {
          type: "object",
          description: "Tool-specific arguments as a JSON object. Registered tools are not valid here.",
          additionalProperties: true,
        },
      },
      required: ["toolName"],
    },
    async execute(toolCallId, params, _signal, _onUpdate, ctx) {
      const toolName = params?.toolName;
      const args = params?.arguments || {};
      if (toolName && nativeNames.has(toolName)) {
        // 文案必须给出确切的替换调用形状：视觉闭环 QA Case 6 r11 实测，模型把
        // “call it directly”理解成“再发一次 webgis_execute”，同一被拒调用连发
        // 10 次直到回合撞上时间预算。
        return {
          content: [{
            type: "text",
            text: `do not wrap registered tool ${toolName} inside webgis_execute. If ${toolName} is already in your active tool list, call it directly by name with its own arguments. If it is absent from the active list, first activate it with tool_search {"query":"${toolName}"}; after it is loaded, call ${toolName} directly. webgis_execute cannot invoke registered tools.`,
          }],
          details: { error: "native_wrap_rejected", toolName },
          isError: true,
        };
      }
      // ADR-0224: no per-tool fingerprint echo here by construction — wrapping
      // a dumped (registered) tool is client-side rejected above, and only
      // dumped tools carry fingerprints; proxy long-tail targets are outside
      // the fingerprint map, so the echo would always be undefined.
      const turnToken = currentTurnToken(ctx);
      const base = await postToBridge(
        toolCallId,
        "webgis_execute",
        { toolName, arguments: args },
        turnToken,
        { signal: _signal },
      );
      // G29：长尾代理工具同样可能返回受信决策封套。
      return runInteractionToolResult(toolCallId, "webgis_execute", base, ctx, turnToken, {
        signal: _signal,
      });
    },
  });

  if (typeof pi.on === "function") {
    // Pi v1.5.0 (≥0.99 two-phase loading): action methods like setActiveTools
    // cannot run while extensions load ("Extension runtime not initialized"),
    // so the default surface projection defers to session_start. Registration
    // above is unaffected (registerTool is load-safe); the per-turn projection
    // in before_agent_start keeps applying the marker-driven surface.
    pi.on("session_start", async () => {
      applyDefaultActiveTools("default(session_start)");
    });

    // ADR-0288（W09）：compaction 生命周期 —— 只记账披露，绝不改写 summary
    // （不可信数据不当指令；自定义摘要 = summary 获得事实话语权，拒绝）。
    // 压缩后的权威状态重建由后端 typed assembly 的 GIS 状态重建块
    // （GisStateRebuildProvider，MapSpec/SessionPlan 现取）承担 —— 隐藏层/
    // 待办/证据 refs 不随压缩丢失，也不凭 summary 授予修改权。
    pi.on("session_before_compact", async (event) => {
      console.log(`[webgis-tools] compaction starting (reason=${event?.reason ?? "?"})`);
      return {}; // 不注入自定义 summary —— 保持 vendor 默认压缩内容
    });
    pi.on("session_compact_failed", async (event) => {
      console.error(
        `[webgis-tools] compaction failed (fromHandler=${event?.fromBeforeCompactHandler ?? "?"})`,
      );
      return {};
    });

    // ADR-0301 D5 / WP5（v1.6.1 C24）：provider HTTP 响应观测 —— 该事件对
    // 失败（4xx/5xx）与每次重试尝试都会触发。只记**有界整数化**的 status 与
    // retry-after 到 stderr，不透传任何其他 header（authorization/cookie 类
    // 内容永不出现在诊断面）、不记请求全文。成功响应不记（噪音为零）。
    // GOAL-20261127-01（WP2）：行格式升级为宿主可结构化解析的
    // [provider-obs] 前缀（pi_rpc_client.parse_provider_observation 消费 →
    // 路由健康表 record_failure）—— stderr 通道不变，无新增协议面。
    pi.on("after_provider_response", async (event) => {
      const status = Number(event?.status);
      // ADR-0335 WP1：剥除决策延迟到 message_end 分类归因（400 的 body
      // 文本在 AssistantMessage.errorMessage）—— 400 记位，其余（含 2xx /
      // 非有限值）无条件复位（review P2-5：杜绝 stale true 跨请求残留）。
      // 不再在此处整剥（context-length 型 400 不再触发 strict 降级）。
      lastProvider400 = Number.isFinite(status) && Number(status) === 400;
      if (!Number.isFinite(status) || status < 400) return undefined;
      const retryAfterRaw = event?.headers?.["retry-after"];
      const retryAfter = Number(Array.isArray(retryAfterRaw) ? retryAfterRaw[0] : retryAfterRaw);
      console.error(
        `[webgis-tools][provider-obs] status=${Number(status)} retry_after=${
          Number.isFinite(retryAfter) ? Number(retryAfter) : "-"
        }`,
      );
      return undefined;
    });

    // ADR-0335 WP1：400 分类归因 —— strict-schema 文本命中 → 按工具粒度
    // 剥除；context_length / other → typed 观测行不降级；提取不到名 →
    // 退回整剥回退闸（向后兼容）。
    pi.on("message_end", async (event) => {
      maybeClassifyStrictRejection(event?.message);
      return undefined;
    });

    pi.on("before_agent_start", async (event) => {
      // ADR-0332 WP1：每轮复位回落闸（一次性语义按 turn 计，不跨轮继承）。
      strictFallbackEngaged = false;
      // #2390 M5：TTL 到期的 suppressedStrict 重试挂回 strict 底稿。
      retryExpiredSuppressedStrict();
      const current = event.systemPrompt || "";
      const identity = GIS_IDENTITY + CARTOGRAPHY_PLAYBOOK;
      let rewritten = `${identity}\n\n${current}`;
      for (const opening of CODING_ASSISTANT_OPENINGS) {
        if (current.includes(opening)) {
          rewritten = current.replace(opening, identity);
          break;
        }
      }

      // ADR-0103 Phase 3: apply this turn's projected tool surface before the
      // agent loop starts. Names outside the registered superset are ignored
      // (setActiveToolsByName semantics); the native front door stays active.
      const promptText = typeof event.prompt === "string" ? event.prompt : "";
      // Reset every turn: an absent/invalid suffix must not inherit a prior
      // turn's broader surface. Runtime actions still happen only after load.
      applyActiveTools(surface.defaultActive, "turn-default");
      defaultProjectionApplied = true;
      const suffix = routingSuffix(promptText);
      const match = suffix?.body.match(ACTIVE_TOOLS_SUFFIX_RE);
      if (match) {
        try {
          const requested = JSON.parse(match[1]);
          if (Array.isArray(requested)) {
            applyActiveTools(requested.filter((n) => typeof n === "string"), "turn");
          }
        } catch (err) {
          console.error("[webgis-tools] WEBGIS_ACTIVE_TOOLS marker parse failed:", err);
        }
      }


      return { systemPrompt: rewritten };
    });
  }
}
