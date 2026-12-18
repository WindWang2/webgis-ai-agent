/**
 * 对比分离宿主的初始相机（纯函数，便于单测）。
 *
 * 左窗格绑定历史来源（checkpoint / candidate / history_anchor）时 map-panel 卸载
 * 主图、ComparisonView 另挂一张 Map 接管主视图。它此前恒以默认视角起步：用户
 * 当前相机丢失，画面跳回默认的北京 zoom 4（Open-5 QA r1）。分离宿主是主视图
 * 的延续，应从主图最后相机起步。
 */
export interface HostViewState {
  longitude: number;
  latitude: number;
  zoom: number;
  bearing?: number;
  pitch?: number;
}

/** 主图最后相机 → 宿主初始相机；经纬度 / zoom 缺失或非有限数时退回 ``fallback``。 */
export function resolveHostView(
  mainCamera: HostViewState | null | undefined,
  fallback: HostViewState,
): HostViewState {
  if (
    mainCamera
    && Number.isFinite(mainCamera.longitude)
    && Number.isFinite(mainCamera.latitude)
    && Number.isFinite(mainCamera.zoom)
  ) {
    return mainCamera;
  }
  return fallback;
}
