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
