/**
 * Chat Message Types
 */

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: number;
}

export interface ChatSession {
  id: string;
  title: string;
  messages: ChatMessage[];
  createdAt: number;
  updatedAt: number;
}
/** 会话恢复 GET /chat/sessions/{id} 中单条消息的防御投影（P2 any 清理
 * 2026-12-03：字段清单即 use-workspace-session.ts 恢复映射消费的键；
 * 全可选 —— 服务端缺字段时走既有的 `??` 回退，不引入新的硬失败面）。 */
export interface SessionAttachmentRecord {
  evidence_id?: string | number;
  source_type?: string;
  label?: unknown;
  mapspec_revision?: number | null;
  viewport_hash?: unknown;
  status?: string;
  reason?: unknown;
}

export interface SessionMessageRecord {
  id?: string;
  role?: string;
  content?: string;
  timestamp?: string | number;
  attachments?: SessionAttachmentRecord[];
  context_receipt?: unknown;
}
