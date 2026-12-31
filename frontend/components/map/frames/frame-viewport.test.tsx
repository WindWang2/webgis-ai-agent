/**
 * G25 FrameViewport 生命周期测试（P4）：实例登记/释放、capture 有界失败、
 * context loss 代际重建、卸载清理（runtime dispose + 注册释放）。
 */
/* eslint-disable @typescript-eslint/no-require-imports -- vi.mock hoist 纪律 */
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { render, act, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { FrameViewport, type FrameViewportHandle } from './frame-viewport';
import { makeMockMaplibreMap } from '../../../test/__mocks__/maplibre-map';
import { mapInstanceRegistry } from './frame-instance-registry';
import type { CameraSnapshot } from '@/lib/cartography/frame-sync';
import type { MapSpec } from '@/lib/mapspec-compiler/types';

const rmg = vi.hoisted(() => ({
  map: null as ReturnType<typeof makeMockMaplibreMap> | null,
  lostHandlers: new Set<() => void>(),
  mapMounts: 0,
}));

vi.mock('react-map-gl/maplibre', () => {
  const React = require('react');
  const MapMock = React.forwardRef(function MapMock(
    props: Record<string, unknown> & { onLoad?: () => void },
    ref: React.Ref<{ getMap: () => unknown }>,
  ) {
    React.useImperativeHandle(ref, () => ({ getMap: () => rmg.map }), []);
    React.useEffect(() => {
      rmg.mapMounts += 1;
      const t = setTimeout(() => props.onLoad?.(), 0);
      return () => clearTimeout(t);
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);
    return React.createElement('div', { 'data-testid': 'frame-map-mock' });
  });
  return { default: MapMock };
});

const spec: MapSpec = {
  view: { center: [104, 30], zoom: 9 },
  sources: { s0: { type: 'geojson', inlineData: { type: 'FeatureCollection', features: [] } } },
  layers: [],
} as unknown as MapSpec;

const cam: CameraSnapshot = { center: [104, 30.6], zoom: 9, bearing: 0, pitch: 0 };

/** mock map 的 on/off 调用记录里是否注册/解绑过某事件（runtime 生命周期探针：
 *  runtime 构造挂 terrainErrorHandler = on('error')，dispose 对称 off('error')）。 */
function hasMapEventCall(map: unknown, method: 'on' | 'off', event: string): boolean {
  const mock = (map as Record<string, { mock: { calls: Array<[string, unknown]> } }>)[method];
  return mock.mock.calls.some(([ev]) => ev === event);
}

function mount() {
  const handleRef: { current: FrameViewportHandle | null } = { current: null };
  const onMountedFact = vi.fn();
  const utils = render(
    <FrameViewport
       
      ref={(h: FrameViewportHandle | null) => { handleRef.current = h; }}
      frameId="fp-1"
      effectiveSpec={spec}
      onMountedFact={onMountedFact}
      onCameraDraft={vi.fn()}
      mapStyle={{ version: 8, sources: {}, layers: [] }}
      initialCamera={cam}
      desiredSpecRevision={3}
      desiredDataRevision={7}
    />,
  );
  return { handleRef, onMountedFact, ...utils };
}

function mountWith(layered: MapSpec) {
  const handleRef: { current: FrameViewportHandle | null } = { current: null };
  const onMountedFact = vi.fn();
  render(
    <FrameViewport
      ref={(h: FrameViewportHandle | null) => { handleRef.current = h; }}
      frameId="fp-1"
      effectiveSpec={layered}
      onMountedFact={onMountedFact}
      onCameraDraft={vi.fn()}
      mapStyle={{ version: 8, sources: {}, layers: [] }}
      initialCamera={cam}
      desiredSpecRevision={3}
      desiredDataRevision={7}
    />,
  );
  return { handleRef, onMountedFact };
}

beforeEach(() => {
  mapInstanceRegistry.resetForTest();
  const map = makeMockMaplibreMap();
  const origOnce = map.once.bind(map);
  map.once = (((type: string, cb: (...a: unknown[]) => void) => {
    if (type === 'idle') {
      setTimeout(() => cb(), 0);
      return map;
    }
    return origOnce(type as never, cb as never);
  }) as typeof map.once);
  rmg.map = map as never;
});

afterEach(() => {
  document.body.innerHTML = '';
});

describe('FrameViewport 生命周期（P4）', () => {
  it('挂载只建一张地图：key 不含首渲染为 null 的登记代际（g0→g1 翻 key）', async () => {
    rmg.mapMounts = 0;
    const { unmount } = mount();
    await waitFor(() => expect(rmg.mapMounts).toBeGreaterThanOrEqual(1));
    // onLoad → mapReady 重渲染：修复前 key 由 g0 翻到 g1，首张地图被弃后重挂。
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(rmg.mapMounts).toBe(1);
    unmount();
  });

  it('挂载登记预算槽位；卸载释放（A09/A26）', async () => {
    const { unmount } = mount();
    await waitFor(() => expect(mapInstanceRegistry.has('frame:fp-1')).toBe(true));
    expect(mapInstanceRegistry.liveCount()).toBe(1);
    unmount();
    expect(mapInstanceRegistry.has('frame:fp-1')).toBe(false);
    expect(mapInstanceRegistry.liveCount()).toBe(0);
  });

  it('capture：idle 后读取 live canvas dataUrl（成功）', async () => {
    const { handleRef, unmount } = mount();
    await waitFor(() => expect(handleRef.current).toBeTruthy());
    const cap = await handleRef.current!.capture();
    expect(cap).not.toBeNull();
    expect(cap!.dataUrl).toContain('data:image/png');
    expect(cap!.camera.zoom).toBeGreaterThan(0);
    unmount();
  });

  it('capture：map 缺席 → null（不伪造空白成功，P6 契约）', async () => {
    const { handleRef, unmount } = mount();
    await waitFor(() => expect(handleRef.current).toBeTruthy());
    const saved = rmg.map;
    rmg.map = null; // map 未就绪
    const cap = await handleRef.current!.capture();
    expect(cap).toBeNull();
    rmg.map = saved;
    unmount();
  });

  it('#2569（B5）：物化实测——addLayer 失败的层 → materialization_incomplete，不回填 desired', async () => {
    const layeredSpec = {
      ...spec,
      layers: [
        { id: 'layer-good', type: 'circle', source: 's0' },
        { id: 'layer-bad', type: 'circle', source: 's0' },
      ],
    } as unknown as MapSpec;
    // 注入：layer-bad 的 addLayer 抛 style-spec 错误（runtime 捕获 → lastError）。
    const map = rmg.map!;
    const orig = map.addLayer.getMockImplementation();
    map.addLayer.mockImplementation((def: { id?: string }, beforeId?: string | null) => {
      if (def?.id === 'layer-bad') throw new Error('style-spec: invalid layer');
      return orig?.(def as never, beforeId as never);
    });
    const { handleRef, onMountedFact } = mountWith(layeredSpec);
    await waitFor(() => {
      expect(onMountedFact).toHaveBeenCalled();
    });
    const facts = onMountedFact.mock.calls.map((c) => c[0] as { errorCode: string | null; errorMessage?: string; resolvedSpecRevision?: number });
    const last = facts[facts.length - 1];
    expect(last.errorCode).toBe('materialization_incomplete');
    expect(String(last.errorMessage)).toContain('add_layer_failed:layer-bad');
    // resolved 事实上报为 -1（未落定），而非回填 desired。
    expect(last.resolvedSpecRevision).toBe(-1);
    // 物化差集走逐层 getLayer（#462：组件内零 getStyle 深克隆——源码级
    // 不变式由 no-getstyle-in-frame-viewport 测试钉住）。
    expect(map.getLayer.mock.calls.some(([id]) => id === 'layer-bad')).toBe(true);
    void handleRef;
  });

  it('#2569（B5）：MapLibre 静默拒绝的层（addLayer 不 throw、层不入样式）→ 仍 materialization_incomplete', async () => {
    // MapLibre Style.addLayer 对非法层经 style-spec 校验 fire ErrorEvent 后
    // **静默 return**（不 throw）—— runtime 不进 catch、lastError 为空、
    // applied spec 照常推进。实测真值须以真实地图样式（getStyle）为差集
    // 基准，而非 runtime 的 applied 账本；否则这类层被判成已物化（假 live）。
    const layeredSpec = {
      ...spec,
      layers: [
        { id: 'layer-good', type: 'circle', source: 's0' },
        { id: 'layer-bad', type: 'definitely-not-a-type', source: 's0' },
      ],
    } as unknown as MapSpec;
    const map = rmg.map!;
    const orig = map.addLayer.getMockImplementation();
    map.addLayer.mockImplementation((def: { id?: string }, beforeId?: string | null) => {
      if (def?.id === 'layer-bad') return; // 静默拒绝：不 throw、不入样式
      return orig?.(def as never, beforeId as never);
    });
    const { onMountedFact } = mountWith(layeredSpec);
    await waitFor(() => {
      expect(onMountedFact).toHaveBeenCalled();
    });
    await waitFor(() => {
      const facts = onMountedFact.mock.calls.map((c) => c[0] as { errorCode: string | null; errorMessage?: string; resolvedSpecRevision?: number });
      const last = facts[facts.length - 1];
      expect(last.errorCode).toBe('materialization_incomplete');
    });
    const facts = onMountedFact.mock.calls.map((c) => c[0] as { errorCode: string | null; errorMessage?: string; resolvedSpecRevision?: number });
    const last = facts[facts.length - 1];
    expect(String(last.errorMessage)).toContain('missing_layers=layer-bad');
    // 不回填 desired：resolved 保持 -1（未落定），徽标不冒充 live r{desired}。
    expect(last.resolvedSpecRevision).toBe(-1);
    // 好层仍在真实地图上（静默拒绝只影响坏层）——测试侧读样式做核对。
    expect(map.getLayer('layer-good')).not.toBeNull();
    expect(map.getLayer('layer-bad')).toBeNull();
    expect(map.getLayer.mock.calls.some(([id]) => id === 'layer-bad')).toBe(true);
  });

  it('#462：FrameViewport 源码内零 getStyle() 调用（per-reconcile 热路径不深克隆样式）', async () => {
    // 源码级不变式：#462 明确禁止在 per-reconcile 热路径调 map.getStyle()
    // （深克隆整份样式，50-100 表达式子层时毫秒级）。物化差集必须走 O(1)
    // 的 map.getLayer(id)。注释行不计。
    const code = await readFile(path.resolve(import.meta.dirname, 'frame-viewport.tsx'), 'utf8');
    const codeLines = code.split('\n').filter((l) => !l.trim().startsWith('//'));
    expect(codeLines.some((l) => /\.getStyle\s*\(/.test(l))).toBe(false);
    expect(codeLines.some((l) => /map\.getLayer\(/.test(l))).toBe(true);
  });

  it('#2569（B4b）：requestReconcile 重跑 reconcile（已活帧激活点击的收敛通路）', async () => {
    const { handleRef, onMountedFact } = mount();
    await waitFor(() => expect(onMountedFact).toHaveBeenCalled());
    const callsBefore = onMountedFact.mock.calls.length;
    await act(async () => {
      handleRef.current?.requestReconcile();
    });
    await waitFor(() => expect(onMountedFact.mock.calls.length).toBeGreaterThan(callsBefore));
  });

  it('webglcontextlost（canvas 有 addEventListener 时）→ 代际重建 + 事实上报', async () => {
    // canvas-like 带 addEventListener 的假面（模拟真实浏览器）。
    const listeners = new Map<string, Set<(e: unknown) => void>>();
    const canvas = {
      width: 300, height: 200,
      addEventListener: (ev: string, h: (e: unknown) => void) => {
        if (!listeners.has(ev)) listeners.set(ev, new Set());
        listeners.get(ev)!.add(h);
      },
      removeEventListener: (ev: string, h: (e: unknown) => void) => listeners.get(ev)?.delete(h),
      toDataURL: () => 'data:image/png;base64,X',
    };
    const origGetCanvas = rmg.map!.getCanvas;
    (rmg.map as unknown as { getCanvas: () => unknown }).getCanvas = () => canvas;
    const onContextLost = vi.fn();
    const handleRef: { current: FrameViewportHandle | null } = { current: null };
    render(
      <FrameViewport
        ref={(h: FrameViewportHandle | null) => { handleRef.current = h; }}
        frameId="fp-1"
        effectiveSpec={spec}
        onMountedFact={vi.fn()}
        onCameraDraft={vi.fn()}
        mapStyle={{ version: 8, sources: {}, layers: [] }}
        initialCamera={cam}
        desiredSpecRevision={3}
        desiredDataRevision={7}
        onContextLost={onContextLost}
      />,
    );
    await waitFor(() => expect(listeners.get('webglcontextlost')?.size ?? 0).toBeGreaterThan(0));
    act(() => {
      for (const h of listeners.get('webglcontextlost')!) {
        h({ preventDefault: () => {} });
      }
    });
    await waitFor(() => expect(onContextLost).toHaveBeenCalledWith('fp-1', expect.any(Number)));
    (rmg.map as unknown as { getCanvas: () => unknown }).getCanvas = origGetCanvas;
  });

  it('context loss 重建后 runtime 随新 Map 实例重建（旧 runtime dispose，不泄漏）', async () => {
    // canvas-like 带 addEventListener 的假面（模拟真实浏览器）。
    const listeners = new Map<string, Set<(e: unknown) => void>>();
    const canvas = {
      width: 300, height: 200,
      addEventListener: (ev: string, h: (e: unknown) => void) => {
        if (!listeners.has(ev)) listeners.set(ev, new Set());
        listeners.get(ev)!.add(h);
      },
      removeEventListener: (ev: string, h: (e: unknown) => void) => listeners.get(ev)?.delete(h),
      toDataURL: () => 'data:image/png;base64,X',
    };
    const firstMap = rmg.map!;
    (firstMap as unknown as { getCanvas: () => unknown }).getCanvas = () => canvas;
    render(
      <FrameViewport
        ref={() => {}}
        frameId="fp-1"
        effectiveSpec={spec}
        onMountedFact={vi.fn()}
        onCameraDraft={vi.fn()}
        mapStyle={{ version: 8, sources: {}, layers: [] }}
        initialCamera={cam}
        desiredSpecRevision={3}
        desiredDataRevision={7}
        onContextLost={vi.fn()}
      />,
    );
    // 首个 runtime 已绑到 firstMap（构造函数挂 terrainErrorHandler = on('error')）。
    await waitFor(() =>
      expect(hasMapEventCall(firstMap, 'on', 'error')).toBe(true),
    );
    await waitFor(() => expect(listeners.get('webglcontextlost')?.size ?? 0).toBeGreaterThan(0));

    // 重建：Map 按 key 重挂 → 底层 map 实例更换（真实浏览器即新 canvas/map）。
    const secondMap = makeMockMaplibreMap();
    const origOnce = secondMap.once.bind(secondMap);
    secondMap.once = (((type: string, cb: (...a: unknown[]) => void) => {
      if (type === 'idle') {
        setTimeout(() => cb(), 0);
        return secondMap;
      }
      return origOnce(type as never, cb as never);
    }) as typeof secondMap.once);
    rmg.map = secondMap as never;
    act(() => {
      for (const h of listeners.get('webglcontextlost')!) {
        h({ preventDefault: () => {} });
      }
    });

    // 修复前：runtimeRef 非空即复用 —— 旧 runtime 留着不 dispose（无 off('error')），
    // 新 map 上永不挂 runtime（无 on('error')）→ 新视窗不渲染业务图层。
    await waitFor(() =>
      expect(hasMapEventCall(firstMap, 'off', 'error')).toBe(true),
    );
    expect(hasMapEventCall(secondMap, 'on', 'error')).toBe(true);
  });

  it('连续挂载/卸载 30 次无注册残留（A26 有界）', async () => {
    for (let i = 0; i < 30; i++) {
      const { unmount } = mount();
      await waitFor(() => expect(mapInstanceRegistry.liveCount()).toBe(1));
      unmount();
    }
    expect(mapInstanceRegistry.liveCount()).toBe(0);
  });
});

