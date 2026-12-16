/**
 * `freezeFreshRenderFrame` 必须以 map 为接收者调用 maplibre 的方法
 * （视觉闭环 QA r22 Case 5：A4 横向 300 DPI 导出 export_failed）。
 *
 * 既有用例的假地图用箭头函数提供 `once` / `triggerRepaint`，裸调用也能过；
 * 真实 maplibre 的 `Evented.once` 是原型方法，内部读 `this._oneTimeListeners`
 * ——方法被拆下来裸调用时 this 为 undefined，导出整笔失败。
 */
import { describe, it, expect, vi } from 'vitest';
import { freezeFreshRenderFrame } from './exporter';

vi.mock('@/lib/api/config', () => ({ API_BASE: 'http://localhost:8001' }));
vi.mock('@/lib/utils/logger', () => ({
  devOnly: { error: vi.fn(), warn: vi.fn(), info: vi.fn() },
}));

/** 与 maplibre Evented 同形：方法挂在原型上、内部读 this。 */
class EventedLikeMap {
  _oneTimeListeners: Record<string, Array<() => void>> = {};
  repaints = 0;
  constructor(private canvas: HTMLCanvasElement) {}
  getCanvas(): HTMLCanvasElement {
    return this.canvas;
  }
  once(type: string, listener: () => void): void {
    (this._oneTimeListeners[type] ??= []).push(listener);
  }
  triggerRepaint(): void {
    this.repaints += 1;
    const listeners = this._oneTimeListeners.render ?? [];
    delete this._oneTimeListeners.render;
    for (const listener of listeners) listener();
  }
}

describe('freezeFreshRenderFrame', () => {
  it('calls once / triggerRepaint on the map instance (methods that read this)', async () => {
    const canvas = document.createElement('canvas');
    canvas.width = 320;
    canvas.height = 200;
    const map = new EventedLikeMap(canvas);
    const frozen = await freezeFreshRenderFrame(map as unknown as Parameters<
      typeof freezeFreshRenderFrame
    >[0]);
    // 渲染回调确实挂在实例上、且重绘只触发一次
    expect(map.repaints).toBe(1);
    expect(map._oneTimeListeners.render ?? []).toHaveLength(0);
    expect(frozen).toBeInstanceOf(HTMLCanvasElement);
    expect(frozen.width).toBe(320);
    expect(frozen.height).toBe(200);
  });
});
