# PLAN — GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX

## 工作包与顺序

1. **WP1 决策辅助成本边界**：先把「规则未裁决」判定收敛为 `(specificity, span)` 前两元全平级的不同任务候选 ≥2；然后实现同上下文有界结果缓存与每回合真实 classify 上限（env 可配置，超限 typed 回落并披露）；最后重跑离线对照并贴前后数据。
2. **WP2 模型运行时出站强制化**：在 model_runtime 内实现 provider-base pinning；在 LLM httpx 池创建处接线（请求 hook 校验目标 origin、显式不跟随 redirect）；测试配置基址放行、改写主机拒绝、跨主机重定向不跟随、私网自托管基址可用。
3. **WP3 决策日志索引**：抽出单次 stat/强指纹源标识，命中查询后返回前复核；必要时附内容摘要防止 size/mtime 重放；补「两次读取之间追加」用例。
4. **WP4 分叉合并计数**：artifact merge 先把登记计数落定为事实，再独立运行血缘诊断；诊断异常只进 `diagnostic`/`failures` 原因码，不把已保存 merged 归零；补用例。
5. **WP5 预算 CLI**：`--json` 时 stdout 恒为单一 JSON 文档，人类可读/进度全部 stderr；补 `--check --report --json` 混排用例。
6. **WP6 哨兵复跑**：`scripts/pi_upstream_sentinel.py --from v1.10.0 --to main`，写入 `docs/PI_UPSTREAM_SENTINEL.md` 新节；若有更新正式发布，只出评估，不升级 pin。
7. **WP7 文档**：ADR-0355 + `docs/PI_RUNTIME_CONTRACT.md` + `docs/PI_UPSTREAM_COMPAT_MATRIX.md` 相关行。

## 边界

- 不改：`index.mjs`、`agent_pi_bridge.py`、`pi_event_mapper.py`、`pi_turn_*`、python_exec、工作流通知文件、`app/core/network.py`、`app/services/data_fabric/security.py`、工作流文件、`CHANGELOG.md`、共享 `.goal-loop-ledger.md`。
- 不升级 vendor pin、不改 `PI_MIN_VENDOR_TAG`。
- 不关闭决策辅助缺省启用；只限定真实调用触发条件、缓存与上限。
- 派生文件/锁文件若出现漂移，如非本波输入导致，写明归属，不越界刷新。

## 验证策略

- 每个 WP 先写/改定向失败测试，再实现；单文件定向命令，10 分钟上限。
- 新增 pytest 子集最终连续两遍。
- `python scripts/pi_tool_description_budget.py`、`pytest tests/quality/test_structural_perf_gates.py -q`、`pytest tests/integration/test_pi_vendor_contract.py`、`ruff check app/ tests/ scripts/ main.py manage.py` 各跑一次。
- pi_doctor 已在基线构建后跑通一次；不再复跑。
