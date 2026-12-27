# REVIEW — GOAL-20261222-P1-LOCAL-READY-BACKEND-LANE

## 独立评审

- 评审方式：只读 subagent，审阅 `scripts/quality_runner.py`、新增分片单测、WP4 python_exec 债务清偿与相关文档；未修改文件、未运行 CI。
- 最终结论：**No P0/P1 found in the current changes.**
- 计数：P0 ×0 / P1 ×0（评审过程中发现的多项 P1 已逐条清偿）；P2/P3 未单独计数。
- 本地验证：`tests/unit/test_quality_runner_backend_shards.py` + 原样 `tests/unit/test_quality_runner_lane_mapping.py` = **50 passed**（35 新 + 15 既有）。

## P1 发现与清偿记录

1. **中断遗留分片子进程**：`_run_subprocess_step` 增加 `BaseException` 清理，脚本入口将 SIGTERM 映射到同一路径；超时/Ctrl-C/SIGTERM 均 kill 整个进程组。新增真实子进程存活标记回归。
2. **恢复可复用编辑前旧片**：恢复身份新增 `manifest_sha256`、coverage digest、JUnit 计数与保守全局输入指纹；本轮启动、每片启动、每片结束指纹必须一致，漂移即 fail-closed。
3. **输入覆盖不足**：指纹遍历仓库全部相关文件（含未跟踪源码、planning markdown、vendored dist、dotfiles），排除运行时 `tmp/data/logs`、缓存、依赖安装与构建产物；包含文件模式、`git ls-files -s -z` index 身份、Python/依赖版本与测试相关环境。runner 控制变量和 agent/session/UI 上下文不参与，`PYTEST_ADDOPTS`、`DATA_DIR`、browser opt-ins、parity controls 等参与。
4. **身份采集失败被当作有效指纹**：git index 与依赖元数据错误直接传播，runner 转为 `None` 并由聚合器拒绝。
5. **随机 hash seed 未入身份**：未显式设置或 `random` 时固定 `PYTHONHASHSEED=0`，显式数值 seed 保留；回归检查子进程环境。
6. **失败报告可读性**：未运行覆盖率门显示「未运行」，不再渲染 `None%`。

## 外部占用面阻塞（非本 PR 代码缺陷）

P4 `app/services/workflow_runtime/notification_delivery.py:664` 的 `_writeback(..., **values)` 仍缺参数注解。按任务书禁触边界不修改；因此 `debt_ratchet.py check` / `ci-local.sh --fast` 在该 P4 修复合入前仍会如实报红。本 PR 已清偿其余全部未占用残余。

## 补充评审：WP5 顺序污染 fixture teardown（后补改动）

- 只读 reviewer 单独审阅 `tests/data/test_project_data_refresh_review_fixes.py` 的 `db` fixture `try/yield/finally` 清理与受害者断言：**No P0/P1 found**。
- 复核确认：`s.rollback()` 清理中断事务状态、先删 `ProjectDataset` 再删 `Project` 符合批量 `Query.delete()` 下的 FK 顺序、`finally` + `s.commit()` 保证异常路径落盘清理；未放松任何测试断言、未改产品代码。
