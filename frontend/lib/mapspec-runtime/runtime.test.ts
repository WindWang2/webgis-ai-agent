import { describe, it, expect, vi, beforeEach } from "vitest";
import { MapSpecRuntime, MAX_STYLE_RETRY_ATTEMPTS } from "./runtime";
import type { MapSpec } from "@/lib/mapspec-compiler/types";
import { consumeDiffLastFailed, _resetWorkerBridgeForTests } from "@/lib/mapspec-compiler/worker-bridge";
import { getPerfCounters, resetPerfCounters } from "@/lib/utils/perf-counters";
import { getSymbolLawEvidence, resetSymbolLawEvidence } from "@/lib/map-kit/symbol-law";

// ADR-0036: MapSpecRuntime — applies a SpecPatch to a live (here: mocked) map.
// House style: do NOT vi.mock('maplibre-gl'); hand-roll a stub map that records
// the calls the runtime makes, then assert on the call sequence.

function makeMockMap() {
  // Internal mutable style state so getSource/getLayer/getStyle behave like a
  // real map's bookkeeping. The runtime reads these to decide add-vs-update.
  const sources: Record<string, any> = {};
  const layers: any[] = [];
  const listeners = new Map<string, Set<() => void>>();

  const calls = {
    addSource: [] as Array<{ id: string; def: any }>,
    removeSource: [] as string[],
    addLayer: [] as Array<{ def: any }>,
    removeLayer: [] as string[],
    moveLayer: [] as string[],
    setData: [] as Array<{ id: string; data: unknown }>,
  };

  const map: any = {
    isStyleLoaded: () => true,
    getStyle: () => ({ sources, layers }),
    getSource(id: string) { return sources[id]; },
    getLayer(id: string) { return layers.find((l) => l.id === id); },
    addSource(id: string, def: any) {
      sources[id] = { ...def, setData: vi.fn() };
      calls.addSource.push({ id, def });
    },
    removeSource(id: string) {
      delete sources[id];
      calls.removeSource.push(id);
    },
    addLayer(def: any) {
      // MapLibre semantics: adding a duplicate id throws (the runtime's
      // addLayerSafe must be idempotent to survive style-swap races).
      if (layers.some((l) => l.id === def.id)) {
        throw new Error(`Layer with id ${def.id} already exists on this map`);
      }
      layers.push(def);
      calls.addLayer.push({ def });
    },
    removeLayer(id: string) {
      const i = layers.findIndex((l) => l.id === id);
      if (i >= 0) layers.splice(i, 1);
      calls.removeLayer.push(id);
    },
    moveLayer(id: string) {
      calls.moveLayer.push(id);
    },
    on(event: string, handler: () => void) {
      const handlers = listeners.get(event) ?? new Set();
      handlers.add(handler);
      listeners.set(event, handlers);
    },
    off(event: string, handler: () => void) {
      listeners.get(event)?.delete(handler);
    },
    _emit(event: string) {
      for (const handler of Array.from(listeners.get(event) ?? [])) handler();
    },
    // GeoJSON source stub used by renderer.addGeoJsonSource
    _sources: sources,
    _calls: calls,
  };
  return map;
}

function pointSpec(layerId = "L1"): MapSpec {
  return {
    version: "1.0",
    sources: {
      [layerId]: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } },
    },
    layers: [
      { id: `${layerId}__point`, source: layerId, type: "circle", paint: { "circle-radius": 6 } },
    ],
  };
}

describe("MapSpecRuntime (ADR-0036)", () => {
  let map: any;
  beforeEach(() => { map = makeMockMap(); });

  describe("reconcile — first application", () => {
    it("adds every source and layer from the spec", () => {
      const rt = new MapSpecRuntime(map);
      rt.reconcile(pointSpec());

      expect(map._calls.addSource.map((c: { id: string }) => c.id)).toEqual(["L1"]);
      expect(map._calls.addLayer.map((c: any) => c.def.id)).toEqual(["L1__point"]);
      expect(rt.getAppliedSpec()).toEqual(pointSpec());
    });

    it("does not touch the view (Q3: view stays imperative)", () => {
      const rt = new MapSpecRuntime(map);
      const spec = pointSpec();
      spec.view = { center: [10, 20], zoom: 5 };
      // Spy on view methods to assert they are never called.
      map.setCenter = vi.fn();
      map.setZoom = vi.fn();
      map.flyTo = vi.fn();
      map.easeTo = vi.fn();
      rt.reconcile(spec);
      expect(map.setCenter).not.toHaveBeenCalled();
      expect(map.setZoom).not.toHaveBeenCalled();
      expect(map.flyTo).not.toHaveBeenCalled();
      expect(map.easeTo).not.toHaveBeenCalled();
    });
  });

  describe("reconcile — identical spec (no-op fast path)", () => {
    it("makes no add/remove calls on the second reconcile of the same spec", () => {
      const rt = new MapSpecRuntime(map);
      rt.reconcile(pointSpec());
      map._calls.addSource.length = 0;
      map._calls.addLayer.length = 0;
      map._calls.removeLayer.length = 0;

      rt.reconcile(pointSpec());

      expect(map._calls.addSource).toEqual([]);
      expect(map._calls.addLayer).toEqual([]);
      expect(map._calls.removeLayer).toEqual([]);
    });
  });

  describe("reconcile — removing a layer", () => {
    it("removes only the absent layer, leaves others untouched", () => {
      const rt = new MapSpecRuntime(map);
      const twoLayers: MapSpec = {
        version: "1.0",
        sources: {
          A: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } },
          B: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } },
        },
        layers: [
          { id: "A__point", source: "A", type: "circle", paint: { "circle-radius": 6 } },
          { id: "B__point", source: "B", type: "circle", paint: { "circle-radius": 6 } },
        ],
      };
      rt.reconcile(twoLayers);
      map._calls.removeLayer.length = 0;
      map._calls.removeSource.length = 0;

      const minusB: MapSpec = {
        version: "1.0",
        sources: { A: twoLayers.sources.A },
        layers: [twoLayers.layers[0]],
      };
      rt.reconcile(minusB);

      expect(map._calls.removeLayer).toEqual(["B__point"]);
      expect(map._calls.removeSource).toEqual(["B"]);
      // A untouched.
      expect(map.getSource("A")).toBeDefined();
      expect(map.getLayer("A__point")).toBeDefined();
    });
  });

  describe("reconcile — changed paint triggers recompile", () => {
    it("removes then re-adds only the changed layer", () => {
      const rt = new MapSpecRuntime(map);
      rt.reconcile(pointSpec());
      map._calls.addLayer.length = 0;
      map._calls.removeLayer.length = 0;

      const changed: MapSpec = {
        version: "1.0",
        sources: { L1: pointSpec().sources.L1 },
        layers: [
          { id: "L1__point", source: "L1", type: "circle", paint: { "circle-radius": 99 } },
        ],
      };
      rt.reconcile(changed);

      expect(map._calls.removeLayer).toEqual(["L1__point"]);
      expect(map._calls.addLayer.map((c: any) => c.def.id)).toEqual(["L1__point"]);
      expect(map._calls.addLayer[0].def.paint["circle-radius"]).toBe(99);
    });
  });

  describe("reconcile — style-not-loaded retry", () => {
    it("style._loaded 缺席 → 兜底路径记一次可观测告警（私有字段漂移不静默）", () => {
      // #1645（#1597 依赖）：真 MapLibre 恒有 style._loaded —— 缺席即私有
      // 依赖漂移（大版移除/改名），静默回退 isStyleLoaded() 会把 spec 无限
      // 推迟到 style_load_timeout。兜底路径必须可观测（evidence + dev
      // 告警），且每实例只记一次（styleSpecReady 每遍 reconcile 都跑）。
      resetSymbolLawEvidence();
      map.style = {}; // style 在场但无 _loaded（私有字段消失的形状）
      const rt = new MapSpecRuntime(map);
      const ready = rt as unknown as { styleSpecReady: () => boolean };
      expect(ready.styleSpecReady()).toBe(true); // 兜底 isStyleLoaded() = true
      ready.styleSpecReady();
      const ev = getSymbolLawEvidence();
      expect(ev.counts["style-spec-ready-fallback"]).toBe(1);
      expect(
        ev.events.filter((e) => e.kind === "style-spec-ready-fallback"),
      ).toHaveLength(1);
    });

    it("defers application until isStyleLoaded becomes true, then applies once", async () => {
      vi.useFakeTimers();
      let loaded = false;
      map.isStyleLoaded = () => loaded;
      const rt = new MapSpecRuntime(map);
      rt.reconcile(pointSpec());

      // Not applied yet.
      expect(map._calls.addSource).toEqual([]);

      loaded = true;
      await vi.advanceTimersByTimeAsync(150);

      expect(map._calls.addSource.map((c: { id: string }) => c.id)).toEqual(["L1"]);
      vi.useRealTimers();
    });

    it("terminates the async retry loop with explicit evidence", async () => {
      vi.useFakeTimers();
      map.isStyleLoaded = () => false;
      const rt = new MapSpecRuntime(map);
      const pending = rt.reconcileAsync(pointSpec());

      await vi.advanceTimersByTimeAsync((MAX_STYLE_RETRY_ATTEMPTS + 1) * 100);
      await pending;

      expect(rt.getLastError()).toBe("style_load_timeout");
      expect(rt.getAppliedSpec()).toBeNull();
      expect(map._calls.addLayer).toEqual([]);
      vi.useRealTimers();
    });

    it("recovers event-driven when a slow style loads after the retry budget", async () => {
      vi.useFakeTimers();
      let loaded = false;
      map.isStyleLoaded = () => loaded;
      const recovered = vi.fn();
      const rt = new MapSpecRuntime(map, { onStyleRecovery: recovered });
      const pending = rt.reconcileAsync(pointSpec());

      await vi.advanceTimersByTimeAsync((MAX_STYLE_RETRY_ATTEMPTS + 1) * 100);
      await pending;
      expect(rt.getLastError()).toBe("style_load_timeout");

      loaded = true;
      map._emit("styledata");

      expect(rt.getLastError()).toBeNull();
      expect(rt.getAppliedSpec()).toEqual(pointSpec());
      expect(map._calls.addLayer.map((call: any) => call.def.id)).toEqual(["L1__point"]);
      expect(recovered).toHaveBeenCalledTimes(1);
      vi.useRealTimers();
    });
  });

  it("does not claim an applied spec when MapLibre rejects a layer", () => {
    map.addLayer = vi.fn(() => { throw new Error("unsupported expression"); });
    const rt = new MapSpecRuntime(map);

    rt.reconcile(pointSpec());

    expect(rt.getLastError()).toBe("add_layer_failed:L1__point");
    expect(rt.getAppliedSpec()).toBeNull();
  });

  describe("z-order sync", () => {
    it("AC-06 P5: sync runs on add but issues ZERO redundant moveLayer calls", () => {
      const rt = new MapSpecRuntime(map);
      rt.reconcile(pointSpec());
      // 最小移动集：新挂的层本就位于栈顶 —— syncLayerZOrder 路径已运行
      // （#375 的 reorder 用例另行断言真实移动），但不再无条件逐层置顶。
      expect(map._calls.moveLayer.length).toBe(0);
    });

    // ── FIX-3-9 (#375): pure reorder produces an EMPTY layer patch ──────────
    // diffSpecs compares layers by id and never notices a position change, so
    // the old `patch.layers.length > 0` gate skipped the z-order sync and the
    // Layers-tab drag-reorder was a visual no-op. The runtime's order-key
    // tracker must still call syncLayerZOrder (observable as moveLayer calls).

    function twoLayerSpec(): MapSpec {
      return {
        version: "1.0",
        sources: {
          A: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } },
          B: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } },
        },
        layers: [
          { id: "A__point", source: "A", type: "circle", paint: { "circle-radius": 6 } },
          { id: "B__point", source: "B", type: "circle", paint: { "circle-radius": 6 } },
        ],
      };
    }

    it("re-syncs z-order on a pure reorder (empty layer patch, direct path)", () => {
      const rt = new MapSpecRuntime(map);
      rt.reconcile(twoLayerSpec());
      map._calls.addLayer.length = 0;
      map._calls.removeLayer.length = 0;
      map._calls.moveLayer.length = 0;

      // Same layers, swapped positions — the HUD drag-reorder shape.
      const reordered = twoLayerSpec();
      reordered.layers = [reordered.layers[1], reordered.layers[0]];
      rt.reconcile(reordered);

      // The diff is silent about the reorder: no layer add/remove...
      expect(map._calls.addLayer).toEqual([]);
      expect(map._calls.removeLayer).toEqual([]);
      // ...but the z-order sync must still run so the map stacks follow the
      // store (moveLayer is invoked by syncLayerZOrder).
      expect(map._calls.moveLayer.length).toBeGreaterThan(0);
    });

    it("re-syncs z-order on a pure reorder through the debounced path", async () => {
      const rt = new MapSpecRuntime(map);
      const p1 = rt.reconcileAsync(twoLayerSpec());
      rt.flush();
      await p1;
      map._calls.addLayer.length = 0;
      map._calls.removeLayer.length = 0;
      map._calls.moveLayer.length = 0;

      const reordered = twoLayerSpec();
      reordered.layers = [reordered.layers[1], reordered.layers[0]];
      const p2 = rt.reconcileAsync(reordered);
      rt.flush();
      await p2;

      expect(map._calls.addLayer).toEqual([]);
      expect(map._calls.removeLayer).toEqual([]);
      expect(map._calls.moveLayer.length).toBeGreaterThan(0);
      expect(rt.getAppliedSpec()).toEqual(reordered);
    });

    it("does not re-sync z-order when the order is unchanged (no-op perf contract)", () => {
      const rt = new MapSpecRuntime(map);
      rt.reconcile(twoLayerSpec());
      map._calls.moveLayer.length = 0;

      // Structurally-equal-but-distinct spec with the SAME order: no layer
      // changes and no order change → syncLayerZOrder must stay silent
      // (fa108d3 work-count contract: no extra MapLibre work on no-ops).
      rt.reconcile(twoLayerSpec());

      expect(map._calls.moveLayer).toEqual([]);
    });
  });

  describe("dispose", () => {
    it("drops the map ref so subsequent reconcile is a no-op", () => {
      const rt = new MapSpecRuntime(map);
      rt.reconcile(pointSpec());
      rt.dispose();

      const before = map._calls.addLayer.length;
      rt.reconcile(pointSpec());
      expect(map._calls.addLayer.length).toBe(before);
    });

    it("cancels a pending style-not-loaded retry", async () => {
      vi.useFakeTimers();
      let loaded = false;
      map.isStyleLoaded = () => loaded;
      const rt = new MapSpecRuntime(map);
      rt.reconcile(pointSpec());
      rt.dispose();
      loaded = true;
      await vi.advanceTimersByTimeAsync(500);
      expect(map._calls.addSource).toEqual([]);
      vi.useRealTimers();
    });
  });

  describe("getAppliedSpec", () => {
    it("returns null before the first successful reconcile", () => {
      const rt = new MapSpecRuntime(map);
      expect(rt.getAppliedSpec()).toBeNull();
    });
  });

  describe("invalidateStyle", () => {
    it("resets appliedSpec to null so next reconcile re-applies all sources and layers", () => {
      const rt = new MapSpecRuntime(map);
      rt.reconcile(pointSpec());
      expect(rt.getAppliedSpec()).not.toBeNull();
      map._calls.addSource.length = 0;
      map._calls.addLayer.length = 0;

      // Simulate MapLibre clearing existing sources/layers when base style changes
      delete map._sources["L1"];

      rt.invalidateStyle();
      expect(rt.getAppliedSpec()).toBeNull();

      rt.reconcile(pointSpec());
      expect(map._calls.addSource.map((c: { id: string }) => c.id)).toEqual(["L1"]);
      expect(map._calls.addLayer.map((c: any) => c.def.id)).toEqual(["L1__point"]);
    });
  });

  describe("reconcileAsync — worker fallback + debounced apply", () => {
    beforeEach(() => {
      // No Worker in the test env → the bridge falls back to a sync diff.
      vi.stubGlobal("Worker", undefined);
    });
    afterEach(() => {
      vi.unstubAllGlobals();
    });

    it("applies the spec once flushed (fallback diff path)", async () => {
      const rt = new MapSpecRuntime(map);
      const pending = rt.reconcileAsync(pointSpec());
      // appliedSpec must NOT lead the map: it is only updated once the ops
      // have actually executed (z-order op). Before flush it stays null.
      expect(rt.getAppliedSpec()).toBeNull();
      rt.flush();
      await pending;
      expect(rt.getAppliedSpec()).toEqual(pointSpec());
      expect(map._calls.addSource.map((c: { id: string }) => c.id)).toEqual(["L1"]);
      expect(map._calls.addLayer.map((c: any) => c.def.id)).toEqual(["L1__point"]);
    });

    it("is a no-op for an identical spec (nothing applied after flush)", async () => {
      const rt = new MapSpecRuntime(map);
      let p = rt.reconcileAsync(pointSpec());
      rt.flush();
      await p;
      map._calls.addSource.length = 0;
      map._calls.addLayer.length = 0;

      p = rt.reconcileAsync(pointSpec());
      rt.flush();
      await p;

      expect(map._calls.addSource).toEqual([]);
      expect(map._calls.addLayer).toEqual([]);
      expect(map._calls.removeLayer).toEqual([]);
    });

    it("defers until the style is loaded, then applies once", async () => {
      vi.useFakeTimers();
      let loaded = false;
      map.isStyleLoaded = () => loaded;
      const rt = new MapSpecRuntime(map);

      const pending = rt.reconcileAsync(pointSpec());
      expect(map._calls.addSource).toEqual([]);

      loaded = true;
      await vi.advanceTimersByTimeAsync(150);
      rt.flush(); // drive the debouncer so the z-order completion op runs
      await pending;

      expect(map._calls.addSource.map((c: { id: string }) => c.id)).toEqual(["L1"]);
      expect(map._calls.addLayer.map((c: any) => c.def.id)).toEqual(["L1__point"]);
      vi.useRealTimers();
    });

    // ── appliedSpec timing correctness (rapid-edit regression) ─────────────

    it("rapid consecutive reconcileAsync must not drop layer updates", async () => {
      // Bug: appliedSpec used to be updated at ENQUEUE time while ops execute
      // next frame. specA then specB (before the debouncer drains) made the
      // second diff compute against specA (which the map never reflected) and
      // the debouncer coalesced `source:apply:L1` (B replaced A) — the first
      // patch's layer add carried specA's paint while appliedSpec already said
      // specB. The paint update was permanently lost.
      const specA: MapSpec = {
        version: "1.0",
        sources: { L1: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } } },
        layers: [{ id: "L1__point", source: "L1", type: "circle", paint: { "circle-radius": 6 } }],
      };
      const specB: MapSpec = {
        ...specA,
        layers: [{ id: "L1__point", source: "L1", type: "circle", paint: { "circle-radius": 99 } }],
      };

      const rt = new MapSpecRuntime(map);
      const p1 = rt.reconcileAsync(specA);
      const p2 = rt.reconcileAsync(specB);
      // Drive the debouncer until both requests have fully applied.
      rt.flush();
      await p1;
      rt.flush();
      await p2;

      // The MAP's final state (not the call log — recompiles remove+re-add)
      // must reflect specB.
      const applied = map.getLayer("L1__point");
      expect(applied.paint["circle-radius"]).toBe(99); // specB wins
      expect(rt.getAppliedSpec()).toEqual(specB);
    });

    it("rapid add-then-remove of a layer ends with the layer removed", async () => {
      const withLayer: MapSpec = {
        version: "1.0",
        sources: { L1: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } } },
        layers: [{ id: "L1__point", source: "L1", type: "circle", paint: { "circle-radius": 6 } }],
      };
      const withoutLayer: MapSpec = {
        version: "1.0",
        sources: { L1: withLayer.sources.L1 },
        layers: [],
      };

      const rt = new MapSpecRuntime(map);
      const p1 = rt.reconcileAsync(withLayer);
      const p2 = rt.reconcileAsync(withoutLayer);
      rt.flush();
      await p1;
      rt.flush();
      await p2;

      expect(map.getLayer("L1__point")).toBeUndefined();
      expect(rt.getAppliedSpec()).toEqual(withoutLayer);
    });

    it("getAppliedSpec stays null until ops drain (first apply)", async () => {
      const rt = new MapSpecRuntime(map);
      const pending = rt.reconcileAsync(pointSpec());
      // Even though diff+enqueue happened, the map does not reflect the spec yet.
      expect(rt.getAppliedSpec()).toBeNull();
      rt.flush();
      await pending;
      expect(rt.getAppliedSpec()).toEqual(pointSpec());
    });

    it("dispose during a pending apply releases the in-flight promise", async () => {
      const rt = new MapSpecRuntime(map);
      const pending = rt.reconcileAsync(pointSpec());
      rt.dispose(); // queue dropped → the z-order completion op never runs
      await pending; // must resolve, not hang
      expect(rt.getAppliedSpec()).toBeNull();
    });

    it("continues promise chain even if processOne throws an error", async () => {
      const rt = new MapSpecRuntime(map);
      vi.spyOn(rt as any, "processOne").mockRejectedValueOnce(new Error("processOne error"));
      await rt.reconcileAsync(pointSpec("L1"));

      const p2 = rt.reconcileAsync(pointSpec("L2"));
      rt.flush();
      await p2;
      expect(rt.getAppliedSpec()).toEqual(pointSpec("L2"));
    });

    // ── FIX-3-6: a failed worker diff must NOT advance appliedSpec ─────────

    it("does not advance appliedSpec when the worker diff fails (empty patch)", async () => {
      _resetWorkerBridgeForTests(); // drop any stale worker from a prior test
      consumeDiffLastFailed(); // clear any leftover failed-diff flag
      class FailingWorker {
        onerror: ((event: ErrorEvent) => void) | null = null;
        constructor(_url: URL, _opts?: { type?: string }) {}
        postMessage() {
          // Fail like a crashed worker: fire `onerror` and never post a response.
          queueMicrotask(() => this.onerror?.({ type: "error" } as ErrorEvent));
        }
        addEventListener() {}
        removeEventListener() {}
        terminate() {}
      }
      vi.stubGlobal("Worker", FailingWorker as unknown as typeof Worker);

      const rt = new MapSpecRuntime(map);
      await rt.reconcileAsync(pointSpec());

      // The failed diff resolved as the EMPTY patch, which the runtime must
      // NOT treat as "specs equal": advancing appliedSpec would make
      // interactive ids reference layers the map never received.
      expect(rt.getAppliedSpec()).toBeNull();
      expect(map._calls.addSource).toEqual([]);
      expect(map._calls.addLayer).toEqual([]);
      expect(consumeDiffLastFailed()).toBe(false); // flag was consumed
    });

    // ── #459: basemap setStyle during an in-flight debounced patch ─────────

    /** Yield ONLY microtasks: lets reconcileAsync's chained processOne run
     * (diff + enqueue) while the debouncer's rAF/setTimeout op frame stays
     * pending — the exact "ops queued but not yet executed" race window. */
    async function pumpMicrotasks(ticks = 12) {
      for (let i = 0; i < ticks; i++) await Promise.resolve();
    }

    it("a stale completion marker must not resurrect appliedSpec after a mid-flight style wipe", async () => {
      _resetWorkerBridgeForTests(); // drop any worker cached by a prior test
      consumeDiffLastFailed();
      const specA: MapSpec = {
        version: "1.0",
        sources: {
          A: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } },
          B: { type: "geojson", inlineData: { type: "FeatureCollection", features: [] } },
        },
        layers: [
          { id: "A__point", source: "A", type: "circle", paint: { "circle-radius": 6 } },
          { id: "B__point", source: "B", type: "circle", paint: { "circle-radius": 6 } },
        ],
      };
      const rt = new MapSpecRuntime(map);
      const p0 = rt.reconcileAsync(specA);
      rt.flush();
      await p0;
      expect(rt.getAppliedSpec()).toEqual(specA);

      // Partial patch: only A's paint changes — the diff does not touch B, so
      // a wipe between enqueue and execution loses B unless a FULL reapply
      // runs afterwards (the exact #459 partial-layer-loss shape).
      const specB: MapSpec = {
        version: "1.0",
        sources: specA.sources,
        layers: [
          { id: "A__point", source: "A", type: "circle", paint: { "circle-radius": 99 } },
          specA.layers[1],
        ],
      };
      const p1 = rt.reconcileAsync(specB); // ops enqueued, NOT yet executed
      await pumpMicrotasks(); // processOne ran: patch ops sit in the debouncer

      // Basemap setStyle fires mid-patch: MapLibre drops every source+layer
      // without going through the runtime, then the panel invalidates.
      for (const l of map.getStyle().layers.slice()) map.removeLayer(l.id);
      for (const id of Object.keys(map._sources)) map.removeSource(id);
      rt.invalidateStyle();

      rt.flush();
      await p1;

      // The stale patch's z-order completion marker must NOT advance
      // appliedSpec — the map was wiped since enqueue, so whatever subset of
      // the patch ran landed on (or was erased by) the new style.
      expect(rt.getAppliedSpec()).toBeNull();

      // Recovery reconcile (map-panel re-issues it on style change): diffs
      // against null → full re-add of every source+layer.
      const p2 = rt.reconcileAsync(specB);
      rt.flush();
      await p2;
      expect(map.getLayer("A__point")).toBeTruthy();
      expect(map.getLayer("B__point")).toBeTruthy();
      expect(rt.getAppliedSpec()).toEqual(specB);
      expect(rt.getLastError()).toBeNull();
    });

    it("rapid double style switches during in-flight patches still end at the spec (adversarial)", async () => {
      _resetWorkerBridgeForTests(); // drop any worker cached by a prior test
      consumeDiffLastFailed();
      const rt = new MapSpecRuntime(map);
      const spec = pointSpec("L1");
      let p = rt.reconcileAsync(spec);
      rt.flush();
      await p;

      for (let round = 0; round < 2; round++) {
        // Layer-changing patch (id-only recompile) races a style switch.
        const next: MapSpec = {
          version: "1.0",
          sources: spec.sources,
          layers: [
            { id: "L1__point", source: "L1", type: "circle", paint: { "circle-radius": 6 + round } },
          ],
        };
        p = rt.reconcileAsync(next);
        await pumpMicrotasks(); // ops queued, debouncer frame still pending
        for (const l of map.getStyle().layers.slice()) map.removeLayer(l.id);
        for (const id of Object.keys(map._sources)) map.removeSource(id);
        rt.invalidateStyle();
        rt.flush();
        await p;
        expect(rt.getAppliedSpec()).toBeNull(); // never resurrected

        p = rt.reconcileAsync(next); // recovery
        rt.flush();
        await p;
        expect(map.getLayer("L1__point")).toBeTruthy();
        expect(rt.getAppliedSpec()).toEqual(next);
      }
    });

    // ── FIX-3-7: perf counters count real work, not no-op churn ────────────

    it("perf counters stay flat across no-op reconciles (count only real work)", async () => {
      _resetWorkerBridgeForTests(); // drop any stale worker from a prior test
      resetPerfCounters();
      const rt = new MapSpecRuntime(map);

      const p1 = rt.reconcileAsync(pointSpec());
      rt.flush();
      await p1;
      await new Promise((r) => setTimeout(r, 0)); // drain any stray debouncer frame

      const afterFirst = getPerfCounters();
      // First apply = source + layer + z-order ops — real work IS counted.
      expect(afterFirst.executedRenderOps).toBeGreaterThanOrEqual(3);
      expect(afterFirst.debounceFrames).toBeGreaterThanOrEqual(1);

      // N no-op reconciles of the SAME spec must not re-apply anything: each
      // only enqueues the unique z-order completion marker (exactly 1 op).
      const N = 5;
      for (let i = 0; i < N; i++) {
        const p = rt.reconcileAsync(pointSpec());
        rt.flush();
        await p;
      }
      await new Promise((r) => setTimeout(r, 0)); // drain trailing stray frames

      const afterNoops = getPerfCounters();
      const deltaOps = afterNoops.executedRenderOps - afterFirst.executedRenderOps;
      const deltaFrames = afterNoops.debounceFrames - afterFirst.debounceFrames;
      expect(deltaOps).toBe(N); // one marker op per no-op — no re-apply work
      // Frame count stays bounded too (a stray empty rAF frame may add ≤1 per op).
      expect(deltaFrames).toBeLessThanOrEqual(N * 3);
      resetPerfCounters();
    });
  });
});

describe("MapSpecRuntime — Data Plane vector tile source", () => {
  let map: any;
  beforeEach(() => { map = makeMockMap(); });

  function vectorSpec(): MapSpec {
    return {
      version: "1.0",
      sources: {
        V1: {
          type: "vector",
          tiles: ["http://x/tiles/{z}/{x}/{y}.mvt?session_id=s"],
          minzoom: 1,
          maxzoom: 16,
        } as any,
      },
      layers: [
        { id: "V1__point", source: "V1", type: "circle", paint: { "circle-radius": 6 } },
      ],
    };
  }

  it("adds a vector source and tags sublayers with source-layer data", () => {
    const rt = new MapSpecRuntime(map);
    rt.reconcile(vectorSpec());

    const srcCall = map._calls.addSource.find((c: { id: string }) => c.id === "V1");
    expect(srcCall.def.type).toBe("vector");
    expect(srcCall.def.tiles[0]).toContain("{z}/{x}/{y}");
    // MapLibre requires source-layer for vector sources
    const layerCall = map._calls.addLayer.find((c: any) => c.def.id === "V1__point");
    expect(layerCall.def["source-layer"]).toBe("data");
  });

  it("replaces a stale geojson source when the same id upgrades to vector", () => {
    const rt = new MapSpecRuntime(map);
    rt.reconcile(pointSpec("V1")); // geojson source first (empty pre-fetch FC)
    map._calls.addSource.length = 0;

    rt.reconcile(vectorSpec()); // big FC arrived → upgrade to vector tiles

    // addVectorTileSource removed the old geojson source then added vector
    const srcCalls = map._calls.addSource.filter((c: { id: string }) => c.id === "V1");
    expect(srcCalls.length).toBe(1);
    expect(srcCalls[0].def.type).toBe("vector");
  });

  it("replaces a same-type vector generation and rebuilds dependent layers", () => {
    const rt = new MapSpecRuntime(map);
    const initial = vectorSpec();
    rt.reconcile(initial);
    map._calls.addSource.length = 0;
    map._calls.addLayer.length = 0;
    map._calls.removeSource.length = 0;
    map._calls.removeLayer.length = 0;

    const updated = vectorSpec();
    (updated.sources.V1 as any).tiles = ["http://x/new/{z}/{x}/{y}.mvt"];
    rt.reconcile(updated);

    expect(map._calls.removeLayer).toEqual(["V1__point"]);
    expect(map._calls.removeSource).toEqual(["V1"]);
    expect(map._calls.addSource[0].def.tiles).toEqual([
      "http://x/new/{z}/{x}/{y}.mvt",
    ]);
    expect(map._calls.addLayer.map((call: any) => call.def.id)).toEqual(["V1__point"]);
  });

  // GOAL-02（M2）：OGC API - Tiles 受控代理的两种 MapSpec 源形态。
  it("applies a relative ogc-tiles proxy template as a vector source", () => {
    const rt = new MapSpecRuntime(map);
    const spec = vectorSpec();
    (spec.sources.V1 as any).tiles = [
      "/api/v1/data-fabric/catalog/admin:WebMercatorQuad/ogc-tiles/{z}/{x}/{y}?session_id=sess-1234",
    ];
    rt.reconcile(spec);

    const srcCall = map._calls.addSource.find((c: { id: string }) => c.id === "V1");
    expect(srcCall.def.type).toBe("vector");
    expect(srcCall.def.tiles[0]).toContain("/ogc-tiles/{z}/{x}/{y}");
    expect(srcCall.def.tiles[0]).toContain("session_id=sess-1234");
  });

  it("applies a fabric source with a raster tile url via addRasterTileSource", () => {
    const rt = new MapSpecRuntime(map);
    rt.reconcile({
      version: "1.0",
      sources: {
        OGC_R: {
          type: "data_fabric",
          protocol: "ogc_api_tiles",
          catalog_item_id: "admin:WebMercatorQuad",
          url: "/api/v1/data-fabric/catalog/admin:WebMercatorQuad/ogc-tiles/{z}/{x}/{y}?session_id=sess-1234",
        } as any,
      },
      layers: [
        { id: "OGC_R__layer", source: "OGC_R", type: "raster", paint: {} },
      ],
    } as any);

    const srcCall = map._calls.addSource.find((c: { id: string }) => c.id === "OGC_R");
    expect(srcCall.def.type).toBe("raster");
    expect(srcCall.def.tiles[0]).toContain("/ogc-tiles/{z}/{x}/{y}");
    expect(srcCall.def.tileSize).toBe(256);
  });
});

// ─── ref-only 源的静默跳过与数据到达后的补挂载（product 图层契约）───

describe("MapSpecRuntime — pending ref-only sources", () => {
  it("ref-only 源的图层不 addLayer、不置 lastError（静默等待数据）", async () => {
    const map = makeMockMap();
    const rt = new MapSpecRuntime(map);
    const spec: MapSpec = {
      version: "1.0",
      sources: {
        webgis_map_product_layer_source: {
          type: "geojson",
          ref_id: "ref:geojson-poi",
          profile: { featureCount: 3 },
        } as any,
      },
      layers: [
        { id: "product-a-heatmap", source: "webgis_map_product_layer_source", type: "heatmap" },
      ],
    };
    await rt.reconcileAsync(spec);
    expect(map._calls.addLayer).toEqual([]);
    expect(map._calls.addSource.map((c: { id: string }) => c.id)).toEqual([]);
    // 不污染 lastError（#459：lastError 阻断 appliedSpec 前进）
    expect(rt.getLastError()).toBeNull();
    expect(rt.getAppliedSpec()).toEqual(spec);

    // 数据到达（inlineData 注入）→ source:update + layer:recompile 补挂载
    const resolved: MapSpec = {
      ...spec,
      sources: {
        webgis_map_product_layer_source: {
          type: "geojson",
          ref_id: "ref:geojson-poi",
          inlineData: { type: "FeatureCollection", features: [] },
        } as any,
      },
    };
    await rt.reconcileAsync(resolved);
    expect(map._calls.addSource.map((c: { id: string }) => c.id)).toEqual(["webgis_map_product_layer_source"]);
    expect(map._calls.addLayer.map((c: any) => c.def.id)).toEqual(["product-a-heatmap"]);
  });
});

describe("MapSpecRuntime 后至 setStyle 抹除（视觉闭环 QA Case 3，reconcile 哨兵）", () => {
  it("同一 spec 对象但样式被抹除 → 失效基准重挂，不再恒等早退", () => {
    const map = makeMockMap();
    const rt = new MapSpecRuntime(map);
    const spec = pointSpec();
    rt.reconcile(spec);
    expect(map.getLayer("L1__point")).toBeTruthy();
    // 底图 setStyle 后至抹除：样式层全没了，appliedSpec 却仍持有同一对象
    const style = map.getStyle();
    style.layers.splice(0, style.layers.length);
    expect(map.getLayer("L1__point")).toBeUndefined();
    rt.reconcile(spec);
    expect(map.getLayer("L1__point")).toBeTruthy();
    rt.dispose();
  });

  it("样式健在时同对象 reconcile 仍是零操作", () => {
    const map = makeMockMap();
    const rt = new MapSpecRuntime(map);
    rt.reconcile(pointSpec());
    map._calls.addLayer.length = 0;
    rt.reconcile(pointSpec());
    expect(map._calls.addLayer).toEqual([]);
    rt.dispose();
  });

  it("reconcileAsync 同对象被抹除 → 同样重挂", async () => {
    const map = makeMockMap();
    const rt = new MapSpecRuntime(map);
    const spec = pointSpec();
    await rt.reconcileAsync(spec);
    expect(map.getLayer("L1__point")).toBeTruthy();
    const style = map.getStyle();
    style.layers.splice(0, style.layers.length);
    await rt.reconcileAsync(spec);
    expect(map.getLayer("L1__point")).toBeTruthy();
    rt.dispose();
  });
});

describe("MapSpecRuntime idle 后至抹除哨兵（无 React 触发时的自愈）", () => {
  it("抹除后没有任何 reconcile 触发时，idle 兜底重挂", () => {
    const map = makeMockMap();
    const rt = new MapSpecRuntime(map);
    const spec = pointSpec();
    rt.reconcile(spec);
    expect(map.getLayer("L1__point")).toBeTruthy();
    const style = map.getStyle();
    style.layers.splice(0, style.layers.length);
    map._emit("idle");
    expect(map.getLayer("L1__point")).toBeTruthy();
    rt.dispose();
  });

  it("图层健在时 idle 不做任何挂载", () => {
    const map = makeMockMap();
    const rt = new MapSpecRuntime(map);
    rt.reconcile(pointSpec());
    map._calls.addLayer.length = 0;
    map._emit("idle");
    expect(map._calls.addLayer).toEqual([]);
    rt.dispose();
  });

  it("ref-only（数据未到位）的层缺席不算抹除，不自旋重挂", () => {
    const map = makeMockMap();
    const rt = new MapSpecRuntime(map);
    const spec: MapSpec = {
      version: "1.0",
      sources: { S: { type: "geojson", ref_id: "ref:geojson-pending" } as any },
      layers: [{ id: "S__point", source: "S", type: "circle" } as any],
    };
    rt.reconcile(spec); // ref-only 源本就跳过挂载
    map._calls.addLayer.length = 0;
    map._emit("idle");
    map._emit("idle");
    expect(map._calls.addLayer).toEqual([]);
    expect(rt.getAppliedSpec()).toEqual(spec);
    rt.dispose();
  });

  it("dispose 解绑 idle 哨兵", () => {
    const map = makeMockMap();
    const rt = new MapSpecRuntime(map);
    rt.reconcile(pointSpec());
    rt.dispose();
    const style = map.getStyle();
    style.layers.splice(0, style.layers.length);
    expect(() => map._emit("idle")).not.toThrow();
    expect(map.getLayer("L1__point")).toBeUndefined();
  });
});

describe("#qa25 C2 addLayer 逐层失败账本", () => {
  it("addLayer 失败入账（getLayerAddFailures），成功重挂载即除名", async () => {
    const map = makeMockMap();
    const orig = map.addLayer.bind(map);
    map.addLayer = (def: { id?: string }) => {
      if (def?.id === "L1__point") throw new Error("style-spec: invalid circle-radius");
      return orig(def);
    };
    const rt = new MapSpecRuntime(map);
    await rt.reconcileAsync(pointSpec());
    const failures = rt.getLayerAddFailures();
    expect(Object.keys(failures)).toContain("L1__point");
    expect(failures["L1__point"]).toContain("style-spec");
    expect(rt.getLastError()).toBe("add_layer_failed:L1__point");

    // 恢复 addLayer → 重物化成功 → 账本除名 + lastError 清空
    map.addLayer = orig;
    await rt.reconcileAsync(pointSpec());
    expect(rt.getLayerAddFailures()).toEqual({});
    expect(rt.getLastError()).toBeNull();
    rt.dispose();
  });

  it("style wipe（invalidateStyle）作废旧账本", async () => {
    const map = makeMockMap();
    map.addLayer = () => {
      throw new Error("style-spec: boom");
    };
    const rt = new MapSpecRuntime(map);
    await rt.reconcileAsync(pointSpec());
    expect(Object.keys(rt.getLayerAddFailures()).length).toBeGreaterThan(0);
    rt.invalidateStyle();
    expect(rt.getLayerAddFailures()).toEqual({});
    rt.dispose();
  });
});
