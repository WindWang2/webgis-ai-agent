/**
 * 按维度同步纯函数测试（GOAL-20261201-06 WP03）。
 *
 * 重点：
 * - 与旧 `resolveSyncPair` 的等价性在取值网格上逐点成立（旧行为零漂移）；
 * - bearing / pitch 可独立关闭与开启；
 * - 幂等收敛：同一补丁应用两次必为 null（无反馈环的构造性断点）。
 */
import { describe, it, expect } from 'vitest';
import { resolveSyncPair, resolveSyncPairByDims, intersectBboxes, type CameraSnapshot } from './comparison-sync';

function cam(center: [number, number], zoom: number, bearing: number, pitch: number): CameraSnapshot {
  return { center, zoom, bearing, pitch };
}

describe('resolveSyncPairByDims · 与旧 resolveSyncPair 等价', () => {
  const sources: CameraSnapshot[] = [
    cam([116.4, 39.9], 10, 0, 0),
    cam([121.47, 31.23], 12, 30, 45),
    cam([116.4, 39.9], 10, -170, 60),
    cam([0, 0], 2, 0, 0),
  ];

  it('pan/zoom 四种组合 × 相机网格：与 resolveSyncPair(s,t,pan,zoom) 逐点相等', () => {
    let checked = 0;
    for (const pan of [true, false]) {
      for (const zoom of [true, false]) {
        for (const s of sources) {
          for (const t of sources) {
            const legacy = resolveSyncPair(s, t, pan, zoom);
            const next = resolveSyncPairByDims(s, t, { pan, zoom, bearing: pan, pitch: pan });
            expect(next).toEqual(legacy);
            checked += 1;
          }
        }
      }
    }
    expect(checked).toBe(64);
  });

  it('bearing 独立关闭：pan 同步 center 但不带 bearing；pitch 仍可独立开启', () => {
    const s = cam([121.47, 31.23], 12, 30, 45);
    const t = cam([116.4, 39.9], 10, 0, 0);
    expect(resolveSyncPairByDims(s, t, { pan: true, zoom: false, bearing: false, pitch: true }))
      .toEqual({ center: [121.47, 31.23], pitch: 45 });
    expect(resolveSyncPairByDims(s, t, { pan: true, zoom: false, bearing: true, pitch: false }))
      .toEqual({ center: [121.47, 31.23], bearing: 30 });
  });

  it('pan 关闭时 center 不随动，但 zoom/bearing/pitch 各自独立', () => {
    const s = cam([121.47, 31.23], 12, 30, 45);
    const t = cam([116.4, 39.9], 10, 0, 0);
    expect(resolveSyncPairByDims(s, t, { pan: false, zoom: true, bearing: true, pitch: true }))
      .toEqual({ zoom: 12, bearing: 30, pitch: 45 });
  });

  it('四维全关 → null', () => {
    expect(resolveSyncPairByDims(sources[1], sources[0], { pan: false, zoom: false, bearing: false, pitch: false }))
      .toBeNull();
  });

  it('幂等收敛：补丁应用到 target 后再次解析为 null（每一维度组合）', () => {
    const s = sources[1];
    for (const mask of [0b0001, 0b0010, 0b0100, 0b1000, 0b1111, 0b1010, 0b0101]) {
      const dims = {
        pan: Boolean(mask & 0b0001), zoom: Boolean(mask & 0b0010),
        bearing: Boolean(mask & 0b0100), pitch: Boolean(mask & 0b1000),
      };
      let target = sources[0];
      const first = resolveSyncPairByDims(s, target, dims);
      if (first) target = { ...target, ...first, center: (first.center ?? target.center) as [number, number] };
      expect(resolveSyncPairByDims(s, target, dims)).toBeNull();
    }
  });

  it('容差：1e-9 量级浮点噪声不产生补丁', () => {
    const s = cam([116.4, 39.9], 10, 0, 0);
    const t = cam([116.4 + 1e-9, 39.9 - 1e-9], 10 + 1e-9, 1e-9, 0);
    expect(resolveSyncPairByDims(s, t, { pan: true, zoom: true, bearing: true, pitch: true })).toBeNull();
  });
});

describe('intersectBboxes', () => {
  it('相交返回真实交集；不相交/非法 → null', () => {
    expect(intersectBboxes([0, 0, 10, 10], [5, 5, 15, 15])).toEqual([5, 5, 10, 10]);
    expect(intersectBboxes([0, 0, 1, 1], [2, 2, 3, 3])).toBeNull();
    expect(intersectBboxes(null, [0, 0, 1, 1])).toBeNull();
    expect(intersectBboxes([0, 0, NaN, 1], [0, 0, 1, 1])).toBeNull();
  });
});
