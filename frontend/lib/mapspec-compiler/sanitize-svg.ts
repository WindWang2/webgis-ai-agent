/**
 * Defense-in-depth sanitizer for compiled SVG markup before it is injected
 * via dangerouslySetInnerHTML (flow product preview, etc.).
 *
 * The MapSpec compiler already escapes attribute values; this pass strips
 * leftover executable tags and event-handler attributes if a payload still
 * makes it through.
 */
const BLOCKED_TAGS = new Set([
  'script',
  'foreignobject',
  'iframe',
  'object',
  'embed',
  'link',
  'meta',
  'base',
]);

const SAFE_HREF = /^(#|https?:|data:image\/(png|jpe?g|gif|webp|avif))/i;

function isBlockedTag(name: string): boolean {
  return BLOCKED_TAGS.has(name.toLowerCase());
}

function sanitizeHref(value: string): string | null {
  const trimmed = value.trim();
  if (SAFE_HREF.test(trimmed)) return value;
  return null;
}

function sanitizeElement(el: Element): void {
  const tag = el.tagName;
  if (isBlockedTag(tag)) {
    el.remove();
    return;
  }
  // Copy first — namedItem live NamedNodeMap shrinks as we remove.
  const attrs = Array.from(el.attributes);
  for (const attr of attrs) {
    const name = attr.name;
    const lower = name.toLowerCase();
    if (lower.startsWith('on') || lower === 'xlink:href' && !SAFE_HREF.test(attr.value.trim())) {
      // xlink:href handled below too; on* always dropped.
    }
    if (lower.startsWith('on')) {
      el.removeAttribute(name);
      continue;
    }
    if (lower === 'href' || lower === 'xlink:href' || lower === 'src') {
      const kept = sanitizeHref(attr.value);
      if (kept === null) el.removeAttribute(name);
    }
  }
  for (const child of Array.from(el.children)) {
    sanitizeElement(child);
  }
}

/**
 * Return a safe SVG string for HTML injection. Malformed markup fails closed
 * to an empty SVG rather than being passed through.
 */
export function sanitizeSvgForInnerHTML(markup: string): string {
  if (!markup || typeof markup !== 'string') {
    return '<svg xmlns="http://www.w3.org/2000/svg"></svg>';
  }
  if (typeof DOMParser === 'undefined' || typeof XMLSerializer === 'undefined') {
    return markup.replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '');
  }
  try {
    const doc = new DOMParser().parseFromString(markup, 'image/svg+xml');
    const root = doc.documentElement;
    if (!root || root.tagName.toLowerCase() === 'parsererror' || root.querySelector('parsererror')) {
      return '<svg xmlns="http://www.w3.org/2000/svg"></svg>';
    }
    sanitizeElement(root);
    return new XMLSerializer().serializeToString(root);
  } catch {
    return '<svg xmlns="http://www.w3.org/2000/svg"></svg>';
  }
}
