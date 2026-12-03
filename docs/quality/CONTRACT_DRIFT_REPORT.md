# Contract Drift Report（自动生成）

> 由 `python scripts/gen_drift_report.py` 从各 registry 派生，请勿手改。红线：BLOCKER/MAJOR 必须清零（tests/quality/test_contract_drift_gate.py）。

- 指纹：`08c969226d1030f0…`
- 计数：total=10，BLOCKER=6，MAJOR=4，MINOR=0

## algorithm_contract（6）

- **BLOCKER** `ALGO_ARTIFACT_TYPE_DANGLING` moving_object.region_events — artifact type 'event_table' not registered
- **BLOCKER** `ALGO_ARTIFACT_TYPE_DANGLING` survey.frame_build — artifact type 'raster_object' not registered
- **MAJOR** `ALGO_METHOD_REF_DANGLING` network.temporal_accessibility — method_reference 'luo2009e2sfca' unknown
- **MAJOR** `ALGO_METHOD_REF_DANGLING` network.temporal_route — method_reference 'delling2009time' unknown
- **MAJOR** `ALGO_UNCERTAINTY_TERM_UNKNOWN` survey.stratified_estimate — uncertainty_outputs term 'ci95' outside vocabulary
- **MAJOR** `ALGO_UNCERTAINTY_TERM_UNKNOWN` survey.stratified_estimate — uncertainty_outputs term 'se' outside vocabulary

## api_frontend（2）

- **BLOCKER** `FRONTEND_CALL_NO_BACKEND_ROUTE` /api/v1/jobs/* — frontend calls /api/v1/jobs/* ×1 but no backend route matches
- **BLOCKER** `FRONTEND_CALL_NO_BACKEND_ROUTE` /api/v1/print-layout/author-context** — frontend calls /api/v1/print-layout/author-context** ×1 but no backend route matches

## capability_contract（2）

- **BLOCKER** `CAP_ARTIFACT_TYPE_DANGLING` region_events — artifact type 'event_table' not registered
- **BLOCKER** `CAP_ARTIFACT_TYPE_DANGLING` survey_sampling — artifact type 'raster_object' not registered
