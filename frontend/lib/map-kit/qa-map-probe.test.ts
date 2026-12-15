import { describe, it, expect } from "vitest";
import {
  installQaMapProbe,
  projectToPage,
  snapshotMap,
  summarizePaintValue,
  type QaProbeMap,
} from "./qa-map-probe";
import type { Layer } from "@/lib/types/layer";

// 只读地图探针：经纬度→页面像素的偏移叠加、快照有界性、以及"无 setter"契约
// （探针只能观测，测试必须走真实 UI）。

function fakeMap(overrides: Partial<QaProbeMap> = {}): QaProbeMap {
  return {
    project: ([lng, lat]) => ({ x: lng * 10, y: lat * 10 }),
    getCenter: () => ({ lng: 104.06, lat: 30.67 }),
    getZoom: () => 8.5,
    getBearing: () => 0,
    getPitch: () => 0,
    loaded: () => true,
    isStyleLoaded: () => true,
    getStyle: () => ({
      layers: [
        {
          id: "poi__point",
          type: "circle",
          source: "poi-source",
          minzoom: 24,
          paint: { "circle-radius": 5, "circle-color": ["get", "color"] },
        },
        { id: "poi__fill", type: "fill", layout: { visibility: "none" } },
      ],
      sources: { "poi-source": { type: "geojson" } },
    }),
    getCanvas: () => ({
      getBoundingClientRect: () =>
        ({ left: 390, top: 42, width: 1050, height: 834 }) as DOMRect,
    }),
    ...overrides,
  };
}

function hudLayer(id: string, extra: Partial<Layer> = {}): Layer {
  return {
    id,
    name: id,
    type: "heatmap",
    visible: true,
    opacity: 1,
    data: { type: "FeatureCollection", features: [] },
    ...extra,
  } as Layer;
}

describe("projectToPage — 容器偏移叠加 + 非有限值拒绝", () => {
  it("adds the canvas page offset to the container-local projection", () => {
    // 104.06×10 + 390 = 1430.6 ; 30.67×10 + 42 = 348.7
    expect(projectToPage(fakeMap(), 104.06, 30.67)).toEqual({ ok: true, x: 1430.6, y: 348.7 });
  });

  it("falls back to a zero offset when the canvas has no rect", () => {
    expect(projectToPage(fakeMap({ getCanvas: () => undefined }), 1, 2)).toEqual({ ok: true, x: 10, y: 20 });
  });

  it("rejects non-finite input and non-finite projections instead of clicking blindly", () => {
    expect(projectToPage(fakeMap(), Number.NaN, 30)).toEqual({ ok: false, reason: "non_finite_lng_lat" });
    expect(
      projectToPage(fakeMap({ project: () => ({ x: Number.POSITIVE_INFINITY, y: 0 }) }), 1, 1),
    ).toEqual({ ok: false, reason: "non_finite_projection" });
  });
});

describe("snapshotMap — 有界且可序列化", () => {
  it("reports camera, render order, visibility and summarized paint", () => {
    const snap = snapshotMap(fakeMap(), [hudLayer("heat", { _refId: "ref:geojson-1", _displayTurn: 2 })]);
    expect(snap.camera).toEqual({ center: [104.06, 30.67], zoom: 8.5, bearing: 0, pitch: 0 });
    expect(snap.canvas).toEqual({ x: 390, y: 42, width: 1050, height: 834 });
    expect(snap.layers.map((l) => l.id)).toEqual(["poi__point", "poi__fill"]);
    expect(snap.layers[1].visibility).toBe("none");
    // zoom 门原样透出；无门的层不携带该键（恒空门 minzoom=24 是"画了但永不显示"的证据）。
    expect(snap.layers[0]).toMatchObject({ minzoom: 24 });
    expect(snap.layers[0].maxzoom).toBeUndefined();
    expect("minzoom" in snap.layers[1]).toBe(false);
    expect(snap.layers[0].paint).toEqual({ "circle-radius": 5, "circle-color": '["get","color"]' });
    expect(snap.sources).toEqual({ "poi-source": "geojson" });
    expect(snap.hud).toEqual([
      { id: "heat", name: "heat", type: "heatmap", visible: true, opacity: 1, refId: "ref:geojson-1", specLayerId: null, displayTurn: 2 },
    ]);
  });

  it("bounds style layers and hud layers", () => {
    const many = Array.from({ length: 450 }, (_, i) => ({ id: `l${i}`, type: "line" }));
    const map = fakeMap({ getStyle: () => ({ layers: many, sources: {} }) });
    const snap = snapshotMap(map, Array.from({ length: 130 }, (_, i) => hudLayer(`h${i}`)));
    expect(snap.styleLayerCount).toBe(450);
    expect(snap.layers).toHaveLength(400);
    expect(snap.hudLayerCount).toBe(130);
    expect(snap.hud).toHaveLength(100);
  });
});

describe("summarizePaintValue — 字面量原样，表达式截断", () => {
  it("keeps primitives and null, truncates long expressions", () => {
    expect(summarizePaintValue(0.9)).toBe(0.9);
    expect(summarizePaintValue("#341058")).toBe("#341058");
    expect(summarizePaintValue(null)).toBeNull();
    expect(summarizePaintValue(undefined)).toBeNull();
    const long = ["interpolate", ["linear"], ["heatmap-density"], ...Array.from({ length: 60 }, (_, i) => i)];
    const out = summarizePaintValue(long) as string;
    expect(out.length).toBeLessThanOrEqual(201);
    expect(out.endsWith("…")).toBe(true);
  });

  it("never throws on unserializable values", () => {
    const cyclic: Record<string, unknown> = {};
    cyclic.self = cyclic;
    expect(summarizePaintValue(cyclic)).toBe("[unserializable]");
  });
});

describe("installQaMapProbe — 只读契约", () => {
  it("exposes exactly project + snapshot + specDebug, frozen, and uninstalls cleanly", () => {
    const uninstall = installQaMapProbe(fakeMap(), () => [hudLayer("heat")]);
    const w = window as unknown as Record<string, unknown>;
    const probe = w.__webgisQa as Record<string, unknown>;
    expect(Object.keys(probe).sort()).toEqual(["project", "snapshot", "specDebug", "sourceDebug"].sort());
    expect(Object.isFrozen(probe)).toBe(true);
    expect(probe.project).toBeTypeOf("function");
    expect((probe.snapshot as () => { hudLayerCount: number })().hudLayerCount).toBe(1);
    // specDebug 只读：committed/pending/挂载行载荷可用性，不含 setter。
    const debug = (probe.specDebug as () => { committedLayerCount: number; hud: unknown[] })();
    expect(debug.committedLayerCount).toBe(0);
    expect(debug.hud.length).toBe(1);
    uninstall();
    expect(w.__webgisQa).toBeUndefined();
  });
});
