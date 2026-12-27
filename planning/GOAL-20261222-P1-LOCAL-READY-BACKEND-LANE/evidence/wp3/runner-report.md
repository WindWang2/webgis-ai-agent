# Local Quality Run（runner 生成）

- 车道：['backend']
- 总判定：**FAIL**（总耗时 11568.8s）

## backend — FAIL（backend（后端主车道，--cov 门；与 production.yml test-backend 同口径）（分片模式 six-shard））

- `resume shard 1 (reused verified artifacts) …` → exit=0（1884.6s）
- `resume shard 2 (reused verified artifacts) …` → exit=1（5163.9s）

```
复用分片 2：{'tests': 6148, 'failures': 0, 'errors': 9, 'skipped': 40, 'passed': 6099}
```
- `/home/kevin/projects/webgis/wt-20261222-p1/.venv/bin/python -m pytest -n 2 --dist …` → exit=0（2075.4s）
- `/home/kevin/projects/webgis/wt-20261222-p1/.venv/bin/python -m pytest -n 2 --dist …` → exit=1（2378.8s）

```
app/utils/geojson_prefix_sampler.py                                            65     65     0%   16-105
app/utils/path.py                                                              42      9    79%   18-19, 95, 98, 100, 102, 109-111
app/utils/security.py                                                          33      8    76%   30-38, 47
app/utils/sse.py                                                              116     20    83%   68-69, 107, 110-117, 143-144, 189, 239, 241, 249, 268, 274, 278
---------------------------------------------------------------------------------------------------------
TOTAL                                                                      407167 186574    54%
Coverage XML written to file coverage.xml
=========================== short test summary info ============================
FAILED tests/unit/test_debt_ratchet.py::TestCheckGate::test_checked_in_baseline_passes
1 failed, 8153 passed, 25 skipped, 6751 warnings in 2363.05s (0:39:23)
```
- `/home/kevin/projects/webgis/wt-20261222-p1/.venv/bin/python -m pytest -n 2 --dist …` → exit=1（2126.9s）

```
app/utils/path.py                                                              42      9    79%   18-19, 95, 98, 100, 102, 109-111
app/utils/security.py                                                          33     11    67%   30-38, 44-47
app/utils/sse.py                                                              116     20    83%   68-69, 102, 107, 110-117, 143-144, 239, 241, 249, 268, 274, 278
---------------------------------------------------------------------------------------------------------
TOTAL                                                                      407167 188776    54%
Coverage XML written to file coverage.xml
=========================== short test summary info ============================
FAILED tests/unit/test_geocompute_v6_scheduler.py::TestDurableScheduling::test_standby_coordinator_never_double_executes
FAILED tests/unit/feature_edit/test_shared_edit_quality.py::TestPerfCurve::test_index_and_preview_scaling[100-60.0]
2 failed, 5980 passed, 28 skipped, 5 xfailed, 25638 warnings in 2110.94s (0:35:10)
```
- `/home/kevin/projects/webgis/wt-20261222-p1/.venv/bin/python -m pytest -n 2 --dist …` → exit=1（4983.3s）

```
FAILED tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time
FAILED tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time
FAILED tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time
FAILED tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time
FAILED tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time
FAILED tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time
FAILED tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time
FAILED tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time
FAILED tests/unit/data_fusion_authoring/test_scale.py::test_scale_20k_recall_and_bounded_time
10 failed, 6150 passed, 35 skipped, 1085 warnings in 4968.07s (1:22:48)
```
- 分片计数：{'passed': 39199, 'failures': 4, 'errors': 18, 'skipped': 211}；总覆盖率 None%（下限 None%）
- 失败原因：分片 2 失败（exit=1）
- 失败原因：分片 4 失败（exit=1）
- 失败原因：分片 5 失败（exit=1）
- 失败原因：分片 6 失败（exit=1）
- 失败原因：覆盖率门未运行（存在失败/缺片分片，combine 未执行）——fail-closed
