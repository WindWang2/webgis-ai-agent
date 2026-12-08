# Contract Drift Report（自动生成）

> 由 `python scripts/gen_drift_report.py` 从各 registry 派生，请勿手改。红线：BLOCKER/MAJOR 必须清零（tests/quality/test_contract_drift_gate.py）。

- 指纹：`2e63a667f1ce54ff…`
- 计数：total=2，BLOCKER=2，MAJOR=0，MINOR=0

## api_frontend（2）

- **BLOCKER** `FRONTEND_CALL_NO_BACKEND_ROUTE` /api/v1/jobs/* — frontend calls /api/v1/jobs/* ×1 but no backend route matches
- **BLOCKER** `FRONTEND_CALL_NO_BACKEND_ROUTE` /api/v1/print-layout/author-context** — frontend calls /api/v1/print-layout/author-context** ×1 but no backend route matches
