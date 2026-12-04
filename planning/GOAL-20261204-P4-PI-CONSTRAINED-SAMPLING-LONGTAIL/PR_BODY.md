# PR: feat(goal-20261204-p4): Pi 扩展侧 constrainedSampling opt-in + 长尾 strict 注解第二波（strict_ratio 85.3%，启用率 100%）（ADR-0325）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书《P4 ｜ 最新 Pi 结合：扩展侧 constrainedSampling opt-in + 长尾 strict 注解（strict_ratio 68.3% → ≥80%，启用率 100%）》；前置：#2350（P5 strict 第一波，已合并）、#2344（index.mjs 解除占用，已合并）。
- Baseline：`origin/master @ d73b0d47d735975e441d10e9489915fe2d8bd54a`（2026-12-04，执行时实测 fetch 后 rev-parse；与任务书快照比对：**无漂移**，vendor pin v1.7.0 gitlink `fb0fe823` 未变）。
- Dedup：见 `planning/GOAL-20261204-P4-PI-CONSTRAINED-SAMPLING-LONGTAIL/DEDUP_MATRIX.md`——open PR #2354（4 个工具文件 0 接触）/ #2355 / #2356（ADR 编号 0325 空闲核实）；P5 vendor-pin PR 未开（index.mjs import/register 区 0 改动让位；合并顺序：本 PR 先合，P5 拥有下一次 manifest 再生成，其 CI 闸会强制重跑生成命令）。

## 根因与证据（Problem Evidence）

1. `scripts/pi_doctor.py:415-425`（基线）`_probe_constrained_sampling` 只 grep 扩展源码文本，`constrained_sampling_enabled` 恒 false——扩展从未 opt-in，线上 strict 车道停在「预接入卫生」。
2. `app/extensions/webgis-tools/index.mjs:473-507` registerTool 循环不透传任何 constrainedSampling；vendor v1.7.0 `ToolDefinition.constrainedSampling` 为 `false | {type:"json_schema", strict:"prefer"|"require"} | grammar`（`coding-agent/src/core/extensions/types.ts:619`），opt-in 面存在但零使用。
3. `app/services/chat/pi_strict_hygiene.py` 完整上游拒绝谓词只被测试与诊断消费——没有可被扩展加载的名单产物；212/668 工具 typed_non_strict（P5 DECISIONS 逐桶账）。
4. bundled provider models.json 走 `openai-completions` 且未设 supportsStrictMode → vendor 默认 `supportsStrictMode: false`（`openai-completions.ts:1620`）：任何 opt-in 必须 prefer（require 在 `constrained-sampling.ts:268-271` 直接 throw，全部带工具请求硬失败）。

## 改动清单（Architecture & Files）

**关键契约（成文）**
- manifest 驱动 opt-in：`app/extensions/webgis-tools/strict-tool-manifest.json` = `{name: {strict_clean, bucket}}`（668 工具、排序键、无时间戳、确定性字节可复现）；生成命令 `python -m app.services.chat.pi_strict_hygiene --dump-manifest <path>`（与 pi_doctor/前门闸共享同一谓词实现）。**不含 `webgis_execute`**（扩展自注册 proxy，`arguments` 开放对象不参与 opt-in）。
- 扩展投影：`loadStrictCleanSet()` 以 `new URL("./strict-tool-manifest.json", import.meta.url)` 解析（jiti 加载语义、cwd 无关）；缺失/损坏 → 空 Set + stderr 一行，**绝不 throw**（factory 抛错 = vendor loader 丢弃整个扩展）。`strict_clean===true` → `registration.constrainedSampling = {type:"json_schema", strict:"prefer"}`；其余不设 = 线上 `strict:false`（原语义）。prefer 而非 require 的裁定与 provider compat 现状（prefer 静默回 strict:false）如实成文于 ADR-0325——本 PR 交付的是**注册面 opt-in 与逐工具可观测**，provider 层真实 strict 上送待 strict-capable compat（单独波次）。
- 一致性双闸：① `test_strict_tool_manifest.py` committed == 谓词现算（增/删/改任一条目即红，负例自证）+ 真实 index.mjs node harness（实际声明 constrainedSampling 的注册集合 == strict_clean 集合）+ manifest 缺失/损坏降级负例；② `app/lib/quality/artifact_graph.py` 登记（inputs=谓词+投影两模块；`app/tools` 数据面由闸①更高保真覆盖）+ `docs/quality/generated-artifacts.json` 指纹账本刷新。
- pi_doctor 逐工具统计：启用数唯一来源 = 真实注册通道（生产 dump × node eval 捕获 `registration.constrainedSampling`；extension 域 harness 顺带回传 `constrained` 计数）；`constrained_sampling_ratio=<启用>/<strict_clean>` ≠100% → WARN + 重生成 remediation；文件级 grep 降为**回退**（node 缺席时 ratio 标 unavailable，不产假 100%）；`--json` surface facts 六字段。
- 长尾注解第二波（114 工具 / 34 个工具文件，全部翻转 clean）：P5 等价投影机制 + 18 个新别名（`strict_schema_types.py`；含 review P1-2 清偿新增的 `BboxArg`；`DictArg/OptDictArg/DictListArg/OptDictListArg/OptIntListArg/OptNumMatrixArg/DatasetArg/StrDictArg/OptStrDictArg/AnyJsonArg/NumListArg/NumArrayArg/OptNumArrayArg/StrOrNumListArg/StrOrListArg/BareListArg/OptBareListArg`）+ **`additionalProperties: true` 删除 = RFC 6901 语义 no-op**（pydantic 对 `Dict[str, Any]` 生成该键、上游谓词拒绝任何非 false 值；删 no-op 键 ≠ 删约束，删值类型才是删约束）+ Any 按工具体合同收窄 + Field 约束随投影 inline 搬运（cube_window maxItems 4/16/64、linked_exploration PreviewArgs maxItems 8/16——契约测试更新并写明原因）。
- `registry._generate_model`：`from __future__ import annotations` 工具文件的字符串注解经 `get_type_hints(func, include_extras=True)` 解析（include_extras 保留 WithJsonSchema 元数据；失败回退 Any 不阻断注册）——修复 modelops 等 9 工具在签名注解下的注册失败。
- chaos/provider 车道：`model_runtime/provider.py` `_SCHEMA_HINTS` 增补 `"strict"`/`"json schema"` → 上游 strict 拒绝 400 归 `INVALID_TOOL_SCHEMA`（结构化原因码、健康表 capability_mismatch 不开冷却、路由 degraded 链 `health_deprioritize:<model>:mismatch` 结构化回落；对照负例：普通 400→UNSUPPORTED、context 双关→CONTEXT_TOO_LARGE 优先不变）。

- 新增：`app/extensions/webgis-tools/strict-tool-manifest.json`、`tests/unit/test_strict_tool_manifest.py`、`tests/unit/chat/test_pi_strict_rejection_chaos.py`、`docs/adr/0325-pi-constrained-sampling-opt-in-and-longtail-annotations.md`、`planning/GOAL-20261204-P4-PI-CONSTRAINED-SAMPLING-LONGTAIL/`（BASELINE/PLAN/DECISIONS/DEDUP_MATRIX/LEDGER/PR_BODY + 分桶与扫描辅助脚本）。
- 修改：`app/extensions/webgis-tools/index.mjs`（helper + factory 1 行 + 循环 3 行；import/register 区 0 改动）、`app/services/chat/pi_strict_hygiene.py`（+manifest 生成命令段）、`scripts/pi_doctor.py`（extension 域计数 + surface 域逐工具统计 + facts）、`app/services/chat/model_runtime/provider.py`（_SCHEMA_HINTS 2 词）、`app/tools/registry.py`（get_type_hints 解析段）、`app/tools/strict_schema_types.py`（+17 别名）、34 个工具文件的注解面、`app/lib/quality/artifact_graph.py`（+1 GeneratedEntry）、`docs/PI_UPSTREAM_COMPAT_MATRIX.md`（**仅 C20 行 + :308 块**，diff 已核）、`tests/unit/test_strict_projection_types.py`（+10 别名用例）、`tests/unit/test_linked_exploration_tool_annotations.py`（schema 契约随 no-op 投影更新，注释写明原因）。

## 验证命令与输出摘要（Test Evidence）

- `python scripts/pi_doctor.py` → 六域 PASS，surface：
  `668 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=668; exposure direct=7 deferred=661; strict_ratio=570/668 (85.3%); constrained_sampling_enabled=true; constrained_sampling_ratio=570/570 (100.0%)`
  （**前值：strict_ratio=456/668 (68.3%)、constrained_sampling_enabled=false**；vendor/build/rpc/env 均 PASS，exit 0）
- `pytest tests/unit/test_strict_tool_manifest.py tests/unit/test_strict_projection_types.py tests/unit/test_strict_annotation_dispatch_probes.py tests/unit/test_pi_native_surface.py tests/unit/chat/test_pi_strict_rejection_chaos.py tests/unit/test_linked_exploration_tool_annotations.py --no-cov -q` → **79 passed**（连续两遍一致）；加 `tests/integration/test_pi_schema_coercion_golden.py` → **81 passed，golden 零漂移**（本波只重排声明形状，运行时校验/强制转换语义不变）。
- `pytest tests/integration/test_pi_schema_coercion_golden.py tests/integration/test_pi_vendor_contract.py --no-cov -q` → **22 passed**（含真实 v1.7.0 rpc-entry 活体比对）。
- 漂移负例（手工实测）：篡改 manifest 一条 `strict_clean: true→false` → surface WARN `ratio=455/456 (99.8%)` + remediation 行（复测后还原）。
- 回归：受影响族测试批次 1502 passed / 273 passed / 88 passed 等全绿；**基线既有失败**（干净 master stash 逐个对照复现，非本波回归）：`test_data_fabric_optimizer_v5.py`+`test_data_fabric_security_v2.py` 29、`test_quality_manifest_gate.py` 3（其中 `test_committed_manifest_is_current` 在 origin/master 同样红——quality-manifest 再生成归属 P1 门禁回绿）、`gis/test_algo_conformance_v2.py::test_ingest_pipeline_tool_typed_payload_rejection` 1。
- 纪律：本地串行；`--no-cov`；`build-vendor-pi.sh` 全程只跑一次（基线，exit 0）；不等线上 CI。
- 关键 Oracle 验证连续两遍一致：清偿前 79/79，清偿后子集扩至 **96 passed / 96 passed**（两遍，含 8 个新别名用例与 vendor 通道断言）；ruff `app/ tests/ scripts/ main.py manage.py` → **All checks passed!**；`git diff --check origin/master` 干净；diff 45 跟踪文件 + 5 新文件（review P3-1 口径：`? vendor/pi` 是子模块内 untracked 构建产物行，gitlink 零改动），无禁区命中（vendor gitlink 未变，submodule 内仅未跟踪的构建产物）。

## Review 意见与清偿（Independent Review）

- Reviewer：只读对抗 review subagent C（独立于实现者；实测复核 pi_doctor --json、golden/契约 22 用例、干净 master git-archive 对照、45 文件机械全量约束丢失/Any 收窄扫描）；结论：**ACCEPT-AFTER-FIXES**（P0 ×0 / P1 ×3 / P2 ×2 / P3 ×6）→ 三项 P1 与两项 P2 当轮全部清偿，复验通过。
- 逐条清偿（详见 `planning/.../REVIEW.md`）：
  - P1-1 cube_window `maxItems:4` 从公告契约消失（共享别名未带约束）→ `_OptStrList` 并入约束，dump 实测带 maxItems:4；
  - P1-2 local_osm `bbox` 误砍服务层字符串 bbox 合法输入 → 新增 `BboxArg`（str|List[float] 双栖 + min/maxItems 4），dispatch 双形态实测到达工具体；
  - P1-3 chaos 语义在 vendor 通道不可达（400 body 不可达、retry 词表无 strict）→ `classify_retry_error_text` 增补 strict/json schema/tool schema → invalid_tool_schema（免冷却语义接通），chaos 用例补 vendor 通道断言；
  - P2-1 别名等价用例 10/17 → 补 8 别名（24 全覆盖）；P2-2 node-less 环境闸①被 skip → skipif 下移到 node 用例。
- 未清偿项：无 P0/P1；P3 备忘 6 条见 REVIEW.md（provider 层 strict 上送归后续 compat 波次）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：工具 schema 变更全部是声明形状重排（运行时 core schema 不变；golden 22 用例零漂移实证）；`constrainedSampling` 为 vendor 原生字段（additive）；manifest 缺失/损坏降级为全量非 strict（= 本 PR 之前的行为）；无 API/DB/flag 破坏面。新增行为面（opt-in、逐工具统计、chaos 车道、staleness 登记）全部 additive。
- 回滚开关：无 env 开关——回滚 = revert 本 PR 单 commit（manifest 文件与投影 3 行同回滚，恢复 `constrained_sampling_enabled=false` 基线；工具注解与 revert 无耦合，可独立保留）。
- 残余风险：① provider 层 strict 真实上送未启用（如实披露，待 strict-capable compat 波次）；② 上游 v1.8.0（P5）若收紧谓词，manifest 需再生成——闸①会在 P5 的 CI 强制；③ 剩余 98 个 fallout 工具（逐桶账 DECISIONS.md），机制已验证可复制。

## Out of Scope

- vendor pin 升级 v1.8.0 / `build-vendor-pi.sh` / sentinel / 矩阵 §3（P5）。
- provider 层 strict 上送启用（strict-capable provider compat 配置，后续波次）。
- `CHANGELOG.md`、`README.md`、既有 ADR 改动（P1）；quality-manifest 再生成（P1 门禁回绿）。
- #2354 的 39 文件（0 接触核实）；frontend/workflow_runtime/atlas_batch（P2/P3）。

## CHANGELOG 条目（草稿，归 P1 落盘）

- `feat(pi): 扩展侧 constrainedSampling opt-in（manifest 驱动，570 工具 prefer 声明，启用率 100%）+ 长尾 strict 注解第二波（strict_ratio 68.3% → 85.3%）+ pi_doctor 逐工具统计与漂移 WARN（ADR-0325）`
