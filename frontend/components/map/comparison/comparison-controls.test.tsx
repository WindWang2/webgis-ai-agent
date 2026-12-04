/** ComparisonControls 用户操作合同测试（GOAL-20261201-06 WP09）。 */
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ComparisonControls, type ComparisonControlsProps } from './comparison-controls';
import { ComparabilityBadge } from './comparability-badge';

function props(overrides: Partial<ComparisonControlsProps> = {}): ComparisonControlsProps {
  return {
    kind: 'side-by-side',
    primaryName: 'Schools 2025',
    secondaryName: 'Schools 2020',
    sync: { pan: true, zoom: true, bearing: false, pitch: true, time: false },
    time: { mode: 'independent', frame_id: 'f-2020' },
    timeFrames: [{ id: 'f-2020', label: '2020' }, { id: 'f-2025', label: '2025' }],
    scenes: [{ scene_ref_id: 'mcn-1', label: 'Before/after' }],
    onKind: vi.fn(), onSync: vi.fn(), onSwap: vi.fn(), onResetCamera: vi.fn(),
    onFitCommonExtent: vi.fn(), onTime: vi.fn(), onSaveScene: vi.fn(),
    onRestoreScene: vi.fn(), onClose: vi.fn(),
    ...overrides,
  };
}

describe('ComparisonControls', () => {
  it('渲染双窗格身份、五维开关、时相与命名现场', () => {
    render(<ComparisonControls {...props()} />);
    expect(screen.getByText('Schools 2025')).toBeInTheDocument();
    expect(screen.getByText('Schools 2020')).toBeInTheDocument();
    expect(screen.getByTestId('comparison-sync-pan')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('comparison-sync-bearing')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByTestId('comparison-time-select')).toHaveValue('f-2020');
    expect(screen.getByTestId('comparison-scene-select')).toBeEnabled();
  });

  it('按钮回调走同一合同；同步维度可独立切换', () => {
    const p = props();
    render(<ComparisonControls {...p} />);
    fireEvent.click(screen.getByTestId('comparison-swap'));
    fireEvent.click(screen.getByTestId('comparison-reset-camera'));
    fireEvent.click(screen.getByTestId('comparison-fit-extent'));
    fireEvent.click(screen.getByTestId('comparison-exit'));
    fireEvent.click(screen.getByTestId('comparison-sync-bearing'));
    expect(p.onSwap).toHaveBeenCalledTimes(1);
    expect(p.onResetCamera).toHaveBeenCalledTimes(1);
    expect(p.onFitCommonExtent).toHaveBeenCalledTimes(1);
    expect(p.onClose).toHaveBeenCalledTimes(1);
    expect(p.onSync).toHaveBeenCalledWith({ bearing: true });
  });

  it('时相选择与命名现场恢复回调携带真实 id', () => {
    const p = props();
    render(<ComparisonControls {...p} />);
    fireEvent.change(screen.getByTestId('comparison-time-select'), { target: { value: 'f-2025' } });
    expect(p.onTime).toHaveBeenCalledWith({ mode: 'independent', frame_id: 'f-2025' });
    fireEvent.change(screen.getByTestId('comparison-scene-select'), { target: { value: 'mcn-1' } });
    expect(p.onRestoreScene).toHaveBeenCalledWith('mcn-1');
  });

  it('空命名现场禁用恢复；busy 禁用保存', () => {
    render(<ComparisonControls {...props({ scenes: [], busy: true })} />);
    expect(screen.getByTestId('comparison-scene-select')).toBeDisabled();
    expect(screen.getByTestId('comparison-save-scene')).toBeDisabled();
  });

  it('窄屏容器可横向滚动且不吞地图手势', () => {
    render(<ComparisonControls {...props()} />);
    expect(screen.getByTestId('comparison-controls')).toHaveClass('overflow-x-auto', 'pointer-events-auto');
  });
});

describe('ComparabilityBadge', () => {
  it('四态与原因可见；unknown 不伪装 comparable', () => {
    const { rerender } = render(<ComparabilityBadge status="unknown" reasons={['unknown_data_refs']} />);
    expect(screen.getByTestId('comparison-comparability')).toHaveAttribute('data-status', 'unknown');
    rerender(<ComparabilityBadge status="visual_only" reasons={['time_mismatch']} />);
    expect(screen.getByTestId('comparison-comparability')).toHaveAttribute('data-status', 'visual_only');
    rerender(<ComparabilityBadge status="not_comparable" reasons={['unit_mismatch']} />);
    expect(screen.getByTestId('comparison-comparability')).toHaveAttribute('data-status', 'not_comparable');
    rerender(<ComparabilityBadge status="comparable" reasons={[]} />);
    expect(screen.getByTestId('comparison-comparability')).toHaveAttribute('data-status', 'comparable');
  });
});
