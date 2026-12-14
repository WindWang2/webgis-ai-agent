import { describe, expect, it } from 'vitest';
import { rankClickFeatures } from './click-ranking';

const fill = { layer: { type: 'fill' } };
const circle = { layer: { type: 'circle' } };
const line = { layer: { type: 'line' } };
const symbol = { layer: { type: 'symbol' } };

describe('rankClickFeatures（视觉闭环 QA Case 4：点选不被面拦截）', () => {
  it('点优先于面：学校点成为主选中而不是缓冲区', () => {
    const school = { ...circle, name: 'school' };
    const buffer = { ...fill, name: 'buffer' };
    const ranked = rankClickFeatures([buffer, school]);
    expect(ranked[0]).toBe(school);
    expect(ranked[1]).toBe(buffer);
  });

  it('点 > 线 > 面', () => {
    const ranked = rankClickFeatures([fill, line, circle]);
    expect(ranked.map((f) => f.layer.type)).toEqual(['circle', 'line', 'fill']);
  });

  it('同优先级保持原返回序（稳定）', () => {
    const a = { ...fill, id: 'a' };
    const b = { ...fill, id: 'b' };
    const c = { ...circle, id: 'c' };
    const d = { ...circle, id: 'd' };
    const ranked = rankClickFeatures([a, c, b, d]);
    expect(ranked.map((f) => f.id)).toEqual(['c', 'd', 'a', 'b']);
  });

  it('symbol 与 circle 同 rank（文字标注也算点目标）', () => {
    const ranked = rankClickFeatures([fill, symbol, circle]);
    expect(ranked.map((f) => f.layer.type)).toEqual(['symbol', 'circle', 'fill']);
  });

  it('未知类型排最后且不抛异常', () => {
    const unknown = { layer: { type: 'background' } };
    const noLayer = {};
    const ranked = rankClickFeatures([unknown, circle, noLayer]);
    expect(ranked[0]).toBe(circle);
    expect(ranked.length).toBe(3);
  });

  it('输入数组不被修改', () => {
    const input = [fill, circle];
    rankClickFeatures(input);
    expect(input[0]).toBe(fill);
  });
});
