/**
 * Usage recorder for the WebGIS Pi extension (ADR-0326, goal P5 WP3).
 *
 * 上游 v1.8.0（49e0b0065，#12654）新增 `pi.appendUsage(record)`：
 * 「Record model usage that the session's own messages do not carry, such as
 * a subagent's run in its own session.」（extensions/types.ts）。约定时机 =
 * 一次**不经 agent loop 的模型调用**完成后记一次。主对话 provider 用量
 * vendor 已按 assistant message 记账 —— 在这里镜像必然双计，禁止。
 *
 * 本模块是「记录点就绪」的记账管道：webgis-tools 当前没有带外模型调用，
 * 未来任何扩展侧直连 LLM/子会话调用完成后调用 recordUsage() 即可入账；
 * 宿主侧经 entry_appended（entry.type === "usage"）事件消费
 * （app/services/chat/pi_usage_ledger.py + continuation checkpoint）。
 *
 * 防御面（vendor appendUsage 无校验、无幂等、无去重 —— session-manager.ts
 * 每调用一条目；畸形 usage 会在 usage-totals 聚合处炸出）：
 *   - 能力探测：typeof pi.appendUsage !== "function"（v1.7.0 上是普通
 *     undefined 属性访问，不抛错）→ 记一次 unavailable 诊断行，调用走 no-op；
 *   - 形状校验：Usage 必须完整（input/output/cacheRead/cacheWrite/totalTokens
 *     与 cost{input,output,cacheRead,cacheWrite,total} 全为有限非负数）——
 *     缺 cost.total 会污染会话成本聚合，宁可拒记也不写坏账；
 *   - try/catch：vendor 对 notInitialized / stale ctx 会抛（loader.ts），捕获后降级；
 *   - usageKey 幂等：同一 key 只记一次（重放安全）。
 */

const SEEN_KEY_CAP = 128;
const SEEN_MAX = 512;
const WORD_CAP = 64;
const NOTE_CAP = 120;

/** @type {Map<string, string>} usageKey → 首次记账状态 */
const seenKeys = new Map();

let availabilityLogged = false;

function boundedWord(value, cap = WORD_CAP) {
  if (typeof value !== "string") return "";
  // 去控制字符（诊断行只走单行 stderr，换行会伪造多行日志）
  const clean = value.replace(/[\x00-\x1f\x7f]/g, " ").trim();
  return clean.slice(0, cap);
}

function finiteNonNegative(value) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

/** vendor Usage 聚合的最小完整形状（缺 cost.total 会炸 usage-totals）。 */
export function isValidUsageShape(usage) {
  if (!usage || typeof usage !== "object") return false;
  for (const field of ["input", "output", "cacheRead", "cacheWrite", "totalTokens"]) {
    if (!finiteNonNegative(usage[field])) return false;
  }
  const cost = usage.cost;
  if (!cost || typeof cost !== "object") return false;
  for (const field of ["input", "output", "cacheRead", "cacheWrite", "total"]) {
    if (!finiteNonNegative(cost[field])) return false;
  }
  return true;
}

/**
 * 探测并声明 appendUsage 可用性（load/session_start 时机调用一次；
 * 旧 vendor 上只打一行有界 stderr 诊断，宿主可结构化识别）。
 * @param {import("@earendil-works/pi-coding-agent").ExtensionAPI} pi
 */
export function setupUsageRecorder(pi) {
  const available = typeof pi?.appendUsage === "function";
  if (!available && !availabilityLogged) {
    availabilityLogged = true;
    console.error(
      "[webgis-tools][usage-recorder] usage_recorder_unavailable: pi.appendUsage missing (vendor pi < 1.8.0); out-of-band usage will not be recorded",
    );
  }
  return { available };
}

/**
 * 在用量记录点（一次带外模型调用完成后）记录用量。永不抛错。
 *
 * @param {import("@earendil-works/pi-coding-agent").ExtensionAPI} pi
 * @param {{
 *   usageKey: string,          // 幂等键（调用方构造，如 `${sessionId}:${callSeq}`）
 *   kind: string,              // 用量分类词（vendor UsageEntry.kind，自由词）
 *   provider: string,
 *   model: string,
 *   usage: object,             // 完整 vendor Usage（见 isValidUsageShape）
 *   note?: string,
 * }} record
 * @returns {"usage_recorded"|"usage_unknown"|"usage_recorder_unavailable"}
 */
export function recordUsage(pi, record) {
  const usageKey = boundedWord(record?.usageKey, SEEN_KEY_CAP);
  if (usageKey && seenKeys.has(usageKey)) {
    return seenKeys.get(usageKey) ?? "usage_recorded"; // 幂等重放：不重复入账
  }

  let status;
  if (typeof pi?.appendUsage !== "function") {
    if (!availabilityLogged) {
      availabilityLogged = true;
      console.error(
        "[webgis-tools][usage-recorder] usage_recorder_unavailable: pi.appendUsage missing (vendor pi < 1.8.0); out-of-band usage will not be recorded",
      );
    }
    status = "usage_recorder_unavailable";
  } else if (!isValidUsageShape(record?.usage)) {
    // 形状不完整：拒记（vendor 无校验，坏账会在聚合处炸或污染成本），
    // 但保持「事实诚实」——绝不补 0 冒充已记账。
    console.error(
      "[webgis-tools][usage-recorder] usage_unknown: incomplete usage shape refused (usageKey=" +
        (usageKey || "-") +
        ")",
    );
    status = "usage_unknown";
  } else {
    try {
      pi.appendUsage({
        kind: boundedWord(record.kind) || "webgis_extension",
        provider: boundedWord(record.provider),
        model: boundedWord(record.model),
        usage: record.usage,
        ...(record.note ? { note: boundedWord(record.note, NOTE_CAP) } : {}),
      });
      status = "usage_recorded";
    } catch (err) {
      // vendor notInitialized / stale ctx 断言（loader.ts:166-206）——降级不抛。
      // 有意取舍：vendor 瞬态拒绝同样按 usageKey 记忆为终态 —— 防重放双计
      // 优先于同 key 重试（重试应换新 usageKey 重新入账）。
      console.error(
        "[webgis-tools][usage-recorder] usage_recorder_unavailable: appendUsage rejected: " +
          boundedWord(String(err?.message ?? err), 100),
      );
      status = "usage_recorder_unavailable";
    }
  }

  if (usageKey) {
    seenKeys.set(usageKey, status);
    if (seenKeys.size > SEEN_MAX) {
      const oldest = seenKeys.keys().next().value;
      if (oldest !== undefined) seenKeys.delete(oldest);
    }
  }
  return status;
}

/** 测试钩子：清空幂等键（仅测试使用）。 */
export function _resetUsageRecorderForTest() {
  seenKeys.clear();
  availabilityLogged = false;
}
