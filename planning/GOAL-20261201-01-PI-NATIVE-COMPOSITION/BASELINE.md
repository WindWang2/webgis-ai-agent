# BASELINE — GOAL-20261201-01-PI-NATIVE-COMPOSITION

记录时间：2026-12-02 UTC（WP01 执行时实测，随证据更新）

## 仓库状态

- 任务书参考 master：`bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`（2026-12-01）
- 实测 origin/master（fetch --prune @ 2026-12-01T16:2x UTC）：`bdda4a03cf8b36a0ab260bb83ac9573dc59d0096` — 与任务书一致，无新提交
- 主仓库：`/home/kevin/projects/webgis/webgis-ai-agent`（`.bare` bare 核心 + 多 worktree；主 checkout 在他人分支 `zcode/docs-showcase-wechat-20261129`，本线不触碰）
- 本任务 worktree：`/home/kevin/projects/webgis/webgis-pi-native-composition-20261201T162524Z`
- 本任务分支：`zcode/goal-pi-native-composition-20261201-20261201T162524Z`（自 `bdda4a03c` 创建）
- vendor/pi gitlink：`160000 commit fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0，`vendor/pi/packages/coding-agent/package.json` version=1.7.0 实测；与任务书 pin 一致，本线不改 pin 除非 WP01 审计发现必要且可回滚）
- `.gitmodules`：`vendor/pi` → `https://github.com/earendil-works/pi.git`；worktree 内 submodule 已 init（depth 1）
- 环境：`.venv`（uv, python 3.12，符合 `.python-version`/`requires-python >=3.12,<3.14`）；`scripts/ci-local.sh` 与 CI production.yml 逐字对齐（`tests/test_ci_local_gate_contract.py` 钉住），支持 `--fast`

## PR / issue 对账（2026-12-01）

- open PR：仅 #2314（draft，`zcode/goal-gis-attribute-workbench-20261130-20261130T181419Z`）— 属性表主权线。**本线回避**其全部文件（attribute-table/*、table-panel、delivery-dialog、upload.py、geojson_guard.py、dataDelivery/table i18n、j53 journey 等，diff name-only 共 55 个文件已读取）
- 近期 merged（Pi host 直接相关，按时间倒序）：
  - #2313 `goal-pi-capability-epoch-20261130` — capability epoch、动态刷新、代际安全、模型包弃用
  - #2315 `goal-carto-direct-authoring-20261130` — 纸面直接编辑（制图线，本线只消费入口）
  - #2312 `goal-parameterized-batch-analysis-20261130` — 参数化批次
  - #2311 `goal-generated-files-lifecycle-20261130` — 生成文件生命周期/下载
  - #2301 `goal-pi-evidence-continuity-20261129` — Pi 长任务上下文连续性/续作
  - #2298 `goal-pi-v170-gis-host-20261128` — stable Pi v1.7.0 + isolated GIS host
  - #2290 `goal-pi-adaptive-execution-20261127` — provider 健康/attempt 链/预算投影
  - #2283 `goal-pi-native-decision-governance-20261126` — 有界决策辅助
  - #2276 `goal-pi-native-gis-host-20261125` — reproducible native Pi host
- 本线（01 PI-NATIVE-COMPOSITION）无同名/同功能 open PR；详细排重矩阵见 DEDUP_MATRIX.md

## 已验证的关键契约锚点（初步，待 explorer 报告细化）

- 兼容矩阵 C11–C15：tool_search 发现合并、exposure/namespace/annotations、嵌套 parentToolCallId、QuickJS 隔离、回调授权（docs/PI_UPSTREAM_COMPAT_MATRIX.md）
- `pi_result_abi.py`：4KB ref-first result envelope
- `pi_native_surface.py`：冻结 native 7 + 长尾裸名与 proxy 同 dispatch
- G29：原生 extension UI 请求，pending/answer_written/resolved 三态
- #2313：capability epoch 代际（generation/recycle、session continuation、fallback disclosure）

## 资源与并发预算

- subagents ≤ 3（A 领域正确性契约 / B 前后端测试性能 / C 独立只读审查）；主 Agent 整合+架构裁决+共享接线+PR
- 构建 -j4；pytest 串行或 -n 2（xdist 已装时）；vitest --maxWorkers ≤ 2；OMP/BLAS/MKL=1
- 详细差距矩阵：explorer A/B/C 报告回来后填入 PLAN.md 与 DEDUP_MATRIX.md
