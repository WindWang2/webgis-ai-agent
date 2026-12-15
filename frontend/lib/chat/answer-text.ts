/**
 * 答复文本的工具调用标记清洗（通用，不针对任何业务场景）。
 *
 * 视觉闭环 QA Case 1/Case 3 实测：模型（OpenAI 兼容通道）把工具调用协议
 * 的闭合标记当作普通文本吐进答复正文 —— 气泡里直接显示
 * `</parameter>\n</function>\n</tool_call_24b82c79>`。这些标记是协议
 * 产物，不是用户可读内容；工具调用本身由结构化事件承载、照常执行，
 * 这里只清洗**展示面**，不影响任何工具链路。
 *
 * 纪律：
 * - 只剥 `tool_call_*` / `parameter` / `function` 三种协议标签（含属性），
 *   其它文本（含普通 HTML 样式写法）原样保留；
 * - 围栏代码块（```…```）内部不清洗 —— 模型展示协议示例代码是合法内容；
 * - 幂等：清洗过的文本再清洗结果不变。
 */

const PROTOCOL_TAG = /<\/?(?:tool_call_[\w-]+|parameter|function)(?:\s[^<>]*|=[^<>]*)?>=?/g;
const FENCED_BLOCK = /(```[\s\S]*?```)/g;

function stripTags(segment: string): string {
  return segment.replace(PROTOCOL_TAG, '');
}

export function sanitizeAnswerText(text: string): string {
  if (!text || !text.includes('<')) return text;
  const cleaned = text
    .split(FENCED_BLOCK)
    .map((part) => (part.startsWith('```') ? part : stripTags(part)))
    .join('');
  // 标记被剥掉后留下的纯空白行不再占版心（仅收敛文首与 3+ 连续换行）。
  return cleaned.replace(/^(?:[ \t]*\n)+/, '').replace(/\n{3,}/g, '\n\n');
}
