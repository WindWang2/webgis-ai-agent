import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as transport from '@/lib/api/transport';
import PredictionPanel from '@/components/method-experiment/prediction-panel';
import { commitMapSpecDocument } from '@/lib/mapspec/session-cursor';

vi.mock('@/lib/api/transport', () => ({ apiFetch: vi.fn() }));
vi.mock('@/lib/mapspec/session-cursor', () => ({ commitMapSpecDocument: vi.fn() }));
const apiFetchMock = vi.mocked(transport.apiFetch);

const adoption = {
  candidate_id: 'idw', trial_id: 't02', metric_snapshot: { cv_rmse: 1.25 },
  reason: '', received_at: 1, plan_fingerprint: 'fp',
};

const plan = {
  schema_version: 1, session_id: 'sess-1', experiment_id: 'mexp-1', trial_id: 't02',
  source_ref: 'ref:points', source_sha256: 'abc123', value_field: 'z', value_unit: 'C',
  source_crs_hint: '', method: 'idw', method_id: 'interpolation.idw', tool_name: 'idw_interpolation',
  params: { method: 'idw', power: 2 },
  grid: {
    schema_version: 1, bbox: [0, 0, 2, 2], crs: 'EPSG:32648', width: 2, height: 2,
    resolution_x: 1, resolution_y: 1, max_cells: 100, pixel_center_convention: 'center', nodata: -9999,
  },
  max_samples: 1000, experiment_plan_fingerprint: 'a', state_plan_fingerprint: 'b',
  trial_fingerprint: 'trial-fp', protocol_digest: 'c', validation_scheme: 'spatial_block', validation_folds: 5,
  algorithm_version: '1',
  algorithm_contract_version: 1, tool_version: '1', adoption_received_at: 1,
};

const artifact = (role: 'prediction' | 'valid_domain', ref: string) => ({
  role, ref, sha256: 'sha', byte_size: 1234, width: 2, height: 2,
  crs: 'EPSG:32648', transform: [0, 1, 0, 0, -1, 2], dtype: 'float64', nodata: -9999,
  band_count: 1 as const, band_description: role, value_unit: 'C', method: 'idw',
  stats: { valid_count: 4, nodata_count: 0 },
  ledger_registered: true,
});

const product = {
  plan_fingerprint: 'plan-fp', product_fingerprint: 'product-fp', method: 'idw',
  experiment_id: 'mexp-1', trial_id: 't02', source_sha256: 'abc123',
  validation: { scheme: 'spatial_block', folds: 5, metrics: { cv_rmse: 1.25 }, basis: {}, diagnostics: {}, independent_holdout: 'unavailable_same_samples_used_for_selection' },
  prediction: artifact('prediction', 'ref:prediction'),
  valid_domain: artifact('valid_domain', 'ref:mask'),
  variance: null, variance_units: null, stddev_derivation: null,
  residual_ref: 'ref:residuals', residual_summary: { n_evaluated: 36 },
  provenance: {}, limitations: ['No theoretical variance.'], committed_layers: {},
};

function routeApi() {
  let mapStateCalls = 0;
  apiFetchMock.mockImplementation(async (path: string) => {
    const url = String(path);
    if (url.includes('/prediction/plan')) {
      return { plan, uncertainty_support: 'unavailable', limitations: ['No theoretical variance.'] } as never;
    }
    if (url.includes('/prediction/execute')) {
      return { job: { job_id: 'job-1', status: 'running', active: true, cancellable: true, cancel_requested: false, cancelling: false, plan_fingerprint: 'plan-fp', result_ref: null, product: null, committed_layers: {}, error: null } } as never;
    }
    if (url.includes('/prediction/status/')) {
      return { job: { job_id: 'job-1', status: 'completed', active: false, cancellable: false, cancel_requested: false, cancelling: false, plan_fingerprint: 'plan-fp', result_ref: 'ref:prediction', product, committed_layers: {}, error: null } } as never;
    }
    if (url.includes('/map-state')) {
      mapStateCalls += 1;
      if (mapStateCalls === 1) throw new Error('transient map-state failure');
      return { mapspec: { version: '1.0', sources: {}, layers: [] }, _cartographic_mutation_revision: 2 } as never;
    }
    if (url.includes('/prediction/compare')) {
      return {
        input_a_ref: 'ref:prediction', input_b_ref: 'ref:other',
        input_a_method: 'idw', input_b_method: 'rbf', value_unit: 'C',
        grid: {}, difference: { ref: 'ref:diff', sha256: 'diff', byte_size: 100, stats: {} },
        summary: { mae: 0.5, rmse: 0.7, valid_overlap: 4 }, valid_domain_applied: [true, true], note: 'A-B',
      } as never;
    }
    throw new Error(`unexpected path ${url}`);
  });
}

beforeEach(() => { apiFetchMock.mockReset(); });
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('PredictionPanel', () => {
  it('compiles a plan, submits a durable job, polls and shows the real product receipt', async () => {
    routeApi();
    render(<PredictionPanel sessionId="sess-1" ownerToken={null} experimentId="mexp-1" adoption={adoption} />);
    fireEvent.change(screen.getByTestId('mexp-prediction-bbox'), { target: { value: '0,0,2,2' } });
    fireEvent.click(screen.getByTestId('mexp-prediction-plan-btn'));
    await act(async () => { await Promise.resolve(); });
    expect(await screen.findByTestId('mexp-prediction-plan')).toBeTruthy();
    fireEvent.click(screen.getByTestId('mexp-prediction-execute-btn'));
    await act(async () => { await Promise.resolve(); });
    expect(await screen.findByTestId('mexp-prediction-job')).toBeTruthy();
    expect(await screen.findByTestId('mexp-prediction-product', {}, { timeout: 3000 })).toBeTruthy();
    expect(screen.getByText('ref:prediction')).toBeTruthy();
    expect(screen.getByText('ref:mask')).toBeTruthy();
    fireEvent.change(screen.getByTestId('mexp-prediction-compare-ref'), { target: { value: 'ref:other' } });
    fireEvent.click(screen.getByTestId('mexp-prediction-compare-btn'));
    expect(await screen.findByTestId('mexp-prediction-comparison')).toBeTruthy();
    expect(screen.getByText('ref:diff')).toBeTruthy();
    await waitFor(() => expect(commitMapSpecDocument).toHaveBeenCalledTimes(1), { timeout: 3000 });
  });

  it('renders legacy completed products without validation evidence', async () => {
    const legacyProduct = { ...product };
    delete (legacyProduct as { validation?: unknown }).validation;
    apiFetchMock.mockImplementation(async (path: string) => {
      const url = String(path);
      if (url.includes('/prediction/plan')) {
        return { plan, uncertainty_support: 'unavailable', limitations: [] } as never;
      }
      if (url.includes('/prediction/execute')) {
        return { job: { job_id: 'job-legacy', status: 'running', active: true, cancellable: true, cancel_requested: false, cancelling: false, plan_fingerprint: 'plan-fp', result_ref: null, product: null, committed_layers: {}, error: null } } as never;
      }
      if (url.includes('/prediction/status/')) {
        return { job: { job_id: 'job-legacy', status: 'completed', active: false, cancellable: false, cancel_requested: false, cancelling: false, plan_fingerprint: 'plan-fp', result_ref: 'ref:prediction', product: legacyProduct, committed_layers: {}, error: null } } as never;
      }
      throw new Error(`unexpected path ${url}`);
    });
    render(<PredictionPanel sessionId="sess-1" experimentId="mexp-1" adoption={adoption} />);
    fireEvent.change(screen.getByTestId('mexp-prediction-bbox'), { target: { value: '0,0,2,2' } });
    fireEvent.click(screen.getByTestId('mexp-prediction-plan-btn'));
    await screen.findByTestId('mexp-prediction-plan');
    fireEvent.click(screen.getByTestId('mexp-prediction-execute-btn'));
    await screen.findByTestId('mexp-prediction-product', {}, { timeout: 3000 });
    expect(screen.getByText('旧产物未记录验证证据')).toBeTruthy();
  });

  it('rejects an invalid bbox before calling the API', () => {
    routeApi();
    render(<PredictionPanel sessionId="sess-1" experimentId="mexp-1" adoption={adoption} />);
    fireEvent.change(screen.getByTestId('mexp-prediction-bbox'), { target: { value: '2,0,0,2' } });
    fireEvent.click(screen.getByTestId('mexp-prediction-plan-btn'));
    expect(screen.getByTestId('mexp-prediction-error').textContent).toContain('PREDICTION_INVALID_GRID');
    expect(apiFetchMock).not.toHaveBeenCalled();
  });
});
