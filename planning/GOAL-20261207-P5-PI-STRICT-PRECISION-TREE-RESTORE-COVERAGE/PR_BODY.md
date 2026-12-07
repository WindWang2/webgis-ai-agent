# PR: p5(GOAL-20261207-P5-PI-STRICT-PRECISION-TREE-RESTORE-COVERAGE): Pi strict 回落信号精化 + 127 个 items 裸对象工具等价投影（资格 ≥540/672）+ fork/tree 恢复加载 Checkpoint 接缝 + 用量覆盖与预算窗口收尾 + provider 精确成本预备 + 哨兵复跑（ADR-0335）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261207-P5 任务书（`/goal-loop` 波次；前置 = ADR-0328/0332 strict 车道与 ADR-0329/0332 用量闭环已合并）。
- Baseline：`origin/master @ 4a73b6787`（2026-12-07 快照；执行时实测无前移——开局 fetch 复核 + PR 前二次复核）。
- Dedup：open PR #2379（P1：对 `usage_ledger.py` 只注解、nightly 接线指向本波同一旅程测试文件但不改测试）、#2380（P3：frontend/atlas）。本波 30 文件清单与其占用面零交集（DEDUP_MATRIX.md 逐行核对）；合并顺序 P1 先行，本波 rebase 消化其注解。P2（agent_pi_bridge.py）零触碰。明细：`planning/GOAL-20261207-P5-PI-STRICT-PRECISION-TREE-RESTORE-COVERAGE/DEDUP_MATRIX.md`。

## 根因与证据（Problem Evidence）

1. **回落闸信号粗糙**（ADR-0332 PR_BODY `:65` 残余风险）：vendor 通道以 `status===400` 为 strict 回落信号（index.mjs `maybeEngageStrictFallback`）——context-length 型 400 触发一次性进程级 strict 降级（`suppressedStrict` 进程即焚，重启才恢复），且整剥无按工具粒度。
2. **127 个 items 位裸 object 工具无 strict 上送资格**（ADR-0332 Out of Scope 明记）：`"items":{"type":"object"}` 被 vendor `makeStrictJsonSchema` 闭合为只接受 `{}`（constrained-sampling.ts L97 字面量对象闸），必须 optout——`strict_upload_eligible=458`。
3. **fork/tree 恢复加载 Checkpoint 未接缝**（CONTEXT.md:533「A future Pi fork/tree restore loads a Checkpoint」）：续作 Checkpoint（ADR-0308/0330）只有 runtime `?revalidate=1` 消费面；vendor RPC 虽有 `fork/get_tree` 命令面，但 worker `--no-session` spawn（pi_rpc_client spawn argv）→ vendor 侧无可恢复会话态。
4. **用量覆盖残余**（ADR-0332 PR_BODY `:54` P2-8/P2-9）：`legacy_host_engine_main_loop` 在 coverage `not_included`（代码路径可达——Pi runtime 不可用时 lifespan fallback ChatEngine）；aware cutoff × naive `created_at` 列窗口漂移（psycopg2 按会话时区折算）；stderr 名单 12 × 正则 600 字符上限耦合（超限丢账）。
5. **精确成本缺 fixture 实证**：`Usage.cost.totalFromProvider`（types.ts:513）解析链路 12-06 波已建，但 wire 端到端（vendor 序列化是否保留标志）无实证。

## 改动清单（Architecture & Files）

- **WP1 回落信号精化**（ADR-0335 D1/D2）：400 body 经 vendor `formatProviderError` 拼进 `AssistantMessage.errorMessage`、`message_end` 扩展事件可达（vendor v1.8.0 实读）→ 扩展剥除决策延迟到 message_end 按宿主同款词表分类（strict/json schema/tool schema 命中才降级；context_length/other → `[strict-observed] reason=<code>` 观测行不降级）；strict 命中 → **按工具粒度**剥除（`_TOOL_NAME_PATTERNS` 提取被拒名，只重注册该工具底稿）；已剥除再被拒 → 升级整剥剩余（≤2 turn 收敛）；提取不到名 → 整剥回退闸（向后兼容）；被拒工具不在 strict 上送集 → 不剥除（typed 观测）。宿主 `record_vendor_strict_fallback(reason=…)` 透传 decision_log；`fallback_signal_stats()` 供 precision。
- **WP2 等价投影**（D3）：单元素 type 数组 `{"type":["object"]}`（JSON Schema 2020-12 §6.1.1 与单值 type 语义全等；vendor 对象闸字面量全等不命中 → 透传；37 个既有 eligible 先例）——`strict_schema_types.py` 四别名 + scenario_harness/linked_exploration 内联共 **3 文件 8 行**；manifest 重生成 **458 → 585/672**（optout 179 → 52，余为根位开放字典，C20 纪律不动）。任务书示例「补充 items: {}」经源码核实不可行（`{}` 无 type → 谓词抛错），DECISIONS D3 记偏差论证。
- **WP3 fork/tree 接缝**（D8）：`continuation_checkpoint.restore_continuation(target, source)`（typed `resumed/requires_replan/absent/blocked` + revalidate verdicts 披露；alias 不继承——target 首次 settle sequence=1 重建）；`vendor_tree.supported` 由 `pi_rpc_client.vendor_persisted_sessions_enabled()` 探针判定（`VENDOR_RPC_BASE_FLAGS` 单一事实源），当前 false + `tree_restore_unsupported`（事实披露非伪造）；无宿主恢复路由（不存在入口，伪造路由 = 伪造恢复）。
- **WP4 覆盖/窗口/上限**（D5/D6/D7）：legacy 主循环两调用点入账（caller=`legacy_host_engine_main_loop`，无双计面——turn 行仅 Pi bridge 生产写入）；`_window_cutoff_utc` 归一 naive-UTC（migrations 禁改 → 列语义确定性对齐）；`PI_STRICT_FALLBACK_LINE_CAP`（默认 600）同键两侧解耦。
- **WP5 精确成本 fixture**（D9）：fixture 闸 F4——真实 rpc-entry + 探针扩展 `pi.appendUsage`（billed/catalog 两形态）→ vendor 序列化原样保留 → 宿主 provider/estimated 桶端到端实证。
- **WP6 旅程 3 断言面**：用量入账（projection 非空 + coverage 含 host_out_of_band）/ strict 回落（触发 → decision_log 留账；未触发 → ==0）/ compaction 事实块；同 armed 门 skip 语义保持（P1 nightly 接线指向本文件且不改测试——衔接成立）。
- **WP7 可观测与文档**：pi_doctor surface 域新增 `strict_upload_eligible_ratio`（0.871）与 `fallback_signal_precision`（无线上数据 → `unavailable`，不产假 0）；矩阵 **只改 C20 行 + 新增 §4.8**（H5–H8）；`docs/PI_UPSTREAM_SENTINEL.md` §5；`docs/PI_RUNTIME_CONTRACT.md` §18（回落信号 / tree 恢复 / 精确成本）；ADR-0335。
- **WP8 哨兵**：`v1.8.0 → main`（ba1fcafef，v1.8.0-834，未发布）前瞻复跑——协议四文档逐字节全零 diff、隔离构建/doctor/契约三步全 PASS、**pin `867444aa6` 与 floor `v1.5.1` 未动**。
- 新增：`docs/adr/0335-…md`、`tests/unit/test_pi_continuation_restore.py`、`tests/unit/chat/test_usage_coverage_window.py`、planning 目录 7 文件。
- 修改：上列 WP 涉及文件；`tests/unit/test_pi_native_surface.py` 为**清偿 master 既有红测试**（基线 `4a73b6787` 同口径实测复现——长尾披露的「面内仍有 #12049 裸节点」自证前提已被前波合法清零推翻，守卫改合成裸 schema 直接钉；DECISIONS D10）。

## 验证命令与输出摘要（Test Evidence）

- `python scripts/pi_doctor.py`（六域 PASS）：
  `✔ surface  672 tools; …; strict_ratio=637/672 (94.8%); strict_upload_eligible=585 optout_transform_unsafe=52; strict_upload_eligible_ratio=0.871; constrained_sampling_enabled=true; constrained_sampling_ratio=585/585 (100.0%); provider_strict_upload=enabled; strict_fallbacks_observed=0; fallback_signal_precision=unavailable`
  （基线 `458/179` → 本波 `585/52`；`strict_ratio` 94.8% 不降；`vendor=PASS pin v1.8.0-0-g867444aa6`）
- `pytest tests/unit/chat/test_pi_vendor_strict_fallback.py tests/unit/chat/test_pi_provider_strict_upload.py tests/unit/chat/test_pi_strict_rejection_chaos.py --no-cov -q` → **29 passed**（回落分类 ≥6：strict 文本按工具粒度〔vLLM/declare 双形态〕/ context_length 不降级 + 进程级不再降级 / 升级收敛幂等 / kill-switch 零降级 / 非 strict 目标与 4xx/5xx 不剥 / 整剥回退；上限可配置；reason 入账）
- `pytest tests/unit/test_strict_tool_manifest.py tests/unit/test_strict_projection_types.py --no-cov -q` → **通过**（127 翻转 + 锚点双向：`webgis_design_spec_create` 仍在门外 / `buffer_analysis` 保持资格；逐桶 fallout = DECISIONS D3）
- fork/tree 接缝：`pytest tests/unit/test_pi_continuation_restore.py --no-cov -q` → **8 passed**（absent / resumed / map 漂移 / ref 漂移 / store 故障 / 未知版本 / spawn 事实披露翻转 / never-raise）+ 既有 continuation 20 用例全过
- coverage/admission/精确成本：`pytest tests/unit/chat/test_usage_coverage_window.py --no-cov -q` → **5 passed**（cutoff 归一 aware/naive、跨 UTC 边界、coverage 词不含 not_included legacy、legacy caller 入账）；fixture 闸 F4 → **1 passed**（携带/未携带两形态 + 台账 provider/estimated 各 1 + 3000 micro-USD 精确累计）
- real-provider 旅程：`pytest tests/integration/test_continuation_real_provider.py --no-cov -q` → **2 skipped**（`PI_REAL_PROVIDER_JOURNEY` 未 armed——诚实 not_run；P1 nightly 接线在本波扩展后的同一文件生效）
- `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py --no-cov -q` → **23 passed**；g37 + project_usage_routes 等 → **76 passed**；usage 台账相邻面（`test_pi_usage_ledger.py` + `test_usage_coverage_closure.py`）→ **16 passed**
- 哨兵（WP8）：`python scripts/pi_upstream_sentinel.py --from v1.8.0 --to main --output planning/…/SENTINEL_REPORT.md` → exit 0；隔离构建 PASS + doctor 五域 PASS（vendor WARN=隔离 tag 漂移预期披露）+ 契约 23 passed（147s）
- `ruff check app/ tests/ scripts/ main.py manage.py` → **All checks passed!**（退出码 0）
- **关键 Oracle 连续两遍一致**：新增/受波测试全子集两遍 → 均 **164 passed, 2 skipped**（78.7s / 78.1s）
- 边界：`git diff --name-only origin/master...HEAD`（30 文件）grep 硬禁区 → **零命中**；`git diff --check` → 干净；`vendor/pi` gitlink 未动（仅构建产物 untracked `.build-manifest.json`）
- 回归披露：master 既有 11 项 stale generated artifacts（P1「派生文件清零」占用面）——本波外科手术只更新 manifest 条目指纹，其余恢复 HEAD 不越界

## Review 意见与清偿（Independent Review）

- Reviewer：subagent C（独立对抗 review，只读；vendor 事件序/manifest 活体/探针事实源/词表洗白路径等 9 维实证）；结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×0 / P1 ×1 / P2 ×12 / P3 ×0；30 文件清单与 vendor gitlink/pin/floor 复核干净
- 逐条清偿：
  - `P1-1 doctor ratio 假 0`（eligible_count=None 被 `(x or 0)` 强转 0.000）→ 条件加 `is not None` + unavailable 兜底；doctor 复跑 0.871 不变
  - `P2-5 lastProvider400 复位不对称` → 复位前置无条件执行；node --check + 11 用例复跑过
  - `P2-4/P2-6/P2-8/P2-10` 注释与措辞修正（index 型映射失真 / 收敛上界改 ≤ 活跃 strict 工具数 turn / ADR 计数 51→50 / TZ 空转桩删除）
  - `P2-1/P2-2/P2-7/P2-11` 契约 §18 与 docstring 披露（流式截断不入账 / 词表对齐非同源 / precision 跨通道口径 / 写侧 TZ 假设）
  - `P2-12` BASELINE.md 证据链重写（开局 458/179 + 收尾 585/52 双块）
- 未清偿（披露）：`P2-3` buildFallbackLine 三处理论边界（生产面不可达，注释如实）；`P2-9` 扩展侧截断无 harness 用例（合成名单不可触达 600 上限，两侧同键同界为代码读证 + 宿主用例）
- Review 全文：`REVIEW.md`；修复后全子集复跑两遍均 **164 passed + 2 skipped**；doctor/ruff 复验过

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全为 additive/等价投影——schema 投影语义逐项全等（不删不宽任何约束）；runtime API/契约快照零漂移（continuation 加性键）；decision_log 复用 additive 字段；coverage 词迁移属投影文案（`not_included` 只剩 compaction）。
- 回滚开关：`PI_PROVIDER_STRICT_TOOLS=0`（kill-switch，回落与上送整体退役）；`PI_STRICT_FALLBACK_LINE_CAP` 不设即 600 默认；strict 投影回滚 = revert 单 commit + manifest 重生成；restore_continuation 为新增只读服务面（无路由消费方），revert 即消失。
- 残余风险（review P2-3/P2-9 披露）：buildFallbackLine 三处理论边界（上限只数名单段/首名不截断/12 名 slice 硬编码——生产面不可达，注释如实）；扩展侧截断无 harness 用例（两侧同键同界 = 代码读证 + 宿主正则用例）。
- 残余风险：① items 位 type 数组在真实后端 strict 子集的接受度与 37 个既有 eligible 先例同风险类（vendor 变换透传已源码级核实；ADR-0328 单次去 strict 回落兜底 + PI_REAL_PROVIDER_JOURNEY 夜间真实车道）；② message_end 分类依赖 vendor 把失败 body 拼进 errorMessage（v1.8.0 实读；上游若改错误面，整剥回退闸仍在，行为不劣于 ADR-0332）；③ 按工具粒度在多 strict 工具请求上最坏 2 turn 收敛（升级规则保证单调）；④ 流式主循环轮目录价如实 unknown（done 帧无 wire model，二次路由解析被否——DECISIONS D5）。

## Out of Scope

- 52 个根位 DictArg/OptDictArg 开放字典 + 2 个深层 items（可后续波次以同款单元素 type 数组投影清零——对根位同样无损）；51 个参数级裸 dict 变换安全化（结构性不可行，ADR-0332 既裁）。
- RPC per-tool strict 开关（vendor 协议无此面；进程内重注册即唯一杠杆）；宿主 turn 重发（bridge 所有权 + attempt 链红线）。
- 宿主 fork/tree 恢复 API 路由（不存在入口；vendor tree 恢复能力待 spawn 旗变更后按 ADR-0308 契约补）；升 pin / 动 floor；合并本 PR、等待线上 CI。
