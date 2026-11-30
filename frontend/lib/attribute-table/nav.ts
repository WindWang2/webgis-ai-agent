/**
 * attribute-table nav（WP3）—— 统一入口的跨面板导航（G19 字段计算面板）。
 *
 * 轻事件而非全局 store：data-sources-tab 的 prepare 子页是组件本地 state，
 * 本模块只派发浏览器自定义事件；监听方（data-sources-tab）3 行加性接线。
 * 事件名有前缀防碰撞；无监听方时静默（入口降级为用户手动路径提示）。
 */
const OPEN_DATA_PREPARE = 'webgis-attribute-table:open-data-prepare';

export function openDataPrepareSubtab(): void {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent(OPEN_DATA_PREPARE));
}

export function subscribeOpenDataPrepare(listener: () => void): () => void {
  if (typeof window === 'undefined') return () => undefined;
  window.addEventListener(OPEN_DATA_PREPARE, listener);
  return () => window.removeEventListener(OPEN_DATA_PREPARE, listener);
}
