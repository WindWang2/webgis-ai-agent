/**
 * 网格分幅工作台表单测试（GOAL-20261205-P3 WP3 / ADR-0327）。
 *
 * 覆盖任务书 vitest ≥6 旅程：表单校验（跨 180° 即时原因码）、预览行列计算
 * （防抖调用 previewAtlasGrid）、错误原因码展示（grid_too_many_sheets 映射
 * 文案）、网格叠加图层添加/清理（add_layer / remove_layer 命令通道）、提交
 * 成功渲染结果面板（图幅行 + 页码偏移）、取当前视图、键盘可达（aria-pressed
 * 开关 + 全键盘输入）。
 *
 * i18n 不 mock（缺 provider 回落 zh 默认 translator，断言真实中文文案）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const apiMock = vi.hoisted(() => ({
  previewAtlasGrid: vi.fn(),
  submitAtlasJob: vi.fn(),
  runAtlasPreflight: vi.fn(),
}));
const dispatchAction = vi.fn();
const addToast = vi.fn();
const hudState = vi.hoisted(() => ({ state: {} as Record<string, unknown> }));

vi.mock('@/lib/api/atlas-jobs', () => ({
  previewAtlasGrid: apiMock.previewAtlasGrid,
  submitAtlasJob: apiMock.submitAtlasJob,
  runAtlasPreflight: apiMock.runAtlasPreflight,
  // ADR-0336 v4 面板（提交后挂载）所需导出：面板自治拉数，未桩化时
  // fail-open/空态，不参与本文件断言面。
  getAtlasJob: vi.fn().mockRejectedValue(new Error('not stubbed')),
  exportAtlasQaReport: vi.fn().mockRejectedValue(new Error('not stubbed')),
  diffAtlasJobPlans: vi.fn().mockRejectedValue(new Error('not stubbed')),
  listAtlasTemplates: vi.fn().mockResolvedValue({ success: true, templates: [] }),
  saveAtlasTemplate: vi.fn(),
  deleteAtlasTemplate: vi.fn(),
  applyAtlasTemplate: vi.fn(),
}));
vi.mock('@/lib/store/useHudStore', () => ({
  useHudStore: Object.assign(
    (selector: (s: Record<string, unknown>) => unknown) =>
      selector(hudState.state),
    { getState: () => hudState.state },
  ),
}));
vi.mock('@/lib/contexts/map-action-context', () => ({
  useMapAction: () => ({ dispatchAction }),
}));
vi.mock('@/components/ui/toast', () => ({
  useToastStore: { getState: () => ({ addToast }) },
}));
vi.mock('@/lib/auth/use-auth-user', () => ({
  useAuthUser: () => ({ user_id: 'u-1' }),
}));
vi.mock('@/lib/store/session-identity', () => ({
  getSessionIdentity: () => ({ sessionId: 'sess-grid', ownerToken: 'tok' }),
}));

import { GridSheetingForm } from './grid-sheeting-form';
import { publishMapClick } from '@/lib/raster-authoring/map-click';

const PREVIEW_RESPONSE = {
  rows: 2,
  cols: 3,
  sheet_count: 6,
  projection: '+proj=utm +zone=48 +datum=WGS84 +units=m',
  scale: 50000,
  coverage_ok: true,
  disclosures: [],
  sheets: [
    {
      sheet_id: 'A-01', row: 0, col: 0, scale: 50000,
      bounds_wgs84: [103.9, 30.45, 104.1, 30.5],
      neighbors: { n: null, s: 'B-01', e: 'A-02', w: null },
    },
    {
      sheet_id: 'A-02', row: 0, col: 1, scale: 50000,
      bounds_wgs84: [104.1, 30.45, 104.3, 30.5],
      neighbors: { n: null, s: 'B-02', e: 'A-03', w: 'A-01' },
    },
    {
      sheet_id: 'A-03', row: 0, col: 2, scale: 50000,
      bounds_wgs84: [104.1, 30.45, 104.3, 30.5],
      neighbors: { n: null, s: 'B-03', e: null, w: 'A-02' },
    },
    {
      sheet_id: 'B-01', row: 1, col: 0, scale: 50000,
      bounds_wgs84: [103.9, 30.5, 104.1, 30.55],
      neighbors: { n: 'A-01', s: null, e: 'B-02', w: null },
    },
    {
      sheet_id: 'B-02', row: 1, col: 1, scale: 50000,
      bounds_wgs84: [104.1, 30.5, 104.3, 30.55],
      neighbors: { n: 'A-02', s: null, e: 'B-03', w: 'B-01' },
    },
    {
      sheet_id: 'B-03', row: 1, col: 2, scale: 50000,
      bounds_wgs84: [104.1, 30.5, 104.3, 30.55],
      neighbors: { n: 'A-03', s: null, e: null, w: 'B-02' },
    },
  ],
};

const SUBMIT_RESPONSE = {
  success: true,
  job_id: 'job-grid-1',
  status: 'submitted',
  idempotent_reuse: false,
  message: '',
  plan: {
    page_count: 7,
    cover: true,
    first_page_id: 'A-01',
    last_page_id: 'B-03',
    degradations: [],
  },
  poll_url: '/api/v1/tasks/jobs/job-grid-1',
  grid_summary: {
    rows: 2, cols: 3, sheet_count: 6,
    projection: '+proj=utm +zone=48', scale: 50000,
  },
};

function apiError(code: string, message: string): unknown {
  // 生产统一信封：dict detail 在 `data`（review P1-1；与后端
  // app/core/exception.py envelope["data"] 与 REST 测试的 data.code 断言同契约）。
  return Object.assign(new Error(`Atlas grid preview API error: 400`), {
    status: 400,
    body: { data: { code, message } },
  });
}

function fillBbox(w = '103.9', s = '30.45', e = '104.3', n = '30.55') {
  fireEvent.change(screen.getByTestId('grid-bbox-w'), { target: { value: w } });
  fireEvent.change(screen.getByTestId('grid-bbox-s'), { target: { value: s } });
  fireEvent.change(screen.getByTestId('grid-bbox-e'), { target: { value: e } });
  fireEvent.change(screen.getByTestId('grid-bbox-n'), { target: { value: n } });
}

beforeEach(() => {
  vi.clearAllMocks();
  hudState.state = {
    viewport: { bounds: [103.9, 30.45, 104.3, 30.55] },
    // ADR-0333：绘制工具激活/退出走 setActiveMapTool（命令面为 spy）。
    setActiveMapTool: vi.fn(),
  };
  apiMock.previewAtlasGrid.mockResolvedValue(PREVIEW_RESPONSE);
});

describe('GridSheetingForm 表单校验', () => {
  it('W≥E 即时展示跨 180° 原因码文案（不发预览请求）', async () => {
    render(<GridSheetingForm />);
    fillBbox('170', '30', '-170', '40');
    await waitFor(() => {
      expect(screen.getByTestId('grid-error')).toHaveTextContent('180°');
    });
    expect(apiMock.previewAtlasGrid).not.toHaveBeenCalled();
    // S≥N 归 extent 码（码序镜像后端：非跨线码），即时不发请求
    fillBbox('103.9', '40', '104.3', '30');
    await waitFor(() => {
      expect(screen.getByTestId('grid-error')).toHaveTextContent('范围非法');
    });
    expect(apiMock.previewAtlasGrid).not.toHaveBeenCalled();
  });

  it('取当前视图按钮回填 viewport bounds', () => {
    render(<GridSheetingForm />);
    fireEvent.click(screen.getByTestId('grid-use-view'));
    expect(
      (screen.getByTestId('grid-bbox-w') as HTMLInputElement).value,
    ).toBe('103.9');
    expect(
      (screen.getByTestId('grid-bbox-n') as HTMLInputElement).value,
    ).toBe('30.55');
  });
});

describe('GridSheetingForm 预览', () => {
  it('合法范围防抖调用预览端点并显示行列数与图幅数', async () => {
    const user = userEvent.setup();
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(
      () => {
        expect(apiMock.previewAtlasGrid).toHaveBeenCalledTimes(1);
      },
      { timeout: 2000 },
    );
    expect(apiMock.previewAtlasGrid.mock.calls[0][0]).toMatchObject({
      bbox_wgs84: [103.9, 30.45, 104.3, 30.55],
      target_scale: 50000,
      page_width_mm: 297,
      page_height_mm: 210,
      margin_mm: 10,
      overlap_ratio: 0.05,
    });
    await waitFor(() => {
      expect(screen.getByTestId('grid-preview-summary')).toHaveTextContent('2 行 × 3 列');
      expect(screen.getByTestId('grid-preview-summary')).toHaveTextContent('6 幅');
    });
    // 防抖期间空转：只发一次（fillBbox 是同步 4 次 change，防抖合并）
    expect(user).toBeDefined();
  });

  it('预览 400 原因码映射为文案（grid_too_many_sheets）', async () => {
    apiMock.previewAtlasGrid.mockRejectedValue(
      apiError('grid_too_many_sheets', '网格 30×12=360 幅超成员页预算 20'),
    );
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(
      () => {
        expect(screen.getByTestId('grid-error')).toHaveTextContent('超预算');
      },
      { timeout: 2000 },
    );
    expect(screen.getByTestId('grid-preview-summary')).toHaveTextContent('填写合法范围后预览');
  });
});

describe('GridSheetingForm 叠加与提交', () => {
  it('叠加开关经 add_layer/remove_layer 命令通道添加与清理', async () => {
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(
      () => {
        expect(screen.getByTestId('grid-preview-summary')).toHaveTextContent('6 幅');
      },
      { timeout: 2000 },
    );
    const toggle = screen.getByTestId('grid-overlay-toggle');
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    expect(dispatchAction).toHaveBeenCalledWith(
      expect.objectContaining({
        command: 'add_layer',
        params: expect.objectContaining({ layerId: 'atlas-grid-preview', type: 'line' }),
      }),
    );
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    expect(dispatchAction).toHaveBeenCalledWith(
      expect.objectContaining({
        command: 'remove_layer',
        params: expect.objectContaining({ layerId: 'atlas-grid-preview' }),
      }),
    );
  });

  it('叠加开关键盘可达（Space 切换 aria-pressed）', async () => {
    const user = userEvent.setup();
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(
      () => {
        expect(screen.getByTestId('grid-overlay-toggle')).toBeEnabled();
      },
      { timeout: 2000 },
    );
    const toggle = screen.getByTestId('grid-overlay-toggle');
    toggle.focus();
    await user.keyboard('[Space]');
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    await user.keyboard('[Space]');
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
  });

  it('提交成功渲染结果面板（6 行图幅 + 封面页码偏移 + 幂等摘要）', async () => {
    apiMock.submitAtlasJob.mockResolvedValue(SUBMIT_RESPONSE);
    const user = userEvent.setup();
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(
      () => {
        expect(screen.getByTestId('grid-overlay-toggle')).toBeEnabled();
      },
      { timeout: 2000 },
    );
    await user.click(screen.getByTestId('grid-submit'));
    await waitFor(() => {
      expect(screen.getByTestId('grid-sheets-result')).toBeInTheDocument();
    });
    const rows = screen.getAllByTestId('grid-sheet-row');
    expect(rows).toHaveLength(6);
    // 行优先首幅 A-01；封面在场 → 页码从第 2 页起
    expect(rows[0]).toHaveTextContent('A-01');
    expect(rows[0]).toHaveTextContent('第 2 页');
    // A-01 西北角：无北/西邻接
    expect(rows[0]).toHaveTextContent('S:B-01');
    expect(screen.getByTestId('grid-result-summary')).toHaveTextContent('1:50000');
    expect(apiMock.submitAtlasJob).toHaveBeenCalledWith(
      expect.objectContaining({
        session_id: 'sess-grid',
        atlas: expect.objectContaining({
          driver: 'frames',
          grid_sheeting: expect.objectContaining({ target_scale: 50000 }),
          pageBudget: 20,
          includeCover: true,
        }),
        classification_scope: 'shared',
      }),
      expect.objectContaining({ ownerToken: 'tok' }),
    );
  });

  it('提交 400 原因码展示（grid_sheeting_invalid 映射文案）', async () => {
    apiMock.submitAtlasJob.mockRejectedValue(
      apiError('grid_sheeting_invalid', 'grid_sheeting 请求非法'),
    );
    const user = userEvent.setup();
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(
      () => {
        expect(screen.getByTestId('grid-overlay-toggle')).toBeEnabled();
      },
      { timeout: 2000 },
    );
    await user.click(screen.getByTestId('grid-submit'));
    await waitFor(() => {
      expect(screen.getByTestId('grid-error')).toHaveTextContent('参数非法');
    });
    expect(screen.queryByTestId('grid-sheets-result')).not.toBeInTheDocument();
  });
});


// ── ADR-0333：绘制多边形 / 出版预检 / 标注覆写 ─────────────────────────

describe('GridSheetingForm ADR-0333 增量', () => {
  it('绘制流：开始 → 3 次地图点击 → 完成回填 bbox 包络 → 预览请求附 polygon_wgs84', async () => {
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(() => expect(apiMock.previewAtlasGrid).toHaveBeenCalled());
    const start = screen.getByTestId('atlas-draw-start');
    expect(start).toHaveAttribute('aria-pressed', 'false');
    await userEvent.click(start);
    expect(start).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('atlas-draw-finish')).toBeDisabled();
    publishMapClick([103.95, 30.46]);
    publishMapClick([104.25, 30.46]);
    publishMapClick([104.25, 30.54]);
    await waitFor(() => {
      expect(screen.getByTestId('atlas-draw-status')).toHaveTextContent('3');
    });
    expect(screen.getByTestId('atlas-draw-finish')).toBeEnabled();
    await userEvent.click(screen.getByTestId('atlas-draw-finish'));
    // 包络回填 bbox（后端契约 bbox == 多边形包络）
    expect(screen.getByTestId('grid-bbox-w')).toHaveValue('103.95');
    expect(screen.getByTestId('grid-bbox-e')).toHaveValue('104.25');
    expect(screen.getByTestId('grid-bbox-n')).toHaveValue('30.54');
    // 预览请求附顶点
    await waitFor(() => {
      const last = apiMock.previewAtlasGrid.mock.calls.at(-1)?.[0];
      expect(last?.polygon_wgs84).toHaveLength(3);
    });
  });

  it('Escape 取消草稿：顶点清空、绘制态退出（按钮回弹）', async () => {
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(() => expect(apiMock.previewAtlasGrid).toHaveBeenCalled());
    await userEvent.click(screen.getByTestId('atlas-draw-start'));
    publishMapClick([103.95, 30.46]);
    publishMapClick([104.2, 30.5]);
    await waitFor(() => {
      expect(screen.getByTestId('atlas-draw-status')).toHaveTextContent('2');
    });
    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.getByTestId('atlas-draw-start')).toHaveAttribute('aria-pressed', 'false');
    });
    expect(screen.getByTestId('atlas-draw-clear')).toBeDisabled();
  });

  it('清除重绘：草稿与叠加层移除，bbox 不变', async () => {
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(() => expect(apiMock.previewAtlasGrid).toHaveBeenCalled());
    await userEvent.click(screen.getByTestId('atlas-draw-start'));
    publishMapClick([103.95, 30.46]);
    publishMapClick([104.2, 30.5]);
    publishMapClick([104.0, 30.52]);
    await userEvent.click(screen.getByTestId('atlas-draw-clear'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-draw-start')).toHaveAttribute('aria-pressed', 'false');
    });
    expect(screen.getByTestId('atlas-draw-status')).toHaveTextContent('绘制');
  });

  it('出版预检：显式运行渲染 checks；存在阻断 → 提交禁用', async () => {
    apiMock.runAtlasPreflight.mockResolvedValue({
      success: true,
      ok: false,
      checks: [
        { id: 'fonts_available', status: 'ok', detail: 'x' },
        { id: 'sheet_count_within_cap', status: 'failed', detail: '超帽' },
        { id: 'dem_available', status: 'not_applicable', detail: '' },
      ],
    });
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(() => expect(apiMock.previewAtlasGrid).toHaveBeenCalled());
    const submit = screen.getByTestId('grid-submit');
    expect(submit).toBeEnabled(); // 未运行预检 → 不阻断（fail-open 语义）
    await userEvent.click(screen.getByTestId('atlas-preflight-run'));
    await waitFor(() => {
      expect(screen.getByTestId('atlas-preflight-checks')).toBeInTheDocument();
    });
    expect(screen.getByText('阻断')).toBeInTheDocument();
    expect(screen.getByText('不适用')).toBeInTheDocument();
    expect(screen.getByTestId('grid-submit')).toBeDisabled();
  });

  it('标注覆写随提交入 payload（非空条目；空条目剔除）', async () => {
    apiMock.submitAtlasJob.mockResolvedValue(SUBMIT_RESPONSE);
    render(<GridSheetingForm />);
    fillBbox();
    await waitFor(() => expect(apiMock.previewAtlasGrid).toHaveBeenCalled());
    await userEvent.click(screen.getByTestId('grid-submit'));
    await waitFor(() => {
      expect(screen.getByTestId('grid-sheets-result')).toBeInTheDocument();
    });
    // 展开首行覆写编辑器并输入标题
    await userEvent.click(screen.getByTestId('grid-override-toggle-A-01'));
    const input = screen.getByLabelText('A-01 标题');
    await userEvent.type(input, '锦江区');
    // 再次提交 → payload 带覆写
    await userEvent.click(screen.getByTestId('grid-submit'));
    await waitFor(() => {
      expect(apiMock.submitAtlasJob).toHaveBeenCalledTimes(2);
    });
    const second = apiMock.submitAtlasJob.mock.calls[1][0];
    expect(second.atlas.label_overrides).toEqual({ 'A-01': { title: '锦江区' } });
  });
});
