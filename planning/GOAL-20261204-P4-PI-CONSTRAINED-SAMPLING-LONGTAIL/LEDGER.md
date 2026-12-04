# LEDGER — GOAL-20261204-P4-PI-CONSTRAINED-SAMPLING-LONGTAIL

（goal-loop 专用账本；不改共享 `.goal-loop-ledger.md`）

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 1 | worktree `../wt-20261204-p4` 建立；vendor v1.7.0 构建（exit 0）；`.venv` 锁定环境；pi_doctor 基线六域 PASS（strict_ratio=456/668=68.3%，constrained_sampling_enabled=false）；开局三读（master 未前移、#2354/#2355/#2356 open、C20/ADR-0318/DECISIONS/谓词源码）；分桶脚本：212 违规按源文件定位（buckets_raw.json） | pi_doctor exit 0；`describe --tags`=v1.7.0-0-gfb0fe8235 | 通过 | WP1 生成命令 |
| 2 | `pi_strict_hygiene.py` 增 `classify_bucket`/`build_strict_tool_manifest`/`dump_strict_tool_manifest`/`main`（`--dump-manifest`）；生成 `strict-tool-manifest.json`（668 工具：clean=456、typed_non_strict=152、bare=58、keyword=2） | 生成命令 exit 0；计数与谓词扫描一致 | 通过 | 等 A/B 审计 → index.mjs 投影 + 一致性测试 |
| 3 | 发现：`test_pi_native_surface.py` 已无 xfail（goal 事实过时，P5 已重构白名单硬闸）；`:306` `any(bare)` 断言在 WP2 后需更新 | 阅读核实 | 通过（信息项） | WP4 一并处理 |
| 4 | WP4.1 chaos：`provider.py` `_SCHEMA_HINTS` 增补 strict/json schema 提示词；`test_pi_strict_rejection_chaos.py` 7 用例（分类/健康表不开冷却/路由 degraded 链回落） | chaos 7 过 + test_model_runtime_v2 + test_provider_contract_v2 共 51 过 | 通过 | WP1 投影落地 |
| 5 | subagent B 审计回收：**prefer 强制结论**（bundled provider supportsStrictMode:false，require 硬失败全部带工具请求）、import.meta.url 相对解析、node harness 双闸、pi_doctor 启用数走真实注册通道 | B 报告（带 file:line 证据） | 通过 | index.mjs 三处落地 |
| 6 | WP1 落地：`index.mjs` loadStrictCleanSet（降级不 throw）+ factory 1 行 + 循环 3 行 prefer opt-in；`test_strict_tool_manifest.py` 6 用例（含 node harness 真实注册通道闸与缺失/损坏降级负例） | 6 过；篡改 manifest → surface WARN 99.8% 负例实测 | 通过 | WP3 |
| 7 | WP3 落地：pi_doctor extension 域 constrained 计数 + surface 域 `_collect_constrained_names` 真实注册通道 + WARN 漂移判定 + facts 六字段；文件级探针降为回退 | pi_doctor --offline：enabled=true、ratio=456/456(100%)（当时值）；漂移负例 WARN 实测 | 通过 | WP2 |
| 8 | WP2a：strict_schema_types 增 17 别名；test_strict_projection_types 增 10 别名对抗用例 | 32 参数化用例全过 | 通过 | WP2b |
| 9 | WP2b（多轮）：发现 args_model 类/签名**双声明面**与 future-annotations 前向引用问题 → `registry._generate_model` 增 `get_type_hints(include_extras=True)` 解析（修复 9 工具注册失败）；逐族注解 41 文件（data_fabric→cartography_tools→spatial/science_temporal/terrain/cube_window/design_spec/rs_cube/map_series/remote_sensing 可翻转子集/feature_edit/project_exchange/scene/sampling/science_eval/templates/coord_transform/capability/geoai/temporal_network/goal_repair/moving_object/chart/local_osm/ecology/layer_manager/spatial_semantics/linked_exploration 类面）；约束搬运修正（cube_window maxItems、linked_exploration PreviewArgs 契约测试按 no-op 语义更新并写因） | 扫描 456→**570/668 (85.3%)**；家族测试回归仅 master 既有失败（stash 对照：data_fabric 29、quality gate 3、ingest 1）；golden+契约 22 过零漂移 | 通过 | 文档+验收 |
| 10 | WP4 文档：矩阵 C20 + :308（diff 核实只落两处）；ADR-0325 新增；DECISIONS 逐桶 fallout（98 工具）；DEDUP_MATRIX；artifact_graph 登记已再生成 | 矩阵 diff 审阅；pi_doctor 六域 PASS（85.3%/100%/true） | 通过 | ruff/两遍/review/PR |
| 11 | ruff 13 错误修复（11 F401 unused typing + 2 T201 print→stderr）；manifest 重生成字节稳定 | ruff All checks passed | 通过 | 两遍 pytest 子集 |
| 12 | 新增 pytest 子集两遍：79 passed / 79 passed（一致）；含 golden 的扩展集 81 passed 零漂移；边界检查 46 文件无禁区命中、gitlink 未变、`git diff --check` 干净 | 两遍一致 | 通过 | 独立 review → PR |
| 13 | 独立 review（subagent C）回收：**ACCEPT-AFTER-FIXES**（P0×0/P1×3/P2×2/P3×6）。P1-1 cube_window maxItems:4 漏搬 → `_OptStrList` 并入约束；P1-2 local_osm bbox 误砍字符串输入 → 新增 `BboxArg`（str|list 双栖）；P1-3 vendor 通道语义不可达 → `classify_retry_error_text` 增补 strict 词表 + chaos 补 vendor 通道断言；P2-1 补 8 别名等价用例（24 全覆盖）；P2-2 skipif 下移（闸① node-less 保持） | 三项 P1 dispatch/dump/分类实测复验；96 passed 两遍一致；ruff 全过；全量 pi_doctor 六域 PASS（85.3%/100%/true） | 通过 | 提交 + PR |
| 14（完结） | rebase origin/master（无前移）→ push → PR #2359 创建（未合并不等 CI）。worktree 保留（含已构建 vendor）。验收清单 10/10 通过（见 PR body 与 BASELINE.md） | PR: https://github.com/WindWang2/webgis-ai-agent/pull/2359 | 完成 | 无（后续波次归属见 PR Out of Scope） |
