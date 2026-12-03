'use client';

/**
 * G34 纸面版式工作台的**shell 级挂载点**（GOAL-20261130-04）。
 *
 * 为什么不放在 MapStudioTab 原位渲染：context-panel 的 <aside> 带
 * `transform: translateX(0)`（滑入动画终态）+ fixed + z-40 —— transform
 * 祖先会把 `position:fixed` 模态困进 z-40 的本地层叠上下文，地图面板
 * （根层叠上下文，z-50 层）的 chrome 会盖住模态右半区域，实测 hit-test
 * 命中 map legend-stack，模态中部不可交互。React portal（body /
 * documentElement）能修层叠，但本应用 React 委托只覆盖原始挂载树
 * （hydrateRoot(document)），portal 内容的 onClick 全部失效（journey
 * 探针实测）——因此把**渲染点上移到 shell 层**：同一棵 React 树的
 * inline 内容（委托正常）+ aside 之外的 DOM 位置（层叠正常）。
 *
 * 开关状态是模块级单例（useSyncExternalStore 范式）；MapStudioTab 只调
 * `openPrintLayoutWorkbench()`，宿主在 shell 层渲染同一份模态标记。
 */
import { useEffect, useRef, useSyncExternalStore } from 'react';

import { PrintLayoutPanel } from '@/components/workbench/print-layout-panel';
import { useDialogFocus } from '@/lib/hooks/use-dialog-focus';
import { apiFetch } from '@/lib/api/transport';
import {
  getMapSpecSessionCursor, subscribeMapSpecLive,
} from '@/lib/mapspec/session-cursor';
import { useT } from '@/lib/i18n/useT';

let workbenchOpen = false;
let activeContext: { sessionId: string | undefined; ownerToken: string | null } | null = null;
const listeners = new Set<() => void>();

function emit() {
  listeners.forEach((l) => l());
}

export function openPrintLayoutWorkbench() {
  const cursor = getMapSpecSessionCursor();
  activeContext = { sessionId: cursor.sessionId, ownerToken: cursor.ownerToken };
  workbenchOpen = true;
  emit();
}

function clearActiveAuthorContext() {
  const active = activeContext;
  activeContext = null;
  if (!active?.sessionId) return;
  const current = getMapSpecSessionCursor();
  // A token can attach after the session is bound. Prefer the fresh token for
  // the same session, but never clear the newly selected session by mistake.
  const ownerToken = current.sessionId === active.sessionId
    ? current.ownerToken : active.ownerToken;
  void apiFetch<Record<string, unknown>>(
    `/api/v1/print-layout/author-context?session_id=${encodeURIComponent(active.sessionId)}`,
    { method: 'DELETE', ownerToken, label: 'Print layout author context cleanup' },
  ).catch(() => { /* cleanup is best-effort; server TTL/eviction remains fallback */ });
}

export function closePrintLayoutWorkbench() {
  clearActiveAuthorContext();
  workbenchOpen = false;
  emit();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

function getSnapshot() {
  return workbenchOpen;
}

function getSessionId() {
  return getMapSpecSessionCursor().sessionId;
}

function getServerSessionId() {
  return undefined;
}

export function usePrintLayoutWorkbenchOpen() {
  return useSyncExternalStore(subscribe, getSnapshot, () => false);
}

/** shell 级宿主：在 app/page 挂载一次；打开时渲染工作台模态。 */
export function PrintLayoutWorkbenchHost() {
  const open = usePrintLayoutWorkbenchOpen();
  const sessionId = useSyncExternalStore(
    subscribeMapSpecLive, getSessionId, getServerSessionId);
  const t = useT();
  const modalRef = useRef<HTMLDivElement | null>(null);
  useDialogFocus({ open, containerRef: modalRef, onEscape: closePrintLayoutWorkbench });

  // The shell survives session changes. Never carry an authoring draft or a
  // published author context from session A into session B.
  useEffect(() => {
    if (open && activeContext && activeContext.sessionId !== sessionId) {
      closePrintLayoutWorkbench();
    }
  }, [open, sessionId]);

  // Route teardown unmounts the shell without clicking Close.
  useEffect(() => () => {
    clearActiveAuthorContext();
    workbenchOpen = false;
    emit();
  }, []);

  // Click 桥：本应用 React 的 click 委托只覆盖原始水合树——shell 级
  // 挂载的模态里，可信（CDP/用户）click 事件不会派发给面板按钮的
  // onClick（journey 探针实测；程序化 element.click() 与键盘激活正常）。
  // 桥把可信 click 重放为元素自身的激活（untrusted click，React 可见），
  // 循环由 isTrusted 守卫截断；键盘激活（detail=0、untrusted）原样直通。
  useEffect(() => {
    if (!open) return undefined;
    const bridged = new WeakSet<MouseEvent>();
    const bridge = (ev: MouseEvent) => {
      if (!ev.isTrusted || bridged.has(ev)) return;
      const target = ev.target as HTMLElement | null;
      const modal = modalRef.current;
      if (!target || !modal || !modal.contains(target)) return;
      const activator = target.closest('button, [role="button"]');
      if (!activator || !(activator instanceof HTMLElement)) return;
      ev.preventDefault();
      ev.stopPropagation();
      // 注意：必须用 element.click()（HTML 激活路径）——dispatchEvent(
      // MouseEvent) 的合成 click React 不响应（journey 探针实证）。
      activator.click();
    };
    document.addEventListener('click', bridge, true);
    return () => document.removeEventListener('click', bridge, true);
  }, [open]);

  if (!open) return null;
  return (
    <div ref={modalRef}
         className="fixed inset-0 z-[80] flex items-center justify-center bg-black/60 p-4"
         role="dialog" aria-modal="true"
         aria-label={t('workbench.printLayout.title')}
         data-testid="print-layout-modal">
      <div className="flex h-[92vh] w-[94vw] flex-col overflow-hidden rounded-lg border border-edge-subtle bg-surface-overlay shadow-2xl">
        <PrintLayoutPanel onClose={() => closePrintLayoutWorkbench()} />
      </div>
    </div>
  );
}
