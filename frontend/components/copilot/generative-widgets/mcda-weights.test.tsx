import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, beforeEach } from 'vitest';
import { recomputeComposite, extractTopCandidates } from './mcda-weights';

const FACTORS = [
  { name: 'rail', label: '轨交', weight: 1, effect: 'attract' },
  { name: 'road', label: '干道', weight: 1, effect: 'attract' },
  { name: 'charger', label: '避让充电站', weight: 1, effect: 'repel' },
];

describe('recomputeComposite — 与后端 suitability_overlay 同公式（qa-classic-gis Open-15）', () => {
  it('均衡权重：子分均值 ×100', () => {
    const props = { sub_rail: 0.9, sub_road: 0.6, sub_charger: 0.3 };
    expect(recomputeComposite(props, FACTORS, { rail: 1, road: 1, charger: 1 })).toBeCloseTo(60, 1);
  });

  it('单因子独大：composite 趋近该因子子分 ×100', () => {
    const props = { sub_rail: 0.8, sub_road: 0.2, sub_charger: 0.2 };
    const out = recomputeComposite(props, FACTORS, { rail: 10, road: 0.1, charger: 0.1 });
    expect(out).not.toBeNull();
    expect(out!).toBeGreaterThan(70);
  });

  it('排除格恒 null（禁建诚实，不随权重复活）', () => {
    const props = { excluded: true, sub_rail: 1, sub_road: 1, sub_charger: 1 };
    expect(recomputeComposite(props, FACTORS, { rail: 5, road: 5, charger: 5 })).toBeNull();
  });

  it('全零权重 → 0 分而非 NaN', () => {
    const props = { sub_rail: 0.5, sub_road: 0.5, sub_charger: 0.5 };
    const out = recomputeComposite(props, FACTORS, { rail: 0, road: 0, charger: 0 });
    expect(out).toBe(0);
  });
});

describe('extractTopCandidates — 客户端重算 Top-N（最小间距压制）', () => {
  const mkCell = (id: number, lon: number, lat: number, subs: Record<string, number>, excluded = false) => ({
    type: 'Feature',
    geometry: { type: 'Polygon', coordinates: [[[lon, lat], [lon + 0.001, lat], [lon + 0.001, lat + 0.001], [lon, lat + 0.001], [lon, lat]]] },
    properties: { cell_id: id, excluded, ...subs },
  });

  it('降序前 N + 排除格跳过', () => {
    const feats = [
      mkCell(0, -122.42, 37.77, { sub_rail: 0.9, sub_road: 0.9, sub_charger: 0.9 }),
      mkCell(1, -122.40, 37.78, { sub_rail: 0.5, sub_road: 0.5, sub_charger: 0.5 }),
      mkCell(2, -122.38, 37.76, { sub_rail: 0.8, sub_road: 0.8, sub_charger: 0.8 }, true),
    ];
    const top = extractTopCandidates(feats as never, FACTORS, { rail: 1, road: 1, charger: 1 }, 2, 0);
    expect(top.length).toBe(2);
    expect(top[0].cell_id).toBe(0);
    expect(top[1].cell_id).toBe(1);
    expect(top.every((c) => !c.excluded)).toBe(true);
  });

  it('权重变化改变排名（repel 独大时远格胜出）', () => {
    // cell 0 近轨近充电站；cell 1 远轨远充电站
    const feats = [
      mkCell(0, -122.42, 37.77, { sub_rail: 0.95, sub_road: 0.9, sub_charger: 0.1 }),
      mkCell(1, -122.38, 37.78, { sub_rail: 0.3, sub_road: 0.3, sub_charger: 0.95 }),
    ];
    const balanced = extractTopCandidates(feats as never, FACTORS, { rail: 1, road: 1, charger: 1 }, 1, 0);
    expect(balanced[0].cell_id).toBe(0); // 均衡下近轨格胜
    const repelHeavy = extractTopCandidates(feats as never, FACTORS, { rail: 0.1, road: 0.1, charger: 10 }, 1, 0);
    expect(repelHeavy[0].cell_id).toBe(1); // 避让独大下远格胜
  });

  it('最小间距压制：连片高分格不垄断名次', () => {
    const feats = [
      mkCell(0, -122.4200, 37.7700, { sub_rail: 0.95, sub_road: 0.95, sub_charger: 0.95 }),
      mkCell(1, -122.4205, 37.7705, { sub_rail: 0.94, sub_road: 0.94, sub_charger: 0.94 }), // 紧邻 cell0
      mkCell(2, -122.3800, 37.7800, { sub_rail: 0.80, sub_road: 0.80, sub_charger: 0.80 }), // 远距
    ];
    const top = extractTopCandidates(feats as never, FACTORS, { rail: 1, road: 1, charger: 1 }, 2, 0.005);
    expect(top.map((c) => c.cell_id)).toEqual([0, 2]); // cell1 被压制
  });
});
