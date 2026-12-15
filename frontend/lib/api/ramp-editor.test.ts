/**
 * 色带与分级编辑器 API client 测试（ADR-0346）：端点契约 / 方法与
 * 载荷形状 / typed 错误抽取（transport mock 隔离——客户端契约是被测对象）。
 */
import { describe, expect, it, vi, beforeEach } from 'vitest';

const apiFetch = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock('./transport', () => ({ apiFetch: apiFetch.apiFetch }));

import {
  asRampError,
  classifyRamp,
  createRampTemplate,
  listRampTemplates,
  previewRamp,
  rampCatalog,
  validateRamp,
} from './ramp-editor';

beforeEach(() => {
  vi.clearAllMocks();
});

describe('classifyRamp', () => {
  it('POST /classify 且载荷与方法透传', async () => {
    apiFetch.apiFetch.mockResolvedValue({ success: true, result: {} });
    await classifyRamp({ values: [1, 2, 3], method: 'quantiles', k: 3 });
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      '/api/v1/cartography/ramp-editor/classify',
      expect.objectContaining({
        method: 'POST',
        body: { values: [1, 2, 3], method: 'quantiles', k: 3 },
      }),
    );
  });

  it('manual 方法附 manual_breaks', async () => {
    apiFetch.apiFetch.mockResolvedValue({ success: true, result: {} });
    await classifyRamp({
      values: [], method: 'manual', k: 2, manual_breaks: [0, 5, 10],
    });
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      expect.any(String),
      expect.objectContaining({
        body: { values: [], method: 'manual', k: 2, manual_breaks: [0, 5, 10] },
      }),
    );
  });
});

describe('validateRamp', () => {
  it('目录源：palette + breaks', async () => {
    apiFetch.apiFetch.mockResolvedValue({ success: true, validation: {} });
    await validateRamp({ palette: 'Blues', breaks: [0, 1, 2] });
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      '/api/v1/cartography/ramp-editor/validate',
      expect.objectContaining({
        body: { palette: 'Blues', breaks: [0, 1, 2] },
      }),
    );
  });

  it('自定义源：custom_colors 直传', async () => {
    apiFetch.apiFetch.mockResolvedValue({ success: true, validation: {} });
    await validateRamp({ custom_colors: ['#112233', '#445566'], k: 2 });
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      expect.any(String),
      expect.objectContaining({
        body: { custom_colors: ['#112233', '#445566'], k: 2 },
      }),
    );
  });
});

describe('catalog / templates / preview', () => {
  it('catalog 是 GET', async () => {
    apiFetch.apiFetch.mockResolvedValue({ success: true, catalog: { palettes: [] } });
    await rampCatalog();
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      '/api/v1/cartography/ramp-editor/catalog',
      expect.not.objectContaining({ method: 'POST' }),
    );
  });

  it('templates POST 载荷完整（名称/方法/断点/色带）', async () => {
    apiFetch.apiFetch.mockResolvedValue({ success: true, template: {} });
    await createRampTemplate({
      name: '我的模板', method: 'manual', breaks: [0, 5], palette: 'YlOrRd',
    });
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      '/api/v1/cartography/ramp-editor/templates',
      expect.objectContaining({
        method: 'POST',
        body: { name: '我的模板', method: 'manual', breaks: [0, 5], palette: 'YlOrRd' },
      }),
    );
  });

  it('listRampTemplates GET 不带 body', async () => {
    apiFetch.apiFetch.mockResolvedValue({ success: true, templates: [] });
    await listRampTemplates();
    const call = apiFetch.apiFetch.mock.calls[0] as unknown[];
    expect(call[0]).toBe('/api/v1/cartography/ramp-editor/templates');
  });

  it('preview 携带候选表达且零突变字段由服务端承载', async () => {
    apiFetch.apiFetch.mockResolvedValue({ success: true, preview: { compiled: false } });
    await previewRamp({
      layer_id: 'lyr-1', field: 'pop', breaks: [0, 10], palette: 'Blues',
    });
    expect(apiFetch.apiFetch).toHaveBeenCalledWith(
      '/api/v1/cartography/ramp-editor/preview',
      expect.objectContaining({
        method: 'POST',
        body: { layer_id: 'lyr-1', field: 'pop', breaks: [0, 10], palette: 'Blues' },
      }),
    );
  });
});

describe('asRampError', () => {
  it('统一信封 data.code 抽取', () => {
    expect(asRampError({
      body: { data: { code: 'classify_k_invalid', message: 'k 域非法' } },
    })).toEqual({ code: 'classify_k_invalid', message: 'k 域非法' });
  });

  it('legacy detail 与 network 兜底', () => {
    expect(asRampError({
      body: { detail: { code: 'ramp_palette_unknown', message: 'x' } },
    })).toEqual({ code: 'ramp_palette_unknown', message: 'x' });
    expect(asRampError(new Error('boom')).code).toBe('network_error');
  });
});
