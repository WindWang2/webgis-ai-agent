'use client';
import React from 'react';
import type { MapSpecComponent } from '@/lib/mapspec-compiler/types';
import type { RendererContext } from './types';
import { getComponentRenderer } from './registry';
import { devOnly } from '@/lib/utils/logger';

// side-effect: register all built-in renderers
import './title';
import './north-arrow';
import './scale-bar';
import './attribution';
import './colorbar';
import './legends';
import './annotation';
import './statistics-panel';
import './chart-panel';
import './table-panel';
import './map-border';
import './graticule';
import './inset-map';
// VNext §5/§9/§13：披露族渲染器（方法论/不确定性/决策）。
import './methodology-note';
import './uncertainty-panel';
import './decision-panel';
import './design-candidates';
// G3D05（ADR-0275）：三维制图产品组件（场景披露卡 / 线路高程剖面）。
import './scene-disclosure';
import './elevation-profile-panel';
// G46：联合探索条件图表控件（多实例；facet 口径渲染 + 条件发布）。
import './exploration-chart-panel';
// qa-cases-v2：compute 型参数滑块（交互重算控件；/analysis/rerun 通道）。
import './param-slider-panel';

export function renderComponent(component: MapSpecComponent, ctx: RendererContext): React.ReactNode {
  const renderer = getComponentRenderer(component.type);
  if (!renderer) {
    // graceful degradation: unknown component type — render nothing, do not crash chrome
    // #1008：裸 console.warn → devOnly（生产不泄漏组件类型等内部细节）。
    devOnly.warn(`[map-components] No renderer for component type: ${component.type}`);
    return null;
  }
  try {
    return renderer(component, ctx);
  } catch (e) {
    // #1008：renderer 异常此前无条件 console.error（生产也打）→ devOnly。
    devOnly.error(`[map-components] Renderer failed for ${component.type}`, e);
    return null;
  }
}
