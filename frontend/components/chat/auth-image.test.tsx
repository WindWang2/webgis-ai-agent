/**
 * AuthImage — F232 匿名会话 ownerToken 透传测试。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, waitFor } from '@testing-library/react';

const apiFetchBlobMock = vi.fn();
vi.mock('@/lib/api/transport', () => ({
  apiFetchBlob: (...args: unknown[]) => apiFetchBlobMock(...args),
  describeApiError: (_err: unknown, fallback: string) => fallback,
}));
vi.mock('@/lib/api/authenticated-download', () => ({
  isProtectedDownloadUrl: (url: string) => typeof url === 'string' && url.includes('/api/v1/export/download/'),
}));
vi.mock('@/lib/api/first-party', () => ({
  isFirstPartyUrl: (url: string) => typeof url === 'string' && !url.startsWith('https://'),
  toApiPath: (url: string) => {
    const u = new URL(url, 'http://localhost:8000');
    return u.pathname + u.search;
  },
}));
vi.mock('@/lib/i18n/useT', () => ({ useT: () => (key: string) => key }));

import { AuthImage } from './auth-image';
import { setSessionIdentity } from '@/lib/store/session-identity';

beforeEach(() => {
  apiFetchBlobMock.mockReset();
  apiFetchBlobMock.mockResolvedValue({ blob: new Blob(['img'], { type: 'image/png' }), filename: null });
  setSessionIdentity(undefined, undefined);
});

describe('AuthImage — F232 ownerToken', () => {
  it('匿名会话 ownerToken 随受保护下载透传', async () => {
    setSessionIdentity('sess-1', 'owner-tok');
    const createSpy = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:img');
    try {
      render(<AuthImage src="/api/v1/export/download/map.png" alt="地图" />);
      await waitFor(() =>
        expect(apiFetchBlobMock).toHaveBeenCalledWith(
          '/api/v1/export/download/map.png',
          { ownerToken: 'owner-tok' },
        ),
      );
    } finally {
      createSpy.mockRestore();
    }
  });

  it('无 ownerToken 时保持单参调用（既有契约）', async () => {
    const createSpy = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:img');
    try {
      render(<AuthImage src="/api/v1/export/download/map.png" alt="地图" />);
      await waitFor(() =>
        expect(apiFetchBlobMock).toHaveBeenCalledWith('/api/v1/export/download/map.png'),
      );
      expect(apiFetchBlobMock.mock.calls[0]).toHaveLength(1);
    } finally {
      createSpy.mockRestore();
    }
  });
});
