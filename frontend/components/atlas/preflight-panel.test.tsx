/**
 * 出版预检面板测试（ADR-0333 WP4 前端）。
 *
 * 徽章三态 / 阻断通报（role=alert + aria-live 容器）/ 空闲态文案 /
 * 运行按钮禁用联动。i18n 不 mock（缺 provider 回落 zh 默认 translator）。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { PreflightPanel } from './preflight-panel';
import type { AtlasPreflightResponse } from '@/lib/api/atlas-jobs';

const OK_RESULT: AtlasPreflightResponse = {
  success: true,
  ok: true,
  checks: [
    { id: 'fonts_available', status: 'ok', detail: 'CJK 可用' },
    { id: 'dem_available', status: 'not_applicable', detail: '无晕渲层' },
  ],
};

const BLOCKED_RESULT: AtlasPreflightResponse = {
  success: true,
  ok: false,
  checks: [
    { id: 'fonts_available', status: 'ok', detail: 'x' },
    { id: 'sheet_count_within_cap', status: 'failed', detail: '启用图幅 7 > 帽 5' },
  ],
};

describe('PreflightPanel', () => {
  it('空闲态：标题 + 运行按钮 + 提示文案，无 checks 区', () => {
    render(<PreflightPanel result={null} running={false} errorText="" onRun={vi.fn()} disabled={false} />);
    expect(screen.getByText('出版预检')).toBeInTheDocument();
    expect(screen.getByTestId('atlas-preflight-run')).toHaveTextContent('运行预检');
    expect(screen.getByText('提交前运行预检（可选，不阻断未运行的提交）')).toBeInTheDocument();
    expect(screen.queryByTestId('atlas-preflight-checks')).toBeNull();
  });

  it('结果态：三态徽章与 check 标签；阻断项 → role=alert 通报', () => {
    render(
      <PreflightPanel
        result={BLOCKED_RESULT}
        running={false}
        errorText=""
        onRun={vi.fn()}
        disabled={false}
      />,
    );
    expect(screen.getByTestId('atlas-preflight-checks')).toBeInTheDocument();
    expect(screen.getByText('通过')).toBeInTheDocument();
    expect(screen.getByText('阻断')).toBeInTheDocument();
    expect(screen.getByText('字体可用性')).toBeInTheDocument();
    expect(screen.getByText('图幅数量上限')).toBeInTheDocument();
    expect(screen.getByText('启用图幅 7 > 帽 5')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('1 项阻断');
  });

  it('全过态无 alert；运行中按钮文案切换并禁用', () => {
    const onRun = vi.fn();
    const { rerender } = render(
      <PreflightPanel result={OK_RESULT} running={false} errorText="" onRun={onRun} disabled={false} />,
    );
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText('重新预检')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('atlas-preflight-run'));
    expect(onRun).toHaveBeenCalledTimes(1);
    rerender(
      <PreflightPanel result={OK_RESULT} running errorText="" onRun={onRun} disabled={false} />,
    );
    expect(screen.getByTestId('atlas-preflight-run')).toBeDisabled();
    expect(screen.getByTestId('atlas-preflight-run')).toHaveTextContent('预检中…');
  });
});
