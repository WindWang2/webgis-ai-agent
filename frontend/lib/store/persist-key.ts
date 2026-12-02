/**
 * Isomorphic home for the hud-store persist key.
 *
 * MUST stay a plain (non-"use client") module: app/layout.tsx embeds this
 * value into the inline no-flash theme bootstrap, and layout runs as a React
 * Server Component — importing any value from a "use client" module there
 * silently yields `undefined` at SSR (the RSC boundary only carries component
 * references), which turned the bootstrap into `localStorage.getItem(undefined)`
 * and made dark-mode flash white on every reload (caught by journey 5,
 * quality-e2e-v9). Import the key from here in both places.
 *
 * F-FE-04: appearance (theme / fontSize / accentColor) stays on this
 * unscoped key so the layout bootstrap can read it before auth is known.
 * Account-bound fields are stored under `accountPersistKey(userId)`.
 */
export const PERSIST_KEY = 'geoagent-settings';

export const ANONYMOUS_PERSIST_USER = 'anonymous';

/** Fields that may remain unscoped across accounts (first-paint appearance). */
export const APPEARANCE_PERSIST_KEYS = ['theme', 'fontSize', 'accentColor'] as const;

/** Account-bound fields: skills, RAG/LLM endpoints, basemap, workbench layout. */
export const ACCOUNT_PERSIST_KEYS = [
  'skills',
  'ragConfig',
  'llmConfigFull',
  'baseLayer',
  'sidebarWidth',
  'leftPanelOpen',
  'activeLeftTab',
  'is3D',
  'mode',
  'modeActiveTab',
  'rightDockWidth',
  'bottomDockHeight',
  'dockPlacements',
  'rightDock',
  'bottomDock',
] as const;

export type AppearancePersistKey = (typeof APPEARANCE_PERSIST_KEYS)[number];
export type AccountPersistKey = (typeof ACCOUNT_PERSIST_KEYS)[number];

/** Persist key for account-bound HUD settings (`geoagent-settings:anonymous` when signed out). */
export function accountPersistKey(userId?: string | null): string {
  const id = typeof userId === 'string' && userId.trim() ? userId.trim() : ANONYMOUS_PERSIST_USER;
  return `${PERSIST_KEY}:${id}`;
}
