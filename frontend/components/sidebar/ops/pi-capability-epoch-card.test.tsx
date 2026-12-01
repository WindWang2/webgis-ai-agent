import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

import { PiCapabilityEpochCard } from './pi-capability-epoch-card';

vi.mock('@/lib/i18n/useT', () => ({
  useT: () => (key: string) => key,
}));

const idleStatus = { lastFetchedAt: null, consecutiveErrors: 0, paused: false };

describe('PiCapabilityEpochCard', () => {
  it('renders worker states from the bounded digest projection', () => {
    render(
      <PiCapabilityEpochCard
        channel="live"
        status={idleStatus}
        digest={{
          pool: {
            worker_count: 2,
            hot_recycle_enabled: true,
            anchored_refresh_enabled: true,
            workers: [
              {
                worker: 0,
                alive: true,
                turn_in_flight: true,
                surface: { spawned: 'a', current: 'b', state: 'pending' },
                config: { spawned: 'a', current: 'a', state: 'up_to_date' },
              },
              {
                worker: 1,
                alive: false,
                turn_in_flight: false,
                surface: { spawned: '', current: '', state: 'unavailable' },
                config: { spawned: '', current: '', state: 'unavailable' },
              },
            ],
          },
          recent_transitions: [
            {
              at_unix: 1764500000,
              reason: 'extension:acme.epoch.activate',
              before_fp: 'aaaaaaaaaaaaaaaa',
              after_fp: 'bbbbbbbbbbbbbbbb',
              added: ['acme_epoch_synth_double'],
              removed: [],
              changed: [],
            },
          ],
        }}
      />,
    );
    expect(screen.getByTestId('ops-pi-capability-epoch')).toBeInTheDocument();
    expect(screen.getByTestId('pi-epoch-worker-0')).toHaveTextContent('pending');
    expect(screen.getByTestId('pi-epoch-worker-0')).toHaveTextContent('up_to_date');
    expect(screen.getByTestId('pi-epoch-worker-1')).toHaveTextContent('unavailable');
    // 变更历史可见（reason + 增删改计数）
    expect(screen.getByText('extension:acme.epoch.activate')).toBeInTheDocument();
    expect(screen.getByText('+1 −0 ~0')).toBeInTheDocument();
    // 指纹与内部值绝不出现在用户面
    expect(screen.queryByText('aaaaaaaaaaaaaaaa')).not.toBeInTheDocument();
  });

  it('renders honest empty state when the backend section is absent', () => {
    render(
      <PiCapabilityEpochCard channel="live" status={idleStatus} digest={null} />,
    );
    expect(screen.getByTestId('ops-pi-capability-epoch')).toBeInTheDocument();
    expect(screen.getByText('probing')).toBeInTheDocument();
    expect(screen.queryByTestId('pi-epoch-worker-0')).not.toBeInTheDocument();
  });

  it('renders the unavailable message on channel error', () => {
    render(
      <PiCapabilityEpochCard
        channel="error"
        status={{ lastFetchedAt: null, consecutiveErrors: 2, paused: false }}
        digest={null}
      />,
    );
    expect(screen.getByText('piEpochDigestUnavailable')).toBeInTheDocument();
  });

  it('renders the permission state for non-admin viewers', () => {
    render(
      <PiCapabilityEpochCard channel="admin-required" status={idleStatus} digest={null} />,
    );
    expect(screen.getByText('requiresAdminPermission')).toBeInTheDocument();
    expect(screen.queryByText('probing')).not.toBeInTheDocument();
  });

});
