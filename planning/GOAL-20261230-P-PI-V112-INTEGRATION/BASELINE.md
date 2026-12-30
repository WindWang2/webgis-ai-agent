# BASELINE — GOAL-20261230-P-PI-V112-INTEGRATION（Prompt 3）

- 分支：`zcode/p-20261230-b2494b95b`（独立 worktree `../wt-20261230-p`，主 checkout 未触碰）
- 基线：`origin/master @ b2494b95b56bc492ec96df3f4c5c24560ffffcfd`（2026-12-29，Merge PR #2571）
- 四读时间：2026-12-30；全程只读，未读取任何 CI 运行结果或 PR 检查状态

## a. 最新 master 头部（first-parent 25 条）

`b2494b95b`(#2571 QA-25 战役报告) ← `2ed41328d`(#2568 Pi catalog 中毒 worker 一次性自愈) ← `aa02e80b6`(#2567 requirements.lock 对齐 pyarrow 27/pypdf 7.4) ← #2561/#2562/#2564/#2563/#2572(dependabot) ← `778a20d64`(#2565 QA-25 平台修复五件) ← #2558–#2540（R6 清偿链）。
与任务书「已核对事实」完全一致；fetch 后 `origin/master` 未前移。

## b. 开放 PR / issue（gh 实测 2026-12-30）

- 开放 PR：**0**。
- 开放 issue：**#2569**（frame_product 渲染层断裂，case09 六轮熔断取证）、**#2570**（产品模板热图主表达压制用户 spec，case12 五轮熔断取证）。
- 与本方向（Pi vendor 升级 / 运行时韧性 / 决策辅助）无文件重叠；#2569/#2570 属渲染/产品通道立案，不在本波 21 项工作内。

## c. 最新 review 与 QA 证据

- **任务书指名的 `docs/reviews/FULL_PROJECT_REVIEW_2026-12-27.md` 在基线与全 git 历史中不存在**。实际最新全项目 review = `docs/reviews/FULL_PROJECT_REVIEW_2026-12-25.md`（第五轮，F209–F291，P0 1 / P1 16 / P2 50 / P3 15；基线 `a7896b5ad`）。本波按「实际存在的最新 review」执行四读。
  - Pi 域相关：F289（`portable_session` 决策日志扫描失败伪装空摘要、`pi_runtime_interaction` 会话桶无全局回收、`usage_ledger` 展示与准入口径不一致）——决策日志/账本相邻，本波 C2 采样账本设计时对齐其口径，不重复立案。
  - F314 / F322 / F386 出自 R6 审查（issue #2511–#2538 分发，审查正文未落 master）：F314 已由 #2544 修复（`agent_end` 非终态、仅 `agent_settled` 终结；锁定于 `tests/unit/test_pi_v1110*` 与 `app/services/chat/pi_event_mapper.py:478-600`），F322/F386 已由 #2550 修复（原型 harness SSE/回调清理）。本波以其为**回归不变量**（B4/B5），不重复修复。
- **QA-25 战役报告**（`docs/qa/visual-qa-25-campaign-2026-12.md`，PR #2571）已读：横断模式三条中「空响应/预算暴毙」（300s turn 预算在重 execute_python 链下暴毙，三案实证）为组 B 直接靶点；「spec→style 物化断裂」「recipe planner 语义断裂」属渲染/产品/配方通道，不在本波范围。修复优先级 #2570 > #2569 属他波。

## d. 契约与执行记录要点（升级六步 / 哨兵 / doctor / 测试面）

- **六步**（`docs/PI_UPSTREAM_COMPAT_MATRIX.md` §3 L58-71）：①submodule 切 tag + `bash scripts/build-vendor-pi.sh`；②`python scripts/pi_doctor.py`；③契约双件 `tests/integration/test_pi_vendor_contract.py` + `test_pi_schema_coercion_golden.py`；④`PI_JOURNEY_E2E=1` stub 旅程；⑤C1–C41 增量复核；⑥发布守卫（正式 tag 才许升 pin）。
- **哨兵**（`scripts/pi_upstream_sentinel.py`，795 行）：`--from/--to` 两份只读比较（隔离 `git clone --shared` + 独立 checkout + 缓存播种 + 构建 + doctor --json + 契约双件），协议四文档逐字节 diff，报告恒 exit 0；constrained-sampling.ts 无自动核对（归 ai 桶计数，需人工 diff 陈述）。新文档节：SENTINEL §17（升级）/§18（→main 复跑），照 §15/§16 样式。
- **doctor**（`scripts/pi_doctor.py`，七域）：FAIL fail-closed（build 缺产物/node 过低/manifest pin_mismatch/非 gitlink/低于 floor v1.5.1）→ exit 1；预算 facts 来自 `app/services/chat/pi_surface_budget_report`（tier2/surface 两组六字段 + 保留披露）。
- **P5 遗产**（`planning/GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION/DECISIONS.md`）：D4——vendor fetch 按显式 URL `https://github.com/badlogic/pi-mono.git`（earendil-works/pi 端点是陈旧镜像；不改 .gitmodules/remote）；D5——缓存键 `843110b7616ae3bb` 跨 pin 碰撞（v1.10/v1.11/main 同键），缓存条目已换入 v1.11.0 真数据（npm tarball 官方离线通道），v1.10.0 备份在 `vendor-build-cache/models-v1100-backup/`。
- **strict 清单重生成命令**：`python -m app.services.chat.pi_strict_hygiene --dump-manifest app/extensions/webgis-tools/strict-tool-manifest.json`；双闸测试 `tests/unit/test_strict_tool_manifest.py`。
- **迁移领号**：`scripts/alloc_migration.py --alloc 0134 --branch <branch> --revision <rev> --down <down>`；链头 `0131_workflow_schedule_run_running_status`（0130 缺号属历史撞号块）；`--check` 单头校验。
- **ADR 规则**（`tests/test_adr_numbering.py`）：文件名 `NNNN-<slug>.md`、首行 `# ADR-NNNN：…`、编号与文件名一致、publication_status 无 Proposed；下一可用全局编号 0363，本波按预分配用 **0366**。
- **旅程注册表**（`frontend/e2e/helpers/registry.ts`）：j92=L379、j93=L380、j96=L383（末条），数组闭合 L384。按任务书锚点：**j101 插在 j93 行之前，j102 插在 j92 行之前**；测试文件 `frontend/e2e/journeys/jNN-<name>.journey.ts`（样式照 j96）。
- **PR body 模板**（`docs/dev/pr-body-template.md`）八节字段集已核对；合并前需 `refresh_derived_artifacts.py`（本波只 `--check` 取证）。

## 环境事实（2026-12-30 实测）

- **网络**：开局时 github.com DNS 污染（`2001:2::94`/fake-IP `198.18.0.149`）+ 本地代理节点失联 → `git fetch`/`gh`/pip/npm 全部 TLS EOF；后台探针 3 轮后恢复，fetch 与 gh 四读补做完成。基线读数不受影响（对象本地已有）。
- **venv**：worktree 内 `python -m venv` 后 `pip install -r requirements-dev.txt -c requirements.lock` 因 pypi TLS 故障失败（重试无效）；主 checkout `.venv`（Python 3.12.15）与基线的 `requirements.txt`/`requirements-dev.txt`/`requirements.lock` 三文件 `diff` 全同 → **只读复用主 venv** 作为本波 Python 运行环境（已验证 pytest 9.2.0 / pyarrow 26.0.1 / pydantic 2.14.4）。装坏的 worktree venv 已删除。
- **vendor 对象**：worktree 的 `vendor/pi` 未初始化（worktree 不自动 init submodule）；主 checkout 的 submodule 对象库 **已含 v1.12.0 lightweight tag `145f6b3a1f9239e82e587ad60a17290227ae1b55`**（commit "Release v1.12.0"，2026-12-25 19:26:38 +0100；280846 objects in-pack）→ gitlink 切换与哨兵隔离克隆全程离线可完成。
- **构建链**：node v24.21.0 / npm 11.19.0（≥22.19 满足）；npm registry 默认官方源；P5 先例 `npm_config_registry=https://registry.npmmirror.com bash scripts/build-vendor-pi.sh --reinstall`（国内镜像直连）。主 checkout `vendor/pi/node_modules` 810M（v1.11.0 安装产物，只读参考/复制源）；`vendor-build-cache/models/{3f775249b6724b8b, 843110b7616ae3bb}`（后者持 v1.11.0 真数据，D5）。
- **vendor 构建计数**：上限 2（正式升级 1 + 回退验证 1）；基线读数复用 P5 产物 `planning/GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION/pi_doctor.v1110.final.txt` 与 `budget.v1110.txt`。

## 本波预分配（仓库现无波次 README，本目录即锚点表；j97–j100/j103–j105 留给同波他 prompt）

- ADR：**0366**（文件 `docs/adr/0366-<slug>.md`，首行 `# ADR-0366：`，`Status: 已实现`）。
- 迁移：**0134**（`--alloc` 协议领号，down_revision = `0131_workflow_schedule_run_running_status`）。
- 旅程：**j101**（B6，插 `registry.ts` j93 行之前）、**j102**（C6，插 j92 行之前）。
- 同波三分支：本波 `zcode/p-20261230-b2494b95b`；另两条分支名待对端 push 后 `git ls-remote` 实测（simulate_merge 收尾执行）。

## 风险登记

1. `npm ci`（--reinstall）依赖镜像可达性：恢复后网络可用；若再断，回退方案 = 复制主 checkout node_modules + `npm install --offline`（如实记录，不伪装）。
2. v1.12.0 聚合器 sha 若 ≠ `843110b7616ae3bb` → 缓存 miss → 需在线预构建（网络）或官方 tarball 通道（P5 D5 先例）。
3. `simulate_merge` 的对端分支未 push 时无法执行 → 收尾实测后如实记入 PR body。
