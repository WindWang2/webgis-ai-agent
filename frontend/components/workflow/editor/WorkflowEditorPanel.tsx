'use client';
/**
 * WorkflowEditorPanel — zero-dependency DAG editor over the persisted
 * workflow recipe (ADR-0317).
 *
 * Canvas: one SVG layer for dependency edges + absolutely-positioned HTML
 * nodes exposed as `option`s of one single-select `listbox`: Tab reaches the
 * selected/first node, arrow keys move focus to the nearest node, Delete
 * removes the selected step (edges cascade), Enter opens the parameter form.
 * Connection is port-to-port via
 * two real buttons per node (output → input), so edge editing is fully
 * keyboard operable. Layout comes from the pure `layeredLayout` of
 * `lib/workflow/model-graph.ts` (read-only reuse).
 *
 * Data flow is host-injected (same contract as `run-inspector`): the panel
 * never fetches; `onSave`/`onRun`/`onBack` come from the workspace host and
 * the host renders the existing run-inspector via `runInspector` slot once a
 * run exists.
 */
import { useEffect, useMemo, useRef, useState } from 'react';

import { Workflow, Play, ArrowLeft, X } from 'lucide-react';

import { useT } from '@/lib/i18n/useT';
import {
  applyParamValue,
  connectSteps,
  graphOfDocument,
  paramSchemaOf,
  removeStep,
  stepSummary,
} from '@/lib/workflow/workflow-compiler';
import type {
  EditorDocument,
  ParamSchema,
  WorkflowRecord,
} from '@/lib/workflow/types';
import { editorDocumentOf } from '@/lib/workflow/workflow-compiler';

export interface WorkflowEditorPanelProps {
  workflow: WorkflowRecord;
  loading?: boolean;
  saveBusy?: boolean;
  saveError?: string | null;
  /** P3-5：base_revision 过期（409）→「有更新版本」提示 + 重载入口。 */
  saveConflict?: boolean;
  onReloadConflict?: () => void;
  /** Existing run-inspector rendered by the host once a run is present. */
  runInspector?: React.ReactNode;
  onSave: (graph: ReturnType<typeof graphOfDocument>, name: string) => Promise<boolean> | void;
  onRun: () => void;
  onBack: () => void;
}

const NODE_W = 160;
const NODE_H = 44;

export function WorkflowEditorPanel(props: WorkflowEditorPanelProps) {
  const t = useT('workflowEditor');
  const { workflow, loading, saveBusy, saveError, saveConflict, onReloadConflict, runInspector, onSave, onRun, onBack } = props;
  const initial = useMemo(() => editorDocumentOf(workflow), [workflow]);
  const [doc, setDoc] = useState<EditorDocument>(initial);
  const [name, setName] = useState(workflow.name);
  const [selectedId, setSelectedId] = useState<string>('');
  const [paramOpen, setParamOpen] = useState(false);
  const [connectFrom, setConnectFrom] = useState<string>('');
  const [savedOk, setSavedOk] = useState(false);
  const nodeRefs = useRef<Record<string, HTMLDivElement | null>>({});
  // review P3-1（ADR-0324）：保存开始后用户键入不被完成回调覆盖。
  // 快照在保存开始时定格（doc + name），由 reset effect 消费裁决（顺序无关
  // ——不依赖保存 promise 的续延先于 effect 执行）：同 workflow 的服务端
  // 副本到达时任一字段漂移 → 保留本地键入；无漂移 → 采纳服务端副本。
  // 切到**另一个** workflow 则无条件全量重置（导航语义，键入属旧工作流）。
  const docAtSaveStartRef = useRef<EditorDocument | null>(null);
  const nameAtSaveStartRef = useRef<string | null>(null);
  const docRef = useRef(doc);
  docRef.current = doc;
  // 导航重置用的最新投影（deps 有意限定 workflow.id，见下）。
  const initialRef = useRef(initial);
  initialRef.current = initial;
  const nameRef = useRef(workflow.name);
  nameRef.current = workflow.name;

  useEffect(() => {
    // 切到另一个 workflow：无条件全量重置（键入属旧工作流）；同一 workflow
    // 的服务端副本更新由下方合并 effect 依快照裁决，故 deps 限定 id。
    docAtSaveStartRef.current = null;
    nameAtSaveStartRef.current = null;
    setDoc(initialRef.current);
    setName(nameRef.current);
    setSelectedId('');
    setParamOpen(false);
    setConnectFrom('');
    setSavedOk(false);
  }, [workflow.id]);

  useEffect(() => {
    // 保存开始后用户键入过（文档或名称漂移）→ 保留本地两者，只消费快照。
    const drifted =
      (docAtSaveStartRef.current !== null && docRef.current !== docAtSaveStartRef.current) ||
      (nameAtSaveStartRef.current !== null && nameRef.current !== nameAtSaveStartRef.current);
    if (drifted) {
      docAtSaveStartRef.current = null;
      nameAtSaveStartRef.current = null;
      return;
    }
    docAtSaveStartRef.current = null;
    nameAtSaveStartRef.current = null;
    setDoc(initial);
    setName(workflow.name);
    setSelectedId('');
    setParamOpen(false);
    setConnectFrom('');
    setSavedOk(false);
  }, [initial, workflow.name]);

  const selected = doc.steps.find((s) => s.stepId === selectedId) ?? null;
  const paramFields = useMemo(
    () => (selected ? paramSchemaOf(selected, workflow.inputsSchema) : []),
    [selected, workflow.inputsSchema],
  );

  const pos = (id: string) => doc.positions[id] ?? { x: 24, y: 24 };
  const center = (id: string) => {
    const p = pos(id);
    return { x: p.x + NODE_W / 2, y: p.y + NODE_H / 2 };
  };

  function focusNeighbor(currentId: string, dx: number, dy: number) {
    const cur = center(currentId);
    let best: string | null = null;
    let bestScore = Infinity;
    for (const step of doc.steps) {
      if (step.stepId === currentId) continue;
      const c = center(step.stepId);
      const ddx = c.x - cur.x;
      const ddy = c.y - cur.y;
      if (dx !== 0 && Math.sign(ddx) !== dx) continue;
      if (dy !== 0 && Math.sign(ddy) !== dy) continue;
      const score = Math.abs(ddx) + Math.abs(ddy);
      if (score < bestScore) {
        bestScore = score;
        best = step.stepId;
      }
    }
    if (best) {
      setSelectedId(best);
      nodeRefs.current[best]?.focus();
    }
  }

  function handleNodeKeyDown(event: React.KeyboardEvent, stepId: string) {
    switch (event.key) {
      case 'ArrowRight':
        event.preventDefault();
        focusNeighbor(stepId, 1, 0);
        break;
      case 'ArrowLeft':
        event.preventDefault();
        focusNeighbor(stepId, -1, 0);
        break;
      case 'ArrowDown':
        event.preventDefault();
        focusNeighbor(stepId, 0, 1);
        break;
      case 'ArrowUp':
        event.preventDefault();
        focusNeighbor(stepId, 0, -1);
        break;
      case 'Delete':
      case 'Backspace':
        event.preventDefault();
        setDoc((d) => removeStep(d, stepId));
        if (connectFrom === stepId) setConnectFrom('');
        if (selectedId === stepId) {
          setSelectedId('');
          setParamOpen(false);
        }
        {
          // review P2-4：焦点节点被删后焦点回落到相邻节点（不死到 body）。
          const neighbor = nearestNeighborId(stepId);
          if (neighbor) {
            setSelectedId(neighbor);
            nodeRefs.current[neighbor]?.focus();
          }
        }
        break;
      case 'Enter':
        event.preventDefault();
        setSelectedId(stepId);
        setParamOpen(true);
        break;
      default:
        break;
    }
  }

  function nearestNeighborId(stepId: string): string {
    const cur = center(stepId);
    let best: string | null = null;
    let bestScore = Infinity;
    for (const step of doc.steps) {
      if (step.stepId === stepId) continue;
      const c = center(step.stepId);
      const score = Math.abs(c.x - cur.x) + Math.abs(c.y - cur.y);
      if (score < bestScore) {
        bestScore = score;
        best = step.stepId;
      }
    }
    return best ?? '';
  }

  async function handleSave() {
    setSavedOk(false);
    docAtSaveStartRef.current = docRef.current;
    nameAtSaveStartRef.current = nameRef.current;
    // 编译溯源（compilation metadata）透传保留——编辑器不抹证据（review P2-5）。
    const ok = await onSave(graphOfDocument(docRef.current, workflow.graphSpec.metadata), name);
    setSavedOk(ok === true);
  }

  if (loading) {
    return (
      <div className="space-y-3" data-testid="workflow-editor-loading">
        <p className="text-micro text-ink-muted">{t('loading')}</p>
      </div>
    );
  }

  return (
    <div className="space-y-3" data-testid="workflow-editor">
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={onBack}
          className="flex items-center gap-1 text-micro text-ink-secondary hover:underline"
        >
          <ArrowLeft size={12} aria-hidden /> {t('back')}
        </button>
        <span className="text-micro text-ink-muted">v{workflow.version}</span>
      </div>

      <div>
        <label htmlFor="wf-editor-name" className="text-micro text-ink-secondary">
          {t('name.label')}
        </label>
        <input
          id="wf-editor-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="mt-0.5 w-full rounded-sm border border-edge-subtle bg-surface-sunken px-2.5 py-1.5 text-meta text-ink focus:outline-none focus:ring-1 focus:ring-status-accent"
        />
      </div>

      <div
        role="application"
        aria-label={t('canvas.label', { nodeCount: doc.steps.length, edgeCount: doc.edges.length })}
        data-testid="workflow-editor-canvas"
        className="relative overflow-auto rounded-sm border border-edge-subtle bg-surface-sunken"
        style={{ height: 280 }}
      >
        <svg
          className="pointer-events-none absolute inset-0 h-full w-full"
          aria-hidden
          focusable="false"
        >
          {doc.edges.map((edge) => {
            const from = center(edge.from);
            const to = center(edge.to);
            const x1 = from.x + NODE_W / 2 - 6;
            const y1 = from.y;
            const x2 = to.x - NODE_W / 2 + 6;
            const y2 = to.y;
            const mid = (x1 + x2) / 2;
            return (
              <path
                key={`${edge.from}->${edge.to}`}
                d={`M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`}
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                className="text-edge-strong"
                data-testid={`wf-edge-${edge.from}-${edge.to}`}
              />
            );
          })}
        </svg>
        {/* 节点选择语义是单选 listbox/option，而不是开关。端口按钮保持
            在 listbox 外部（下方兄弟层），避免 option 内嵌交互元素。 */}
        <div
          role="listbox"
          aria-label={t('canvas.label', { nodeCount: doc.steps.length, edgeCount: doc.edges.length })}
          className="absolute inset-0"
        >
          {doc.steps.map((step, index) => {
            const p = pos(step.stepId);
            const isSelected = step.stepId === selectedId;
            return (
              <div
                key={step.stepId}
                ref={(el) => {
                  nodeRefs.current[step.stepId] = el;
                }}
                role="option"
                tabIndex={isSelected || (!selectedId && index === 0) ? 0 : -1}
                aria-label={t('node.label', {
                  tool: step.toolName,
                  args: stepSummary(step) || t('node.noArgs'),
                })}
                aria-selected={isSelected}
                data-testid={`wf-node-${step.stepId}`}
                onClick={(event) => {
                  setSelectedId(step.stepId);
                  setParamOpen(false);
                  // roving tabindex 下未选项是 -1；显式聚焦保证鼠标路径后
                  // Delete/方向键仍作用于刚选中的节点。
                  event.currentTarget.focus();
                }}
                onKeyDown={(e) => handleNodeKeyDown(e, step.stepId)}
                className={`absolute cursor-pointer rounded-md border bg-surface-raised px-2 py-1 text-left shadow-sm transition-colors ${
                  isSelected ? 'border-status-accent ring-1 ring-status-accent' : 'border-edge-subtle'
                }`}
                style={{ left: p.x, top: p.y, width: NODE_W, minHeight: NODE_H }}
              >
                <div className="flex items-center gap-1 text-caption font-semibold text-ink">
                  <Workflow size={11} aria-hidden />
                  <span className="truncate">{step.toolName}</span>
                </div>
                <div className="truncate text-micro text-ink-muted">
                  {stepSummary(step) || t('node.noArgs')}
                </div>
                <span className="absolute -top-2 -left-1 rounded-sm bg-surface-panel px-1 text-[9px] text-ink-muted">
                  {index + 1}
                </span>
              </div>
            );
          })}
        </div>
        {/* 端口是节点 listbox 外部的兄弟按钮（review P2-7：option 内不嵌套
            交互元素），绝对定位到节点左右边缘。 */}
        {doc.steps.map((step) => {
          const p = pos(step.stepId);
          const portY = p.y + NODE_H / 2 - 8;
          const isConnectSource = connectFrom === step.stepId;
          return (
            <div key={`ports-${step.stepId}`}>
              {/* Output port → start a connection. */}
              <button
                type="button"
                aria-label={t('port.out', { step: step.toolName })}
                data-testid={`wf-port-out-${step.stepId}`}
                onClick={() => setConnectFrom(isConnectSource ? '' : step.stepId)}
                className={`absolute z-10 h-4 w-4 rounded-full border text-[8px] leading-none ${
                  isConnectSource
                    ? 'border-status-accent bg-status-accent text-ink-on-accent'
                    : 'border-edge-strong bg-surface-panel text-ink-muted'
                }`}
                style={{ left: p.x + NODE_W - 8, top: portY }}
              >
                →
              </button>
              {/* Input port → complete the pending connection. */}
              <button
                type="button"
                aria-label={t('port.in', { step: step.toolName })}
                data-testid={`wf-port-in-${step.stepId}`}
                onClick={() => {
                  if (connectFrom && connectFrom !== step.stepId) {
                    setDoc((d) => connectSteps(d, connectFrom, step.stepId));
                    setConnectFrom('');
                  }
                }}
                className="absolute z-10 h-4 w-4 rounded-full border border-edge-strong bg-surface-panel text-[8px] leading-none text-ink-muted"
                style={{ left: p.x - 8, top: portY }}
              >
                ←
              </button>
            </div>
          );
        })}
      </div>
      {connectFrom !== '' && (
        <p className="text-micro text-ink-secondary" aria-live="polite">
          {t('connect.pending')}
        </p>
      )}

      {selected && paramOpen && (
        <section
          aria-labelledby="wf-param-heading"
          data-testid="workflow-editor-params"
          className="space-y-2 rounded-sm border border-edge-subtle bg-surface-raised p-2"
        >
          <div className="flex items-center justify-between">
            <h3
              id="wf-param-heading"
              className="text-micro font-semibold uppercase tracking-wide text-ink-muted"
            >
              {t('param.title', { tool: selected.toolName })}
            </h3>
            <button
              type="button"
              aria-label={t('param.close')}
              onClick={() => setParamOpen(false)}
              className="text-ink-muted hover:text-ink"
            >
              <X size={12} aria-hidden />
            </button>
          </div>
          {paramFields.length === 0 && (
            <p className="text-micro text-ink-muted">{t('param.empty')}</p>
          )}
          {paramFields.map((field) => (
            <ParamField
              key={field.key}
              field={field}
              stepId={selected.stepId}
              disabled={saveBusy}
              onChange={(key, value) => {
                setDoc((d) => ({
                  ...d,
                  steps: d.steps.map((s) =>
                    s.stepId === selected.stepId ? applyParamValue(s, key, value) : s,
                  ),
                }));
              }}
            />
          ))}
        </section>
      )}

      {saveConflict && (
        <p
          role="alert"
          data-testid="workflow-editor-conflict"
          className="flex items-center justify-between gap-2 rounded-sm border border-status-danger px-2 py-1 text-micro text-status-danger"
        >
          <span>{t('saveConflict')}</span>
          {onReloadConflict && (
            <button
              type="button"
              data-testid="workflow-editor-conflict-reload"
              onClick={onReloadConflict}
              className="shrink-0 rounded-sm border border-status-danger px-1.5 py-0.5 text-micro text-status-danger hover:opacity-80"
            >
              {t('retry')}
            </button>
          )}
        </p>
      )}

      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={handleSave}
          disabled={saveBusy}
          data-testid="workflow-editor-save"
          className="rounded-sm bg-status-accent px-2.5 py-1 text-meta font-medium text-ink-on-accent hover:opacity-90 disabled:opacity-60"
        >
          {t('save')}
        </button>
        <button
          type="button"
          onClick={onRun}
          data-testid="workflow-editor-run"
          className="flex items-center gap-1 rounded-sm border border-edge-subtle px-2.5 py-1 text-meta text-ink-secondary hover:bg-surface-sunken"
        >
          <Play size={12} aria-hidden /> {t('run')}
        </button>
        <span aria-live="polite" className="text-micro text-ink-muted" data-testid="workflow-editor-status">
          {saveError ? saveError : savedOk ? t('savedOk') : ''}
        </span>
      </div>

      {runInspector && (
        <section aria-labelledby="wf-editor-run-heading" data-testid="workflow-editor-run-inspector">
          <h3
            id="wf-editor-run-heading"
            className="text-micro font-semibold uppercase tracking-wide text-ink-muted"
          >
            {t('runSection')}
          </h3>
          {runInspector}
        </section>
      )}
    </div>
  );
}

function ParamField(props: {
  field: ParamSchema;
  stepId: string;
  disabled?: boolean;
  onChange: (key: string, value: string | number | boolean) => void;
}) {
  const { field, stepId, disabled, onChange } = props;
  const inputId = `wf-param-${stepId}-${field.key}`;
  const label = (
    <label htmlFor={inputId} className="text-micro text-ink-secondary">
      {field.label}
    </label>
  );
  if (field.kind === 'boolean') {
    return (
      <div className="flex items-center gap-2">
        <input
          id={inputId}
          type="checkbox"
          checked={field.default}
          disabled={disabled}
          onChange={(e) => onChange(field.key, e.target.checked)}
        />
        {label}
      </div>
    );
  }
  if (field.kind === 'number') {
    return (
      <div className="space-y-0.5">
        {label}
        <input
          id={inputId}
          type="number"
          value={field.default}
          disabled={disabled}
          onChange={(e) => onChange(field.key, e.target.value === '' ? '' : Number(e.target.value))}
          className="w-full rounded-sm border border-edge-subtle bg-surface-sunken px-2 py-1 text-meta text-ink focus:outline-none focus:ring-1 focus:ring-status-accent"
        />
      </div>
    );
  }
  return (
    <div className="space-y-0.5">
      {label}
      <input
        id={inputId}
        type="text"
        value={field.default}
        disabled={disabled}
        onChange={(e) => onChange(field.key, e.target.value)}
        className="w-full rounded-sm border border-edge-subtle bg-surface-sunken px-2 py-1 text-meta text-ink focus:outline-none focus:ring-1 focus:ring-status-accent"
      />
    </div>
  );
}
