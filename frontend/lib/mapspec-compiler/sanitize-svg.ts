/**
 * Defense-in-depth sanitizer for compiled SVG markup before it is injected
 * via dangerouslySetInnerHTML (flow product preview, print-layout preview).
 *
 * The MapSpec compiler already escapes attribute values; this pass is the
 * last gate before injection and is therefore an ALLOWLIST (#2389 F-FE-R2):
 * only known-safe SVG elements and attributes survive, everything else
 * (script/foreignObject/iframe/style/animate/set/handler/a, event handlers,
 * unknown namespaced attributes, …) is removed. Without a DOMParser (SSR)
 * the input cannot be parsed structurally, so the sanitizer fails closed to
 * an empty SVG instead of falling back to regex stripping.
 */

const EMPTY_SVG = '<svg xmlns="http://www.w3.org/2000/svg"></svg>';

const SVG_NS = 'http://www.w3.org/2000/svg';
const XLINK_NS = 'http://www.w3.org/1999/xlink';
const XMLNS_NS = 'http://www.w3.org/2000/xmlns/';
const XML_NS = 'http://www.w3.org/XML/1998/namespace';

/** Static, non-executable SVG content used by the MapSpec / print compilers. */
const ALLOWED_TAGS = new Set([
  'svg',
  'g',
  // <a> is kept as a container, but its href is restricted to same-document
  // fragments (see isSafeUrlAttr) → no external / phishing / javascript links.
  'a',
  'defs',
  'symbol',
  'use',
  'switch',
  'title',
  'desc',
  'rect',
  'circle',
  'ellipse',
  'line',
  'polyline',
  'polygon',
  'path',
  'text',
  'tspan',
  'textpath',
  'image',
  'clippath',
  'mask',
  'pattern',
  'marker',
  'lineargradient',
  'radialgradient',
  'stop',
]);

/** Presentation / geometry / metadata attributes (compared lower-cased). */
const ALLOWED_ATTRS = new Set([
  'id',
  'class',
  'transform',
  'opacity',
  'x',
  'y',
  'x1',
  'y1',
  'x2',
  'y2',
  'cx',
  'cy',
  'r',
  'rx',
  'ry',
  'dx',
  'dy',
  'width',
  'height',
  'd',
  'points',
  'pathlength',
  'viewbox',
  'preserveaspectratio',
  'overflow',
  'fill',
  'fill-opacity',
  'fill-rule',
  'stroke',
  'stroke-width',
  'stroke-opacity',
  'stroke-linecap',
  'stroke-linejoin',
  'stroke-dasharray',
  'stroke-dashoffset',
  'stroke-miterlimit',
  'vector-effect',
  'paint-order',
  'shape-rendering',
  'color',
  'display',
  'visibility',
  'font-family',
  'font-size',
  'font-weight',
  'font-style',
  'text-anchor',
  'dominant-baseline',
  'alignment-baseline',
  'letter-spacing',
  'word-spacing',
  'text-decoration',
  'textlength',
  'lengthadjust',
  'rotate',
  'clip-path',
  'clip-rule',
  'mask',
  'patternunits',
  'patterncontentunits',
  'patterntransform',
  'gradientunits',
  'gradienttransform',
  'spreadmethod',
  'offset',
  'stop-color',
  'stop-opacity',
  'markerwidth',
  'markerheight',
  'markerunits',
  'refx',
  'refy',
  'orient',
  'maskunits',
  'maskcontentunits',
  'clippathunits',
  'role',
  'focusable',
  'href',
]);

const DATA_OR_ARIA_ATTR = /^(data|aria)-[a-z0-9_.:-]+$/;

/** Fragment-only references, raster data: images, http(s) and root-relative URLs. */
const RASTER_DATA_URL = /^data:image\/(png|jpe?g|gif|webp|avif)[;,]/i;
const HTTP_URL = /^https?:\/\//i;
const SCHEME = /^[a-z][a-z0-9+.-]*:/i;

/** Strip ASCII whitespace / control chars that browsers ignore inside URLs. */
function normalizeUrl(value: string): string {
  return value.replace(/[\u0000-\u0020\u007f-\u009f]+/g, '');
}

function isSafeFragment(value: string): boolean {
  return /^#[^\s]*$/.test(value);
}

/**
 * URL policy per element:
 * - <image href>: #fragment, data:image/(png|jpeg|gif|webp|avif), http(s)://,
 *   root-relative "/…" (basemap tile templates may be same-origin).
 *   Never data:image/svg+xml (nested active content), javascript:, blob:, //.
 * - <use href> / <a href> / anything else: same-document #fragment only
 *   (external <use> can pull in foreign SVG; external <a> = phishing links).
 */
function isSafeUrlAttr(tag: string, value: string): boolean {
  const v = normalizeUrl(value);
  if (!v) return false;
  if (isSafeFragment(v)) return true;
  if (tag !== 'image') return false;
  if (RASTER_DATA_URL.test(v)) return true;
  if (HTTP_URL.test(v)) return true;
  if (v.startsWith('/') && !v.startsWith('//')) return true;
  // Relative path without a scheme (e.g. "tiles/1/2/3.png").
  return !SCHEME.test(v) && !v.startsWith('//') && !v.startsWith('\\');
}

/** Paint servers / clipping may reference local fragments only. */
function isSafeFuncIriAttr(value: string): boolean {
  const v = normalizeUrl(value);
  if (!/url\(/i.test(v)) return !SCHEME.test(v);
  // Every url(...) must be a local fragment: url(#id) or url('#id').
  const refs = v.match(/url\([^)]*\)/gi) ?? [];
  return refs.every((ref) => /^url\((['"]?)#[^)'"]*\1\)$/i.test(ref));
}

const FUNC_IRI_ATTRS = new Set(['fill', 'stroke', 'clip-path', 'mask']);

function isAllowedAttribute(el: Element, attr: Attr): boolean {
  const ns = attr.namespaceURI;
  const name = attr.name.toLowerCase();
  const local = (attr.localName || attr.name).toLowerCase();
  const tag = (el.localName || el.tagName).toLowerCase();

  if (ns === XMLNS_NS) {
    // Keep only the SVG default namespace and the xlink prefix declaration.
    if (name === 'xmlns') return attr.value === SVG_NS;
    if (name === 'xmlns:xlink') return attr.value === XLINK_NS;
    return false;
  }
  if (ns === XML_NS) return local === 'space' || local === 'lang';
  if (ns === XLINK_NS) {
    return local === 'href' && isSafeUrlAttr(tag, attr.value);
  }
  if (ns) return false; // unknown namespace → drop

  if (local === 'href') return isSafeUrlAttr(tag, attr.value);
  if (DATA_OR_ARIA_ATTR.test(local)) return true;
  if (!ALLOWED_ATTRS.has(local)) return false;
  if (FUNC_IRI_ATTRS.has(local)) return isSafeFuncIriAttr(attr.value);
  return true;
}

function isSvgElement(el: Element): boolean {
  const ns = el.namespaceURI;
  return ns === SVG_NS || ns === null;
}

function sanitizeChildren(parent: Element): void {
  for (const child of Array.from(parent.childNodes)) {
    if (child.nodeType === Node.ELEMENT_NODE) {
      sanitizeElement(child as Element);
    } else if (child.nodeType === Node.TEXT_NODE) {
      // Text is kept (labels). It is serialized escaped.
    } else {
      // Comments, processing instructions (<?xml-stylesheet?>), CDATA, …
      parent.removeChild(child);
    }
  }
}

function sanitizeElement(el: Element): void {
  const tag = (el.localName || el.tagName).toLowerCase();
  if (!isSvgElement(el) || !ALLOWED_TAGS.has(tag)) {
    // Drop the whole subtree: disallowed containers (foreignObject, style,
    // animate, a, …) must not leak their children back into the output.
    el.remove();
    return;
  }
  for (const attr of Array.from(el.attributes)) {
    if (!isAllowedAttribute(el, attr)) el.removeAttributeNode(attr);
  }
  sanitizeChildren(el);
}

/**
 * Return a safe SVG string for HTML injection. Malformed markup, a non-SVG
 * root, or a missing DOMParser/XMLSerializer fails closed to an empty SVG
 * rather than being passed through.
 */
export function sanitizeSvgForInnerHTML(markup: string): string {
  if (!markup || typeof markup !== 'string') return EMPTY_SVG;
  if (typeof DOMParser === 'undefined' || typeof XMLSerializer === 'undefined') {
    return EMPTY_SVG;
  }
  try {
    const doc = new DOMParser().parseFromString(markup, 'image/svg+xml');
    const root = doc.documentElement;
    if (!root || root.tagName.toLowerCase() === 'parsererror' || root.querySelector('parsererror')) {
      return EMPTY_SVG;
    }
    // The root may be <svg> or an SVG fragment root such as <g> (symbol
    // swatches are injected inside an outer <svg>, see #2386). Any other /
    // disallowed root fails closed.
    if (!ALLOWED_TAGS.has((root.localName || root.tagName).toLowerCase()) || !isSvgElement(root)) {
      return EMPTY_SVG;
    }
    sanitizeElement(root);
    return new XMLSerializer().serializeToString(root);
  } catch {
    return EMPTY_SVG;
  }
}
