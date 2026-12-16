import type { Map } from 'maplibre-gl';

interface StyleWaiter {
  fire: () => void;
  detach: () => void;
}

interface StyleGate {
  style: unknown;
  ready: boolean;
  waiters: Set<StyleWaiter>;
}

const gates = new WeakMap<Map, StyleGate>();

function styleOf(map: Map): unknown {
  return (map as unknown as { style?: unknown }).style;
}

function flush(gate: StyleGate): void {
  const pending = [...gate.waiters];
  gate.waiters.clear();
  for (const waiter of pending) {
    waiter.detach();
    waiter.fire();
  }
}

function gateFor(map: Map): StyleGate {
  const existing = gates.get(map);
  if (existing) {
    // The style object was replaced (setStyle / basemap swap): back to
    // not-ready until the new style reports `style.load`.
    const style = styleOf(map);
    if (existing.style !== style) {
      existing.style = style;
      existing.ready = false;
    }
    return existing;
  }
  const gate: StyleGate = { style: styleOf(map), ready: false, waiters: new Set() };
  gates.set(map, gate);
  if (typeof map.on === 'function') {
    // `style.load` fires at the end of Style._load() — the moment addSource /
    // addLayer stop throwing "Style is not done loading". It does NOT wait for
    // tiles: `isStyleLoaded()` also requires every tile manager and image to be
    // loaded, so with slow external tiles it stays false for tens of seconds
    // and starves the command-queue head (visual-loop QA Case 7 r7: a
    // BASE_LAYER_CHANGE sat at the head for ~60 s while basemap tiles loaded).
    map.on('style.load', () => {
      const current = gates.get(map);
      if (!current) return;
      current.style = styleOf(map);
      current.ready = true;
      flush(current);
    });
  }
  return gate;
}

/**
 * Runs `onReady` once the map's base style can accept mutations.
 *
 * react-map-gl yields the MapLibre instance at React-mount time, but the style
 * loads asynchronously afterwards; addSource/addLayer in that window throw
 * "Style is not done loading." (MapSpecRuntime.reconcile guards its own patch
 * path with an isStyleLoaded retry loop — this is the same contract for the
 * imperative command/annotation paths.)
 *
 * - `isStyleLoaded()` true (or absent, e.g. slim test doubles) → synchronous.
 * - Otherwise wait for `style.load` (the style object finished loading — the
 *   same signal MapLibre's own setStyle completion uses), or, as a fallback for
 *   doubles that never emit it, `load` / the first `styledata` that reports the
 *   style loaded.
 * - Once a style has loaded, later calls are synchronous until the style object
 *   is replaced — pending tile fetches never hold the queue again.
 *
 * Returns a cancel function that detaches listeners and suppresses a pending
 * callback — React effects use it as cleanup so a remap/unmount cannot fire a
 * stale mount.
 */
export function whenStyleReady(map: Map, onReady: () => void): () => void {
  const probe = map as unknown as { isStyleLoaded?: () => boolean | void };
  const reportedLoaded = (): boolean =>
    typeof probe.isStyleLoaded === 'function' ? probe.isStyleLoaded() === true : true;
  const gate = gateFor(map);

  if (reportedLoaded() || gate.ready) {
    gate.ready = true;
    onReady();
    return () => {};
  }

  // Fallback signals for maps/doubles that never emit `style.load`. `load`
  // fires after the first visually complete render — the style is usable then
  // even if isStyleLoaded() lags a tick on the same frame; `styledata` only
  // counts when it reports the style loaded.
  const detach: Array<() => void> = [];
  const onLoad = () => {
    gate.ready = true;
    flush(gate);
  };
  const onStyleData = () => {
    if (gate.ready || reportedLoaded()) {
      gate.ready = true;
      flush(gate);
    }
  };
  if (typeof map.once === 'function') {
    map.once('load', onLoad);
    detach.push(() => map.off('load', onLoad));
  }
  if (typeof map.on === 'function') {
    map.on('styledata', onStyleData);
    detach.push(() => map.off('styledata', onStyleData));
  }
  const waiter: StyleWaiter = {
    fire: onReady,
    detach: () => {
      for (const off of detach) off();
    },
  };
  gate.waiters.add(waiter);
  return () => {
    gate.waiters.delete(waiter);
    waiter.detach();
  };
}
