import { describe, expect, it } from 'vitest';
import { sanitizeAnswerText } from './answer-text';

describe('sanitizeAnswerText（视觉闭环 QA Case 1/3：协议标记不进气泡）', () => {
  it('剥掉 Case 3 r1 实测的闭合标记串，保留正文', () => {
    const leaked = '</parameter>\n</function>\n</tool_call_24b82c79>已完成。地图现在包含：\n\n- 成都市 **982 个小学 POI** 点数据；';
    expect(sanitizeAnswerText(leaked)).toBe('已完成。地图现在包含：\n\n- 成都市 **982 个小学 POI** 点数据；');
  });

  it('正文中间的标记同样剥掉，两侧文本保留', () => {
    expect(sanitizeAnswerText('前段</function>后段')).toBe('前段后段');
    expect(sanitizeAnswerText('前段<parameter name="bbox">后段')).toBe('前段后段');
    expect(sanitizeAnswerText('前段<function=tools.query>后段')).toBe('前段后段');
    expect(sanitizeAnswerText('<tool_call_abc-123>正文</tool_call_abc-123>')).toBe('正文');
  });

  it('普通文本与 HTML 样式写法不动', () => {
    const text = '含 <div> 与 <span class="x"> 的写法，以及数学 a < b。';
    expect(sanitizeAnswerText(text)).toBe(text);
  });

  it('围栏代码块内的协议示例原样保留', () => {
    const text = '示例：\n```xml\n<function=tools.query>\n<parameter name="a">1</parameter>\n</function>\n```\n完。';
    expect(sanitizeAnswerText(text)).toBe(text);
  });

  it('幂等', () => {
    const leaked = '</parameter>\n</function>\n</tool_call_x>正文';
    const once = sanitizeAnswerText(leaked);
    expect(sanitizeAnswerText(once)).toBe(once);
  });

  it('闭合标记后悬挂的 = 一并剥掉（提供方 </tool_call_id>= 形态）', () => {
    expect(sanitizeAnswerText('</tool_call_24b82c79>=\n已完成。')).toBe('已完成。');
  });

  it('空串与无标记文本零开销直返', () => {
    expect(sanitizeAnswerText('')).toBe('');
    expect(sanitizeAnswerText('没有尖括号的普通答复。')).toBe('没有尖括号的普通答复。');
  });
});
