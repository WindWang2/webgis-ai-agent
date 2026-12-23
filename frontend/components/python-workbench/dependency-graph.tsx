'use client';

/**
 * 单元格依赖图（ADR-0358 WP5）—— 原生 SVG，键盘可达。
 *
 * 数据面 = `previewPythonFlowGraph`（与「另存为工作流」共用同一 AST 推导：
 * 节点 = 将生成的步骤，边 = 变量依赖；动态 globals / eval 无法静态捕获的
 * 既有口径不变，图上如实展示推导出的边）。纯呈现组件：布局固定自上而下
 * （步骤即流内顺序），边从上游节点底部连到下游节点顶部。
 *
 * 可达性：每个节点 `tabIndex=0` + `role="button"` + aria-label；↑↓/Tab 在
 * 节点间移动焦点（方向键由组件接管为「上一步/下一步」，Home/End 首尾）。
 */
import { useCallback, useRef } from 'react';
import { useT } from '@/lib/i18n/useT';
import type { PythonFlowGraphPreview } from '@/lib/api/python-exec';

const NODE_W = 220;
const NODE_H = 44;
const V_GAP = 36;
const TOP_PAD = 8;

export function DependencyGraphView({ graph }: { graph: PythonFlowGraphPreview }) {
  const t = useT('pythonWorkbench');
  const containerRef = useRef<SVGSVGElement | null>(null);

  const height = TOP_PAD + graph.nodes.length * (NODE_H + V_GAP);
  const nodeById = new Map(graph.nodes.map((n, i) => [n.step_id, { ...n, index: i }]));
  const focusNode = useCallback((index: number) => {
    const el = containerRef.current?.querySelector<SVGGElement>(
      `[data-node-index="${index}"]`,
    );
    el?.focus();
  }, []);

  const onKeyDown = useCallback(
    (event: React.KeyboardEvent, index: number) => {
      const last = graph.nodes.length - 1;
      let target: number | null = null;
      if (event.key === 'ArrowDown' || event.key === 'ArrowRight') {
        target = Math.min(index + 1, last);
      } else if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') {
        target = Math.max(index - 1, 0);
      } else if (event.key === 'Home') {
        target = 0;
      } else if (event.key === 'End') {
        target = last;
      }
      if (target !== null) {
        event.preventDefault();
        focusNode(target);
      }
    },
    [graph.nodes.length, focusNode],
  );

  const warnings = (graph.warnings ?? []).filter((w) => typeof w.message === 'string' && w.message);

  return (
    <div className="overflow-auto" data-testid="pyexec-depgraph">
      {warnings.length > 0 && (
        <div
          role="status"
          data-testid="pyexec-depgraph-warnings"
          className="mb-2 rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-800 dark:text-amber-200"
        >
          <p className="font-medium">{t('graph.warningsTitle')}</p>
          <ul className="list-disc pl-4">
            {warnings.map((w, i) => (
              <li key={`${w.code ?? 'warn'}-${i}`}>{w.message}</li>
            ))}
          </ul>
        </div>
      )}
      <svg
        ref={containerRef}
        role="group"
        aria-label={t('graph.aria')}
        width={NODE_W + 48}
        height={height}
        data-testid="pyexec-depgraph-svg"
      >
        {/* 依赖边（先画，节点覆盖锚点；上游底部 → 下游顶部）。 */}
        {graph.edges.map((edge, i) => {
          const from = nodeById.get(edge.from_step);
          const to = nodeById.get(edge.to_step);
          if (!from || !to) return null;
          const x = 24 + NODE_W / 2;
          const y1 = TOP_PAD + from.index * (NODE_H + V_GAP) + NODE_H;
          const y2 = TOP_PAD + to.index * (NODE_H + V_GAP);
          return (
            <g key={`edge-${i}`} data-testid="pyexec-depgraph-edge">
              <line x1={x} y1={y1} x2={x} y2={y2} stroke="currentColor" strokeWidth={1.5} className="text-body-faint" />
              <text
                x={x + 6}
                y={(y1 + y2) / 2 + 3}
                className="fill-current text-[9px] text-body-faint"
              >
                {edge.variables.join(', ')}
              </text>
            </g>
          );
        })}
        {/* 步骤节点（顺序即流内顺序；键盘焦点在节点间上下移动）。 */}
        {graph.nodes.map((node, i) => {
          const y = TOP_PAD + i * (NODE_H + V_GAP);
          const label = t('graph.nodeAria', {
            index: i + 1,
            vars: node.bound_variables.join(', '),
          });
          return (
            <g
              key={node.step_id}
              data-node-index={i}
              tabIndex={0}
              role="button"
              aria-label={label}
              data-testid="pyexec-depgraph-node"
              className="cursor-default outline-none focus:ring-2"
              onKeyDown={(e) => onKeyDown(e, i)}
            >
              <rect
                x={24}
                y={y}
                width={NODE_W}
                height={NODE_H}
                rx={6}
                className="fill-surface-sunken stroke-edge-subtle"
                strokeWidth={1}
              />
              <text x={34} y={y + 18} className="fill-current text-[11px] text-body">
                {i + 1}. {node.label}
              </text>
              <text x={34} y={y + 34} className="fill-current text-[9px] text-body-faint">
                {node.bound_variables.length > 0
                  ? t('graph.binds', { vars: node.bound_variables.join(', ') })
                  : ''}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
