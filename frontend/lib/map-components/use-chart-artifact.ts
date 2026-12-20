/**
 * chart-artifact ref 通道的响应式消费 hook（D4，qa-openapi-b2）。
 *
 * 缺陷：chart_panel / elevation_profile 的拉取 effect 只键 ref —— 恢复流
 * 时序下 chrome 先挂载、会话 cursor 后到，loadChartArtifact 对无 cursor
 * 返回 null 且**不缓存**（模块注释承诺「cursor 就位后可重试」），但重试
 * 触发器不存在：面板永驻 unavailable 终态。
 *
 * 本 hook 订阅 mapspec live 代次：cursor 绑定/重绑（setMapSpecSessionCursor
 * emit）或任何 spec 代次推进都重发拉取；缓存命中兑现同一对象引用，state
 * 按值比较跳过 —— 无重渲染抖动。副作用：#1078(G-4) 的失败 TTL 重试窗口
 * 第一次有了真实的触发源（此前承诺只在文档里）。
 *
 * 返回语义与面板既有三态一致：undefined = 加载中/无 ref；null = 不可用；
 * ChartData = 就绪。ref 切换时旧数据不短暂驻留（state 按 ref 键控 ——
 * 无需显式 reset，切 ref 即回 loading 态）。
 */
import { useEffect, useState, useSyncExternalStore } from 'react';
import { loadChartArtifact } from '@/lib/map-components/chart-artifact';
import { getMapSpecLiveGeneration, subscribeMapSpecLive } from '@/lib/mapspec/session-cursor';
import type { ChartData } from '@/lib/types';

export function useChartArtifactData(ref: string): ChartData | null | undefined {
  const generation = useSyncExternalStore(subscribeMapSpecLive, getMapSpecLiveGeneration);
  const [state, setState] = useState<{ ref: string; data: ChartData | null | undefined }>({
    ref: '',
    data: undefined,
  });

  useEffect(() => {
    if (!ref) return;
    let alive = true;
    loadChartArtifact(ref)
      .then((chart) => {
        if (!alive) return;
        setState((prev) => (prev.ref === ref && prev.data === chart ? prev : { ref, data: chart }));
      })
      .catch(() => {
        // 拒绝（如 cursor 读取抛错）必须落 unavailable 终态 —— 否则永驻
        // loading（#2160 同构契约）。
        if (!alive) return;
        setState((prev) => (prev.ref === ref && prev.data === null ? prev : { ref, data: null }));
      });
    return () => {
      alive = false;
    };
  }, [ref, generation]);

  if (!ref) return undefined;
  return state.ref === ref ? state.data : undefined;
}
