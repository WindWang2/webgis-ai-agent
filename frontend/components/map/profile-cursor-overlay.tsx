"use client"
import React from "react"
import { Marker } from "react-map-gl/maplibre"
import { useProfileCursorStore } from "@/lib/store/useProfileCursorStore"

/**
 * 剖面联动光标叠加层（qa-openapi-b2 / Open-6）：订阅 profile cursor
 * store，把 elevation_profile 面板的 hover 位置渲染为地图上的脉冲
 * 圆点。位置缺席（未悬停/点无坐标/面板卸载）→ 不渲染任何东西。
 *
 * 与 HoverTooltipOverlay 同级孤立渲染：store 更新只重渲染本 Marker，
 * 不级联 MapPanel（60fps hover 同纪律）。
 */
export function ProfileCursorOverlay() {
  const position = useProfileCursorStore((s) => s.position)
  if (!position) return null
  return (
    <Marker longitude={position.lon} latitude={position.lat} anchor="center">
      <div
        data-testid="profile-cursor-marker"
        aria-hidden="true"
        className="pointer-events-none relative flex items-center justify-center"
      >
        <span className="absolute h-5 w-5 animate-ping rounded-full bg-cyan-400/40" />
        <span className="relative h-2.5 w-2.5 rounded-full border-2 border-white bg-cyan-500 shadow-md" />
      </div>
    </Marker>
  )
}
