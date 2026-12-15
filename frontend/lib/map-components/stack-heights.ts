/**
 * 同槽堆叠的真实高度登记处（live chrome）。
 *
 * 顶槽堆叠此前按「序号 × 固定步长」偏移，步长与同槽上方面板的实际高度
 * 无关：空态统计面板（91px）后面的面板只让 36px，被压住 55px。固定步长
 * 只对折叠到标题条的面板成立。各面板用 ResizeObserver 把自身高度登记到
 * 这里，堆叠偏移按「同槽上方面板高度之和」求解（helpers.buildTopSlotOffsets）；
 * 未测得时回落类型估算高度，首帧即接近终位。
 *
 * 纯登记处：不持组件、不算布局（布局仍是 MapSpec/求解器的事），只在
 * 高度变化时通知订阅者重算偏移。dev 与 test 同一份实现（jsdom 无
 * ResizeObserver → 不登记 → 回落估算）。
 */

/** 同槽相邻面板的间隙（px）。 */
export const STACK_GAP_PX = 8;

const heights = new Map<string, number>();
const listeners = new Set<() => void>();
let generation = 0;

function notify(): void {
  generation += 1;
  for (const listener of listeners) listener();
}

/** 登记面板高度；非有限 / 非正高度视为未测得（不覆盖已有值）。 */
export function reportChromeHeight(id: string, height: number): boolean {
  if (!id || !Number.isFinite(height) || height <= 0) return false;
  const rounded = Math.round(height);
  if (heights.get(id) === rounded) return false;
  heights.set(id, rounded);
  notify();
  return true;
}

/** 面板卸载 / 停靠后退出 chrome 布局时清除登记。 */
export function clearChromeHeight(id: string): boolean {
  if (!heights.delete(id)) return false;
  notify();
  return true;
}

export function getChromeHeight(id: string): number | undefined {
  return heights.get(id);
}

export function subscribeChromeHeights(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getChromeHeightsGeneration(): number {
  return generation;
}

/** 仅测试用：清空登记与代数。 */
export function resetChromeHeightsForTests(): void {
  heights.clear();
  generation = 0;
  listeners.clear();
}
