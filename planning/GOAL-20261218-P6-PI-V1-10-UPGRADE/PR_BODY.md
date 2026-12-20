# PR: p6(GOAL-20261218-P6): vendor Pi v1.8.0 → v1.10.0 六步正式升级 + 新能力消费评估 + 决策辅助缺省值评估 + 预算护栏残余收口 + 哨兵复跑（ADR-0353）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P6 ｜ 最新 Pi 结合：vendor 升级 v1.8.0 → v1.10.0（按兼容矩阵六步正式记录）、新能力消费评估、决策辅助缺省值评估、上一波预算护栏残余收口、哨兵复跑」；前置 = ADR-0351（12-17 P6，四项残余原文）与 SENTINEL §12（「待正式 release notes 甄别」义务）。
- Baseline：`origin/master @ fe917e044`（2026-12-19 实测；任务书快照 `e0d31b89` 之后合入 #2471 hotfix —— 按任务书「启动时以实际头部为准」采用实际头部，已重新核对已核对事实：pin v1.8.0、floor v1.5.1、open PR/issue 为空均不变）。
- Dedup：执行时 open PR / open issue 均为 0（#2469/#2470/#2471 已合入）；并行波占用面（index.mjs、前端 e2e、工作流、CHANGELOG.md、python_exec、数据访问契约、P2 残余测试）零触碰（见「Out of Scope」与边界核查）。

## 根因与证据（Problem Evidence）

1. **pin 落后三个正式版本**：gitlink `867444aa6`（v1.8.0，2026-12-03）；上游已发布 v1.9.0/v1.9.1/v1.10.0（2026-12-09/10/11）。升级义务在矩阵 §3 挂了三波（SENTINEL §7/§8/§10 评估、§12 挂 release-notes 甄别），本波清偿。
2. **决策辅助自 12-03 接线以来默认不启用**（`docs/PI_RUNTIME_CONTRACT.md` §15.2 旧表：「`PI_DECISION_ASSIST` 未设（默认）→ 传输不装配」）——任务书要求离线对照评估后决定缺省值。
3. **上一波预算护栏四项残余**（ADR-0351 PR_BODY 未清偿项）：嵌套对象内层字段描述在参数护栏之外（`pi_surface_budget_report.param_description_inventory` 原口径只走 schema 顶层）；预算 CLI `--json` 未给 `--report` 时输出两段 JSON（`scripts/pi_tool_description_budget.py:123-127` 默认双模式 + 两处 `print(json.dumps(...))`）；fork-merge 整体读写失败以空报告静默通过（`app/services/artifact_registry.py:821-826` 旧行为 `except Exception: return _empty_artifact_merge_report()`）；决策日志索引存在检查→查询时间窗（`decision_log_index.py` 旧 `_indexed_entries` 一次 stat 后直接信任查询）。
4. **升级前接口面**（只读 subagent 梳理 + 本机 diff 双向复核）：协议四文档与 `modes/rpc` 源码在 867444aa..v1.9.0..v1.9.1..v1.10.0..main 全区间逐字节零 diff；`constrained-sampling.ts`/`appendUsage`/fork/get_tree/事件词表零变化；扩展 API 纯新增。

## 改动清单（Architecture & Files）

- **升级提交（`66d752b6e`，单独承载）**：vendor/pi gitlink → `23b38e60d3506a7fefc2b31db65e680f4d7a8350`（v1.10.0 标签提交，mode 160000 保持）；`PI_MIN_VENDOR_TAG` 不动（v1.5.1，pin/floor 解耦）；唯一适配 = checkout gitlink 哨兵测试随 pin 推进（`tests/unit/test_pi_vendor_capability_snapshot.py::test_this_checkout_is_gitlink_at_v1100`）。能力快照不变（17 项，无生产消费即不进快照——v1.7.0 C27–C32 先例）。
- **C 项复核结论**：C1–C35 零漂移；增量记账 **C36**（`registerPendingNamespace`/`getPendingNamespaces`/`PendingNamespace`，v1.10.0）；1.9.0 `ToolInfo.outputSchema`、1.9.1 `SystemPromptModel` 导出 no-consumer；1.10.0 codemode `reachesTools` 返回空的 Breaking 不触及宿主（扩展 load() 一次性注册，`rg` 零命中）；main 的 `directCallError` 未发布 → 禁止消费。
- **WP4 受控实验（`19e29c9a6` 附近，tests/integration/test_pi_pending_namespace_budget_probe.py 新增）**：fixture 扩展 eager vs pending 双模式活体对照；时序契约（pending_declared → session_start〔rpc 模式由 new_session 触发——C18 补充事实〕→ ready → registered）、`<ns>__<tool>` 命名契约、两模式首轮模型声明面逐名一致；预算余量增加 = 0（宿主预算由 ToolCatalog 投影治理，与 vendor 注册时机解耦）→ 判据不成立，不保留生产开关，只保留评估结论 + 回归用例。
- **WP5 缺省值翻转**：`app/services/chat/pi_decision.py::decision_assist_enabled` 未设 = **启用**；`=0/false/off` 强制关闭（旧缺省语义保留为显式关闭开关）；`=1` 显式启用；未识别取值保守按关闭；`PI_DECISION_ASSIST_TRANSPORT=none` kill-switch 不变。依据 = 离线对照（评估测试 + 数据快照）：规则回归 0、朴素一致率 1.0、健康回落率 0.0 ≤ 0.20、注入回落率 1.0、额外耗时 p95 = 30.91ms ≤ 200ms（提交快照值）（阈值全达标）。classifier 未配置仍 `no_provider` 诚实回落（不触网零成本）。
- **WP6 四项（`4ade46cfe`）**：①参数护栏递归嵌套（`param.inner`/`param[].inner`/`param.<additional>`，深度上限 6，沿用工具级分级上限；生产面 +8 行、零违例）；②`--json` 恒单 JSON 文档（双模式合并 `{ok, violations, param_violations, report}`）；③fork-merge IO 失败按阶段原因码披露（`artifact_merge_io_failure` + `source_load/target_load/target_save/merge`，空账本事实 0 仍为干净空报告）；④决策日志索引查询后同快照复核 `(size,mtime_ns)`（失配落重建，无追加保持命中）。
- **WP7/WP8 文档**：`docs/adr/0353-pi-v110-upgrade-decision-default-guardrail-tail.md`；矩阵（头部 pin 表、§3 v1.10.0 六步执行记录、§4.15 H43–H48、§5 新行）；哨兵 §13（升级六步证据 + 复跑）；契约 §15.2 门控表 + §15.2.1 缺省值评估；planning/ 目录全套。
- 新增：3 个测试文件、1 个 ADR、planning 目录；修改：`vendor/pi` gitlink、4 个宿主源文件、2 个既有测试、3 份文档。

## 验证命令与输出摘要（Test Evidence）

- `git -C vendor/pi describe --tags` → `v1.10.0`；gitlink = `23b38e60d3506a7fefc2b31db65e680f4d7a8350`；`PI_MIN_VENDOR_TAG = "v1.5.1"`（未变）
- `bash scripts/build-vendor-pi.sh` → EXIT=0（v1.8.0 基线缓存命中；v1.10.0 键 `843110b7616ae3bb` 缓存缺失 → 在线 1 次 + 收割；lockfile 守卫触发 npm ci）
- `python scripts/pi_doctor.py` → **无 FAIL**：`vendor PASS pin ok (v1.10.0-0-g23b38e60d); floor v1.5.1; version 1.10.0 (entry_probe); manifest consistent; capabilities 17/17`；`surface 683 tools; strict_ratio=639/683 (93.6%); strict_upload_eligible=639 optout=0; constrained_sampling_ratio=639/639 (100.0%); tier2_budget=16910/18432 (headroom=1522); surface_budget=31396/32768 (headroom=1372)`；rpc 活体事件词表全量；完整输出 `planning/GOAL-20261218-P6-PI-V1-10-UPGRADE/pi_doctor.v1100.final.txt`
- `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py --no-cov -q` → **23 passed**；**golden 零变化**（每处变化的原因说明：无变化即无原因——constrained-sampling.ts 与 pi-schema 面零 diff 的旁证）
- `PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_stub_llm_journeys.py --no-cov -q` → **1 passed**（36.78s）
- `python scripts/pi_upstream_sentinel.py --from v1.10.0 --to main` → main=`1d5e811fe`（v1.10.0-2829，无新正式 release tag）：四文档零 diff；隔离构建 PASS + doctor 全 PASS + 契约 23 passed；报告 `planning/.../sentinel-v1.10.0-to-main-20261219.md` + 哨兵文档 §13
- `python scripts/pi_tool_description_budget.py --report` → 三 case 余量 `18432/1522/1038`（tier2）与 `1119/1372/1415`（dynamic），**与升级前基线逐字节一致**（不低于升级前 ✓）
- `pytest tests/quality/test_structural_perf_gates.py -q --no-cov` → 7 passed, 1 skipped（基线值零改动）
- 新增 pytest 子集**连续两遍**：`pytest <11 个本波新增/修改测试文件> --no-cov -q` → 两遍各 **147 passed**（22.68s / 21.88s；`new_tests_round{1,2}.txt`）
- `ruff check app/ tests/ scripts/ main.py manage.py` → 本波 13 个改动 py 文件 **All checks passed**；全树剩 1 个 **master 既有** DTZ001（`tests/unit/test_job_stale_heartbeat_fence.py:36`，#2471 引入、P2 所有权、不在本波 diff——干净 master 同口径复现确认，本波不动兄弟目标文件）
- `git diff --check origin/master...HEAD` → 通过；`git diff --name-only origin/master...HEAD` = 30 文件，不含 `index.mjs`、`frontend/e2e/**`、`.github/workflows/**`、`CHANGELOG.md`、python_exec、数据访问契约、#2469/#2470 文件
- 回归：决策辅助全相关 71 passed；相邻消费面（audit4_tools_meta / usage_cost / usage_coverage / provider_switch_attribution）56 passed；WP6 三文件 41 passed

## Independent Review

独立对抗 review（只读 subagent，2026-12-19）：**无 P0**；P1 ×5 全清偿，P2 ×7 逐条处置如下。

| # | 发现 | 处置 |
|---|---|---|
| P1-1 | `pi_decision_wiring.get_decision_assist` 装配点注释仍是旧「默认关」语义 | **已修**：注释更新为缺省启用 + `=0` 强制关 + classifier 缺席 no_provider |
| P1-2 | 评估快照被单测重复运行覆写 + 文档引用数字（31.7）与提交快照（30.91）失配 | **已修**：测试改**仅在快照缺席时落盘**（重复运行不再覆写受管证据）；契约 §15.2.1/矩阵 H46/ADR/PR body/DECISIONS 五处统一为提交快照值 30.91 ms |
| P1-3 | 本波无 CHANGELOG 条目 | **口径说明**：`CHANGELOG.md` 为并行 P1 波所有权（任务书边界禁改），条目草稿在本 PR body「CHANGELOG 条目」节，随合并由所有者落卷 |
| P1-4 | LEDGER 第 14 轮未提交且声称的 union 分支回填当时不在库 | **已清**：union 分支补丁在 review 运行中已提交（`15fc1c85b`，reviewer 读的是中途快照）；本轮补 union 分支护栏测试 + 矩阵 H47/ADR 口径同步 + LEDGER 全部轮次随本提交入库 |
| P1-5 | 通用异常兜底复用 `artifact_merge_io_failure` 名不符实 | **已修**：新封闭原因码 `artifact_merge_failed`（stage=merge）承载非 IO 编排异常；typed IO 路径（source_load/target_load/target_save）保持 `artifact_merge_io_failure`；新增用例钉住坏锁场景分码 |
| P2-1 | 嵌套护栏不走 union 分支（与 P1-4 同源） | **已修**（`15fc1c85b` + 本轮测试）：anyOf/oneOf/allOf 分支入护栏（每组合至多 8 分支）；patternProperties/prefixItems 评估为不在生产面出现、暂不入（如实记录） |
| P2-2 | 递归 walker 环引用无 visited 集 | **已修**：`_visited` 按对象身份拦截（自引用环活体验证 + 16 护栏测试全绿） |
| P2-3 | 「消除时间窗」表述过强（复核→返回残余窗仍在） | **已修**：docstring 校准为「消除检查→查询窗；复核→返回残余窗由 append-only 下次读取自愈」 |
| P2-4 | save 成功后诊断阶段抛错时 merged 报 0（少记不虚记） | 记录：改动前同样少记、非本波回归；本波已补 stage 分型，循环体可抛点在 source 记录结构化后基本不可达 |
| P2-5 | 集成实验理论性假红（wallMs 与 driver 内部上限叠加） | 记录：stub 实际 1–2s settle、余量足够；heavy + 三层显式 skip 不 silent-green |
| P2-6 | vendor 子模块内未跟踪 `.build-manifest.json` | 记录：ADR-0301 设计（manifest 位于子模块工作树内、超项目索引天然不可见），非本波引入 |
| P2-7 | `--check`（人类可读）+ `--report --json` 组合 stdout 混排（仍单 JSON 文档） | 记录：三条主 flag 路径单文档 + rc 传播有测试钉点；机读方按约定用显式单模式 flag |
| 信息 | diff 实计 33 文件（任务书口径 30 少计 3 个 planning 证据文件），非越界 | 核对 |

## 兼容性（Compatibility）

- 协议层：零变化（四文档 + modes/rpc 零 diff 自证）；扩展 API 纯新增，宿主零消费新增面。
- schema/API/DB：无 schema 变更；fork-merge 失败报告为**加性键**（`failures[].reason_code/stage/detail` 新码 `artifact_merge_io_failure`，既有三码与计数语义不变）；预算 CLI `--json --report`（前端消费形态）形状不变，`--json` 无 flag 的合并文档为新形状（旧形态是坏的——两段 JSON 无法解析）。
- 行为变更面：①决策辅助缺省启用（关闭开关保留，见下）；②决策日志索引命中路径在查询后多一次 stat（纳秒级）；③参数清单新增嵌套行（只影响护栏报告面）。
- 回滚开关：
  - 决策辅助缺省：`PI_DECISION_ASSIST=0`（强制关闭，回到与未接线逐字节一致）+ `PI_DECISION_ASSIST_TRANSPORT=none`（传输 kill-switch）；
  - vendor 升级：revert 升级提交 `66d752b6e` + `bash scripts/build-vendor-pi.sh --reinstall` + doctor/契约复跑（floor 不动，v1.5.1 仍满足下限）；
  - WP6 各项：revert `4ade46cfe`（互不依赖、各自成块）。
- 残余风险：①决策日志索引「复核→返回」的无锁读残余窗（append-only 下次读取自愈，P2-3）；②fork-merge save 成功后诊断阶段抛错时 merged 少记（P2-4，非本波回归）；③预算 CLI `--check --report --json` 混排需机读方用显式单模式（P2-7）；④缺省启用后，已配置 `PI_DECISION_CLASSIFIER` 的部署会在出题查询上产生一次真实 classify 调用（10s 硬截止、单次无重试、失败即回落披露）——当前规则表下真实查询零采纳翻转，收益待规则表出现全平级兑现（§15.2.1 如实记录）；哨兵复跑发现 main 的 `coding_agent_core_ext` 30 文件变更挂下一波 release-notes 甄别。

## CHANGELOG 条目（草稿——本波不改 `CHANGELOG.md`：该文件为并行 P1 波所有权〔任务书边界〕，草稿随合并交所有者落卷；review P1-3 口径）

- `feat(pi)`: vendor Pi 升级 v1.8.0 → v1.10.0（六步正式记录，ADR-0353）；协议面零漂移，扩展 API 纯新增（C36 记账）。
- `feat(pi-decision)`: 决策辅助缺省改启用（`PI_DECISION_ASSIST` 未设 = 启用；`=0` 强制关闭保留；`=none` kill-switch 不变）；离线对照阈值全达标（回归 0 / 一致率 1.0 / 健康回落 0.0 / 注入回落 1.0 / p95 31.7ms）。
- `fix(pi)`: 预算护栏四项残余收口——嵌套字段参数护栏、预算 CLI 单 JSON 文档、fork-merge IO 失败原因码分型、决策日志索引 TOCTOU 消除。

## Out of Scope

- 不消费 `registerPendingNamespace` 进生产（判据不成立；消费入口在扩展侧 `index.mjs`，本波禁改——确需时单独成 PR，验收锚点 = 本波实验测试）。
- 不继续升到 main/`directCallError`（未发布 rev 纪律）；`coding_agent_core_ext` 30 文件甄别挂下一波。
- 不改 `index.mjs`、前端 e2e、工作流、`CHANGELOG.md`、python_exec、数据访问契约、#2469/#2470 文件、P2 残余测试（兄弟目标边界）；master 既有 DTZ001（`test_job_stale_heartbeat_fence.py`）归 P2 所有权，本波不触碰。
- 不合并 PR、不等线上 CI。
