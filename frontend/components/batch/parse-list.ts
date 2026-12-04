/**
 * 显式清单解析（批量生产工作台，GOAL-20261130-05 WP4b）。
 *
 * textarea 每行一个 child：`key,param_json,refs_json,labels_json`。后三列是
 * JSON 片段，内部可能含逗号，所以不能用裸 `split(',')` —— 这里做**深度感知
 * 切分**：只在花括号/方括号深度 0 且不在字符串内的逗号处断开。
 *
 * 纯字符串处理：本模块绝不执行任何输入，只 parse + 结构校验，错误带行号
 * 返回给 UI 展示（零写入纪律 —— 真正的参数校验在 plan 端点）。
 */

export interface ParsedChildRow {
  key: string;
  paramValues: Record<string, string | number | boolean>;
  inputBindings: Record<string, string>;
  labels?: Record<string, string>;
}

export interface ListParseError {
  line: number;
  detail: string;
}

export interface ListParseResult {
  rows: ParsedChildRow[];
  errors: ListParseError[];
}

/** 深度感知的顶层逗号切分（JSON 片段内的逗号不断开）。 */
export function splitTopLevelCommas(line: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let quote: string | null = null;
  let start = 0;
  for (let i = 0; i < line.length; i += 1) {
    const c = line[i];
    if (quote !== null) {
      if (c === '\\') i += 1;
      else if (c === quote) quote = null;
      continue;
    }
    if (c === '"' || c === "'") {
      quote = c;
    } else if (c === '{' || c === '[') {
      depth += 1;
    } else if (c === '}' || c === ']') {
      depth = Math.max(0, depth - 1);
    } else if (c === ',' && depth === 0) {
      parts.push(line.slice(start, i));
      start = i + 1;
    }
  }
  parts.push(line.slice(start));
  return parts;
}

function parseJsonObject(raw: string): Record<string, unknown> | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const value: unknown = JSON.parse(trimmed);
    if (value === null || typeof value !== 'object' || Array.isArray(value)) return null;
    return value as Record<string, unknown>;
  } catch {
    return null;
  }
}

/** 参数值只接受 string | number | boolean（API 契约），其余列无效。 */
function isScalarParamValue(v: unknown): v is string | number | boolean {
  return typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean';
}

/**
 * 解析显式清单文本。返回行与逐行错误（两语言 UI 只负责展示 detail 字符串，
 * detail 本身保持英文技术短语，避免在本模块引入 i18n 依赖）。
 */
export function parseChildList(text: string): ListParseResult {
  const rows: ParsedChildRow[] = [];
  const errors: ListParseError[] = [];
  const seen = new Set<string>();

  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const lineNo = i + 1;
    const raw = lines[i].trim();
    if (!raw) continue;

    const parts = splitTopLevelCommas(raw).map((p) => p.trim());
    if (parts.length < 3 || !parts[0]) {
      errors.push({ line: lineNo, detail: 'expected key,param_json,refs_json[,labels_json]' });
      continue;
    }
    const key = parts[0];
    if (seen.has(key)) {
      errors.push({ line: lineNo, detail: `duplicate key "${key}"` });
      continue;
    }

    const params = parseJsonObject(parts[1]);
    if (params === null) {
      errors.push({ line: lineNo, detail: 'param_json must be a JSON object' });
      continue;
    }
    const paramValues: Record<string, string | number | boolean> = {};
    let paramsOk = true;
    for (const [pk, pv] of Object.entries(params)) {
      if (!isScalarParamValue(pv)) {
        paramsOk = false;
        break;
      }
      paramValues[pk] = pv;
    }
    if (!paramsOk) {
      errors.push({ line: lineNo, detail: 'param values must be string/number/boolean' });
      continue;
    }

    const bindings = parseJsonObject(parts[2]);
    if (bindings === null) {
      errors.push({ line: lineNo, detail: 'refs_json must be a JSON object' });
      continue;
    }
    const inputBindings: Record<string, string> = {};
    let bindingsOk = true;
    for (const [bk, bv] of Object.entries(bindings)) {
      if (typeof bv !== 'string') {
        bindingsOk = false;
        break;
      }
      inputBindings[bk] = bv;
    }
    if (!bindingsOk) {
      errors.push({ line: lineNo, detail: 'refs values must be strings' });
      continue;
    }

    let labels: Record<string, string> | undefined;
    if (parts.length >= 4 && parts[3]) {
      const parsedLabels = parseJsonObject(parts[3]);
      if (parsedLabels === null) {
        errors.push({ line: lineNo, detail: 'labels_json must be a JSON object' });
        continue;
      }
      const stringLabels: Record<string, string> = {};
      let labelsOk = true;
      for (const [lk, lv] of Object.entries(parsedLabels)) {
        if (typeof lv !== 'string') {
          labelsOk = false;
          break;
        }
        stringLabels[lk] = lv;
      }
      if (!labelsOk) {
        errors.push({ line: lineNo, detail: 'labels values must be strings' });
        continue;
      }
      labels = stringLabels;
    }

    seen.add(key);
    rows.push({ key, paramValues, inputBindings, labels });
  }

  return { rows, errors };
}
