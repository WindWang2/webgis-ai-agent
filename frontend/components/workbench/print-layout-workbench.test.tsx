import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  cursor: { sessionId: 's1' as string | undefined, ownerToken: 't1' as string | null },
  listeners: new Set<() => void>(),
  apiFetch: vi.fn(),
}));

vi.mock('@/lib/api/transport', () => ({ apiFetch: mocks.apiFetch }));
vi.mock('@/lib/i18n/useT', () => ({ useT: () => (key: string) => key }));
vi.mock('@/lib/mapspec/session-cursor', () => ({
  getMapSpecSessionCursor: () => mocks.cursor,
  subscribeMapSpecLive: (listener: () => void) => {
    mocks.listeners.add(listener);
    return () => mocks.listeners.delete(listener);
  },
}));
vi.mock('./print-layout-panel', () => ({
  PrintLayoutPanel: ({ onClose }: { onClose?: () => void }) => (
    <button type="button" data-testid="panel-close" onClick={onClose}>close panel</button>
  ),
}));

import {
  closePrintLayoutWorkbench, openPrintLayoutWorkbench, PrintLayoutWorkbenchHost,
} from './print-layout-workbench';

function setSession(sessionId: string | undefined, ownerToken: string | null) {
  mocks.cursor.sessionId = sessionId;
  mocks.cursor.ownerToken = ownerToken;
  mocks.listeners.forEach((listener) => listener());
}

beforeEach(() => {
  mocks.cursor.sessionId = 's1';
  mocks.cursor.ownerToken = 't1';
  mocks.listeners.clear();
  mocks.apiFetch.mockReset();
  mocks.apiFetch.mockResolvedValue({ success: true });
});

afterEach(() => {
  cleanup();
  mocks.listeners.clear();
});

describe('PrintLayoutWorkbenchHost', () => {
  it('moves focus inside, traps Tab, closes on Escape, and restores the opener', async () => {
    render(<><button type="button">opener</button><PrintLayoutWorkbenchHost /></>);
    const opener = screen.getByRole('button', { name: 'opener' });
    opener.focus();
    act(() => openPrintLayoutWorkbench());
    expect(screen.getByTestId('print-layout-modal')).toBeTruthy();

    await waitFor(() => expect(document.activeElement?.closest('[data-testid="print-layout-modal"]')).toBeTruthy());
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement?.closest('[data-testid="print-layout-modal"]')).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByTestId('print-layout-modal')).toBeNull();
    expect(document.activeElement).toBe(opener);
    expect(mocks.apiFetch).toHaveBeenCalledWith(
      '/api/v1/print-layout/author-context?session_id=s1',
      expect.objectContaining({ method: 'DELETE', ownerToken: 't1' }),
    );
  });

  it('closes and clears the old context when session identity changes', () => {
    render(<PrintLayoutWorkbenchHost />);
    act(() => openPrintLayoutWorkbench());
    expect(screen.getByTestId('print-layout-modal')).toBeTruthy();
    act(() => setSession('s2', 't2'));
    expect(screen.queryByTestId('print-layout-modal')).toBeNull();
    expect(mocks.apiFetch).toHaveBeenCalledTimes(1);
    expect(mocks.apiFetch).toHaveBeenCalledWith(
      '/api/v1/print-layout/author-context?session_id=s1',
      expect.objectContaining({ method: 'DELETE', ownerToken: 't1' }),
    );
  });

  it('uses a newly attached owner token for the same session', () => {
    render(<PrintLayoutWorkbenchHost />);
    mocks.cursor.ownerToken = null;
    act(() => openPrintLayoutWorkbench());
    act(() => setSession('s1', 't1-late'));
    expect(screen.getByTestId('print-layout-modal')).toBeTruthy();
    act(() => closePrintLayoutWorkbench());
    expect(mocks.apiFetch).toHaveBeenCalledWith(
      '/api/v1/print-layout/author-context?session_id=s1',
      expect.objectContaining({ method: 'DELETE', ownerToken: 't1-late' }),
    );
  });

  it('clears author context and resets open state on unmount', () => {
    const view = render(<PrintLayoutWorkbenchHost />);
    act(() => openPrintLayoutWorkbench());
    view.unmount();
    expect(mocks.apiFetch).toHaveBeenCalledWith(
      '/api/v1/print-layout/author-context?session_id=s1',
      expect.objectContaining({ method: 'DELETE', ownerToken: 't1' }),
    );
    render(<PrintLayoutWorkbenchHost />);
    expect(screen.queryByTestId('print-layout-modal')).toBeNull();
  });
});
