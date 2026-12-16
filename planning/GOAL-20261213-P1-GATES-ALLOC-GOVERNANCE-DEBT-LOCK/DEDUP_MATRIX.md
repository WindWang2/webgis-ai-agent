# DEDUP_MATRIX — GOAL-20261213-P1-GATES-ALLOC-GOVERNANCE-DEBT-LOCK

| 债务/红灯项 | 归属 | 本波动作 |
| --- | --- | --- |
| `0119` 双迁移未领号 + 年鉴改号 | P1（本波） | 拆分修复（WP1） |
| derived-artifacts-refresh.yml / model-catalog-refresh.yml 治理不变量 | P1（本波） | 修复（WP2/D5） |
| `scripts/model_catalog_drift_check.py` 缺失 | P1（本波） | 新建 + 6 夹具自测（WP2/D6） |
| `routing.py` except_silent L95/L498 | P1（本波） | 改 debug 日志（WP3） |
| `atlas_jobs.py` god_modules + dict_str_any 25 处 | P1（本波） | 拆分 + object 化（WP3/D3/D4） |
| `local_yearbook.py` unannotated_defs 8 处、`local_cartography/batch.py:156` 静默异常、templates/batch/local_yearbook dict_str_any | **P3** | 不碰（验收清单核对项） |
| `session_fork.py`（15）/`portable_session.py`（11）dict_str_any | **P5/P2** | 不碰 |
| requirements.lock 两处漂移 | P1（本波） | 重编译（WP4） |
| 术语表矩阵缺 0340/0341 | P1（本波） | 补矩阵（WP5） |
| env.py 缺 5 模型 import | P1（本波） | 补 import（WP6） |
| skill_api 两例 / geocompute metrics 一例陈旧期望 | P1（本波） | 按判定改测试（WP7/D7） |
| 派生文件复核 | P1（本波） | --check（WP8） |
| CHANGELOG 0.1.13 + 台账 4 行 | P1（本波） | 落盘（WP9） |
| P2 python 工具 schema/预算常量/注册表；P4 适配器/地形/瓦片/FAISS；P5 Pi/harness 文件 | 其波 | 不碰（git diff 核对项） |
