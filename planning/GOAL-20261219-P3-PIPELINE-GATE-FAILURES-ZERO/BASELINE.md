# BASELINE — P3 流水线闸门失败归零（2026-12-19）

- 基线：origin/master `d8cd41025`（2026-12-19，开局核对一致，无前移）。
- 样本运行：run 50377399420（pull_request，提交 `e7276987`，2026-12-18 20:01 → 12-19 00:53 UTC，约 4.9h，结论 failure）。
- worktree：`../wt-20261219-p3`，分支 `zcode/p3-pipeline-gate-failures-zero-20261219-d8cd4102`。

## WP1 闸门失败对账表（当前头部 `d8cd41025` 定向复核，2026-12-19 夜）

| # | 闸门 / 用例 | CI 证据（run 50377399420） | 当前头部定向运行 | 终态 | 依据 / 来源提交 |
|---|---|---|---|---|---|
| 1 | Code Quality Check：`tests/unit/test_job_stale_heartbeat_fence.py:36 DTZ001` | failure（Ruff） | 不适用（主干已带 noqa 修复，Ruff 收尾统一跑） | 已绿 | 主干 merge 后修复（prompt 事实面预判成立） |
| 2 | Cartography Closed-Loop：`test_atlas_flagship_12_districts.py::test_flagship_12_district_atlas`（页号「第 2 / 13 页」被提取为「第2 / 13 页」） | failure | **本地复现成功**（fontconfig 模拟 Ubuntu runner 后 100% 复现；本地默认字体配置下本来通过） | 仍红（环境条件性）→ 本波修复 | 根因 = weasyprint 逐字符绘制 + CI fontconfig 将 sans-serif 的 Latin 字形给 DejaVu Sans，CJK→Latin 字体切换边界 pypdf 位移推断丢空格；修复 = 页号字体族 CJK 优先（`page_compiler.py` `_PAGE_NUMBER_FONT_FAMILY`）+ 回归用例 `test_page_compiler_number_font_family_and_format` |
| 3 | Performance Regression Gate：`test_dispatch_stall_perf.py:247`「budgeted walk 15.2ms — must be O(budget)」 | failure（15.17ms > 15.0ms） | 本地全过（14/14）；本地同载荷 walker 中位数 11.4ms（HEAD 优化前）→ CI 机速比 ~1.29 | 仍红（CI 机速余量不足）→ 本波修复 | walker 无 #2462 后改动（`json_size.py` 最后改动早于 CI 运行）；修复 = 标量叶子内联（估计值逐字节等价，19 载荷 × 8 预算对账零差异），本地中位数 10.3–11.0ms，CI 等效 ~13.5ms < 15.0 |
| 4 | Performance Regression Gate 日志：`RuntimeError: Event loop is closed`（aiosqlite worker 线程） | 出现（warning 级，归因到无关测试） | 本地复现 1/6 次全量 lane 跑（间歇性竞态）；探针实证：lane 全程 179 个 aiosqlite 连接全部正确关闭、无未关连接、teardown 边界无滞留 worker | 竞态仍在（详见 DECISIONS.md WP3-B 分析） | aiosqlite 0.22.1 `Connection.close()` finally 段的 µs 级收尾竞态 + GC `__del__`→`stop()` 路径；非本波可根治面，处理记录见 DECISIONS |
| 5 | Frontend Tests：`map-action-handler.test.tsx`「V3: export_map failure → failed ack export_failed」 | failure（1/826 文件） | **本地复现成功** | 仍红 → 本波修复 | 根因 = 测试期望过期：D02 `11ee02de1`（12-18 23:24）刻意将失败 ACK 从泛化 `export_failed` 改为透传引擎具体错误；测试仍钉旧契约。修复 = 按新契约改期望为 `canvas busy` + 新增「无 error 字段 → 兜底 export_failed」分支用例 |
| 6 | Backend Tests：`test_g02_science_oracles.py::TestO12PerformanceBudget::test_full_registry_resolve_and_contract_under_budget`（276 == 274） | failure | **通过**（4 passed 定向运行） | 已绿 | `ed9f2cac8`「test(contracts): 同步 #2462 新增算法/工具与 D09 发现契约」重钉 274→276（#2462 Open-3/Open-4 新增工具，已评审来源） |
| 7 | Backend Tests：`test_map_intent_next_action.py::test_list_available_tools_puts_next_action_before_the_listing` | failure | **通过** | 已绿 | `f76cfce69` / `ed9f2cac8`：D09 pi_activation 四键前缀契约（envelope 顺序 domain/count/pi_activation/next_action） |
| 8 | Backend Tests：`test_platform_capabilities.py::test_platform_capability_thematic_cartography` | failure | **通过** | 已绿 | `ed9f2cac8` 同步平台能力绑定 |
| 9 | Backend Tests：`test_gis_lib_registries.py::TestAlgorithmRegistry::test_derived_capability_tool_map_matches_legacy_order`（grid_binning） | failure | **通过** | 已绿 | `ed9f2cac8` + `46e44a786`（#2462 Open-4 hexbin_extrusion 在 h3 与 fishnet 之间插入，legacy 两项相对顺序不变） |
| 10 | Dependency CVE Audit（锁文件新鲜度） | failure | 不适用 | 归 P1（基线文件/锁文件所有权属 P1），本波不触碰 |

## 修复面清单（本波实际改动）

1. `app/services/atlas_batch/page_compiler.py` — 页号字体族 CJK 优先（WP2）。
2. `tests/cartography/atlas_batch/test_page_compiler_and_qa.py` — 页号格式+字体回归用例（WP2）。
3. `app/lib/json_size.py` — 预算化估计器标量叶子内联 + `_sampled` 预算恰尽除零防护（WP3）。
4. `frontend/components/map/map-action-handler.test.tsx` — 导出失败回执两分支用例（WP4）。

WP5 四用例零改动（全部已绿，仅记录）；工作流文件 / 派生文件 / 基线文件 / 锁文件 / CHANGELOG 均未触碰。
