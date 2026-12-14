# PR: p2(GOAL-20261214-P2-CONTRACT-REGISTRY-TAIL): 契约与注册表收口——findings 棘轮复核 + 结构基线 + binding_unbacked 披露进位 + portable_session 类型化

> **合并顺序：P1 之后。** 本 PR 不合并、不等线上 CI。

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261214-P2-CONTRACT-REGISTRY-TAIL`（P2 基础完善：#2421 并入后仍未收口的契约与注册表红灯清零，六个工作包 WP1–WP6）。
- Baseline：`origin/master @ 8e78987a1`（2026-12-14，Merge PR #2438；执行时实测；与任务书快照比对：任务书失败清单来自 run 49074182547（提交 `d018321bb`，早于 #2438 三个 first-parent 提交），定向复核证实其中 10/13 目标已被 #2438（含提交 `412f62cbf`）清零，本 PR 只处理残余三项）。
- Dedup：开局 `gh pr list --state open` 为 0；本分支触碰的 7 个文件均不在 P1（Schemathesis 测试/派生文件台账/CHANGELOG）、P3（年鉴）、P4（数据适配器/地形/瓦片/FAISS/GeoAI 前端）、P5（session_fork/continuation_checkpoint/session_cancellation/agent_pi_bridge/harness_kernel settle）占用清单内；派生文件再生成仅为本分支自身代码变更的指纹同步（合并顺序 P1 之后，冲突以 P1 为准重放）。

## 根因与证据（Problem Evidence）

1. **WP1 残余（唯一未愈的 #2438 红灯）**：`tests/unit/gis_tool_conformance/test_live_registry_audit.py:64` 的 `binding_unbacked` 上限 254 在本树实测 **256**。根因：254 定钉树 `69fded76b`（#2438 分支的 review-fixes 提交）早于 #2421（`e9ae2289b`，execute_python / python_workspace）合入；两树 unbacked 集合逐名比对 **+2/-0**（新增恰为 `execute_python`、`python_workspace`，无移除、无漂移）。两工具声明 platform 能力 `python_code_execution`（`app/lib/gis/capabilities/platform.py:245`，声明型、无算法链 producer，#2421 未新增任何算法条目），与既有 254 个交互/编排面同型。8e78987a1 合并时该测试 CI 未出结果（流水线排队），红灯带病入 master。
2. **WP3（结构基线红灯）**：`tests/quality/test_structural_perf_gates.py` 报 `multi_domain_turn 39467 > 39459`（CI 在 d018321bb 实测 39469）。逐工具 diff（对基线提交 a3c388714 实测，其值 39459 与 committed 基线逐字节吻合，证实测量环境等效）：**+10** = `list_available_tools` 的 `domain` 枚举新增 `'python'`（#2421 新执行面的领域词表，`app/tools/categories.py`），**−2** = `ts_smooth_gapfill` values 描述补偿（#2438 自带），净 +8 属**新增能力的结构性增长**。
3. **WP6（类型债）**：`app/services/chat/portable_session.py` 存留 11 处 `dict[str, Any]` / `Dict[str, Any]`（#2438 债务棘轮 dict_str_any 中归该文件的部分），函数边界与 bundle 形状无类型化结构。
4. **WP2/WP4/WP5（复核即清）**：findings 棘轮 43 条（TOOL_UNTESTED 8→27 等）已由 #2438 提交 `412f62cbf` 全部清账（本树复测 `test_findings_ratchet_gate.py` 14✅）；binding taxonomy 三 intent（`ApplyFlowProductIntent` 等）已由 #2438 的 taxonomy.py 改动覆盖（15✅）；`recipes.md` 指纹已一致（17✅）；「把地图导出成图片」→ `finalize_display` 已可达（6✅）。均无待办。

## 改动清单（Architecture & Files）

- **binding_unbacked 披露进位 254→256**（`test_live_registry_audit.py`）：沿用文件自身六次进位先例（61→63→64→74→111→254），按其登记格式写入逐名比对证据（69fded76b vs 8e78987a1，+2/-0，恰为 #2421 两工具）与「新增算法链后由各自波次回推」的回收条款。非本波自身债务增长——是既有红灯的披露性清偿，**显式披露供 review 裁决**（见 Review 节）。
- **结构基线最小刷新**（`tests/quality/structural_baselines.json`）：仅 `context_chars_multi_domain_turn` 39459→39467 一键。`STRUCTURAL_UPDATE_BASELINES=1` record 模式会把本地实测的 network/no_domain（committed 基线在其自身记录点即虚松 1502 字符，成因：历史描述瘦身未同步基线）一并收紧，而这两 case 的 CI 环境等效性未经验证 → 回退全量重写、保五键不变，CI 对这两键行为与现状完全一致；multi_domain 数值经 CI 算术两重验证（39459+10−2=39467 与 d018321bb 实测 39469−2=39467）。
- **portable_session 类型化**（`app/services/chat/portable_session.py`）：11 处 Any dict → 6 个 TypedDict（`UsageSummaryAvailable`/`UsageSummaryUnavailable`/`DecisionSummaryEntry`/`DecisionSummaryPage`/`DecisionLogSummary`/`PortableSessionBundle`）；`bundle_fingerprint` 参数 `Dict[str, object]`→`Mapping[str, object]`（TypedDict 可赋值、运行时只读 .get）。**对外 JSON 形状逐字节不变**：TypedDict 仅静态类型面（`from __future__ import annotations`），`bundle_fingerprint` 在字面量中以第 8 键（末位）占位后覆写，序列化键序与原「字面量 7 键 + 追加第 8 键」一致；零新增运行时依赖。
- **派生文件再生成**（`scripts/refresh_derived_artifacts.py` 一次）：`QUALITY_MANIFEST.md`/`quality-manifest.json`（内容指纹 + test 引用索引新增 `test_live_registry_audit.py` 对两 python 工具的引用）、`quality-report.json`、`generated-artifacts.json`；`python scripts/check_generated_staleness.py` 通过。
- 新增：无代码文件新增（仅 planning 过程文档目录）。
- 修改：上列 4 类共 7 文件；`requirements.lock`、`app/services/tool_catalog.py`（tier-2 预算常量）、`docs/quality/findings-baseline.json`、CHANGELOG **零接触**。

## 验证命令与输出摘要（Test Evidence）

- WP1 七文件各一次单文件运行（每结果对应独立代码状态，不重复计数）：
  - `.venv/bin/python -m pytest tests/unit/gis_tool_conformance/test_live_registry_audit.py -q` → 修复前 `1 failed, 5 passed`（256>254）→ 修复后 **6 passed**
  - `… tests/unit/gis/test_g02_science_oracles.py -q` → **22 passed**（#2438 已修）
  - `… tests/test_import_boundaries.py -q` → **17 passed**（两次：基线复核 + WP6 后回归，均过）
  - `… tests/test_prompt_tool_name_integrity_438.py -q` → **4 passed**
  - `… tests/unit/test_audit4_catalog_and_discovery.py -q` → **15 passed**（tier-2 schema 预算 #2438 已修，预算常量未动）
  - `… tests/unit/test_pi_abi_adversarial.py -q` → **13 passed**
  - `… tests/test_critical_auth_hardening.py -q` → **12 passed**
- WP2/WP4/WP5 复核：`… tests/quality/test_findings_ratchet_gate.py -q` → 14✅；`… tests/unit/gis_harness/representation_binding/test_binding_taxonomy.py -q` → 15✅；`… tests/unit/gis_harness/test_workflow_guards.py -q` → 17✅；`… tests/unit/test_pi_surface_metrics.py -q` → 6✅
- WP3：`STRUCTURAL_UPDATE_BASELINES=1 … tests/quality/test_structural_perf_gates.py -q`（一次记录）→ 回退全量、单键刷新后 `… -q` → **7 passed, 1 skipped**（两遍一致：7✅ ×2）
- WP6：`rg -n "dict\[str, Any\]|Dict\[str, Any\]" app/services/chat/portable_session.py` → **0**；`… tests/unit/test_pi_continuation_restore.py tests/unit/test_pi_restore_entry_points.py -q` → **18 passed**；`… tests/test_import_boundaries.py -q` → **17 passed**
- 收尾终验（唯一一次多文件合跑）：`.venv/bin/python -m pytest tests/quality/test_findings_ratchet_gate.py tests/quality/test_structural_perf_gates.py tests/quality/test_quality_manifest_gate.py tests/unit/test_pi_surface_metrics.py tests/unit/gis_harness/representation_binding/test_binding_taxonomy.py tests/unit/gis_harness/test_workflow_guards.py tests/test_import_boundaries.py -q` → 首轮 `1 failed, 87 passed`（manifest 指纹因本分支代码变化过期）→ `refresh_derived_artifacts.py` 再生成后复跑 **88 passed, 1 skipped**
- 派生物新鲜度：`python scripts/check_generated_staleness.py` → `generated artifacts up to date (input fingerprints match)`，退出码 0
- 纪律：完整构建（pnpm build / Docker / vendor/pi）**0 次**；全量测试 **0 次**（收尾终验为任务书指定的 7 文件合跑，非全仓）；所有命令单文件/定向、超时 10 分钟内、同一代码状态不重复跑（WP6 后的 import_boundaries 与 structural 复跑均为新代码状态的首跑）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（与实现者分离）；结论：**ACCEPT——无未处理 P0/P1**
- 计数：P0 ×0 / P1 ×0 / P2 ×1 / P3 ×4
- 逐条清偿：`P2-1 multi_domain 计数闸顶格（55=52+3 slack 用满，master 既有）` → PR body 披露（见下）+ 归属后续基线卫生波次；`P3-1/2/3`（注解面过度承诺/静态不兼容/Optional 超集，运行时零影响、mypy 白名单不含本文件）→ 如实接受；`P3-4` 注释路径简写（语义无损）→ 如实接受
- 未清偿项：无（P2-1 以披露+归属闭环，P3×4 reviewer 自评可忽略）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：portable_session 对外 JSON 形状逐字节不变（TypedDict 为纯静态注解）；structural_baselines 单键 +8 为测试明示的刷新路径；binding_unbacked 上限推进为披露性（附逐名证据，测试内登记回收条款）；派生文件为账本类自愈再生成。
- 回滚开关：无 flag；revert 单 commit 即可（改动 7 文件互相独立可部分回退）。
- 残余风险：① network/no_domain 结构基线虚松 1502 字符为**存量状态**（本 PR 未触碰，归属后续基线卫生波次，需先证实 CI 环境等效）；② binding_unbacked 债务 256 为披露性上限，按文件先例待算法链波次回推；③ **multi_domain 计数闸顶格**（review P2-1：`schema_count_multi_domain_turn` 实测 55 = 基线 52 + COUNT_SLACK 3，#2421 两 python 工具入选择面所致、master 既有状态；下一次任何工具进入该选择面即触发 count 闸，届时需按当时组成抬 count 基线并披露）；④ lockfile-freshness 本地闸因本地 uv 版本（0.13.5 vs CI pin 0.13.1）解析漂移不可复现，requirements.lock 零接触、以 CI 为准。

## Out of Scope

- findings 棘轮 43 条、taxonomy 三 intent、recipes 指纹、Pi 表面映射、tier-2 schema 预算：#2438 已清（本 PR 仅复核记账，不重复改动）。
- network/no_domain 结构基线的虚松收口：归属后续基线卫生波次（需 CI 环境等效性证据）。
- portable_session 更深层重构（dataclass 化、checkpoint payload 强类型）：本波仅类型注解面，行为零变更。
- CHANGELOG 与台账收录：由 P1 统一收录（本 PR 仅在 PR body 提供条目草稿）。
