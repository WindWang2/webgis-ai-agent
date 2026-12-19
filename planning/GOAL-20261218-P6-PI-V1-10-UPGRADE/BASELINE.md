# BASELINE

- 日期：2026-12-19（任务书口径 2026-12-18 夜）
- origin/master：`fe917e044`（任务书基线 `e0d31b89` 之后合入 #2471 hotfix；按协议以实际头部为准，已重新核对已核对事实：pin 仍 v1.8.0、floor 仍 v1.5.1、open PR/issues 为空——#2469/#2470/#2471 均已合入）
- worktree：/home/kevin/projects/webgis/wt-20261218-p6
- 分支：zcode/p6-pi-v1-10-upgrade-20261218-e0d31b89
- vendor/pi pin：v1.8.0（`867444aa64f64a5dd69efe74a620530fa5fd37ea`，describe 输出 `v1.8.0`）
- PI_MIN_VENDOR_TAG：`v1.5.1`（pi_compat.py:61，升级全程不动）
- 上游 tags：v1.10.0（`23b38e60d3506a7fefc2b31db65e680f4d7a8350`）、v1.9.1、v1.9.0、v1.8.0；main = `60ec8f044`（v1.10.0-2831，未发布）——与哨兵 §12 记录一致，无更新正式 tag
- open issues：0；open PR：0

## 只读 subagent 预评估（WP1 输入，详见 DECISIONS.md）

- 协议四文档 + modes/rpc 源码：v1.8.0→v1.10.0→main 逐字节零 diff
- 扩展 API 纯新增：ToolInfo.outputSchema（1.9.0）、SystemPromptModel re-export（1.9.1）、registerPendingNamespace/getPendingNamespaces（1.10.0）、directCallError（main 未发布，禁止消费）
- appendUsage / fork / get_tree / 事件词表 / constrained-sampling.ts：零变化
- 1.10.0 CHANGELOG Breaking：codemode reachesTools 返回空（宿主扩展 load() 一次性注册，待复核不触及）
- engines.node >=22.19.0 不变；typescript 7.0.2 恒定至 v1.10.0（main 才 7.1.1-rc）

## 实测基线（2026-12-19）

- build-vendor-pi（v1.8.0 @ worktree）：EXIT=0（model-data cache hit `3f775249b6724b8b`，model_data=cache；bundle+dist 均生成；manifest pin `867444aa6`，entry sha16 `24e4841c818de0b0`）
- pi_doctor（升级前基线）：见 `pi_doctor.baseline.txt`（venv 安装后补跑）
- 预算基线（升级前）：见 `budget.baseline.txt`（pi_tool_description_budget.py --report）
- structural perf gates 基线：见 `structural_perf_gates.baseline.txt`
