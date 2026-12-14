# PR: p3(GOAL-20261214-P3-SHARD-RESIDUAL-TAIL): 分片剩余红灯按域归零（制图字形 + temporal_media 与几何性能 + 文档与质量 + 年鉴债务 + 桥接内存测试）+ 红灯清单重写

**合并顺序：P1、P2 之后。**

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书《P3 ｜ 基础完善（分片剩余红灯）》——把 run `49074182547`（`d018321bb`，最近一次六分片完整跑完的 pipeline）读数中未被任何已合并修改覆盖的既有红灯按域清零，并按新头部重写 `docs/quality/SHARD_RED_LIST.md`。
- Baseline：`origin/master @ 8e78987a1`（2026-12-14，merge of #2438；执行时实测无漂移）。开局 open PR = 0（`gh pr list` = `[]`）。
- Dedup：P1/P2/P4/P5 无 open PR、无在途冲突面；本 diff 对其占用文件零接触（见边界自检）。#2438/#2440 已消除的 39 项不重复修复，只做定向复跑归属。

## 根因与证据（Problem Evidence）

1. **制图字形（t33/t08，shard2/5）**：`app/services/print_layout_authoring/fonts.py` 把 CJK 兜底族硬编码在 `/usr/share/fonts/noto-cjk`（Arch 布局）；CI 的 `fonts-noto-cjk`（production.yml:340）装在 `/usr/share/fonts/opentype/noto` → 变体解析 None → t08 落 embedded 回退（`weight_applied='normal'`）、t33 经 `DEFAULT_FONT_ID` 打包量测快路径度量（不借兜底 advance）。`publication_export.py:520-526` 早已知道发行版布局，fonts.py 不知道——单布局假设即根因。引入提交 `ae5aea1d2`（G34）。
2. **codec probe（shard3）**：`app/services/temporal_media/capabilities.py` 的两条早退返回缺 `deployment_enabled` 合同键（CI runner 无 ffmpeg 必走第一条）→ KeyError。引入提交 `b4d649ffd`（G35）。
3. **ring 批量耗时（shard4）**：CI 读数 `913.37 - 896.76` 是 `perf_counter` 时间戳对（elapsed≈16.6s > 5s 预算）。本机 3 次实测批/参考比值 7.23/10.14/10.17（理想 10）→ 无算法退化，属 2 核 runner 负载误报（`tests/unit/test_data_query_issue_regressions.py:46-48` 单点绝对阈值无负载鲁棒性）。
4. **桥接内存测试（shard1）**：字节上限 4.5MB 按 2026-10-17 standalone 读数 3.95MB 钉定；CI 分片进程里同 worker 前序测试的后台活动（能力缓存快照重建线程、logging、事件循环清理）在 tracemalloc 计量窗内新增分配 → 读数 4,542,879（retained≤5 主守卫绿，非泄漏）。本机 standalone 4 次实测 ~1.5MB。
5. **年鉴债务（debt ratchet 三类）**：`local_yearbook.py` 8 函数未注解、`batch.py:156` 临时文件清理 `except OSError: pass`、三文件 48 处 `dict[str, Any]`。
6. **文档与质量**：悬空第 6 条已由 #2440（`c36632b84` 建 `scripts/model_catalog_drift_check.py`）修复；派生 staleness 在纯 master 即 stale（stash 验证），叠加本目标自身输入变化 → 按工作流同款刷新收敛。

## 改动清单（Architecture & Files）

- **fonts.py**：CJK 资源候选路径三分册（手工布局在前、发行版包布局在后，`_first_existing` 取首个存在者——本机行为逐字节不变）；`measure_text_pt` 打包量测快路径仅在子集**完整覆盖**文本时走；fontTools 路径改逐字素度量并与 `FontMetricsAuthority._advance_em` 同口径（含缺字的多码位簇按一个兜底字形 1.0em 计）。
- **capabilities.py**：`probe_video_codecs` 三条返回统一合同键（`deployment_enabled`/`deployment_flag`/`formats`）；`ffmpeg` 值域归一 `None|'present'`（测试断言口径）。
- **test_data_query_issue_regressions.py**：批量耗时断言改比值口径 `elapsed < max(5.0, 15 × 同进程 500 件参考)`；附本机三次实测（7.23/10.14/10.17）与 CI 单次 16.6s 证据；不跳过、不删；环数超帽退化仍由 `rings_skipped_over_cap == 0` 守卫。
- **templates.py / batch.py / local_yearbook.py**：48 处 `dict[str, Any]` → TypedDict（闭形状：chart point/disclosure/summary/build 结果、batch spec/记录/门判定/job 结果）+ 嵌入式 pydantic 模型（路由响应 job/plan/approval/publications/publication 子结构，键集与测试钉死值精确对齐）+ `Dict[str, object]`（开放边界：查询行/地区行/result_summary/mapspec 内部）。运行时行为不变（注解不求值；pydantic 对 object 值不校验）。`batch.py` 清理链改 warning 后仍走外层 `raise`。
- **local_yearbook.py**：8 个未注解函数补注解（`db: AsyncSession`；`_publication_for_owner -> YearbookPublication` TYPE_CHECKING；`_publication_view/_event_view/_panel` 参数与返回）。
- **test_pi_bridge_leak.py**：字节上限 4.5→5.5MB（= CI 观测 4.54MB + ~21% 余量），校准注释附 standalone 4 次实测与 CI 读数；`retained ≤ 5` 主泄漏守卫原样。
- **SHARD_RED_LIST.md**：按 `8e78987a1` 基线重写——run `49074182547` 六分片 FAILED 3/4/5/14/7/19 = 52 项逐项归属（本目标已修复 9 / 已由 #2438、#2440 消除 39 / 跨波残余仍红 4：P1 debt_ratchet、P2 live_registry 257>255、P5 structural_perf 39469>39459、P4/P5 golden_surface 间歇），无归属失败项 = 0；12-13 版全文下沉历史存档。
- **派生文件**：`refresh_derived_artifacts.py` 收敛（quality 链 + 账本 `--update` + RELEASE_READINESS `--check` PASS）；OpenAPI 显式闸按工具指示 `API_SNAPSHOT_UPDATE=1` 刷新（diff 仅 yearbook 端点 schema：8 个新 Yearbook* 组件替换匿名 additionalProperties 对象）；`api_contract_fields.json` 差异仅 yearbook 字段类型投影；`requirements.lock` 落盘后已还原（diff 无此文件）。
- 新增：`planning/GOAL-20261214-P3-SHARD-RESIDUAL-TAIL/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`。
- 修改：上列 7 个产品/测试文件 + 3 个派生快照 + 1 个账本 + `docs/quality/SHARD_RED_LIST.md`。CHANGELOG 条目草稿由 P1 收录（本 PR 不动 CHANGELOG）。

## 验证命令与输出摘要（Test Evidence）

本地串行；`--no-cov`；CI-lane 文件带 `-m "not perf and not cartography and not real_services"`。完整构建 0 次、后端全量测试 0 次、六分片本地全跑 0 次。

- WP1（10 文件各一遍）：`pytest tests/test_pdf_export_auth.py` 20 passed；`tests/unit/test_review_export_harness_5f.py` 15；`tests/unit/gis_context/test_revalidation_scenarios.py` 9；`tests/unit/test_planning_v3_scenarios.py` 34；`tests/unit/test_gc_process_recovery_review.py` 7；`tests/unit/test_simulation_runtime.py` 68+1 skip（既有 pyarrow 环境型）；`tests/test_generated_files_journeys.py` 11；`tests/unit/local_cartography/test_batch.py` 9；`tests/data_operations/test_scale.py` 3；`tests/unit/test_local_stats_data.py` 26 —— 10/10 绿。
- WP2（两遍）：`pytest tests/cartography/test_g34_apply_chain.py tests/cartography/test_g34_print_layout_authoring.py -q` → 第一遍 60 passed；第二遍 60 passed。
- WP3（两遍）：`pytest tests/unit/temporal_media/test_jobs.py -q` → 17 passed ×2；`pytest tests/unit/test_data_query_issue_regressions.py -q` → 9 passed ×2。
- WP4（两遍）：`pytest tests/test_docs_no_absolute_file_links.py tests/integration/test_quality_v3_coordination.py -q` → 2+35 passed ×2（preflight 与悬空棘轮全绿）。
- WP5：`pytest tests/unit/local_cartography tests/unit/test_local_stats_data.py -q` → 72 passed ×2；`pytest tests/unit/yearbook` → 18 passed；`python scripts/debt_ratchet.py check` → 三文件条目/`except_silent` 消失，`unannotated_defs` 回 1870 基线，`dict_str_any` 9606→9556（本目标 −50；残余 +26 属他波文件，归 P1 重钉）；`rg -n "dict\[str, Any\]|Dict\[str, Any\]" <三文件>` 计数 0。
- WP6（连续三遍 + 第四遍在终态）：`pytest tests/unit/test_pi_bridge_leak.py -q` → 4 passed ×4。
- 归属批（23 文件单跑）：全部绿或如实仍红（仍红 3 件 = §三跨波残余 + golden_surface 间歇不复现 6 passed）；`tests/quality/test_api_compatibility.py`（OpenAPI 显式闸刷新）14 passed + 1 skip。
- 关键 Oracle 连续两遍一致：WP2/WP3/WP4/WP5 命令均两遍绿；WP6 四遍绿。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 subagent（Explore，与实现者不同上下文）；结论：**ACCEPT**
- 计数：P0 ×0 / P1 ×0 / P2 ×0 / P3 ×4（全部为备注，无行动项）
- 逐条核验：A 响应形状逐字段对照（JSON 输出逐键不变，钉死值复跑绿）；B 字体度量无 golden 回归（覆盖文本仍走原快路径）；C codec probe 消费方全兼容；D 比值/阈值守卫面完整（`rings_skipped_over_cap == 0` 与 `retained ≤ 5` 原样）；E 边界零违规（11 文件、lock 不在 diff、零新增 skip/xfail）；F 红灯清单计数自洽（52 = 9+39+4）；G 三文件 `dict[str, Any]` 0 命中、静默链已改披露；H planning 文档无禁写字面。
- P3 备注（无需修复）：①DECISIONS.md 禁写字面 review 期间已同步转述（终态保持）；②字素度量两处有意差异被未改动的 t33/t08 钉定；③覆盖门控 O(n) 扫描有 lru_cache 背书；④`YearbookEventView.actor: str` 依赖写入侧非空约定（已在 REVIEW.md 登记）。
- 未清偿项：无（P0/P1/P2 = 0）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：OpenAPI 契约**收紧**（响应 schema 由匿名 object 变具名模型，字段集不变；Schemathesis/契约闸随快照同步）；字体路径候选为纯增（首个存在者语义，本机首候选不变）；codec probe 返回新增键为 additive（消费方 `video.get("formats") or {}` 兼容）。运行时行为不变面：年鉴查询/发布/回滚路由 JSON 输出逐键不变（测试钉死值复跑绿）。
- 回滚开关：无新 flag；回滚 = revert 本 PR 单 merge commit（派生快照随 revert 恢复）。
- 残余风险：ring 比值断言在「全局均匀变慢」的机器上上限为 15×参考 + 5s 绝对下限——真正的算法退化（逐环复杂化/环数超帽）仍由 `rings_skipped_over_cap == 0` 与 15× 比值双守卫；桥接字节上限 5.5MB 若未来 standalone 量级再漂移需重新校准（retained≤5 主守卫不受影响）。

## Out of Scope

- P1：`scripts/debt_ratchet_baseline.json` 新头部重钉（残余 `dict_str_any +26` 属他波文件）。
- P2/#2421：live registry `binding_unbacked 257 > 255` 披露进位。
- P5/#2421：`test_context_schema_bytes_gate` 基线 39,459 → 实测值（`STRUCTURAL_UPDATE_BASELINES=1` + PR 说明）。
- P4/P5：golden surface 语料域间歇项（定向复跑不复现，维持「不改、不隔离」披露口径）。
- 本目标不合并 PR、不等线上 CI（8e78987a1 的 run `49187163706` 成文时 pending）。
