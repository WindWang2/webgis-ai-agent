import { describe, it, expect } from "vitest";
import { hudStateToMapSpec, _resetSceneEvidenceForTests, sceneEvidenceSnapshot, nativeHeatIntensityExpression, HEAT_LONE_POINT_DENSITY } from "./adapter";
import { getSymbolLawEvidence, resetSymbolLawEvidence } from "@/lib/map-kit/symbol-law";
import { toMapLibrePaint } from "./paint-bridge";
import type { Layer } from "@/lib/types/layer";
import type { GeoJSONFeatureCollection, HeatmapRasterSource } from "@/lib/types";

// ADR-0036: hudStateToMapSpec is the pure adapter that flattens the HUD store's
// Layer[] (with conditional multi-sublayer fan-out driven by geometry
// introspection) into a flat MapSpec. It must produce byte-identical MapLibre
// paint/filter/expressions to the inline code it replaces in map-panel.tsx —
// these tests pin that contract.

const SUBLAYER_SEP = "__"; // see adapter.ts

function pointFeature(props: Record<string, unknown> = {}): any {
  return { type: "Feature", properties: props, geometry: { type: "Point", coordinates: [0, 0] } };
}
function lineFeature(props: Record<string, unknown> = {}): any {
  return { type: "Feature", properties: props, geometry: { type: "LineString", coordinates: [[0, 0], [1, 1]] } };
}
function polygonFeature(props: Record<string, unknown> = {}): any {
  return { type: "Feature", properties: props, geometry: { type: "Polygon", coordinates: [[[0, 0], [1, 0], [1, 1], [0, 0]]] } };
}

function fc(...features: any[]): GeoJSONFeatureCollection {
  return { type: "FeatureCollection", features } as any;
}

function baseLayer(overrides: Partial<Layer> = {}): Layer {
  return {
    id: "L1",
    name: "Layer 1",
    type: "vector",
    visible: true,
    opacity: 1,
    source: fc(pointFeature()),
    style: { color: "#16a34a", strokeColor: "#16a34a" },
    ...overrides,
  };
}

describe("MapSpec Runtime Adapter — hudStateToMapSpec (ADR-0036)", () => {
  describe("empty input", () => {
    it("produces an empty MapSpec", () => {
      const spec = hudStateToMapSpec({ layers: [], processLayers: {}, activeFilters: {}, is3D: false });
      expect(spec.layers).toEqual([]);
      expect(spec.sources).toEqual({});
    });
  });

  describe("point-only layer → circle sublayer", () => {
    it("emits one circle layer with the exact point paint", () => {
      const layer = baseLayer({ source: fc(pointFeature()) });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });

      expect(Object.keys(spec.sources)).toEqual(["L1"]);
      expect(spec.sources.L1).toEqual({ type: "geojson", inlineData: layer.source });

      expect(spec.layers).toHaveLength(1);
      const circle = spec.layers[0];
      expect(circle.id).toBe(`L1${SUBLAYER_SEP}point`);
      expect(circle.source).toBe("L1");
      expect(circle.type).toBe("circle");
      expect(circle.paint).toEqual({
        "circle-radius": 6,
        "circle-color": ["coalesce", ["get", "fill_color"], "#16a34a"],
        "circle-stroke-width": 1.5,
        "circle-stroke-color": "rgba(22, 163, 74, 0.3)",
        "circle-opacity": 1,
      });
      expect(circle.layout?.visibility).toBe("visible");
    });

    it("uses interpolated weight radius when features carry weight and no pointSize", () => {
      const layer = baseLayer({
        style: { color: "#16a34a", strokeColor: "#16a34a" },
        source: fc(pointFeature({ weight: 0.5 })),
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      const circle = spec.layers[0];
      expect(circle.paint!["circle-radius"]).toEqual([
        "interpolate", ["linear"], ["get", "weight"], 0, 4, 1, 8,
      ]);
    });

    it("honors style.pointSize over weight interpolation", () => {
      const layer = baseLayer({
        style: { color: "#16a34a", strokeColor: "#16a34a", pointSize: 9 },
        source: fc(pointFeature({ weight: 0.5 })),
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      expect(spec.layers[0].paint!["circle-radius"]).toBe(9);
    });
  });

  describe("line features → line sublayer", () => {
    it("emits a line layer with the exact line paint", () => {
      const layer = baseLayer({
        style: { color: "#16a34a", strokeColor: "#0000ff", strokeWidth: 3 },
        source: fc(lineFeature()),
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      const line = spec.layers.find((l) => l.type === "line");
      expect(line).toBeDefined();
      expect(line!.paint).toEqual({
        "line-color": ["coalesce", ["get", "fill_color"], "#0000ff"],
        "line-width": 3,
        "line-opacity": 1,
      });
    });

    it("compiles dashArray into line-dasharray when not 'solid'", () => {
      const layer = baseLayer({
        style: { color: "#16a34a", strokeColor: "#0000ff", strokeWidth: 2, dashArray: "dashed" },
        source: fc(lineFeature()),
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      expect(spec.layers[0].paint!["line-dasharray"]).toEqual([4, 2]);
    });
  });

  // 视觉闭环 QA Case 2 实测：5 级黄→红分层设色在地图上读不出色带 ——
  // 填充不透明度被普通面的 0.3 衰减冲成 0.12，界线又借用分级同色。
  describe("thematic polygons (legend_spec classified fill)", () => {
    const graduated = {
      type: "graduated" as const,
      field: "count",
      breaks: [20, 29.6, 41.6, 49.4, 74.6, 90],
      palette_colors: ["#ffffb2", "#fed976", "#feb24c", "#fd8d3c", "#bd0026"],
      palette: "YlOrRd",
      method: "quantiles",
      labels: [],
    };
    const thematicLayer = (overrides: Partial<Layer> = {}) => baseLayer({
      style: { color: "#ff0000" },
      opacity: 0.4,
      legend_spec: graduated as never,
      source: fc(polygonFeature()),
      ...overrides,
    });
    const adapt = (layer: Layer) =>
      hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });

    it("spec-bound: the authored opacity is the final fill alpha (no 0.3 damp)", () => {
      const spec = adapt(thematicLayer({ _mapspecLayerId: "result-call-1" }));
      const fill = spec.layers.find((l) => l.type === "fill")!;
      expect(fill.paint!["fill-opacity"]).toBe(0.4);
    });

    it("HUD-only thematic layer keeps the legacy overlay damp", () => {
      const spec = adapt(thematicLayer());
      const fill = spec.layers.find((l) => l.type === "fill")!;
      expect(fill.paint!["fill-opacity"]).toBeCloseTo(0.4 * 0.3, 10);
    });

    it("style.fillOpacity still wins over the layer opacity", () => {
      const spec = adapt(thematicLayer({
        _mapspecLayerId: "result-call-1",
        style: { color: "#ff0000", fillOpacity: 0.85 },
      }));
      expect(spec.layers.find((l) => l.type === "fill")!.paint!["fill-opacity"]).toBe(0.85);
    });

    it("boundary is a neutral contrast colour, not the class colour, and does not fade with the fill", () => {
      const spec = adapt(thematicLayer({ _mapspecLayerId: "result-call-1" }));
      const outline = spec.layers.find((l) => l.type === "line")!;
      expect(outline.paint!["line-color"]).toBe("rgba(38, 50, 66, 0.75)");
      expect(outline.paint!["line-opacity"]).toBe(1);
      expect(outline.paint!["line-width"]).toBe(2);
    });

    it("a dark palette gets a light boundary", () => {
      const spec = adapt(thematicLayer({
        _mapspecLayerId: "result-call-1",
        legend_spec: {
          ...graduated,
          palette: "Blues",
          palette_colors: ["#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#08306b"],
        } as never,
      }));
      expect(spec.layers.find((l) => l.type === "line")!.paint!["line-color"])
        .toBe("rgba(255, 255, 255, 0.85)");
    });

    it("an explicit style.strokeColor wins over the neutral boundary", () => {
      const spec = adapt(thematicLayer({
        _mapspecLayerId: "result-call-1",
        style: { color: "#ff0000", strokeColor: "#00ff00", strokeWidth: 3 },
      }));
      const outline = spec.layers.find((l) => l.type === "line")!;
      expect(outline.paint!["line-color"]).toBe("#00ff00");
      expect(outline.paint!["line-width"]).toBe(3);
    });
  });

  describe("polygon features (normal mode)", () => {
    const layer = baseLayer({
      style: { color: "#ff0000", strokeColor: "#00ff00", strokeWidth: 2 },
      source: fc(polygonFeature()),
    });

    it("emits fill + outline (no extrusion when is3D=false)", () => {
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      const fills = spec.layers.filter((l) => l.type === "fill");
      const lines = spec.layers.filter((l) => l.type === "line");
      const extrusions = spec.layers.filter((l) => l.type === "fill-extrusion");
      expect(fills).toHaveLength(1);
      expect(lines).toHaveLength(1);
      expect(extrusions).toHaveLength(0);

      expect(fills[0].paint).toEqual({
        "fill-color": ["coalesce", ["get", "fill_color"], "#ff0000"],
        "fill-opacity": 0.3,
      });
      expect(lines[0].paint).toEqual({
        "line-color": ["coalesce", ["get", "stroke_color"], ["get", "fill_color"], "#00ff00"],
        "line-width": 2,
        "line-opacity": 1,
      });
    });

    it("does NOT extrude without height evidence when is3D=true (ADR-0199 fail-closed)", () => {
      // 旧语义 coalesce(get height, 20) 给无 height 图层虚构 20m —— 伪造
      // 垂直证据，ADR-0199 起改为证据门控：无证据 = 平面 + 证据登记。
      _resetSceneEvidenceForTests();
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: true });
      const extrusions = spec.layers.filter((l) => l.type === "fill-extrusion");
      expect(extrusions).toHaveLength(0);
      const codes = sceneEvidenceSnapshot().filter((e) => e.layerId === layer.id);
      expect(codes.length).toBeGreaterThanOrEqual(1);
      expect(codes.some((e) => e.code === "scene_extrusion_no_height_evidence")).toBe(true);
    });

    it("extrudes with honest coalesce-0 when features carry numeric height", () => {
      const base = polygonFeature();
      const withHeight = {
        ...base,
        properties: { ...base.properties, height: 42 },
      };
      const lyr: Layer = { ...layer, source: fc(withHeight) };
      const spec = hudStateToMapSpec({ layers: [lyr], processLayers: {}, activeFilters: {}, is3D: true });
      const extrusions = spec.layers.filter((l) => l.type === "fill-extrusion");
      expect(extrusions).toHaveLength(1);
      expect(extrusions[0].paint).toMatchObject({
        "fill-extrusion-height": ["coalesce", ["get", "height"], 0],
      });
    });

    it("extrudes from explicit layer.extrusion contract (declared data semantics)", () => {
      const lyr: Layer = {
        ...layer,
        extrusion: { height_field: "building_h", min_visual_height_m: 5 },
      };
      const spec = hudStateToMapSpec({ layers: [lyr], processLayers: {}, activeFilters: {}, is3D: true });
      const extrusions = spec.layers.filter((l) => l.type === "fill-extrusion");
      expect(extrusions).toHaveLength(1);
      expect(extrusions[0].paint).toMatchObject({
        "fill-extrusion-height": ["coalesce", ["get", "building_h"], 5],
      });
    });

    it("honors style.fill=false by making fill transparent", () => {
      const noFill = baseLayer({
        style: { color: "#ff0000", strokeColor: "#00ff00", strokeWidth: 2, fill: false },
        source: fc(polygonFeature()),
      });
      const spec = hudStateToMapSpec({ layers: [noFill], processLayers: {}, activeFilters: {}, is3D: false });
      const fill = spec.layers.find((l) => l.type === "fill")!;
      expect(fill.paint!["fill-color"]).toBe("rgba(0,0,0,0)");
      expect(fill.paint!["fill-opacity"]).toBe(0);
    });

    it("emits fill-extrusion natively when layer.type === 'fill-extrusion' regardless of is3D (ADR-0095)", () => {
      const extLayer = baseLayer({
        id: "pop-3d",
        type: "fill-extrusion",
        paint: {
          "fill-extrusion-color": "#ea580c",
          "fill-extrusion-height": ["*", ["get", "pop"], 0.1],
          "fill-extrusion-base": 0,
          "fill-extrusion-opacity": 0.85,
        },
        source: fc(polygonFeature()),
      });
      const spec = hudStateToMapSpec({ layers: [extLayer], processLayers: {}, activeFilters: {}, is3D: false });
      const extrusions = spec.layers.filter((l) => l.type === "fill-extrusion");
      expect(extrusions).toHaveLength(1);
      expect(extrusions[0].paint!["fill-extrusion-color"]).toBe("#ea580c");
      expect(extrusions[0].paint!["fill-extrusion-height"]).toEqual(["*", ["get", "pop"], 0.1]);
    });

    it("fill-extrusion: paint bridge passes height and base canonical and style method (ADR-0095)", () => {
      const canonicalPaint = toMapLibrePaint({
        id: "l1",
        type: "fill-extrusion",
        source: "s1",
        paint: {
          color: "#f97316",
          opacity: 0.85,
          height: 200,
          base: 15,
        },
      });
      expect(canonicalPaint).toEqual({
        "fill-extrusion-color": "#f97316",
        "fill-extrusion-opacity": 0.85,
        "fill-extrusion-height": 200,
        "fill-extrusion-base": 15,
      });

      const styleMethodPaint = toMapLibrePaint({
        id: "l2",
        type: "fill-extrusion",
        source: "s1",
        paint: {
          "fill-extrusion-height": {
            method: "interpolate",
            field: "gdp",
            stops: [
              [0, 10],
              [100, 500],
            ],
          },
        },
      });
      expect(styleMethodPaint["fill-extrusion-height"]).toEqual([
        "interpolate",
        ["linear"],
        ["to-number", ["get", "gdp"]],
        0,
        10,
        100,
        500,
      ]);
    });
  });

  describe("mixed-geometry layer fans out to multiple sublayers", () => {
    it("emits fill + outline(line) + line + circle for a source with all three geometry types", () => {
      // Mirrors map-panel.tsx: polygons emit fill + an `outline` line sublayer,
      // and line features emit a separate `line` sublayer. Both sublayers are
      // MapLibre type "line" but distinct (different filters/paint) — pinning
      // this prevents collapsing them into one and losing the outline.
      const layer = baseLayer({
        source: fc(polygonFeature(), lineFeature(), pointFeature()),
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      const ids = spec.layers.map((l) => l.id).sort();
      expect(ids).toEqual([
        `L1${SUBLAYER_SEP}fill`,
        `L1${SUBLAYER_SEP}line`,
        `L1${SUBLAYER_SEP}outline`,
        `L1${SUBLAYER_SEP}point`,
      ]);
      // All share the same source.
      expect(spec.layers.every((l) => l.source === "L1")).toBe(true);
      // The two line-type sublayers filter to different geometry types.
      const outline = spec.layers.find((l) => l.id === `L1${SUBLAYER_SEP}outline`)!;
      const line = spec.layers.find((l) => l.id === `L1${SUBLAYER_SEP}line`)!;
      expect(outline.filter).toEqual(["==", ["geometry-type"], "Polygon"]);
      expect(line.filter).toEqual(["==", ["geometry-type"], "LineString"]);
    });
  });

  describe("native heatmap mode", () => {
    it("emits a single native MapLibre heatmap layer with the fixed intensity/weight paint", () => {
      const layer = baseLayer({
        type: "heatmap",
        source: fc(pointFeature({ weight: 0.7 })),
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      const heat = spec.layers.find((l) => l.type === "heatmap");
      expect(heat).toBeDefined();
      expect(heat!.paint).toHaveProperty("heatmap-weight");
      expect(heat!.paint).toHaveProperty("heatmap-intensity");
      expect(heat!.paint).toHaveProperty("heatmap-color");
      expect(heat!.paint).toHaveProperty("heatmap-radius");
      expect(heat!.paint).toHaveProperty("heatmap-opacity");
    });

    it("applies layer, legend-range and selection filters to native heatmap", () => {
      const source = {
        ...fc(pointFeature({ score: 10 })),
        metadata: { field: "score" },
      } as any;
      const layer = baseLayer({
        type: "heatmap",
        source,
        filter: ["==", ["get", "enabled"], true],
      });
      const spec = hudStateToMapSpec({
        layers: [layer],
        processLayers: {},
        activeFilters: { L1: [[0, 25]] },
        selectionFilters: { L1: ["==", ["get", "selected"], true] },
        is3D: false,
      });
      const heat = spec.layers.find((l) => l.type === "heatmap")!;
      expect(heat.filter).toEqual([
        "all",
        ["==", ["geometry-type"], "Point"],
        ["==", ["get", "enabled"], true],
        ["any", ["all", [">=", ["get", "score"], 0], ["<", ["get", "score"], 25]]],
        ["==", ["get", "selected"], true],
      ]);
    });

    it("does NOT emit separate fill/line/circle sublayers in native heatmap mode", () => {
      const layer = baseLayer({
        type: "heatmap",
        source: fc(pointFeature({ weight: 0.7 })),
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      expect(spec.layers.filter((l) => ["fill", "line", "circle"].includes(l.type))).toEqual([]);
    });
  });

  describe("heatgrid mode (polygon + renderType heatmap/grid)", () => {
    it("emits a fill layer with the heatgrid interpolate paint", () => {
      const layer = baseLayer({
        style: { color: "#16a34a", strokeColor: "#16a34a", renderType: "heatmap" },
        source: fc(polygonFeature({ weight: 0.5 })),
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      const fills = spec.layers.filter((l) => l.type === "fill");
      expect(fills).toHaveLength(1);
      expect(fills[0].paint!["fill-color"]).toEqual([
        "interpolate", ["linear"], ["get", "weight"],
        0.0, "rgba(0,0,0,0)",
        0.2, "rgba(0,242,255,0.4)",
        0.4, "rgba(0,255,65,0.6)",
        0.6, "rgba(255,255,0,0.7)",
        0.8, "rgba(255,95,0,0.85)",
        1.0, "rgba(255,45,85,0.95)",
      ]);
    });
  });

  describe("raster-image heatmap source (HeatmapRasterSource)", () => {
    it("emits a raster image source + raster layer", () => {
      const rasterSource: HeatmapRasterSource = {
        image: "https://example.com/heat.png",
        bbox: [100, 20, 101, 21],
      } as any;
      const layer = baseLayer({
        type: "heatmap",
        opacity: 0.85,
        source: rasterSource,
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });

      expect(spec.sources.L1).toEqual({
        type: "raster",
        imageRef: "https://example.com/heat.png",
        bounds: [100, 20, 101, 21],
      });
      const raster = spec.layers.find((l) => l.type === "raster");
      expect(raster).toBeDefined();
      expect(raster!.paint).toEqual({ "raster-opacity": 0.85, "raster-resampling": "linear" });
    });
  });

  describe("raster/tile layer (URL source)", () => {
    it("emits a raster tile source + raster layer with style adjustments", () => {
      const layer = baseLayer({
        type: "raster",
        opacity: 0.9,
        source: "https://tiles.example.com/{z}/{x}/{y}.png",
        style: { brightness: 0.5, contrast: 0.3, saturation: 0.2 },
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      expect(spec.sources.L1).toEqual({ type: "geojson", url: "https://tiles.example.com/{z}/{x}/{y}.png" });
      const raster = spec.layers.find((l) => l.type === "raster")!;
      expect(raster.paint).toEqual({
        "raster-opacity": 0.9,
        "raster-brightness-max": 0.5,
        "raster-contrast": 0.3,
        "raster-saturation": 0.2,
      });
    });
  });

  describe("activeFilters (legend range filters)", () => {
    it("compiles thematic field + ranges into a composite filter expression", () => {
      const layer = baseLayer({
        source: fc(polygonFeature({ score: 50 }), { metadata: { field: "score" } } as any),
      });
      // The thematic field is read from source.metadata.field (mirrors map-panel:204).
      const fcWithMeta = { type: "FeatureCollection", features: [polygonFeature({ score: 50 })], metadata: { field: "score" } } as any;
      const layerWithMeta = { ...layer, source: fcWithMeta };
      const spec = hudStateToMapSpec({
        layers: [layerWithMeta],
        processLayers: {},
        activeFilters: { L1: [[0, 25], [50, 100]] },
        is3D: false,
      });
      const fill = spec.layers.find((l) => l.type === "fill")!;
      expect(fill.filter).toEqual([
        "all",
        ["==", ["geometry-type"], "Polygon"],
        ["any",
          ["all", [">=", ["get", "score"], 0], ["<", ["get", "score"], 25]],
          ["all", [">=", ["get", "score"], 50], ["<", ["get", "score"], 100]],
        ],
      ]);
    });

    it("emits a bare $type filter when no activeFilters/field present", () => {
      const layer = baseLayer({ source: fc(polygonFeature()) });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      const fill = spec.layers.find((l) => l.type === "fill")!;
      expect(fill.filter).toEqual(["==", ["geometry-type"], "Polygon"]);
    });
  });

  describe("layer.filter (issue #393: imperative APPLY_LAYER_FILTER survives reconcile)", () => {
    it("ANDs the imperative filter with the $type base on every sublayer", () => {
      const layer = baseLayer({
        source: fc(polygonFeature(), lineFeature(), pointFeature()),
        filter: [">", ["get", "pop"], 1000],
      });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });

      const fill = spec.layers.find((l) => l.id === `L1${SUBLAYER_SEP}fill`)!;
      const line = spec.layers.find((l) => l.id === `L1${SUBLAYER_SEP}line`)!;
      const point = spec.layers.find((l) => l.id === `L1${SUBLAYER_SEP}point`)!;
      expect(fill.filter).toEqual(["all", ["==", ["geometry-type"], "Polygon"], [">", ["get", "pop"], 1000]]);
      expect(line.filter).toEqual(["all", ["==", ["geometry-type"], "LineString"], [">", ["get", "pop"], 1000]]);
      expect(point.filter).toEqual(["all", ["==", ["geometry-type"], "Point"], [">", ["get", "pop"], 1000]]);
    });

    it("combines the imperative filter with activeFilters range filters", () => {
      const src = fc(polygonFeature({ score: 10 })) as any;
      src.metadata = { field: "score" };
      const layer = baseLayer({
        source: src,
        filter: ["==", ["get", "name"], "mall"],
      });
      const spec = hudStateToMapSpec({
        layers: [layer],
        processLayers: {},
        activeFilters: { L1: [[0, 25]] },
        is3D: false,
      });
      const fill = spec.layers.find((l) => l.type === "fill")!;
      expect(fill.filter).toEqual([
        "all",
        ["==", ["geometry-type"], "Polygon"],
        ["==", ["get", "name"], "mall"],
        ["any", ["all", [">=", ["get", "score"], 0], ["<", ["get", "score"], 25]]],
      ]);
    });

    it("emits no filter clause when layer.filter is null (cleared)", () => {
      const layer = baseLayer({ source: fc(polygonFeature()), filter: null });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      const fill = spec.layers.find((l) => l.type === "fill")!;
      expect(fill.filter).toEqual(["==", ["geometry-type"], "Polygon"]);
    });
  });

  describe("visibility", () => {
    it("marks all sublayers visibility:none when layer.visible=false", () => {
      const layer = baseLayer({ visible: false, source: fc(polygonFeature(), lineFeature(), pointFeature()) });
      const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
      expect(spec.layers.length).toBeGreaterThan(0);
      expect(spec.layers.every((l) => l.layout?.visibility === "none")).toBe(true);
    });
  });

  describe("process layers", () => {
    it("emits a 3-layer stack (fill+line+point) per process step with the green process paint", () => {
      const processLayers = {
        step1: fc(polygonFeature(), pointFeature()),
      };
      const spec = hudStateToMapSpec({ layers: [], processLayers, activeFilters: {}, is3D: false });
      expect(spec.sources["process-step1"]).toBeDefined();
      const ids = spec.layers.map((l) => l.id).sort();
      expect(ids).toEqual([
        "process-step1__fill",
        "process-step1__line",
        "process-step1__point",
      ]);
      const fill = spec.layers.find((l) => l.id === "process-step1__fill")!;
      expect(fill.paint!["fill-color"]).toBe("rgba(22, 163, 74, 0.08)");
    });
  });
});

describe("Data Plane — MVT vector tile source for large ref layers", () => {
  const tileUrl = "http://x/api/v1/layers/data/ref:geojson-abc/tiles/{z}/{x}/{y}.mvt?session_id=sess";

  function bigSource(n: number): any {
    return {
      type: "FeatureCollection",
      features: Array.from({ length: n }, (_, i) => pointFeature({ i })),
    };
  }

  it("emits a vector source when _tileUrl set and features exceed the threshold", () => {
    const layer = baseLayer({ source: bigSource(6000), _tileUrl: tileUrl });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    expect(spec.sources.L1).toEqual({ type: "vector", tiles: [tileUrl], minzoom: 1, maxzoom: 16 });
  });

  it("keeps the geojson inline path below the threshold", () => {
    const small = bigSource(100);
    const layer = baseLayer({ source: small, _tileUrl: tileUrl });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    expect(spec.sources.L1).toEqual({ type: "geojson", inlineData: small });
  });

  it("stays on geojson when _tileUrl is absent even for huge layers", () => {
    const big = bigSource(10000);
    const layer = baseLayer({ source: big });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    expect(spec.sources.L1).toEqual({ type: "geojson", inlineData: big });
  });
});

describe("native heatmap mode — #679 single color source", () => {
  const legendSpec = {
    type: "continuous" as const,
    min: 0,
    max: 1,
    palette: "YlOrRd",
    palette_colors: ["#428cd2", "#3dbce8", "#60d678", "#fae032", "#fa8c28", "#eb2828"],
  };

  it("rebuilds heatmap-color from layer.legend_spec.palette_colors (backend NATIVE_HEATMAP_COLORS source)", () => {
    const layer = baseLayer({
      type: "heatmap",
      source: fc(pointFeature({ weight: 0.7 })),
      legend_spec: legendSpec,
    });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    const heat = spec.layers.find((l) => l.type === "heatmap")!;
    expect(heat).toBeDefined();
    // 停靠点镜像后端 HEATMAP_STOP_POSITIONS；首停靠为首可见色的透明变体
    // （NATIVE_HEATMAP_COLORS[palette][0] 语义，避免低密度段向黑插值）
    expect(heat.paint!["heatmap-color"]).toEqual([
      "interpolate", ["linear"], ["heatmap-density"],
      0, "rgba(66,140,210,0)",
      0.12, "#428cd2",
      0.25, "#3dbce8",
      0.45, "#60d678",
      0.65, "#fae032",
      0.85, "#fa8c28",
      1.0, "#eb2828",
    ]);
    // weight 死 ramp（要素从不携带 weight）按后端 paint 语义改常量 1
    expect(heat.paint!["heatmap-weight"]).toBe(1);
    expect(heat.paint!["heatmap-opacity"]).toBe(0.9);
  });

  it("lone point never saturates at overview zooms (intensity mirrors backend heatmap_paint)", () => {
    const layer = baseLayer({
      type: "heatmap",
      source: fc(pointFeature({ weight: 0.7 })),
      legend_spec: legendSpec,
    });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    const heat = spec.layers.find((l) => l.type === "heatmap")!;
    expect(heat.paint!["heatmap-intensity"]).toEqual(nativeHeatIntensityExpression());
    // 与后端 app/lib/cartography/palettes.py:heatmap_paint 逐项一致
    expect(nativeHeatIntensityExpression()).toEqual(
      ["interpolate", ["linear"], ["zoom"], 0, 0.3, 9, 0.3, 13, 2.2],
    );
    // 孤立单点核密度 = intensity × weight(1)：z ≤ 9 必须留在色带中低段，
    // 顶格只属于核真正重叠的集聚区（Case 1 实测：此前 z9=1.4 让任何孤点都顶格）
    expect(HEAT_LONE_POINT_DENSITY).toBeGreaterThan(0);
    expect(HEAT_LONE_POINT_DENSITY).toBeLessThanOrEqual(0.5);
  });

  it("legacy fallback without legend_spec keeps the hardcoded cyan→red band and constant weight 1", () => {
    const layer = baseLayer({
      type: "heatmap",
      source: fc(pointFeature({ weight: 0.7 })),
    });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    const heat = spec.layers.find((l) => l.type === "heatmap")!;
    const color = heat.paint!["heatmap-color"] as unknown as unknown[];
    expect(color).toContain("rgba(0,242,255,0.3)");
    expect(color).not.toContain("#428cd2");
    expect(heat.paint!["heatmap-weight"]).toBe(1);
  });

  it("radius contract: style.radius_px preferred; legacy meters value never pixels", () => {
    // 显式 radius_px（后端 dispatch 投影）→ 直通 clamp [4,80]
    const explicit = baseLayer({
      type: "heatmap",
      source: fc(pointFeature({ weight: 0.7 })),
      legend_spec: legendSpec,
      style: { renderType: "heatmap", radius_px: 22 },
    });
    const spec1 = hudStateToMapSpec({ layers: [explicit], processLayers: {}, activeFilters: {}, is3D: false });
    const r1 = spec1.layers.find((l) => l.type === "heatmap")!.paint!["heatmap-radius"] as unknown as unknown[];
    expect(r1).toEqual(["interpolate", ["linear"], ["zoom"], 0, 2, 9, 22, 13, 37]);

    // legacy style.radius=1500（米制残留）→ 超出 px 窗口 [4,100]，回落契约
    // 默认 30px（绝不 1500px；与后端 heatmap_contract 归一化阈值族一致）
    const layer = baseLayer({
      type: "heatmap",
      source: fc(pointFeature({ weight: 0.7 })),
      legend_spec: legendSpec,
      style: { renderType: "heatmap", radius: 1500 },
    });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    const heat = spec.layers.find((l) => l.type === "heatmap")!;
    const radius = heat.paint!["heatmap-radius"] as unknown as unknown[];
    expect(radius).toEqual(["interpolate", ["linear"], ["zoom"], 0, 2, 9, 30, 13, 51]);

    // legacy 面板/模板 px 值（4-100）直通
    const pxLayer = baseLayer({
      type: "heatmap",
      source: fc(pointFeature({ weight: 0.7 })),
      legend_spec: legendSpec,
      style: { renderType: "heatmap", radius: 25 },
    });
    const spec3 = hudStateToMapSpec({ layers: [pxLayer], processLayers: {}, activeFilters: {}, is3D: false });
    const r3 = spec3.layers.find((l) => l.type === "heatmap")!.paint!["heatmap-radius"] as unknown as unknown[];
    expect(r3[6]).toBe(25);
  });

  it("radius contract: radius_px=null is 'unset' → default 30px (Number(null)===0 trap)", () => {
    // Number(null)===0 会让 null 走「有限数值即显式」分支压成 4px；null 必须
    // 与 undefined 同义（未设置）→ 缺省 30px。
    const layer = baseLayer({
      type: "heatmap",
      source: fc(pointFeature({ weight: 0.7 })),
      legend_spec: legendSpec,
      style: { renderType: "heatmap", radius_px: null as unknown as number },
    });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    const radius = spec.layers.find((l) => l.type === "heatmap")!.paint!["heatmap-radius"] as unknown as unknown[];
    expect(radius).toEqual(["interpolate", ["linear"], ["zoom"], 0, 2, 9, 30, 13, 51]);
  });
});

describe("heatgrid mode — #679 single color source", () => {
  it("derives fill-color stops from legend_spec.palette_colors (weight-driven, transparent head)", () => {
    const layer = baseLayer({
      style: { color: "#16a34a", strokeColor: "#16a34a", renderType: "heatmap" },
      source: fc(polygonFeature({ weight: 0.5 })),
      legend_spec: {
        type: "continuous",
        min: 0,
        max: 1,
        palette: "YlOrRd",
        palette_colors: ["#428cd2", "#3dbce8", "#60d678", "#fae032", "#fa8c28", "#eb2828"],
      },
    });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    const fills = spec.layers.filter((l) => l.type === "fill");
    expect(fills).toHaveLength(1);
    expect(fills[0].paint!["fill-color"]).toEqual([
      "interpolate", ["linear"], ["get", "weight"],
      0, "rgba(66,140,210,0)",
      0.167, "#3dbce8",
      0.333, "#60d678",
      0.5, "#fae032",
      0.667, "#fa8c28",
      1.0, "#eb2828",
    ]);
  });

  it("legacy fallback without legend_spec keeps the hardcoded heatgrid band", () => {
    const layer = baseLayer({
      style: { color: "#16a34a", strokeColor: "#16a34a", renderType: "heatmap" },
      source: fc(polygonFeature({ weight: 0.5 })),
    });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    const fills = spec.layers.filter((l) => l.type === "fill");
    const color = fills[0].paint!["fill-color"] as unknown as unknown[];
    expect(color).toContain("rgba(0,242,255,0.4)");
  });
});

describe("source-shape robustness", () => {
  it("malformed FeatureCollection (features not an array) does not crash the adapter", () => {
    const malformed = {
      type: "FeatureCollection",
      features: {},
    } as unknown as GeoJSONFeatureCollection;
    const layer = baseLayer({ source: malformed });
    expect(() => hudStateToMapSpec({
      layers: [layer], processLayers: {}, activeFilters: {}, is3D: false,
    })).not.toThrow();
  });

  it("unrecognized source shape is disclosed via unknown-source-type evidence", () => {
    resetSymbolLawEvidence();
    // heatmap 型 + string URL：非 raster/tile、非热力栅格、非矢量瓦片、非 FC。
    const layer = baseLayer({
      id: "heat-unknown",
      type: "heatmap",
      source: "https://example.com/tiles/{z}/{x}/{y}.png" as unknown as Layer["source"],
    });
    const spec = hudStateToMapSpec({ layers: [layer], processLayers: {}, activeFilters: {}, is3D: false });
    expect(spec.layers).toHaveLength(0); // 该层无 sublayer（既有行为）
    const events = getSymbolLawEvidence().events
      .filter((e) => e.kind === "unknown-source-type");
    expect(events.some((e) => e.id === "heat-unknown")).toBe(true);
  });
});

describe("categorical legend filter（qa-openapi-b2 / Open-7/8）", () => {
  const categorical = {
    type: "categorical" as const,
    field: "status",
    categories: [
      { key: "ok", color: "#22c55e", label: "正常" },
      { key: "empty", color: "#ef4444", label: "缺车" },
      { key: "full", color: "#eab308", label: "满桩" },
    ],
  };
  const catLayer = () => baseLayer({
    legend_spec: categorical as never,
    source: fc(pointFeature({ status: "ok" })),
  });

  it("activeCategoryFilters 编译为 in/literal 表达式并入 AND 链", () => {
    const spec = hudStateToMapSpec({
      layers: [catLayer()],
      processLayers: {},
      activeFilters: {},
      activeCategoryFilters: { L1: ["ok"] },
      is3D: false,
    } as never);
    const circle = spec.layers.find((l) => l.type === "circle")!;
    expect(JSON.stringify(circle.filter)).toContain('"in"');
    expect(JSON.stringify(circle.filter)).toContain('"status"');
    expect(JSON.stringify(circle.filter)).toContain('"ok"');
    // 几何基座仍在（AND 组合不丢 $type 守卫）
    expect(JSON.stringify(circle.filter)).toContain('"all"');
  });

  it("activeCategoryFilters 缺席 → filter 无类别项（行为不变）", () => {
    const spec = hudStateToMapSpec({
      layers: [catLayer()],
      processLayers: {},
      activeFilters: {},
      is3D: false,
    });
    const circle = spec.layers.find((l) => l.type === "circle")!;
    expect(JSON.stringify(circle.filter ?? [])).not.toContain('"in"');
  });

  it("可见键集 = 全量类别 → 由调用方清除条目（adapter 不重复发明全量语义）", () => {
    // 纪律注：全量可见 = 无过滤，清除职责在 resolveCategoryFilterState
    // （map-panel 侧纯函数）；adapter 只对在案条目诚实编译。
    const spec = hudStateToMapSpec({
      layers: [catLayer()],
      processLayers: {},
      activeFilters: {},
      activeCategoryFilters: {},
      is3D: false,
    } as never);
    const circle = spec.layers.find((l) => l.type === "circle")!;
    expect(JSON.stringify(circle.filter ?? [])).not.toContain('"in"');
  });
});
