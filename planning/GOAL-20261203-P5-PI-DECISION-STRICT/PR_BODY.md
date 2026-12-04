# PR: feat(p5-pi-decision-strict): Pi 决策辅助生产接线（宿主侧传输）+ schema strict 注解收尾（ADR-0318）

## 来源（issue / 文档债 / 任务书）

- 目标来源：P5 goal 任务书（2026-12-03，`/goal-loop` 波次 p）——完成与最新 Pi（v1.7.0）的结合中两条「注入点已留、生产未接通」的能力。
- Baseline：任务书快照 `bf00e4a10`（2026-12-03）；执行时 origin/master 实测已前移至 `ca20baee6`（merge-base 仍为 bf00e4a10，线性前移），分支基于 `ca20baee6` 创建，事实重核后无失效（vendor gitlink 不变 `fb0fe823`/v1.7.0；决策注入点接口未变）。
- Dedup：执行时 #2344/#2343/#2345 已合入 master（原占用面成 master 内容，仍保守不触碰）；现存 open PR #2347（P1）/ #2348（P3）与本目标文件级零交集（逐文件对照见 planning/DEDUP_MATRIX.md）。P6（continuation_checkpoint/pi_event_mapper/SENTINEL）与 P1（journey 测试环境行/CHANGELOG）未触碰。

## 根因与证据（Problem Evidence）

1. 决策辅助传输未接线：`app/services/chat/pi_decision_wiring.py` 的 `set_decision_assist_transport` 全仓 0 调用方（生产默认 `transport=None` → `no_provider` 确定性回落）；矩阵 §6 C22 原记载「生产 classify 传输未接线（如实披露）」。
2. provider 无结构化输出通道：`app/services/chat/llm_client.py:136-152` `_build_payload` 只发 `model/messages/max_tokens[/temperature][/tools]`，无 `response_format` → 结构化只能走 prompt 约定 + 宿主严格校验。
3. strict 长尾：上游完整拒绝谓词实测 299/668 工具违规（bare=188 / keyword=2 / other=346）；native 前门 2 例 `xfail(strict)`（`query_local_poi` + `webgis_component_update`）。
4. 上游谓词关键事实（vendor v1.7.0 `constrained-sampling.ts:38-101` 实证）：anyOf 含结构化变体（type 含 object/array 或带 properties/items）→ 拒；**单节点 `type` 数组合法**（`isObjectSchema` 仅匹配 `type === "object"` 字面量，跳过对象闸）→ 同构 union 可做等价投影。

## 改动清单（Architecture & Files）

**WP1 决策辅助宿主侧传输**
- 新增 `app/services/chat/pi_decision_assist_transport.py`：`HostDecisionTransport`（实现既有 `DecisionTransport` Protocol）——复用 `resolve_llm_config(ModelRole.SPATIAL)` 同一端点三元组/池化 client/egress allowlist hook（零新增网络出口登记）；prompt 内嵌 JSON + 剥围栏 + 首个平衡大括号截取 + 严格形状校验（`parse_llm_answer`）；`max_tokens=256`、`timeout_s=10s` + `asyncio.wait_for` 硬截止、单次调用无重试。
- 装配：`pi_decision_wiring.get_decision_assist()` 单例创建处经 `build_host_transport()` 接入——`PI_DECISION_ASSIST=1` 门控（默认关 = 与未接线逐字节同行为）+ kill-switch `PI_DECISION_ASSIST_TRANSPORT=none` + `PI_DECISION_CLASSIFIER` 尾段覆盖 `cfg.model`。
- 披露（additive）：尝试失败 entry 增 `decision_assist_unavailable: <reason_code>`；classify 与规则冲突 → 规则优先 + `gate = {classify_choice, deterministic_task, resolved_by: "deterministic_rule"}` 双记。`decision_log.py`（工具选择专用 JSONL）不强接，语义裁定见 DECISIONS.md D1。
- 新增测试 `tests/unit/chat/test_pi_decision_assist_transport.py`（目标 6 场景 + 2 解析器用例）。

**WP2 schema strict 注解收尾**
- 新增 `app/tools/strict_schema_types.py`：8 个 `WithJsonSchema` 等价投影别名（GeoJSONArg/PointArg/PointListArg/PointLayerArg/OptNumListArg/OptStrListArg/OptBarrierListArg/LevelsArg）——只重排声明 schema，运行时 core schema 不变；等价性由新增 `tests/unit/test_strict_projection_types.py` 对抗锁定（12 用例：空数组空认可、混合深度、元素越界、lax coercion；初版投影的 `minItems` 不等价正是被它抓出后移除）。
- 注解波次：`spatial_stats.py`(34)/`advanced_spatial.py`(30)/`network_tools.py`(8)/`point_pattern_tools.py`(8)/`chinese_maps`(9) 共 **89 个违规工具 → 全净**；`query_local_poi` bbox/subtype 投影 strict-clean（description 幸存、运行时等价）。
- 前门重构（`tests/unit/test_pi_native_surface.py`，本目标独占）：**摘除 xfail(strict)** → 「7 工具 bare/keyword 恒空 + 5 全净工具 other 恒空 + typed_non_strict 精确白名单（violating 路径与类都锁定）」——纯宿主侧判定，不依赖扩展侧开关，比整刀 xfail 更强。`polygon`（混合深度 union）与 `webgis_component_update`（5 开放字典）保持 typed_non_strict，原因白名单/注释/矩阵三处成文。
- 谓词上移 `app/services/chat/pi_strict_hygiene.py`（前门闸与 pi_doctor 共享同一实现防漂移；测试薄再导出）。
- `scripts/pi_doctor.py` surface 域新增 `strict_ratio`（全净/已注册）与 `constrained_sampling_enabled`（扩展源码文件级探针，本波如实 false）。

**WP3 文档**
- `docs/PI_UPSTREAM_COMPAT_MATRIX.md`：仅 C20 段（:46 表行 + §6 C22 传输状态一句修正 + §6 schema 卫生小节）——diff hunk 实证只有 `@@ -43,7` 与 `@@ -285,14` 两处。
- 新增 `docs/adr/0318-pi-decision-host-transport-and-strict-annotations.md`（Status: 已实现）。
- `docs/PI_RUNTIME_CONTRACT.md` 新增 §15（传输形态/门控表/回落披露语义）。

## 验证命令与输出摘要（Test Evidence）

解释器：`P=../webgis-ai-agent/.venv/bin/python`（worktree `../wt-p5`；vendor 已构建 pin fb0fe8235）。

- `bash scripts/build-vendor-pi.sh` → BUILD_EXIT=0（node v24.21.0，manifest pin fb0fe8235）
- `$P scripts/pi_doctor.py` → **六域 PASS**：
  ```
  ✔ vendor     PASS  pin ok (v1.7.0-0-gfb0fe8235); floor v1.5.1; version 1.7.0 (entry_probe); manifest consistent; capabilities 16/16
  ✔ build      PASS  rpc entry ready (bundle); node v24.21.0; manifest consistent
  ✔ extension  PASS  loads clean; registers 2 tools
  ✔ surface    PASS  668 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=668; exposure direct=7 deferred=661; strict_ratio=456/668 (68.3%); constrained_sampling_enabled=false
  ✔ rpc        PASS  handshake/turn/settled ok; events: agent_start,…,agent_settled
  ✔ env        PASS  bridge secret resolvable; entry self-contained
  ```
- `$P -m pytest tests/unit/chat/test_pi_decision_assist_transport.py tests/unit/test_pi_decision_wiring.py tests/unit/test_pi_decision.py -q --no-cov` → **69 passed**（classify 计数断言：`len(stub.calls) >= 1`；门控关 `Counting.calls == 0`；超时/不合规 `decision_assist_unavailable` 披露断言；冲突 `gate` 双记断言；kill-switch 装配 None 断言）
- 五族注解后全量扫描 → **456/668 clean（68.3%）**，注解 88 全净 + search_poi_polygon 归 typed_non_strict（工具体钉定坐标点错误通道）；strict_ratio 前后值 **55.2% → 68.3%**（bare 节点 188 → 71）
- `$P -m pytest tests/unit/chat/… tests/unit/test_strict_projection_types.py tests/unit/test_pi_native_surface.py tests/unit/test_pi_schema_poi_typed.py tests/unit/test_pi_decision_wiring.py tests/unit/test_pi_decision.py -q --no-cov` → **111 passed, 0 xfail**（`query_local_poi` 用例在无扩展侧开关下通过、xfail 已移除）
- `$P -m pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py -q --no-cov` → **22 passed**（golden 无需更新——注解保持 schema 语义等价）
- 广义回归（族相关行为套件）：`tests/test_spatial_tasks.py tests/test_spatial_engine_bugs.py tests/test_kde_contours_caching.py tests/test_h3_binning_caching.py tests/test_chat_session_plan_route.py tests/test_pi_composition_dispatch.py tests/test_r1_tools_regressions_2146_2156.py tests/test_v2_integration_sanity.py tests/test_prompt_tool_name_integrity_438.py tests/test_tool_error_classification_529.py tests/test_critical_backend_correctness.py tests/test_tool_registry_async_policy.py tests/test_medium_backend_arch.py` → **187 passed**（104+83）
- 广义 pi 面回归 `pytest tests/unit/ -k "pi_" -q --no-cov` → 1202 passed / **5 failed（基线既有，与本波无关）**：失败五例（`test_pi_surface_metrics::test_golden_surface_quality_gate`、`test_pi_abi_adversarial::test_kill_switch_dump_and_surface_match_master`、`api_contract/test_field_contract::test_response_field_signatures_unchanged`、`api_contract/test_response_model_coverage::test_all_json_endpoints_have_response_model`、`test_brief_tools::TestPiAdapterChain::test_dispatch_via_pi_http_callback_adapter`）已在**干净 origin/master `ca20baee6` 独立 worktree 同口径复现同样 5 failed**（跨测试注册表漂移：`webgis_query_view_delete` 混入 v2 dump，#2314 spatial-query-views 合入引入）；单跑任一均通过，属测试间状态污染，与本波 diff 无关（本波不触碰 query_view 注册面）。
- `ruff check app/ tests/ main.py manage.py` → 退出码 0（All checks passed!）
- `git diff --check origin/master...HEAD` → 退出码 0；`git diff --name-only origin/master...HEAD` 24 文件，不含 `index.mjs`/`pi_post_dispatch.py`/`continuation_checkpoint.py`/`pi_event_mapper.py`/`replay/*`/`data_fabric/*`/`.goal-loop-ledger.md`/`docs/PI_UPSTREAM_SENTINEL.md`/`CHANGELOG.md`
- 关键 Oracle 验证连续两遍一致：新增子集 111 passed ×2（第二遍见 review 清偿后记录）

**CHANGELOG 条目（草稿，不改 CHANGELOG.md，归 P1）**

```markdown
### Added
- Pi 决策辅助生产接线：宿主侧 classify 传输（`PI_DECISION_ASSIST=1` 门控 +
  `PI_DECISION_ASSIST_TRANSPORT=none` kill-switch + `PI_DECISION_CLASSIFIER`
  模型引用），不可用/超时/不合规回落确定性规则并披露原因码，classify 与
  规则冲突时规则优先且 decision meta 双记（ADR-0318）。
- pi_doctor surface 域新增 `strict_ratio` 与 `constrained_sampling_enabled`。

### Changed
- schema strict 注解收尾：5 个工具族 89 个违规工具 type 注解
  （88 全净 + search_poi_polygon 归 typed_non_strict；strict_ratio
  55.2% → 68.3%）；`query_local_poi` 前门 xfail 摘除
  （bbox/subtype 等价投影，polygon 保持 typed_non_strict）；strict 谓词
  上移共享模块。工具输入语义零变更（schema 形状投影 + 等价锁定测试）。
```

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读，独立上下文，含干净 master 基线对照）；初判 **FIX-FIRST** → 修复后全清
- 计数：P0 ×1 / P1 ×1 / P2 ×3 / P3 ×7
- 逐条清偿（全文见 planning/REVIEW.md）：
  - P0-1 `search_poi_polygon` 误用 GeoJSONArg 收窄 bbox/坐标环输入（2 既有测试红）→ 专用 `PolygonArg` 别名（环元素容忍标量/内层列表，点级校验住工具体——「坐标点」错误通道被 `test_chinese_maps_split` 钉定）；两红测转绿 + 探针锁定四形态
  - P1-1 `network_accessibility.demand_layer` 同类收窄 → `PointLayerArg`（与 closest_facility 同合同）+ 探针
  - P2-1 origin/destination 描述去除不存在的 address string；P2-2 新增 `test_strict_annotation_dispatch_probes.py`（校验层探针 14 用例，封「注解 vs 运行时合同」缝隙）；P2-3 传输解析同义词收紧（answer 键删除；choice 置信双键与宿主验题闸逐键对齐；bool 只认 probability）
  - P3 ×7：契约 §15.2/§15.3 补 env 一次性读与披露值域；ADR/DECISIONS 声明改写（P3-2）；注入 config 浅拷贝（P3-3）；docstring 重试语义如实（P3-4）；strict_class 冒号切分对齐（P3-6）；config 解析移入 try → typed unavailable（P3-7）
- 未清偿项：无 P0/P1 残留；P3-7 外分层语义偏好、长尾 212 工具存量债（typed_non_strict 为主）维持披露归后续
- 修复后验证：新增子集+红测+探针 **157 passed ×2**（两遍一致）；族回归 129 passed；ruff 0；pi_doctor 六域 PASS（strict_ratio=456/668 68.3%）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：决策辅助默认关（`PI_DECISION_ASSIST` 未设 = 行为与现状逐字节一致）；披露字段全部 additive（既有精确 dict 断言测试零改动通过）；工具 schema 注解/投影不改运行时校验语义（core schema 不变，等价测试锁定），工具执行路径与 `ToolDispatchService` 零接触。
- 回滚开关：决策辅助 `PI_DECISION_ASSIST=0`（或 unset）/ kill-switch `PI_DECISION_ASSIST_TRANSPORT=none` 即回确定性规则；strict 注解与 pi_doctor 指标无运行时行为面，revert 单 commit 即回。
- 残余风险：classify 依赖 provider 可用性（不可用时自动回落并披露，不阻塞）；剩余长尾 211 工具（开放字典 171 + 结构化联合 160 节点为主）为 typed_non_strict 存量债，逐桶清单在 DECISIONS.md，属后续波次。

## Out of Scope

- 不升 vendor pin、不改 floor（v1.7.0 `fb0fe823` 不动）。
- 不改 `app/extensions/webgis-tools/index.mjs`、不启用扩展侧 `constrainedSampling`——后续 PR（矩阵 C20「后续」段；落地后 pi_doctor 探针自动翻 true）。
- 不接 `decision_log.py` 工具选择 JSONL（语义不符，见 DECISIONS.md D1）；`template_candidates` tie 探测点接线维持 SCOPE 既有裁定。
- 剩余长尾注解（211 工具）与 keyword=2 节点（prefixItems/$ref）不属本波（fallout 已披露）。
- 不合并本 PR、不等线上 CI。
