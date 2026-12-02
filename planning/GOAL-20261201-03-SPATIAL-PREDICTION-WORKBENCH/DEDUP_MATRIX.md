# Deduplication matrix

| Requirement / adjacent capability | Existing evidence | Decision |
|---|---|---|
| Block CV / shared folds | ADR-0300; `geo_analysis/cv.py`; `interpolation_block_cv` | reuse; do not create another splitter |
| Fair candidate experiment / ≤24 budget / adoption receipt | `method_experiment/{plan,runner,evaluate,service,state}.py` | deepen receipt into prediction plan |
| Interpolation algorithms | `geo_analysis/{interpolation,interpolation_compare,kriging,rbf_interpolation,tin_interpolation,regression_kriging}.py` | reuse actual implementations |
| Raster atomic writes / nodata | #2259 and current raster authoring/store | reuse |
| Raster sampling products / durable execution | #2119 `raster_sampling` | consume as pattern/interface, not duplicate |
| Exact partition/incremental reuse | #2296 geocompute | reuse if prediction chunking is added |
| Raster map layer / tile service | #2304 and current raster services | reuse |
| MapSpec/cartography acceptance | #2302 and current lifecycle | reuse; no template ownership |
| Parameterized model batches | #2312 | reuse for multi-batch needs; no scheduler |
| Model/package registry | #2277 | save plans only through existing explicit model/workflow operations |
| Attribute table | open #2314 | avoid all files/semantics |
| Contextual map comparison | open #2316 | no prediction-domain overlap; generated API docs only |
| Generated assets delivery | open #2317 | no prediction-domain overlap; generated API docs/OpenAPI only |

## WP classification (initial)

| WP | Classification | Rationale |
|---|---|---|
| WP01 | deepen | algorithms/experiment exist; audit actual product closure |
| WP02 | deepen | qualification exists; prediction-domain/grid contract needs verification |
| WP03 | deepen | block CV exists; independent holdout/adoption linkage needs verification |
| WP04 | missing/partial | executable adopted prediction plan is the likely gap |
| WP05 | partial | raster store exists; prediction materialization/product receipt likely missing |
| WP06 | partial | kriging variance exists; product diagnostics/calibration likely incomplete |
| WP07 | partial | raster/MapSpec exists; prediction-specific layer descriptors likely missing |
| WP08 | partial/deepen | method-experiment UI exists; complete prediction journey likely missing |
| WP09 | missing/partial | targeted real journeys need addition |
| WP10 | deepen | existing oracles/tests; add prediction-product/performance coverage |
| WP11 | deepen | method cards/help exist; update actual prediction semantics |
| WP12 | pending | final evidence gate |

## Delivered classification update

- WP01–WP03: **deepened** — real capability audit, TIN/trend experiment candidates, OOF residuals, missing-prediction disclosure.
- WP04–WP06: **delivered** for IDW/OK/RBF/TIN/trend — immutable plan, atomic GeoTIFF, mask/variance/residuals; regression-kriging product remains explicitly out of current plan contract.
- WP07–WP08: **delivered** — existing MapSpec/raster channel, shared color stretch, method-experiment panel prediction step.
- WP09–WP10: **delivered except live Pi dynamic-surface blocker** — real backend/browser-component/scientific/performance journeys pass; real Pi dispatch reaches the inspect tool, then the existing surface returns `abstained/no_candidates`.
- WP11: **delivered** — ADR-0316, user guide, method cards and API docs.
- WP12: **in progress** — final gates and independent review.

## Runtime audit findings (Role A)

| Method | Algorithm / validation | Experiment / adoption | Product output | Decision |
|---|---|---|---|---|
| IDW | `interpolation.py:idw_surface`, `idw_loocv` | card + block CV | H3 FC; scalar LOOCV quantiles only | reuse; add true grid raster + explicit no-variance |
| Ordinary kriging | `kriging.py:ordinary_kriging`, `cross_validate_kriging` | card + block CV | H3 FC + variance/stddev FC; tool drops PI95 fields | reuse; preserve variance/PI95 semantics in raster product |
| RBF | `rbf_interpolation.py:rbf_predict`, `rbf_loocv` | card + block CV | H3 FC; scalar residual quantiles | reuse; add true grid raster + explicit no-variance |
| TIN | `tin_interpolation.py:tin_predict`, `tin_loocv` | legacy comparison only; absent cards/block CV | H3 FC; outside-hull omission | deepen cards/adapter; raster nodata hull |
| Trend | `trend_surface.py:trend_predict`, `trend_loocv` | block-CV vocabulary only; absent cards | H3 FC with extrapolated flag | deepen cards/adapter; raster extrapolation mask |
| Regression kriging | `regression_kriging.py:regression_kriging_predict` | absent cards/block CV | H3 FC + residual-stddev FC | audit/representative path; covariate-grid contract required |

Additional confirmed gaps:

- `AdoptionReceipt` has no source revision, actual trial parameters, grid or output refs (`state.py:68`).
- `ExperimentInput.crs_hint` / `unit_hint` are not consumed by trial construction (`runner.py:250`).
- Legacy comparison ranks LOOCV and k-fold RMSE together (`interpolation_compare.py:88,247`); new product must use the common method-experiment protocol.
- `sample_floor` is compiled but not consumed by the runner (`plan.py:325`).
- Failed folds are skipped while `CVReport.n_samples` still reports full input (`cv.py:276`); product receipts must disclose evaluated counts.
- RBF card says global solve while implementation defaults to local `neighbors=32`; correct the card when extending it.
