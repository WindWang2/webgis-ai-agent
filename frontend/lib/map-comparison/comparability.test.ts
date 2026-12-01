/** Independent synthetic oracle for frontend comparability (WP07). */
import { describe, expect, it } from 'vitest';
import {
  COMPARABILITY_REASON_CODES,
  METRIC_REASON_CODES,
  computeMetricDifferences,
  evaluateComparability,
  type MetricRow,
  type PaneComparabilityEvidence,
} from './comparability';

function pane(overrides: Record<string, unknown> = {}): PaneComparabilityEvidence {
  return {
    source: { kind: 'current' },
    family: 'parcels',
    frame: {
      id: '2024',
      start: '2024-01-01T00:00:00Z',
      end: '2024-12-31T23:59:59Z',
      tz: 'UTC',
      representation: 'interval',
    },
    temporal_applied: true,
    data_refs: [{ ref_id: 'parcels-ref', content_revision: 7 }],
    classification_digest: 'classification-v1',
    review_only: false,
    candidate_stale: false,
    verified_status: 'verified',
    ...overrides,
  } as PaneComparabilityEvidence;
}

function extents(bbox: [number, number, number, number] = [0, 0, 10, 10], crs = 'EPSG:4326') {
  return {
    left: { bbox: [...bbox], crs },
    right: { bbox: [...bbox], crs },
  };
}

function metricRow(
  key = 'population',
  overrides: Partial<MetricRow> = {},
): MetricRow {
  return {
    metric_key: key,
    metric: 'sum',
    value: 1,
    unit: 'people',
    denominator: 'resident_population',
    time: '2024-01-01T00:00:00Z/2024-12-31T23:59:59Z',
    extent: { bbox: [0, 0, 10, 10], crs: 'EPSG:4326' },
    authoritative: true,
    ...overrides,
  };
}

function onlyRow(result: ReturnType<typeof computeMetricDifferences>) {
  expect(result.rows).toHaveLength(1);
  return result.rows[0];
}

describe('evaluateComparability', () => {
  it('identical authoritative evidence is comparable', () => {
    const result = evaluateComparability(pane(), pane());
    expect(result.schema_version).toBe('map_comparison.comparability.v1');
    expect(result.status).toBe('comparable');
    expect(result.numeric_comparable).toBe(true);
    expect(result.visual_comparable).toBe(true);
    expect(result.reasons).toEqual([]);
  });

  it('optional extent is not required for a core evidence match', () => {
    const result = evaluateComparability(pane(), pane(), null);
    expect(result.status).toBe('comparable');
    expect(result.evidence.extent).toBeNull();
  });

  it('identical explicit extent is comparable', () => {
    const result = evaluateComparability(pane(), pane(), extents());
    expect(result.status).toBe('comparable');
    expect(result.evidence.extent?.relationship).toBe('same');
  });

  it('is deterministic, bounded, and has no ranking', () => {
    const left = pane({ data_refs: [
      { ref_id: 'b', content_revision: 2 },
      { ref_id: 'a', content_revision: 1 },
    ] });
    const right = pane({ data_refs: [
      { ref_id: 'a', content_revision: 1 },
      { ref_id: 'b', content_revision: 2 },
    ] });
    const first = evaluateComparability(left, right, extents());
    const second = evaluateComparability(left, right, extents());
    expect(first).toEqual(second);
    expect(first).not.toHaveProperty('ranking');
  });

  it('different content revision is not comparable', () => {
    const result = evaluateComparability(
      pane(),
      pane({ data_refs: [{ ref_id: 'parcels-ref', content_revision: 8 }] }),
    );
    expect(result.status).toBe('not_comparable');
    expect(result.reasons).toContain('data_revision_mismatch');
  });

  it('different ref identity is not comparable', () => {
    const result = evaluateComparability(
      pane(),
      pane({ data_refs: [{ ref_id: 'other-ref', content_revision: 7 }] }),
    );
    expect(result.status).toBe('not_comparable');
    expect(result.reasons).toContain('data_revision_mismatch');
  });

  it('missing revision is unknown and never assumed equal', () => {
    const result = evaluateComparability(
      pane(),
      pane({ data_refs: [{ ref_id: 'parcels-ref' }] }),
    );
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_data_revision');
    expect(result.numeric_comparable).toBe(false);
  });

  it('empty data refs are unknown', () => {
    const result = evaluateComparability(pane({ data_refs: [] }), pane({ data_refs: [] }));
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_data_refs');
  });

  it('too many refs are bounded and unknown', () => {
    const refs = Array.from({ length: 9 }, (_, index) => ({ ref_id: `ref-${index}`, content_revision: 1 }));
    const result = evaluateComparability(pane({ data_refs: refs }), pane({ data_refs: refs }));
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('evidence_too_large');
    expect(result.evidence.left.data_refs).toHaveLength(8);
    expect(result.evidence.left.data_refs_truncated).toBe(true);
  });

  it('explicit ref truncation stays unknown even when retained rows fit', () => {
    const result = evaluateComparability(pane({ data_refs_truncated: true }), pane(), extents());
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('evidence_too_large');
    expect(result.evidence.left.data_refs_truncated).toBe(true);
  });

  it('duplicate ref rows are rejected as ambiguous', () => {
    const refs = [{ ref_id: 'parcels-ref', content_revision: 7 }, { ref_id: 'parcels-ref', content_revision: 7 }];
    const result = evaluateComparability(pane({ data_refs: refs }), pane({ data_refs: refs }));
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('invalid_data_refs');
  });

  it('different frame id is visual only', () => {
    const right = pane();
    right.frame = { ...right.frame!, id: '2025' };
    const result = evaluateComparability(pane(), right);
    expect(result.status).toBe('visual_only');
    expect(result.reasons).toContain('time_mismatch');
  });

  it('different frame interval is visual only', () => {
    const right = pane();
    right.frame = { ...right.frame!, start: '2024-02-01T00:00:00Z' };
    const result = evaluateComparability(pane(), right);
    expect(result.status).toBe('visual_only');
    expect(result.reasons).toContain('time_mismatch');
  });

  it('different timezone is not normalized', () => {
    const right = pane();
    right.frame = { ...right.frame!, tz: 'Asia/Shanghai' };
    const result = evaluateComparability(pane(), right);
    expect(result.status).toBe('visual_only');
    expect(result.reasons).toContain('time_mismatch');
  });

  it('missing frame evidence is unknown', () => {
    const result = evaluateComparability(pane({ frame: null }), pane({ frame: null }));
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_frame');
  });

  it('explicit non-temporal panes can be comparable', () => {
    const left = pane({ frame: null, temporal_applied: false });
    const right = pane({ frame: null, temporal_applied: false });
    expect(evaluateComparability(left, right).status).toBe('comparable');
  });

  it('temporal and non-temporal panes are visual only', () => {
    const result = evaluateComparability(pane(), pane({ frame: null, temporal_applied: false }));
    expect(result.status).toBe('visual_only');
    expect(result.reasons).toContain('time_mismatch');
  });

  it('different classification is visual only', () => {
    const result = evaluateComparability(pane(), pane({ classification_digest: 'classification-v2' }));
    expect(result.status).toBe('visual_only');
    expect(result.reasons).toContain('classification_mismatch');
  });

  it('missing classification is unknown', () => {
    const result = evaluateComparability(
      pane({ classification_digest: null }),
      pane({ classification_digest: null }),
    );
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_classification');
  });

  it('explicit absent classification can be comparable', () => {
    const left = pane({ classification_digest: null, classification_applicable: false });
    const right = pane({ classification_digest: null, classification_applicable: false });
    expect(evaluateComparability(left, right).status).toBe('comparable');
  });

  it('same color does not make different data comparable', () => {
    const result = evaluateComparability(
      pane({ classification_digest: 'same-color' }),
      pane({
        classification_digest: 'same-color',
        data_refs: [{ ref_id: 'parcels-ref', content_revision: 99 }],
      }),
    );
    expect(result.status).toBe('not_comparable');
    expect(result.reasons).toContain('data_revision_mismatch');
  });

  it('different family is visual only', () => {
    const result = evaluateComparability(pane({ family: 'parcels' }), pane({ family: 'roads' }));
    expect(result.status).toBe('visual_only');
    expect(result.reasons).toContain('family_mismatch');
  });

  it('forged source kind is unknown', () => {
    const result = evaluateComparability(pane({ source_kind: 'success' }), pane({ source_kind: 'success' }));
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_source_kind');
  });

  it('accepts the nested source shape produced by resolvePaneSpec', () => {
    const left = pane();
    const right = pane();
    expect(evaluateComparability(left, right).status).toBe('comparable');
    expect(evaluateComparability(left, right).evidence.left.source_kind).toBe('current');
  });

  it('stale candidate is visual only', () => {
    const left = pane({ source: { kind: 'candidate', candidate_id: 'c1' }, review_only: true, candidate_stale: true });
    const right = pane({ source: { kind: 'candidate', candidate_id: 'c1' }, review_only: true, candidate_stale: true });
    const result = evaluateComparability(left, right);
    expect(result.status).toBe('visual_only');
    expect(result.reasons).toContain('candidate_stale');
  });

  it('candidate with unknown staleness is unknown', () => {
    const left = pane({ source: { kind: 'candidate', candidate_id: 'c1' }, review_only: true });
    delete left.candidate_stale;
    const right = pane({ source: { kind: 'candidate', candidate_id: 'c1' }, review_only: true });
    delete right.candidate_stale;
    const result = evaluateComparability(left, right);
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_candidate_staleness');
  });

  it('forged success verification cannot be comparable', () => {
    const result = evaluateComparability(
      pane({ verified_status: 'success' }),
      pane({ verified_status: 'success' }),
    );
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_verification');
    expect(result.numeric_comparable).toBe(false);
  });

  it('unverified status cannot be comparable', () => {
    const result = evaluateComparability(
      pane({ verified_status: 'unverified' }),
      pane({ verified_status: 'unverified' }),
    );
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_verification');
  });

  it('unavailable verification is unknown', () => {
    const result = evaluateComparability(
      pane({ verified_status: 'unavailable' }),
      pane({ verified_status: 'unavailable' }),
    );
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('verification_unavailable');
  });

  it('review-only does not change numeric comparability', () => {
    const result = evaluateComparability(pane({ review_only: true }), pane({ review_only: true }));
    expect(result.status).toBe('comparable');
    expect(result.evidence.left.review_only).toBe(true);
  });

  it('different range is visual only without resampling', () => {
    const extent = extents();
    extent.right.bbox = [0, 0, 20, 20];
    const result = evaluateComparability(pane(), pane(), extent);
    expect(result.status).toBe('visual_only');
    expect(result.reasons).toContain('range_mismatch');
  });

  it('different CRS is not comparable and never reprojected', () => {
    const extent = extents();
    extent.right.crs = 'EPSG:3857';
    const result = evaluateComparability(pane(), pane(), extent);
    expect(result.status).toBe('not_comparable');
    expect(result.reasons).toContain('crs_mismatch');
  });

  it('missing extent CRS is unknown', () => {
    const extent = extents();
    delete (extent.right as { crs?: string }).crs;
    const result = evaluateComparability(pane(), pane(), extent);
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_extent_crs');
  });

  it('malformed extent is unknown', () => {
    const result = evaluateComparability(pane(), pane(), { left: { bbox: [0, 0, 1], crs: 'EPSG:4326' }, right: { bbox: [0, 0, 1, 1], crs: 'EPSG:4326' } });
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('invalid_extent');
  });

  it('different units are not comparable', () => {
    const result = evaluateComparability(pane({ unit: 'people' }), pane({ unit: 'households' }));
    expect(result.status).toBe('not_comparable');
    expect(result.reasons).toContain('unit_mismatch');
  });

  it('different denominators are not comparable', () => {
    const result = evaluateComparability(
      pane({ denominator: 'resident_population' }),
      pane({ denominator: 'land_area' }),
    );
    expect(result.status).toBe('not_comparable');
    expect(result.reasons).toContain('denominator_mismatch');
  });

  it('one-sided measurement evidence is unknown', () => {
    const result = evaluateComparability(pane({ unit: 'people' }), pane());
    expect(result.status).toBe('unknown');
    expect(result.reasons).toContain('unknown_unit');
  });

  it('reason codes are closed and bounded', () => {
    const result = evaluateComparability(
      pane({
        source_kind: 'success',
        family: 'roads',
        frame: null,
        data_refs: [],
        classification_digest: null,
        verified_status: 'success',
        unit: 'people',
        denominator: 'one',
      }),
      pane({
        source_kind: 'checkpoint',
        family: 'water',
        frame: null,
        data_refs: [],
        classification_digest: 'other',
        verified_status: 'unverified',
        unit: 'households',
        denominator: 'two',
      }),
      { left: { bbox: [0, 0, 1, 1], crs: 'EPSG:4326' }, right: { bbox: [0, 0, 2, 2], crs: 'EPSG:3857' } },
    );
    expect(result.reasons.every((reason) => (COMPARABILITY_REASON_CODES as readonly string[]).includes(reason))).toBe(true);
    expect(result.reasons.length).toBeLessThanOrEqual(8);
  });
});

describe('computeMetricDifferences', () => {
  it('count difference is right minus left by hand calculation', () => {
    const result = computeMetricDifferences(
      [metricRow('parcels', { value: 12, metric: 'count', unit: 'features', denominator: 'all_features' })],
      [metricRow('parcels', { value: 17, metric: 'count', unit: 'features', denominator: 'all_features' })],
      'count',
    );
    const row = onlyRow(result);
    expect(result.direction).toBe('right_minus_left');
    expect([row.left, row.right, row.delta]).toEqual([12, 17, 5]);
    expect(row.status).toBe('comparable');
  });

  it('sum difference is right minus left by hand calculation', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: 100.5 })],
      [metricRow('population', { value: 73.25 })],
      'sum',
    );
    expect([onlyRow(result).left, onlyRow(result).right, onlyRow(result).delta]).toEqual([100.5, 73.25, -27.25]);
  });

  it('identical metric rows have zero delta, not null', () => {
    const result = computeMetricDifferences([metricRow('population', { value: 42 })], [metricRow('population', { value: 42 })], 'sum');
    expect(onlyRow(result).delta).toBe(0);
    expect(onlyRow(result).status).toBe('comparable');
  });

  it('missing right metric is null, never zero', () => {
    const result = computeMetricDifferences([metricRow('population', { value: 8 })], null, 'sum');
    const row = onlyRow(result);
    expect(row.left).toBe(8);
    expect(row.right).toBeNull();
    expect(row.delta).toBeNull();
    expect(row.status).toBe('unknown');
    expect(row.reasons).toContain('right_metric_missing');
  });

  it('missing left metric is null, never zero', () => {
    const result = computeMetricDifferences(undefined, [metricRow('population', { value: 8 })], 'sum');
    const row = onlyRow(result);
    expect(row.left).toBeNull();
    expect(row.right).toBe(8);
    expect(row.delta).toBeNull();
    expect(row.reasons).toContain('left_metric_missing');
  });

  it('missing row among multiple metrics stays null', () => {
    const result = computeMetricDifferences(
      [metricRow('a', { value: 2 }), metricRow('b', { value: 4 })],
      [metricRow('a', { value: 5 })],
      'sum',
    );
    const rows = Object.fromEntries(result.rows.map((row) => [row.metric_key, row]));
    expect(rows.a.delta).toBe(3);
    expect(rows.b.delta).toBeNull();
    expect(rows.b.status).toBe('unknown');
  });

  it('metric unit mismatch is rejected', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: 10, unit: 'people' })],
      [metricRow('population', { value: 12, unit: 'households' })],
      'sum',
    );
    expect(onlyRow(result).status).toBe('not_comparable');
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toContain('unit_mismatch');
  });

  it('metric denominator mismatch is rejected', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: 10, denominator: 'resident_population' })],
      [metricRow('population', { value: 12, denominator: 'land_area' })],
      'sum',
    );
    expect(onlyRow(result).status).toBe('not_comparable');
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toContain('denominator_mismatch');
  });

  it('metric time mismatch is rejected', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: 10, time: '2024' })],
      [metricRow('population', { value: 12, time: '2025' })],
      'sum',
    );
    expect(onlyRow(result).status).toBe('not_comparable');
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toContain('time_mismatch');
  });

  it('metric extent mismatch is rejected', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: 10, extent: { bbox: [0, 0, 10, 10], crs: 'EPSG:4326' } })],
      [metricRow('population', { value: 12, extent: { bbox: [0, 0, 20, 20], crs: 'EPSG:4326' } })],
      'sum',
    );
    expect(onlyRow(result).status).toBe('not_comparable');
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toContain('range_mismatch');
  });

  it('non-authoritative metric row is unknown', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: 10, authoritative: false })],
      [metricRow('population', { value: 12, authoritative: false })],
      'sum',
    );
    expect(onlyRow(result).status).toBe('unknown');
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toContain('metric_not_authoritative');
  });

  it('boolean count is rejected, not treated as one', () => {
    const result = computeMetricDifferences(
      [metricRow('parcels', { value: true as unknown as number, metric: 'count', unit: 'features', denominator: 'all_features' })],
      [metricRow('parcels', { value: 2, metric: 'count', unit: 'features', denominator: 'all_features' })],
      'count',
    );
    expect(onlyRow(result).status).toBe('unknown');
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toContain('invalid_metric_value');
  });

  it('non-finite sum is rejected', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: Number.NaN })],
      [metricRow('population', { value: 2 })],
      'sum',
    );
    expect(onlyRow(result).status).toBe('unknown');
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toContain('invalid_metric_value');
  });

  it('duplicate metric key is rejected', () => {
    const result = computeMetricDifferences(
      [metricRow('a', { value: 1 }), metricRow('a', { value: 2 })],
      [metricRow('a', { value: 3 })],
      'sum',
    );
    expect(result.status).toBe('unknown');
    expect(result.rows).toEqual([]);
    expect(result.reasons).toContain('duplicate_metric_key');
  });

  it('metric rows are sorted deterministically', () => {
    const result = computeMetricDifferences(
      [metricRow('z', { value: 1 }), metricRow('a', { value: 2 })],
      [metricRow('a', { value: 5 }), metricRow('z', { value: 4 })],
      'sum',
    );
    expect(result.rows.map((row) => row.metric_key)).toEqual(['a', 'z']);
    expect(result.rows.map((row) => row.delta)).toEqual([3, 3]);
  });

  it('empty metric inputs are unknown, not zero', () => {
    const result = computeMetricDifferences([], [], 'sum');
    expect(result.status).toBe('unknown');
    expect(result.rows).toEqual([]);
    expect(result.reasons).toContain('no_metric_rows');
  });

  it('metric kind mismatch is rejected', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: 1, metric: 'count' })],
      [metricRow('population', { value: 2, metric: 'count' })],
      'sum',
    );
    expect(onlyRow(result).status).toBe('unknown');
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toContain('metric_kind_mismatch');
  });

  it('metric reason codes are closed', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: 1 })],
      [metricRow('population', { value: 2, unit: 'other' })],
      'sum',
    );
    expect(result.reasons.every((reason) => (METRIC_REASON_CODES as readonly string[]).includes(reason))).toBe(true);
    expect(result.rows[0].reasons.every((reason) => (METRIC_REASON_CODES as readonly string[]).includes(reason))).toBe(true);
  });

  it('metric row count is bounded', () => {
    const left = Array.from({ length: 257 }, (_, index) => metricRow(`m-${String(index).padStart(3, '0')}`, { value: index }));
    const right = Array.from({ length: 257 }, (_, index) => metricRow(`m-${String(index).padStart(3, '0')}`, { value: index + 1 }));
    const result = computeMetricDifferences(left, right, 'sum');
    expect(result.status).toBe('unknown');
    expect(result.rows).toEqual([]);
    expect(result.reasons).toContain('evidence_too_large');
  });

  it.each(['12', null, Number.POSITIVE_INFINITY])('invalid metric value %s never becomes zero', (value) => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: value as unknown as number })],
      [metricRow('population', { value: 2 })],
      'sum',
    );
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toContain('invalid_metric_value');
  });

  it('all metric evidence mismatches are disclosed', () => {
    const result = computeMetricDifferences(
      [metricRow('population', { value: 10, unit: 'people', denominator: 'residents', time: '2024' })],
      [metricRow('population', { value: 12, unit: 'households', denominator: 'land', time: '2025' })],
      'sum',
    );
    expect(onlyRow(result).status).toBe('not_comparable');
    expect(onlyRow(result).delta).toBeNull();
    expect(onlyRow(result).reasons).toEqual(expect.arrayContaining(['unit_mismatch', 'denominator_mismatch', 'time_mismatch']));
  });

  it('does not mutate caller evidence or metric rows', () => {
    const left = pane();
    const right = pane();
    const leftRows = [metricRow('population', { value: 10 })];
    const rightRows = [metricRow('population', { value: 12 })];
    const before = JSON.stringify({ left, right, leftRows, rightRows });
    evaluateComparability(left, right, extents());
    computeMetricDifferences(leftRows, rightRows, 'sum');
    expect(JSON.stringify({ left, right, leftRows, rightRows })).toBe(before);
  });
});
