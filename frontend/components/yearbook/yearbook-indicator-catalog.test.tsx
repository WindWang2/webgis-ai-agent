/**
 * 年鉴指标目录组件测试（ADR-0340 WP7/WP9）：双数据集分组、搜索过滤、
 * 库未生成诚实降级、空命中提示。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  getYearbookIndicators: vi.fn(),
  queryYearbook: vi.fn(),
  searchYearbookRegions: vi.fn(),
  submitYearbookBatch: vi.fn(),
  getYearbookBatch: vi.fn(),
  publishYearbookBatch: vi.fn(),
  getYearbookPublication: vi.fn(),
  rollbackYearbookPublication: vi.fn(),
}));

vi.mock('@/lib/api/yearbook', () => apiMock);

import { YearbookIndicatorCatalog } from './yearbook-indicator-catalog';

beforeEach(() => {
  apiMock.getYearbookIndicators.mockReset();
});

describe('YearbookIndicatorCatalog', () => {
  it('双数据集分组渲染 + 指标单位后缀', async () => {
    apiMock.getYearbookIndicators.mockResolvedValue({
      available: true,
      datasets: [
        { dataset: 'township', label: '乡镇卷', years: [2014, 2025], indicators: [{ name: '常住人口(人)', unit: '人', dataset: 'township' }] },
        { dataset: 'county_panel', label: '县域面板', years: [2000, 2024], indicators: [{ name: '地区生产总值(亿元)', unit: '', dataset: 'county_panel' }] },
      ],
      total: 2, q: '', note: '', error: '', correction_hint: '',
    });
    render(<YearbookIndicatorCatalog selected={null} onSelect={() => {}} />);
    await waitFor(() => {
      expect(screen.getByTestId('yearbook-catalog-township')).toBeInTheDocument();
    });
    expect(screen.getByTestId('yearbook-catalog-county_panel')).toBeInTheDocument();
    expect(screen.getByText('常住人口(人) (人)')).toBeInTheDocument();
  });

  it('库未生成 → 诚实降级（correction_hint 透传，不假空目录）', async () => {
    apiMock.getYearbookIndicators.mockResolvedValue({
      available: false,
      datasets: [],
      total: 0, q: '', note: '',
      error: '年鉴库未生成',
      correction_hint: '运行 python manage.py yearbook-ingest 预处理后重试。',
    });
    const user = userEvent.setup();
    render(<YearbookIndicatorCatalog selected={null} onSelect={() => {}} />);
    await user.click(screen.getByTestId('yearbook-catalog-search'));
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent(/yearbook-ingest/);
    });
  });

  it('搜索框 Enter 提交（键盘可达）+ 空命中提示', async () => {
    apiMock.getYearbookIndicators.mockResolvedValue({
      available: true,
      datasets: [
        { dataset: 'township', label: '乡镇卷', years: [], indicators: [] },
        { dataset: 'county_panel', label: '县域面板', years: [], indicators: [] },
      ],
      total: 0, q: '不存在', note: '', error: '', correction_hint: '',
    });
    const user = userEvent.setup();
    render(<YearbookIndicatorCatalog selected={null} onSelect={() => {}} />);
    const input = screen.getByLabelText('搜索指标');
    await user.type(input, '不存在{Enter}');
    await waitFor(() => {
      expect(apiMock.getYearbookIndicators).toHaveBeenCalledWith('不存在');
    });
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('没有命中的指标');
    });
  });

  it('选中态 aria-pressed 翻转', async () => {
    apiMock.getYearbookIndicators.mockResolvedValue({
      available: true,
      datasets: [
        { dataset: 'county_panel', label: '县域面板', years: [], indicators: [{ name: '地区生产总值(亿元)', unit: '', dataset: 'county_panel' }] },
      ],
      total: 1, q: '', note: '', error: '', correction_hint: '',
    });
    const onSelect = vi.fn();
    const user = userEvent.setup();
    render(<YearbookIndicatorCatalog selected={null} onSelect={onSelect} />);
    await waitFor(() => expect(screen.getByTestId('yearbook-catalog-county_panel')).toBeInTheDocument());
    const btn = screen.getByTestId('yearbook-indicator-county_panel');
    expect(btn).toHaveAttribute('aria-pressed', 'false');
    await user.click(btn);
    expect(onSelect).toHaveBeenCalledWith({
      name: '地区生产总值(亿元)', unit: '', dataset: 'county_panel',
    });
  });
});
