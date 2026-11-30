'use client';

/**
 * 锚点全时相序列折线图（VS3）。
 *
 * recharts 仅此子模块引用（bundle 常载面最小化 —— 面板经 next/dynamic
 * 按需加载本模块）。缺步 null 断线（connectNulls=false —— 不补值）；
 * reduced-motion 下禁动画（isAnimationActive 固定 false —— 数据诚实
 * 呈现优先，不做入场动画）。
 */
import {
  Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import type { CubeSeriesReceipt } from '@/lib/api/cube-window';

export default function SeriesChart({ series, variable, height = 132 }: {
  series: CubeSeriesReceipt;
  variable: string | null;
  height?: number;
}) {
  const name = variable && series.variables[variable]
    ? variable
    : Object.keys(series.variables)[0];
  const meta = name ? series.variables[name] : undefined;
  if (!name || !meta) return null;
  const points = series.times.map((time, i) => ({
    time,
    value: meta.values[i] ?? null,
  }));
  return (
    <div style={{ width: '100%', height }} data-testid="series-chart">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={points} margin={{ top: 4, right: 6, bottom: 0, left: 0 }}>
          <XAxis
            dataKey="time"
            tick={{ fontSize: 9 }}
            tickFormatter={(v: string) => v.slice(5, 16)}
          />
          <YAxis tick={{ fontSize: 9 }} width={40} domain={['auto', 'auto']} />
          <Tooltip
            contentStyle={{ fontSize: 11 }}
            labelFormatter={(v) => String(v)}
          />
          <Line
            type="monotone"
            dataKey="value"
            name={name}
            dot={false}
            isAnimationActive={false}
            connectNulls={false}
            strokeWidth={1.5}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
