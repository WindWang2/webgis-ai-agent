/**
 * R6 #2537 follow-up（PR #2554 合入后的独立审查发现）：
 * - F417 follow-up：URL 白名单必须放行**同源** http —— `resolveUri` 把 glTF 外部 buffer /
 *   3D Tiles 相对 URI 解析成绝对地址，本地开发、桌面端（http://127.0.0.1）与内网 http
 *   部署下它们都是 http:，被误拒会让外部 buffer 与瓦片全部 url_rejected；
 * - F419 follow-up：自动聚焦恢复预计算 bbox 的 O(1) 快路径 —— 只有「跨度 > 180° 的非
 *   跨线宽框」才回退到坐标扫描。
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { fetchExternalGltfBuffer, fetchJson, isAllowedUrl, resolveUri } from './map-kit/scene3d/resource';
import { calculateBBox, isPrecomputedBboxSafe } from './map-kit/navigation';

describe('F417 follow-up: 同源 http 放行，跨源 http 照旧拒绝', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('http 页面（jsdom）：同源绝对 http 地址与相对路径等价放行；跨源 http / 其它协议拒绝', () => {
    expect(location.protocol).toBe('http:');
    expect(isAllowedUrl(`${location.origin}/models/city.glb`)).toBe(true);
    expect(isAllowedUrl('/models/city.glb')).toBe(true);
    expect(isAllowedUrl('http://evil.test/model.glb')).toBe(false);
    expect(isAllowedUrl('http://127.0.0.1:1/x.glb')).toBe(false);
    expect(isAllowedUrl('https://assets.test/tileset.json')).toBe(true);
    for (const bad of ['file:///etc/passwd', 'data:text/plain;base64,aGk=', '//evil.test/x.bin', 'blob:http://evil.test/uuid']) {
      expect(isAllowedUrl(bad)).toBe(false);
    }
  });

  it('https 页面：任何 http 绝对地址都是跨源/混合内容 → 拒绝（相对路径仍可）', () => {
    vi.stubGlobal('location', new URL('https://app.example/map/'));
    expect(isAllowedUrl('http://app.example/a.glb')).toBe(false);
    expect(isAllowedUrl('http://127.0.0.1:8000/a.glb')).toBe(false);
    expect(isAllowedUrl('https://cdn.example/a.glb')).toBe(true);
    expect(isAllowedUrl('/api/local.json')).toBe(true);
  });

  it('http 页面下 glTF 外部 buffer / 相对 URI 可取（桌面 real 栈就是 http://127.0.0.1）', async () => {
    const fetchSpy = vi.fn(async (url: string) => new Response(
      String(url).endsWith('.json') ? '{"ok":true}' : new Uint8Array([1, 2, 3]), { status: 200 }));
    vi.stubGlobal('fetch', fetchSpy);
    const model = `${location.origin}/models/city.gltf`;
    expect(resolveUri(model, 'buffers/a.bin')).toBe(`${location.origin}/models/buffers/a.bin`);

    const ab = await fetchExternalGltfBuffer(model, 'buffers/a.bin');
    expect(ab.byteLength).toBe(3);
    expect(fetchSpy.mock.calls[0][0]).toBe(`${location.origin}/models/buffers/a.bin`);

    // 同源绝对地址作为顶层 source.url 同样放行。
    await expect(fetchJson(`${location.origin}/api/tileset.json`)).resolves.toEqual({ ok: true });
    expect(fetchSpy).toHaveBeenCalledTimes(2);

    // 跨源 http（哪怕只是端口不同）仍 typed 拒绝且不发请求。
    await expect(fetchExternalGltfBuffer(model, 'http://evil.test/b.bin')).rejects.toMatchObject({ code: 'url_rejected' });
    await expect(fetchJson('http://127.0.0.1:1/x.json')).rejects.toMatchObject({ code: 'url_rejected' });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });
});

describe('F419 follow-up: 预计算 bbox 的 O(1) 快路径', () => {
  it('窄框与 west > east 的跨线框可直接使用；跨度 > 180° 的非跨线宽框不安全', () => {
    expect(isPrecomputedBboxSafe([100, 30, 110, 40])).toBe(true);
    expect(isPrecomputedBboxSafe([179, -20, -179, 20])).toBe(true);
    expect(isPrecomputedBboxSafe([-179, -20, 179, 20])).toBe(false);
    expect(isPrecomputedBboxSafe([-170, -20, 170, 20])).toBe(false);
    expect(isPrecomputedBboxSafe([100, 30, 300, 40])).toBe(false);
    expect(isPrecomputedBboxSafe(null)).toBe(false);
    expect(isPrecomputedBboxSafe([1, 2, 3])).toBe(false);
    expect(isPrecomputedBboxSafe([Number.NaN, 0, 1, 1])).toBe(false);
  });

  it('calculateBBox 对带安全 bbox 的大图层不做坐标扫描', () => {
    const big = {
      type: 'FeatureCollection',
      bbox: [100, 30, 110, 40],
      // 故意放与 bbox 不符的坐标：快路径必须原样返回声明框，不读坐标。
      features: Array.from({ length: 20_000 }, (_, i) => ({
        type: 'Feature', geometry: { type: 'Point', coordinates: [-50 + (i % 7), 0] }, properties: { i },
      })),
    };
    expect(calculateBBox(big)).toEqual([100, 30, 110, 40]);
  });

  it('带宽的非跨线 bbox 时仍按坐标最小经度弧判定（F419 主用例不被快路径吃掉）', () => {
    const wide = {
      type: 'FeatureCollection',
      bbox: [-179, -20, 179, 20],
      features: [
        { type: 'Feature', geometry: { type: 'Point', coordinates: [179.2, 10] }, properties: {} },
        { type: 'Feature', geometry: { type: 'Point', coordinates: [-179.2, -10] }, properties: {} },
      ],
    };
    const [west, south, east, north] = calculateBBox(wide) as [number, number, number, number];
    expect(west).toBeGreaterThan(east);
    expect(west).toBeCloseTo(179.2, 9);
    expect(east).toBeCloseTo(-179.2, 9);
    expect([south, north]).toEqual([-10, 10]);
  });
});
