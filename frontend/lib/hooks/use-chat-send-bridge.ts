'use client';

import { create } from 'zustand';

/**
 * 面板 → 对话发送桥（GOAL-20261128-04）。
 *
 * 视图历史面板的「按此范围分析」需要把一条结构化消息交给既有对话链路
 * （ContextPanel 持有 onSend）。桥是**注册面**不是第二发送通道：ContextPanel
 * 挂载时注册真实 onSend，卸载时注销；无注册（对话面未挂载）时 trySend
 * 如实返回 false（调用方给诚实反馈，不假装已发送）。
 */
interface ChatSendBridgeState {
  send: ((text: string) => void) | null;
  registerSend: (send: ((text: string) => void) | null) => void;
}

export const useChatSendBridge = create<ChatSendBridgeState>((set) => ({
  send: null,
  registerSend: (send) => set({ send }),
}));

/** 面板侧入口：有注册链路才发送；返回是否真的交给了对话链路。 */
export function trySendChatMessage(text: string): boolean {
  const send = useChatSendBridge.getState().send;
  if (!send) return false;
  send(text);
  return true;
}
