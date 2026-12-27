import { create } from 'zustand';
import { onAuthIdentityLeft } from '@/lib/auth/tokenStore';

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: Date | number | null;
  isThinking?: boolean;
  charts?: unknown[];
  resultId?: string;
  plan?: unknown;
  toolCalls?: unknown[];
  /** G36（ADR-0291）：用户消息的视觉附件（乐观 chips/回执/恢复三态）。 */
  attachments?: import('@/lib/chat/message-reducer').VisualAttachmentView[];
  [key: string]: unknown;
}

export interface ChatStoreState {
  messages: ChatMessage[];
  streamingToken: string;
  setMessages: (messages: ChatMessage[] | ((prev: ChatMessage[]) => ChatMessage[])) => void;
  setStreamingToken: (token: string) => void;
  clearMessages: () => void;
}

/**
 * FRONT-05: Dedicated chat store to decouple streaming token and chat message
 * state from the page root component (Home), avoiding 60fps subtree re-renders
 * during token streaming.
 */
export const useChatStore = create<ChatStoreState>((set) => ({
  messages: [],
  streamingToken: '',
  setMessages: (updater) =>
    set((state) => ({
      messages: typeof updater === 'function' ? updater(state.messages) : updater,
    })),
  setStreamingToken: (token) => set({ streamingToken: token }),
  clearMessages: () => set({ messages: [], streamingToken: '' }),
}));

// R5 F230: logout / account switch (and the cross-tab equivalent) must not
// leave the previous identity's transcript or in-flight stream in memory.
// Registered at module load so it runs even if the chat UI is unmounted.
if (typeof window !== 'undefined') {
  onAuthIdentityLeft(() => {
    useChatStore.getState().clearMessages();
  });
}
