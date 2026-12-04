/**
 * GOAL-20261201-06 browser comparison measurements (mock lane only).
 *
 * This module never imports production stores/components and never mutates app
 * state. It installs a passive DOM EventTarget listener probe and samples real
 * canvas/DOM/resource state. The listener count is explicitly a DOM-listener
 * count, not a claim about MapLibre's private Evented emitter listeners.
 */
import type { Page } from 'playwright/test';

export interface ComparisonSnapshot {
  canvases: number;
  mapLibreCanvases: number;
  liveDrawingContexts: number;
  lostDrawingContexts: number;
  domNodes: number;
  domListeners: number;
  attachedDomListeners: number;
  listenerKinds: Record<string, number>;
  attachedListenerKinds: Record<string, number>;
  comparisonOverlays: number;
  resources: number;
  apiRequests: number;
  documentWidth: number;
  viewportWidth: number;
}

export interface ComparisonCycleTiming {
  cycle: number;
  openMs: number;
  closeMs: number;
  totalMs: number;
}

export interface TimingSummary {
  count: number;
  p50Ms: number;
  p95Ms: number;
  minMs: number;
  maxMs: number;
  totalMs: number;
}

export interface ComparisonStressReport {
  cycles: number;
  baseline: ComparisonSnapshot;
  firstOpen: ComparisonSnapshot;
  finalOpen: ComparisonSnapshot;
  afterClose: ComparisonSnapshot;
  maxOpen: ComparisonSnapshot;
  maxClosed: ComparisonSnapshot;
  open: TimingSummary;
  close: TimingSummary;
  cycle: TimingSummary;
  apiRequestDelta: number;
  resourceDelta: number;
  listenerDelta: number;
}

interface ProbeSnapshot {
  canvases: number;
  mapLibreCanvases: number;
  liveDrawingContexts: number;
  lostDrawingContexts: number;
  domNodes: number;
  domListeners: number;
  attachedDomListeners: number;
  listenerKinds: Record<string, number>;
  attachedListenerKinds: Record<string, number>;
  comparisonOverlays: number;
  resources: number;
}

declare global {
  interface Window {
    __comparisonStressProbe?: { snapshot: () => ProbeSnapshot };
  }
}

/** Install before navigation so initial listeners/resources are included. */
export async function installComparisonProbe(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const active = new WeakMap<EventTarget, Map<string, Set<EventListenerOrEventListenerObject>>>();
    const add = EventTarget.prototype.addEventListener;
    const remove = EventTarget.prototype.removeEventListener;
    let listenerTotal = 0;
    const listenerKinds = new Map<string, number>();
    // Weak references keep this diagnostic probe from retaining detached nodes
    // or changing their GC eligibility. `active` mirrors removeEventListener.
    const registrations: Array<{ target: WeakRef<EventTarget>; kind: string; active: boolean }> = [];
    const kindOf = (target: EventTarget, type: string, captures: boolean) => {
      const element = target instanceof Element ? target : null;
      const tag = element?.tagName?.toLowerCase() ?? target.constructor?.name ?? 'EventTarget';
      const testId = element?.getAttribute('data-testid');
      return `${tag}${testId ? `[${testId}]` : ''}:${type}:${captures ? 'capture' : 'bubble'}`;
    };

    function listenersFor(target: EventTarget, type: string): Set<EventListenerOrEventListenerObject> {
      let byType = active.get(target);
      if (!byType) {
        byType = new Map();
        active.set(target, byType);
      }
      let listeners = byType.get(type);
      if (!listeners) {
        listeners = new Set();
        byType.set(type, listeners);
      }
      return listeners;
    }

    EventTarget.prototype.addEventListener = function (type, listener, options) {
      if (listener) {
        const captures = options === true || (typeof options === 'object' && options?.capture === true);
        const bucket = listenersFor(this, `${type}\u0000${captures}`);
        const kind = kindOf(this, type, captures);
        if (!bucket.has(listener)) {
          bucket.add(listener);
          listenerTotal += 1;
          listenerKinds.set(kind, (listenerKinds.get(kind) ?? 0) + 1);
          registrations.push({ target: new WeakRef(this), kind, active: true });
        }
      }
      return add.call(this, type, listener, options);
    };
    EventTarget.prototype.removeEventListener = function (type, listener, options) {
      if (listener) {
        const captures = options === true || (typeof options === 'object' && options?.capture === true);
        const bucket = listenersFor(this, `${type}\u0000${captures}`);
        const kind = kindOf(this, type, captures);
        if (bucket.delete(listener)) {
          listenerTotal -= 1;
          listenerKinds.set(kind, (listenerKinds.get(kind) ?? 1) - 1);
          for (const registration of registrations) {
            if (registration.active && registration.target.deref() === this && registration.kind === kind) {
              registration.active = false;
            }
          }
        }
      }
      return remove.call(this, type, listener, options);
    };

    window.__comparisonStressProbe = {
      snapshot: () => {
        const canvases = Array.from(document.querySelectorAll('canvas'));
        let liveDrawingContexts = 0;
        let lostDrawingContexts = 0;
        for (const canvas of canvases) {
          try {
            // Same context type returns MapLibre's existing context; do not
            // force a different type or lose/restore the context.
            const gl = canvas.getContext('webgl2') ?? canvas.getContext('webgl');
            if (gl) {
              if (gl.isContextLost()) lostDrawingContexts += 1;
              else liveDrawingContexts += 1;
            }
          } catch {
            lostDrawingContexts += 1;
          }
        }
        const attachedKinds = new Map<string, number>();
        let attachedTotal = 0;
        for (const registration of registrations) {
          if (!registration.active) continue;
          const target = registration.target.deref();
          if (!target) continue;
          const attached = !(target instanceof Element) || target.isConnected;
          if (!attached) continue;
          attachedTotal += 1;
          attachedKinds.set(registration.kind, (attachedKinds.get(registration.kind) ?? 0) + 1);
        }
        return {
          canvases: canvases.length,
          mapLibreCanvases: canvases.filter((canvas) => canvas.classList.contains('maplibregl-canvas')).length,
          liveDrawingContexts,
          lostDrawingContexts,
          domNodes: document.querySelectorAll('*').length,
          domListeners: listenerTotal,
          attachedDomListeners: attachedTotal,
          listenerKinds: Object.fromEntries(
            [...listenerKinds.entries()].filter(([, count]) => count > 0).sort((a, b) => b[1] - a[1]),
          ),
          attachedListenerKinds: Object.fromEntries(
            [...attachedKinds.entries()].filter(([, count]) => count > 0).sort((a, b) => b[1] - a[1]),
          ),
          comparisonOverlays: document.querySelectorAll('[data-testid="comparison-overlay"]').length,
          resources: performance.getEntriesByType('resource').length,
        };
      },
    };
  });
}

export async function measureComparison(page: Page, apiRequests: number): Promise<ComparisonSnapshot> {
  return page.evaluate(async (requests) => {
    // Let passive-effect teardown/attach finish after the visible UI signal.
    await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    const snapshot = window.__comparisonStressProbe?.snapshot();
    if (!snapshot) throw new Error('comparison probe not installed');
    return {
      ...snapshot,
      apiRequests: requests,
      documentWidth: document.documentElement.scrollWidth,
      viewportWidth: window.innerWidth,
    };
  }, apiRequests);
}

export function maxSnapshot(snapshots: ComparisonSnapshot[]): ComparisonSnapshot {
  return snapshots.reduce((max, next) => ({
    canvases: Math.max(max.canvases, next.canvases),
    mapLibreCanvases: Math.max(max.mapLibreCanvases, next.mapLibreCanvases),
    liveDrawingContexts: Math.max(max.liveDrawingContexts, next.liveDrawingContexts),
    lostDrawingContexts: Math.max(max.lostDrawingContexts, next.lostDrawingContexts),
    domNodes: Math.max(max.domNodes, next.domNodes),
    domListeners: Math.max(max.domListeners, next.domListeners),
    attachedDomListeners: Math.max(max.attachedDomListeners, next.attachedDomListeners),
    listenerKinds: next.domListeners >= max.domListeners ? next.listenerKinds : max.listenerKinds,
    attachedListenerKinds: next.attachedDomListeners >= max.attachedDomListeners
      ? next.attachedListenerKinds : max.attachedListenerKinds,
    comparisonOverlays: Math.max(max.comparisonOverlays, next.comparisonOverlays),
    resources: Math.max(max.resources, next.resources),
    apiRequests: Math.max(max.apiRequests, next.apiRequests),
    documentWidth: Math.max(max.documentWidth, next.documentWidth),
    viewportWidth: Math.max(max.viewportWidth, next.viewportWidth),
  }));
}

export function summarizeTimings(values: number[]): TimingSummary {
  if (values.length === 0) throw new Error('timing sample set must not be empty');
  const sorted = [...values].sort((a, b) => a - b);
  const at = (percentile: number) => sorted[Math.max(0, Math.ceil(sorted.length * percentile) - 1)];
  return {
    count: sorted.length,
    p50Ms: round(at(0.5)),
    p95Ms: round(at(0.95)),
    minMs: round(sorted[0]),
    maxMs: round(sorted[sorted.length - 1]),
    totalMs: round(values.reduce((sum, value) => sum + value, 0)),
  };
}

export function buildStressReport(input: {
  cycles: ComparisonCycleTiming[];
  baseline: ComparisonSnapshot;
  firstOpen: ComparisonSnapshot;
  finalOpen: ComparisonSnapshot;
  afterClose: ComparisonSnapshot;
  openSnapshots: ComparisonSnapshot[];
  closedSnapshots: ComparisonSnapshot[];
}): ComparisonStressReport {
  const maxOpen = maxSnapshot(input.openSnapshots);
  const maxClosed = maxSnapshot(input.closedSnapshots);
  return {
    cycles: input.cycles.length,
    baseline: input.baseline,
    firstOpen: input.firstOpen,
    finalOpen: input.finalOpen,
    afterClose: input.afterClose,
    maxOpen,
    maxClosed,
    open: summarizeTimings(input.cycles.map((cycle) => cycle.openMs)),
    close: summarizeTimings(input.cycles.map((cycle) => cycle.closeMs)),
    cycle: summarizeTimings(input.cycles.map((cycle) => cycle.totalMs)),
    apiRequestDelta: maxOpen.apiRequests - input.baseline.apiRequests,
    resourceDelta: maxOpen.resources - input.baseline.resources,
    listenerDelta: maxOpen.domListeners - input.baseline.domListeners,
  };
}

export function round(value: number): number {
  return Math.round(value * 100) / 100;
}
