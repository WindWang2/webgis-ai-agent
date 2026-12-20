# PLAN — GOAL-20261218-P4-E2E-SMOKE-CROSS-FEATURE-JOURNEYS

目标：端到端车道在实测新头部重新变绿，补齐三条跨功能全链路旅程，核实 full/real 车道口径并加固翻转旅程。迭代上限 45 轮，token 预算 810M。

## 工作包顺序（每轮单一改动 → 亲自验证 → 记账 LEDGER.md）

1. **WP1 冒烟车道复现与修复**：当前头部 `E2E_MODE=mock CI=1` 单 worker 跑冒烟清单；逐条修复失败，retries 保持 0。
2. **WP2 j87 对话到发布**：制图产物落层 → 自动取景回执 → 评估证据看板 → 两位评审者会签批准 → 发布；LLM stub + 接口 stub。
3. **WP3 j88 代码到制图**：Python 工作台异步运行 → 产物入库 → GeoJSON 加图层 → 分位数 5 级写回 MapSpec → 保存制图样式模板。
4. **WP4 j89 调度到通知**：调度 → 立即运行 → SLA/预算阈值 → 通知已读 → 运行成本视图。
5. **WP5 full 车道**：本地单 worker 跑通一遍；失败按「旅程过期 / 产品缺陷 / 环境依赖」分诊并处理。
6. **WP6 real 车道门控**：有 docker 跑 j1/g48 real 用例；无 docker 核实显式跳过与摘要说明。
7. **WP7 稳定性**：翻转旅程按两态取证与诊断柄定位根因；加固后连续两遍一致。
8. **WP8 文档**：更新 `frontend/e2e/README.md` 与 `docs/quality/README.md` 旅程车道节。
9. **收尾**：lint/typecheck、derived artifacts、独立 review、rebase/push/PR（不合并不等 CI）。

## 构建节流纪律

- 中间过程只跑单条旅程；单条命令 10 分钟超时。
- 冒烟与 full 清单各至多完整运行 1 次；修复后的终验再加 1 次。
- Playwright 单 worker；不构建后端镜像；并行度 ≤2；禁止按 nproc 设并行度。
- 不等待线上 CI，不用 retries 掩盖失败。

## 完成判定

按任务书 Oracle 清单逐条核验；所有关键验证记录命令、结果与证据路径。
