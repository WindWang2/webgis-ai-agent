// D1（qa-openapi-b2 整饰发现）：非 symbol 层携带 symbol 专属 layout 键
// （text-field/text-size/icon-image/…）时，live runtime 原样直传 MapLibre —
// addLayer 校验拒收 → 整层静默不渲染（open8 四类事件点层全灭实锤）。
// 契约：非法键按层型剥除 + fail-loud 符号律留痕；symbol 层不受损。
import { describe, it, expect, beforeEach } from "vitest";
import type { Map as MaplibreMap } from "maplibre-gl";
import { MapSpecRuntime } from "./runtime";
import type { MapSpec } from "@/lib/mapspec-compiler/types";
import { getSymbolLawEvidence, resetSymbolLawEvidence } from "@/lib/map-kit/symbol-law";

interface MockSource {
  [key: string]: unknown;
  setData?: () => void;
}

interface MockLayer {
  id: string;
  type?: string;
  layout?: Record<string, unknown>;
  [key: string]: unknown;
}

function makeMockMap() {
  const sources: Record<string, MockSource> = {};
  const layers: MockLayer[] = [];
  const listeners = new Map<string, Set<() => void>>();
  const calls = { addLayer: [] as Array<{ def: MockLayer }> };
  const map = {
    isStyleLoaded: () => true,
    getStyle: () => ({ sources, layers }),
    getSource(id: string) { return sources[id]; },
    getLayer(id: string) { return layers.find((layer) => layer.id === id); },
    addSource(id: string, def: Record<string, unknown>) { sources[id] = { ...def, setData: () => {} }; },
    removeSource(id: string) { delete sources[id]; },
    addLayer(def: MockLayer) {
      if (layers.some((layer) => layer.id === def.id)) throw new Error("dup");
      layers.push(def);
      calls.addLayer.push({ def });
    },
    removeLayer(id: string) {
      const i = layers.findIndex((layer) => layer.id === id);
      if (i >= 0) layers.splice(i, 1);
    },
    moveLayer: () => {},
    on(event: string, handler: () => void) {
      const handlers = listeners.get(event) ?? new Set();
      handlers.add(handler);
      listeners.set(event, handlers);
    },
    off(event: string, handler: () => void) { listeners.get(event)?.delete(handler); },
    _emit(event: string) { for (const h of Array.from(listeners.get(event) ?? [])) h(); },
    _calls: calls,
  };
  return map;
}

function specWithLayout(type: string, layout: Record<string, unknown>): MapSpec {
  return {
    version: "1.0",
    sources: { s: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } } },
    layers: [{ id: "probe", source: "s", type, paint: { color: "#e8590c" }, layout } as never],
  };
}

describe("D1 layout 层型安全（qa-openapi-b2）", () => {
  let map: ReturnType<typeof makeMockMap>;
  beforeEach(() => {
    map = makeMockMap();
    resetSymbolLawEvidence();
  });

  it("circle 层携带 text-field 等 symbol 专属键时被剥除且留痕", () => {
    const rt = new MapSpecRuntime(map as unknown as MaplibreMap);
    rt.reconcile(specWithLayout("circle", {
      "text-field": ["get", "symbol"], "text-size": 14, "text-allow-overlap": true, visibility: "visible",
    }));
    const def = map._calls.addLayer.find((c) => c.def.id === "probe")?.def;
    expect(def).toBeTruthy();
    expect(def?.type).toBe("circle");
    expect(def?.layout?.["text-field"]).toBeUndefined();
    expect(def?.layout?.["text-size"]).toBeUndefined();
    expect(def?.layout?.["text-allow-overlap"]).toBeUndefined();
    expect(def?.layout?.visibility).toBe("visible");
    const evidence = getSymbolLawEvidence().events.filter((e) => String(e.kind).includes("layout-key-type-invalid"));
    expect(evidence.length).toBeGreaterThan(0);
  });

  it("line/fill 层同款剥除", () => {
    const rt = new MapSpecRuntime(map as unknown as MaplibreMap);
    rt.reconcile(specWithLayout("line", { "text-field": ["get", "name"], visibility: "visible" }));
    const def = map._calls.addLayer.find((c) => c.def.id === "probe")?.def;
    expect(def?.layout?.["text-field"]).toBeUndefined();
  });

  it("symbol 层的 text-*/icon-* 键完整保留（不误伤）", () => {
    const rt = new MapSpecRuntime(map as unknown as MaplibreMap);
    rt.reconcile(specWithLayout("symbol", {
      "text-field": ["get", "name"], "text-size": 12, "icon-image": "marker", visibility: "visible",
    }));
    const def = map._calls.addLayer.find((c) => c.def.id === "probe")?.def;
    expect(def?.layout?.["text-field"]).toEqual(["get", "name"]);
    expect(def?.layout?.["text-size"]).toBe(12);
    expect(def?.layout?.["icon-image"]).toBe("marker");
  });

  it("circle 层的合法键（circle-sort-key/visibility）保留", () => {
    const rt = new MapSpecRuntime(map as unknown as MaplibreMap);
    rt.reconcile(specWithLayout("circle", { "circle-sort-key": 3, visibility: "visible" }));
    const def = map._calls.addLayer.find((c) => c.def.id === "probe")?.def;
    expect(def?.layout?.["circle-sort-key"]).toBe(3);
  });
});
