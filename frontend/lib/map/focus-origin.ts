/**
 * 聚焦请求的来源 → 地图面板取景后是否把视口落到服务端。
 *
 * `set_view`（commitExplicitView）是**用户通道**的 MapSpec CAS 写，提交后成为
 * 服务端 desired view（user-wins）。只有用户点击发起的聚焦才是用户意图。
 * Agent 图层挂载后的自动取景只动相机：服务端 desired view 已由同一批 step
 * 结果的 MapSpec 携带，浏览器再发一笔 set_view 只会拿着滞后的 revision 与
 * 服务端 layer_upsert 竞争（视觉闭环 QA Case 1 实测：
 * `POST …/mapspec/mutations 409 superseded`，相机在「贴 bbox」与 Agent 取景
 * 之间来回），还会把 Agent 的取景当成用户意图覆盖。
 */
export type FocusOrigin = 'user' | 'agent';

export function focusCommitsUserView(origin: FocusOrigin | null | undefined): boolean {
  // 来源缺席（不带来源的旧调用方 / 测试夹具）按用户点击处理 —— 既有行为不变。
  return (origin ?? 'user') === 'user';
}
