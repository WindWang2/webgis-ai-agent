/** 用户自动取景偏好（ADR-0349 WP1）。默认开；关闭后不执行宿主标记的
 * zoom_to_bbox，并以 auto_framing_disabled 回执披露（产品落层不受影响）。 */
export const AUTO_FRAMING_PREF_KEY = 'webgis.map.autoFraming';

export function isAutoFramingEnabled(storage: Pick<Storage, 'getItem'> | undefined = typeof window === 'undefined' ? undefined : window.localStorage): boolean {
  try {
    return storage?.getItem(AUTO_FRAMING_PREF_KEY) !== '0';
  } catch {
    return true;
  }
}

export function setAutoFramingEnabled(enabled: boolean, storage: Pick<Storage, 'setItem'> | undefined = typeof window === 'undefined' ? undefined : window.localStorage): void {
  try {
    storage?.setItem(AUTO_FRAMING_PREF_KEY, enabled ? '1' : '0');
  } catch {
    // 存储不可用不抛；本次页面内仍按默认行为执行。
  }
}

export function isHostAutoFramingCommand(command: string, params: Record<string, unknown> | undefined): boolean {
  return command.toLowerCase() === 'zoom_to_bbox' && params?.auto_framing === true;
}
