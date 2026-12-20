# DECISIONS — P3 流水线闸门失败归零（2026-12-19）

## D1（WP2）页号格式回归的修复层级：渲染端字体族，而非测试放宽

**决策**：`page_compiler.py` 页号 `<text>` 字体族改为 CJK 优先（`'Noto Sans CJK SC','Noto Sans CJK JP',sans-serif`），保持 `第 n / N 页` 格式与真实空格不变；不放宽旗舰 PDF 层断言。

**依据链**（全部实证）：
- SVG 源码自 CI 提交 `e7276987` 起就含空格（`git show e7276987:...page_compiler.py` line 85 与 HEAD 一致）——丢失发生在渲染/提取链。
- 复现实验：fontconfig 覆盖（sans-serif→DejaVu Sans 优先，模拟 Ubuntu runner）下，提取 `第 2 / 13 页` → `第2 / 13 页`，100% 复现 CI 红灯；本地默认 fontconfig（Noto CJK 优先）下测试本来就绿——CI 红灯是 fontconfig 环境分叉。
- 机制：weasyprint 对 SVG `<text>` **逐字符**布局绘制（`weasyprint/svg/text.py` Layout letters 循环），每个字符是独立文本操作；pypdf 依赖位移阈值推断空格。CI 上 `第`来自 Noto Sans CJK JP、` 2 / 13 `来自 DejaVu Sans，CJK→Latin run 边界处推断失败（同页 `图册 · 双流区` 被提取为 `图册· 双流区`，同样的 CJK 后空格丢失模式）。
- HarfBuzz-Subset vs fontTools 子集路径**不是**根因（本地强制 fontTools 路径提取仍正确，最小实验排除）。
- 修复后：本地与 CI-sim 双环境提取均为 `第 2 / 13 页`；旗舰测试 CI-sim 下通过。

**放弃的替代方案**：NBSP/全角空格（提取出 `\xa0`/U+3000，与规范字符串不符）；HTML 层注入页号（触及 publication_export 共享面，越出本波图集页号实现文件所有权）。

**已知限制（review P2-1 记录 + 2026-12-20 追加实验）**：同一 CJK→Latin run 边界丢空格机制对其他注入文本同样适用——`inject_page_header` 的 title/subtitle（如「图册 · 双流区」→提取「图册· 双流区」）与 note、网格整饰块仍用裸 `sans-serif`。追加实验曾把 title/subtitle/note/网格两行也切到 CJK 优先栈，结果页题提取变为「图册·双流区」（中间点两侧空格仍丢），说明该路径还受 pypdf 对 CJK 标点间距处理影响，**单一字体栈并不能保证页题空格可提取**。因此撤回扩面，保持本波只修已验证的页号路径；后续若出现对这些文本层空格的断言需求，需要单独设计（例如调整文本切分/标注层），不能在本次 PR 内顺带假设已解决。

## D2（WP3）性能闸门的修复层级：估计器内联优化，而非放宽阈值

**决策**：`app/lib/json_size.py` 的 `estimate_json_bytes` 在 dict/list 小容器遍历循环里内联标量叶子处理；阈值 15.0ms 与 `ESTIMATE_MAX_NODES=20000` 预算均不动。

**依据链**：
- 失败断言只计 `_estimate_json_bytes({"geojson": fc100k}, _budget=[20k])` 的墙钟；`json_size.py` 在 CI 运行（e7276987）之后零改动（git log 实证）→ 耗时增长来自 CI 机速（本地中位数 11.4ms，CI 15.17ms，比值 ~1.29），非代码回归。
- 热点画像：`_sampled` 采样阶段每 100k-FC 要素 ~11 次递归调用占 walker 全部耗时大头。
- 内联后：每次遍历的标量叶子不再走函数调用帧。等价性纪律——预算仅在被访问且 >0 时 -1（与原入口早退分支一致），估计值与预算终态逐字节对账（19 类载荷 × 8 档预算 vs HEAD 版本：0 值差异、0 异常差异）。
- 三遍 perf：14/14 通过 ×3；本地 walker 中位数 10.34–11.00ms；CI 等效 ~13.5ms < 15.0，恢复真实余量。

**附带修复（同文件，等价性语料撞出）**：`_sampled` 在宽容器以 budget==1 进入（自减后 0）时 `cost / sampled` 除零——HEAD 即存在的潜在崩溃（`git show HEAD:app/lib/json_size.py` 复跑实证 ZeroDivisionError）。防护：无样本可推时以 `_probe_weight` 结构权重直接充当未采样部分字节贡献（`_quick_weight` 兜底语义）。

## D3（WP3-B）「Event loop is closed」泄漏：定位结论与后续建议

**现象**：perf 作业日志出现 aiosqlite worker 线程 `RuntimeError: Event loop is closed`（warning 级，pytest 归因到当刻在跑的无关测试——CI 上归 `test_pi_perf spawn_ready`，本地归 Thread-341）。

**取证**（专用探针插件，注入 aiosqlite worker）：
- 泄漏为间歇性竞态：本地全量 perf lane 复现率 ~1/6（6 次全量跑 1 次命中），单文件跑零复现（18 文件逐个排查全 0）。
- 连接普查：lane 全程创建 179 个 aiosqlite 连接（150 个来自 `test_job_runtime_perf.py` 的并发竞争用例），**全部正确关闭**——探针在 GC 时机检查 `Connection._connection is not None`，零未关连接。
- 机制：aiosqlite 0.22.1 `Connection.close()` finally 段 `stop()` 提交哨兵请求后 worker 在另一线程执行 sqlite close（文件 I/O），`future.get_loop().call_soon_threadsafe` 与 pytest-asyncio 的 loop 关闭存在 µs 级竞态窗口；CI 日志两条 traceback（line 66 set_result / line 75 set_exception）均为该窗口。非连接泄漏、非会话遗漏，是库级收尾竞态。

**本波结论**：非测试缺陷、非产品会话泄漏，属 aiosqlite 库级竞态；在 `tests/benchmarks/**` 所有权内无不动产品代码的根治手段（压制 warning = 掩盖，违反「不为变绿弱化」精神）。**建议**（归后续票）：升级 aiosqlite（>0.22 若修复 upstream race）或在 app 侧为 sqlite async 引擎统一加 loop 关闭前 drain；工作量与收益另行评估。本波记录于 BASELINE 对账表 #4，验收清单按「已在日志取证并定性」处理。

## D4（WP6）流水线时长画像（run 50377399420，PR 分支，2026-12-18 20:01 → 12-19 00:53 UTC）

统计口径：作业自身耗时 = completedAt − startedAt；排队等待 = startedAt − run.createdAt（**含依赖等待与 runner 排队，二者无法从 gh jobs 字段拆分**）。

### 总量
- 墙钟 4.88h（17561s）；21 个实际运行作业自身耗时合计 4.09h（14717s），自/墙比 0.84。
- 排队等待合计 61.06h（21 作业累计），均值 174.5min/作业——瓶颈是**依赖链深度 + 慢作业占道**，不是作业自身时长。

### Top 耗时（min = 分钟）
| 作业 | 结果 | 自身耗时 | 排队 |
|---|---|---|---|
| Backend Tests (4) | failure | 36.8 | 231.4 |
| Backend Tests (6) | failure | 31.6 | 246.6 |
| Backend Tests (2) | failure | 28.0 | 234.4 |
| Backend Tests (3) | failure | 23.6 | 239.9 |
| Backend Tests (5) | failure | 22.7 | 258.0 |
| Independent Production Image Build | success | 20.6 | 1.0 |
| Backend Tests (1) | failure | 18.0 | 155.8 |
| Cartography & Harness Closed-Loop Gate | failure | 16.6 | 127.8 |
| API Contract Gate | success | 13.9 | 200.8 |
| Frontend Tests | failure | 7.8 | 150.2 |
| Real Services Smoke | success | 6.9 | 256.1 |
| Performance Regression Gate | failure | 5.1 | 205.5 |
| 其余 9 作业（GIS Manifest / DB Migration / Perf Budget / Security / Code Quality / CVE Audit / Transport / Compose / 聚合 Backend Tests） | — | 均 <5 | 22–293 |

### 关键观察
1. **关键路径 = Backend Tests 分片链**：6 个分片全部在 231–258min 才启动（等 lint/config-gates/构建镜像链），尾部聚合作业在 292min 启动、4 分钟内失败——聚合与分片是串行两段。
2. **镜像构建（20.6min，队列 1min）是所有 DB/Real-Services 类作业的前置**：排队最长的 5 个分片 + Real Services Smoke + DB Migration 全部在等它。
3. **快速失败信号被拖尾**：Code Quality Check（1.1min，108min 才跑）与 Cartography Gate（16.6min，127.8min 才跑）本可更早给 PR 反馈；perf gate 205.5min 才启动。
4. 合并前 PR 分支运行与合并后 push 运行共享同一并发池：12-19 上午 6 个 PR 陆续合并（10:50–11:04 UTC），每次合并的 push 运行以 concurrency 取代上一次（run 50478890205、50478284452 均取消，作业列表为空——未及启动即被取代）；最新的 d8cd41025 push 运行（50479554343）作业全部 queued（创建 11:04Z，计划 13:07Z 启动，队列 ≥2h）——**主干 push 运行至今没有一次完整跑完，纯排队就被下一次合并取代**。

### 作业合并效果与可合并/可拆分建议（不改工作流文件，供后续 P1 采纳）
- 合并后作业名（config-gates / lint / test-backend×6 / test-perf / cartography-smoke / test-frontend / contract-gate / real-services-smoke / perf-budget-gate / release-gate 等）在样本运行中已对应就位；样本运行的自/墙比 0.84 说明**并行面已较满**，进一步压缩墙钟的杠杆在依赖链而不是作业合并：
  1. **可拆分**：Code Quality Check（1.1min）不应挂在 108min 处——若并入 config-gates 层（与 Compose/Transport 同层）可把 Ruff 红灯反馈从 ~110min 提前到 ~2min；本波样本里它就是最先失败、最晚被看见的信号。
  2. **可拆分**：Cartography & Harness Gate（16.6min）与 Backend 分片无依赖耦合，若提前并行（与镜像构建同层）可在 ~127min 而非页尾给出制图红灯。
  3. **可合并（反向）**：DB Migration Gate（3.2min）与 Real Services Smoke（6.9min）同为 PostGIS 服务依赖层，若服务复用同一容器可省一次服务拉起（估 ~2–3min 且减少 runner 占位）。
  4. **不建议合并**：Backend 六分片自身 18–37min 已贴近单 runner 舒适区，合并回单作业会回到 ~160min 串行（12-18 前形态）。
  5. **结构性问题**：PR 分支运行与 push 运行共用并发配额导致 push 运行永远排队/被取代——若期望主干有完整运行，需要 concurrency 分组或 push 运行瘦身（此为工作流文件改动，归 P1 所有权，本波只留建议）。

## D5（WP4）前端导出失败回执：测试期望过期判定

**判定**：D02 `11ee02de1`（2026-12-18 23:24 +0800，CI 运行前 21 分钟合入该 PR 分支基线之外的主干方向提交）将 export_map 失败 ACK 从固定 `'export_failed'` 改为 `outcome.error || 'export_failed'`（提交说明：失败原因进 ACK，模型才能停止盲目重试）——产品契约变更是**有意的可观测性修复**。测试期望过期，非导出路径缺字段。
**处置**：原用例改为钉「透传分支」（`canvas busy` 进 ACK），新增「引擎无 error 字段 → 兜底 `export_failed`」用例保住原分支覆盖。71/71 通过。

## D6 文件所有权合规

本波 diff 限定：`app/services/atlas_batch/page_compiler.py`、`app/lib/json_size.py`、`tests/cartography/atlas_batch/test_page_compiler_and_qa.py`、`frontend/components/map/map-action-handler.test.tsx` + planning 文档。P1（派生/工作流/锁/基线/CHANGELOG）、P2（六分片残余）、P4（出站/安全测试/queue-triage）、P5（python_exec/工作台）、P6（pi_decision/model_runtime/session_fork）、P7（通知出站）占用面零触碰。
