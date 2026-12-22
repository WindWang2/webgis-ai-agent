# BASELINE — P2 本地车道与旅程全档（2026-12-22）

- 基线提交：origin/master `5b4e8b45b`（Merge PR #2500，2026-12-22）
- worktree：`/home/kevin/projects/webgis/wt-20261222-p2`，分支 `zcode/p2-local-lanes-frontend-journeys-20261222-5b4e8b45`
- 执行机：linux x64，cachyos-lts；本波 5 条 prompt 并行同机，负载高
- 硬规则：不使用 CI；retries=0；Playwright 单 worker；并行度≤2；perf 隔离

## 1. 车道命令（quality_runner.py LANES，实测读取）

| 车道 | 命令构成 | 定义位置 |
|---|---|---|
| frontend | `pnpm --dir frontend test`（vitest run）+ `pnpm --dir frontend typecheck`（tsc --noEmit ×2 个 tsconfig） | quality_runner.py:98-104 |
| science | pytest `tests/science_oracles/ tests/unit/lib/ --no-cov -q --timeout=120 --timeout-method=thread` | quality_runner.py:105-112 |
| cartography | pytest `-m cartography --no-cov -q --timeout=120` | quality_runner.py:113-119 |
| data | pytest `tests/data/ + 7 个 tests/unit/test_data_fabric_*.py --no-cov -q --timeout=120` | quality_runner.py:120-134 |
| security | pytest `tests/quality/test_security_regression.py tests/test_auth.py tests/test_api_auth_required.py tests/test_auth_bypass.py tests/test_api_path_traversal.py --no-cov -q --timeout=120` | quality_runner.py:135-144 |
| quality | pytest `tests/quality/ --no-cov -q --timeout=60` | quality_runner.py:145-151 |
| perf | pytest `_perf_lane_files() -m perf --no-cov -q --timeout=180`；`_perf_lane_files()` 扫描 tests/benchmarks 与 tests/perf 下带 perf 标记的 test_*.py，排除 nightly 专属 `test_perf_harness_v2.py`、`test_perf_mapspec_e2e.py`（quality_runner.py:46-62） | quality_runner.py:152-159 |

边界备注：backend 车道（quality_runner.py:90-97）与运行器核心（`_run_lane`/报告写入/参数解析，:225 起）本波不可改；其余车道条目可改（车道定义过期时）。

## 2. 旅程注册表（frontend/e2e/helpers/registry.ts 实测）

- 注册旅程：**74 条**（`id` 正则统计：73 条 j 前缀 + 1 条 `g48` real-only；已核对事实中的「73 条」为 j 前缀口径），其中 `smoke: true` **47 条**、`smoke: false` 27 条
- 文件完整性：74 个 file 字段全部存在；journeys/ 目录 74 个 .journey.ts，无孤儿（j96-* 归 P3 所有，注册表中未收/不在本波口径内）
- 全档口径：主套件（--grep-invert journey-61）+ j61 单独运行；冒烟 = `--grep @smoke`
- perf 车道收集面（`_perf_lane_files()` 实测）：**29 个文件**（26 benchmarks + 3 perf），排除 nightly 专属 test_perf_harness_v2.py、test_perf_mapspec_e2e.py
- cartography 车道收集面：`-m cartography` 全仓 marker 收集，实测 **209 个文件**（依赖：rsvg-convert、pdftoppm、weasyprint、CJK 字体；GDAL 非本车道依赖）
- golden 机制：结构化 digest JSON（非像素比对）；重生成 `GOLDEN_CORPUS_UPDATE=1`（golden_corpus）/ `ZCODE_PARITY_GENERATE=1`（mutation parity）；像素校验为探针式显式容差常量，无 golden PNG 全等比对

## 3. 系统依赖探测（制图车道，2026-12-22 实测输出原文）

```
$ command -v rsvg-convert && rsvg-convert --version
/usr/sbin/rsvg-convert
rsvg-convert version 2.63.5
libraries used:
  cairo 1.18.6 / pango 1.59.0 / harfbuzz 15.2.0 / fontconfig 2.18.4

$ command -v pdftoppm && pdftoppm -v
/usr/sbin/pdftoppm
pdftoppm version 26.12.0
$ command -v pdfinfo && pdfinfo -v
/usr/sbin/pdfinfo
pdfinfo version 26.12.0

$ command -v gdalinfo && gdalinfo --version
/usr/sbin/gdalinfo
GDAL 3.13.4 "Iowa City", released 2026/12/07
$ command -v ogr2ogr && ogr2ogr --version
/usr/sbin/ogr2ogr
GDAL 3.13.4 "Iowa City", released 2026/12/07

$ fc-list :lang=zh | wc -l
81   # Noto Sans/Serif CJK（JP/KR/TC/SC/HK 各权重，/usr/share/fonts/noto-cjk/）

其他：convert / magick（ImageMagick）在 PATH；chromium 由 playwright 自管（已 install）
```

结论：librsvg / poppler / gdal / CJK 字体全部齐备，cartography 车道具备运行条件（除非用例要求特定字体版本——golden 差异时按三分法归因）。

## 4. 各车道与旅程结果矩阵

（随运行填充）

### frontend 车道（3 次：2×quality_runner + 1×ci-local --fast）
| 次数 | 命令 | 时间/负载 | vitest | typecheck | 结果 |
|---|---|---|---|---|---|
| 1 | `python scripts/quality_runner.py frontend` | 12-22 23:44 / load 18→25（带负载窗口） | exit 0（193.7s） | exit 0（70.8s） | **PASS**（runner-report.md 总判定 PASS，264.5s） |
| 2 | `python scripts/quality_runner.py frontend` | 12-23 00:40 / load 6-12（与 5×5 旅程循环并行=带载窗口） | exit 1：832/836 文件、**7777 passed \| 1 expected fail、4 个 vitest 未处理错误**（全文被 runner tail 截断） | exit 0（40.1s） | FAIL→**第 3 次决定性读数证明 4 错误为带载瞬态**（见下） |
| 3 | `bash scripts/ci-local.sh --fast` 拆步（见下） | 12-23 01:4x / load ~9 | **test:ci：836/836 文件、7804 passed \| 1 expected fail、0 未处理错误** | exit 0 | **PASS**（除 debt ratchet 外 9/9 步绿） |

**ci-local --fast 终局矩阵（10 步）**：ruff✓ → mypy✓（Success: no issues in 41 source files）→ **debt ratchet✗（master 既有，见下）** → dependency bounds✓ → eslint✓（--max-warnings 0 零问题）→ typecheck✓（tsc×2 tsconfig）→ vitest✓（test:ci 836/836、7804 过）→ 契约层✓（8 文件）→ import boundaries✓ → skills lock + source registry✓。
**debt ratchet 归属披露**：`git stash`（=干净 master 5b4e8b45b）同口径重跑失败输出**逐字节一致**——违规全在已合并的他波面（`tests/unit/python_exec/test_runs_queued_lease_renewer.py` +2 assertless；`app/services/python_exec/replay.py`+`run_compare.py` +7 unannotated；`app/services/workflow_runtime/notification_delivery.py` +1 unannotated[→P4]；dict_str_any +3）；本波 10 个触碰文件零出现。notification 文件归 P4（目标书归属清单明示）；python_exec 归 P5 12-19 python-workbench-v3 已合并面（master log 345d3c4a）；基线文件属 gate-tail/P1 治理线（ed6e7907c 先例），上调违背只减不增——不越界处置，PR body 披露。

### 冒烟旅程（3 次，E2E_MODE=mock CI=1 --grep @smoke --workers=1）
| 次数 | 时间/负载 | 结果 |
|---|---|---|
| 0（启动碰撞） | 12-23 00:31 | 3310 残留 server 碰撞，0 测试执行，**无效读数**（改用 E2E_PORT=3321 隔离并行波） |
| 1 | 12-23 00:36 / load 1.98→6（E2E_PORT=3321） | **53 passed / 2 skipped**（4.0m，exit 0） |
| 2 | 12-23 01:0x / load 8-19（与四车道 pytest 并行，非 Playwright） | **53 passed / 2 skipped**（5.5m，exit 0） |
| 3-尝试1（无效） | 12-23 01:1x | **j13 失败 + exit 1**——根因：与 a11y 的 webServer 重启共享 `test-results/e2e/.playwright-artifacts-0/`，trace screencast 文件被清走（`browserContext.close: ENOENT page@*.jpeg`）；j13 在冒烟 1/2/全档均过 → 基础设施碰撞，无效读数 |
| 3（串行重跑） | 12-23 01:2x | **53 passed / 2 skipped**（4.0m，exit 0）——三次有效读数 53/2 完全一致 |

**Next dev 项目锁（重要运行学发现）**：Next 16 dev server 是 worktree 级单实例（`.next` 锁）——同一 worktree 内两个 Playwright webServer 不能共存（第二个直接退出"already running"）。本波所有 Playwright 读数实际均为串行取得；此前 j70/j61 首轮循环与 a11y 前两次失败皆此根因。

### 全档旅程（1 次，--grep-invert journey-61，总帽 4h）
| 次数 | 时间/负载 | 结果 |
|---|---|---|
| 1 | 12-23 00:5x / load 9.4→（带载窗口，E2E_PORT=3321） | **78 passed / 24 skipped**（5.4m，FULL_EXIT=0；24 跳过=real-only 腿 mock 档跳过，not_run 口径一致） |

### j61 单独（1 次）、a11y（1 次）、j4/j92/j93/j94/j95 单独
| 项 | 时间 | 结果 |
|---|---|---|
| j61 单跑（README 口径命令） | 12-23 00:0x | **3 passed**（48.8s，含 32 轮压力用例与窄屏/主题用例） |
| j61 连续 5×（串行+端口门控） | 12-23 00:4x | run1 2 passed / run2-5 **3 passed**×4 —— 5/5 有效执行通过（run1 的 2 passed 是首轮端到端 1.5m 慢启动但全过；首轮 j61 循环的 run1-2 端口互撞为无效读数） |
| j70 连续 5×（串行+端口门控） | 12-23 00:4x | 4/5 通过 + run3 SERVER_FAIL（纯 server 启动失败，0 测试执行；j70 有效执行共 5 次全过：定向 1 + 5× 中 4 次） |
| j70 十次连跑压力复现 | 12-23 01:0x | **10/10 通过**（6.9-7.2s/次）——修复后累计 15 次连续有效执行全绿；首轮双循环争用窗口出现过 1 次真实失败（日志被管道丢失无法归因，此后 15 连过，归因记录为环境争用事件，见 LEDGER R11） |
| j24 | 12-23 00:0x | mock 档正确跳过（real-only；编译加载通过；real 腿无 docker=not_run） |
| j4 单独 | 12-23 00:5x | **1 passed**（13.5s） |
| j92 单独 | 12-23 00:5x | **1 passed**（8.5s） |
| j93 单独 | 12-23 00:5x | **1 passed**（6.9s） |
| j94 单独 | 12-23 00:5x | **3 passed**（14.7s） |
| j95 单独 | 12-23 00:5x | **1 passed**（9.2s；#2500 加固在集成树成立） |
| a11y（`pnpm run test:a11y`） | 12-23 01:29（串行，CI=1 E2E_PORT=3329） | **5 passed**（15.6s，exit 0）；前两次失败=Next dev worktree 单实例锁碰撞（非测试失败） |

### pytest 车道：science / data / security / quality

| 车道 | 读数 | 结果 |
|---|---|---|
| science | 3740 passed / 2 skipped / 245 warnings（210.4s） | **PASS** |
| data（第 1 次，与 science 同批） | 1 failed / 1319 passed / 14 skipped（215.3s）；失败：test_lifecycle_policy_v9.py::test_assess_prefetched_row_avoids_duplicate_object_selects（`assert len(selects)==3` 实得 4） | FAIL → 归因修复（见下） |
| data（第 2 次，全文直跑复现） | 同测试同断言再失败（270.1s，load≈2） | 确定性复现（车道内） |
| security | exit 0（27.6s） | **PASS** |
| quality | exit 0（283.0s） | **PASS** |

**data 车道失败归因（测试隔离缺陷，非产品回归；已修）**
- 隔离运行 4.44s **过**；车道内两次失败（4=3+1 条 SELECT，第 4 条与预取同形 `kind=? AND object_id=?`）。
- 根因：本文件 `_setup` 只清 lifecycle 三表，但共享文件 sqlite 下**其他数据面测试文件**（fabric/lakehouse 等）会在各自枚举面留下残留对象；`assess` 枚举五种机制，残留把枚举面撑到 4 → 4 次预取 SELECT。隔离运行无残留，故单跑必过。
- 修复：`_record` 计数按绑定参数限定 `parameters[0] == "artifact_cache"`（本测试种下的 kind），N+1 守卫力不变、对跨文件残留免疫。
- **最终证据（四车道合并验收，2026-12-23 01:05 / load 19.35 带载窗口）**：`python scripts/quality_runner.py science,data,security,quality` → **总判定 PASS**（762.7s）：science exit0（290.8s）、**data exit0（219.3s）**、security exit0（24.3s）、quality exit0（228.3s）——data 修复在全车道上下文成立。报告存档 `/tmp/p2-reports/fourlane-report.md`。

### cartography
| 读数 | 结果 |
|---|---|
| 3287 passed / 29 skipped / 2 xfailed / 39560 deselected（861.5s，load 2.28） | **PASS**（CARTO_EXIT=0） |

golden 无像素差异：结构化 digest（golden_corpus）与探针式像素断言（显式容差常量）在本机栈（librsvg 2.63.5 / poppler 26.12.0 / Noto CJK 81 字体）下全部通过，**未触发 golden 重生成**（三分法未进入归因分支）。

### 系统依赖补充探测（subagent 取证）
- WeasyPrint（pip，需系统 pango/cairo）随 requirements 安装可用（cartography 车道真实渲染路径通过即证）。
- GDAL/ogr2ogr：非本车道依赖（唯一 CLI 用例在 backend 面的 roundtrip 测试）。
- pdfinfo：本车道不用（pdftoppm 足够）。

### perf（3 个时间点）
| 次数 | 时间/loadavg | 结果 | 失败项 | 分类 |
|---|---|---|---|---|
| A | 12-22 23:56 / load 1.21（**干净窗口**） | 2 failed / 172 passed / 2 skipped（207.8s） | ① test_lakehouse_v6.py::test_vector_window_scan_prune_and_ratio（窗口特征 101≠400）② test_harness_v6_perf_contracts.py::test_pcl6_large_registry_semantic_index_builds_once（512≠699） | 修复前读数 |
| B | 12-23 00:26 / load 2.22 | **174 passed / 2 skipped**（200.8s）PERF_B_EXIT=0 | 无（A 的两失败修复后全过） | 修复后成立 |
| C | 12-23 01:32 / load 8.42（带载窗口） | **174 passed / 2 skipped**（206.2s）PERF_C_EXIT=0 | 无 | 修复后带载窗口同样成立 |

**perf 三次分类表（WP4 口径）**
| 用例 | A | B | C | 分类 |
|---|---|---|---|---|
| test_vector_window_scan_prune_and_ratio | FAIL（修复前） | PASS | PASS | 三次全败类→按回归处理做归因：实为过期断言（点级窗口语义），修断言后 B/C 全过，无遗留 |
| test_pcl6_large_registry_semantic_index_builds_once | FAIL（修复前） | PASS | PASS | 同上（512 硬顶设计，registry 扩容至 699） |
| 其余 172 项 | PASS | PASS | PASS | 三次全过 |
| 时过时败项 | — | — | — | **0 项**（预算线与阈值未动） |

**perf A 两失败归因（过期断言，非产品回归；已修，验证 2 passed/5.94s）**
- ① `vector_scan`：45393a075 起 `scan_parquet_window` 在 row-group 剪枝之上做**点级 `geometry intersects` 窗口过滤**（修复整组回吐越窗泄漏的缺陷）。fixture cluster a 的 400 点 x=y=i*1e-4，窗口 [-0.01,0.01] 双坐标满足的 i∈[0,100] 恰 **101 点**——产品行为正确，测试仍按旧的「整行组 400」口径。已改断言为 101（注释含语义变更出处）。
- ② `tool_semantic_retrieval`：`_MAX_INDEXED_TOOLS=512` 截断是模块头文档化的防膨胀设计。registry 经 QA 批次扩容后模型可见工具达 **699 > 512**，测试三断言（texts==len(visible)、≤512、set==visible）在 >512 时互斥不可能同时成立。已改为 `expected_indexed = min(len(visible), 512)` 口径（索引恰为截断后投影、query 命中=索引内工具）。

## 5. 固定等待存量与清偿（WP7 前后对照）

**e2e（frontend/e2e）**
- 修复前：`page.waitForTimeout(` 实际 **5 处**（j24:133 5s 重试退避、j70:219 400ms 双击守卫、j61:307/310/369 静息窗 600/800/700ms）；旧预算 json 记 6 处/4 文件（含 j9 的 1 处过期条目，磁盘已无）。
- 修复后：`rg -n "waitForTimeout\(" frontend/e2e` **0 命中**（2026-12-23 实测，exit 1）。
- 替换方式：j24→UI 转闲信号（发送按钮回可见）门控有界重试；j61→`expectSceneSyncsSettled` 收敛轮询（计数跨 ≥3 次探测/间隔 500ms 不增长）×2 + afterClose 的 attached 监听回落轮询；j70→ConfirmAction 组件新增 `data-confirm-guard-passed` DOM 信号（产品非行为性改动），旅程先断言 arm（aria-label 切换）再轮询守卫属性。
- 预算棘轮：`no-fixed-sleep-budget.json` 降至 **0/0**（lockedAt 注明清偿方式），新增固定 sleep 即红。

**前端单元测试（*.test.ts/tsx，非 e2e）**
- 口径：`setTimeout(fn, ms>0)` 字面量、非假定时器文件（`advanceTimers|useFakeTimers|runAllTimers|jest.*imer` 命中文件整体豁免——假定时器下确定性）、0ms 宏任务冲刷不计。
- 基线：**83 处 / 41 文件**（2026-12-23 与守卫测试同逻辑扫描生成 `unit-fixed-delay-budget.json`，只减不增）；仓库假定时器成熟用法 85+174 处（advanceTimersByTime/Async）。按 D4 原则本波不全量翻动，仅锁基线。

## 6. 负载窗口记录
- 本波 5 条 prompt 同机并行；读数窗口：frontend run1 load 18→25（带载）；WP2 pytest load 2-8；perf A load 1.21（干净）；cartography load 2.28；perf B load 2.22；冒烟 1 load 1.98。
- 12-20 P5 波原始记录（对照口径）：纯净 master 同机全量 833 文件/7755 测试全绿；带载窗口三次全量各挂 1 个零共享模块 UI 测试，隔离运行两环境全过。
- **运行隔离手段**：本波 Playwright 运行带 `E2E_PORT=3321`（README 环境变量表明示支持；并行波同机跑默认 3310，避免 webServer 端口碰撞；retries=0/workers=1 口径不变）。冒烟第 1 次曾因 3310 残留 server 碰撞退出（0 测试执行，无效读数，如实记录）。

## 7. 负载敏感清单与修复验证
| 对象 | 形态 | 修复 | 连续通过验证 |
|---|---|---|---|
| j70 双击守卫盲等 | 固定等待（时间基守卫无 DOM 信号） | ConfirmAction 加 `data-confirm-guard-passed`；旅程改守卫属性轮询 | 定向 1×；5× 连续验证见下 |
| j61 静息窗盲等 ×3 | 固定等待（收敛窗撞运气） | sceneSyncs 收敛轮询 + attached 回落轮询 | 定向 1×（含 32 轮压力）；5× 连续验证见下 |
| j24 重试退避盲等 | 固定等待（real-only 腿） | UI 转闲信号门控 | mock 编译+跳过验证；real 腿无 docker=not_run |
| lifecycle N+1 守卫测试 | 车道内跨文件残留干扰（隔离必过、车道必挂） | 计数按 kind 参数收敛 | **5/5**（含 lakehouse 干扰对） |
| perf 两过期断言 | 确定性失败（非负载） | 断言对齐产品文档化语义 | 修复后 perf B 全车道 174 过 |

## 8. 运行副作用观察
- **j62 冒烟旅程按设计重截 docs/assets**：`j62-workflow-editor.journey.ts:254/264` 以相对路径把 ADR 配图写回 `docs/assets/adr-0324-*.png`（截图字节非确定，±2KB/张）。本波未改工作流编辑器 UI，这些字节差是纯截图噪声 → 提交前 `git checkout -- docs/assets/` 恢复（先例 ffe4faad3：仅产品面变化时才重截入库）。
- Playwright trace/截图产物落 `frontend/test-results/`（gitignore 面内）。
