# PR: p3(GOAL-20261219-P3-PIPELINE-GATE-FAILURES-ZERO): 流水线闸门失败归零（制图页号 + 性能预算线 + 前端导出回执 + 注册表对账）+ 流水线时长画像

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书《P3 ｜ 基础完善（流水线闸门）：最近一次完整流水线暴露的闸门失败归零》（WP1–WP7 七工作包，`/goal-loop` 模式）。
- Baseline：`origin/master @ d8cd41025`（2026-12-19，开局实测；与任务书快照比对结论：**无漂移**——任务书即以 d8cd41025 为基线）。
- Dedup：无 open PR/issue（开局 `gh pr list` / `gh issue list` 均 0）；样本运行 run 50377399420 的 10 项失败逐项复核后，5 项已被 12-19 晨合并的兄弟目标修复（WP5 四用例 ← `ed9f2cac8`，Ruff DTZ001 ← 主干 noqa），本波只处理仍红 4 项。P1/P2/P4/P5/P6/P7 占用面零触碰（见 DEDUP_MATRIX.md）。

## 根因与证据（Problem Evidence）

1. **WP2 制图闭环**：`tests/cartography/atlas_batch/test_atlas_flagship_12_districts.py:57` 断言 PDF 文本层含「第 2 / 13 页」，CI 实际提取「第2 / 13 页」。SVG 源码（`page_compiler.py:85`）自 CI 提交起就含空格——丢失在渲染/提取链。本地 fontconfig 覆盖（模拟 Ubuntu runner：sans-serif 的 Latin 字形给 DejaVu Sans）**100% 复现**；机制 = weasyprint 对 SVG `<text>` 逐字符布局绘制（`weasyprint/svg/text.py`），CJK→Latin 字体 run 切换边界处 pypdf 位移推断丢空格（同页「图册 · 双流区」→「图册· 双流区」同模式）。本地默认 fontconfig（Noto CJK 优先）下测试本来就绿——环境分叉型红灯。
2. **WP3 性能闸门**：`tests/benchmarks/test_dispatch_stall_perf.py:247`「budgeted walk 15.2ms — must be O(budget)」，CI 15.17ms > 15.0ms。`app/lib/json_size.py` 在 CI 运行提交之后零改动（git log 实证）→ 非代码回归，是 CI 机速余量不足（本地中位数 11.4ms × 机速比 ~1.29 ≈ 15.17）。热点画像：`_sampled` 采样阶段每 100k-FC 要素 ~11 次递归调用占 walker 耗时大头。
3. **WP3 附带**：等价性对账语料撞出 `_sampled` 预存除零——宽容器以 budget==1 进入（自减后 0）时 `cost/sampled` ZeroDivisionError（`git show HEAD:app/lib/json_size.py` 复跑实证，dispatch 闸门路径上的潜在崩溃）。
4. **WP4 前端闸门**：`map-action-handler.test.tsx`「V3: export_map failure → failed ack export_failed」失败。根因 = **测试期望过期**：D02 `11ee02de1`（run 50377399420 启动前已在该分支）刻意把失败 ACK 从泛化 `export_failed` 改为透传引擎具体错误（`outcome.error || 'export_failed'`，提交说明：失败原因进 ACK，模型才能停止盲目重试）。本地复现成功，非 CI 独有。
5. **WP5**：四用例当前头部全绿（重钉来源 `ed9f2cac8`「test(contracts): 同步 #2462 新增算法/工具与 D09 发现契约」：O12 计数 274→276、D09 pi_activation 四键前缀、hexbin_extrusion 插入 h3 与 fishnet 之间）。零改动。
6. **WP6**：run 50377399420 作业画像 = 墙钟 4.88h、21 作业自身合计 4.09h（自/墙 0.84）、排队合计 61.06h；关键路径是镜像构建（20.6min）→ 六分片（18–37min）→ 聚合的串行链；快信号（Code Quality 1.1min）被拖到 108min 处。合并后 push 运行全部纯排队即被下一次合并取代（最新 d8cd41025 运行队列 ≥2h 未启动）。结论与可合并/可拆分建议入 DECISIONS.md D4（不改工作流文件）。
7. **WP3-B「Event loop is closed」**：aiosqlite 0.22.1 worker 线程 `RuntimeError`（warning 级，归因到无关测试）。专用探针取证：全量 lane 复现率 ~1/6；179 个连接全部正确关闭、无未关连接、无滞留 worker → 定性为 `Connection.close()` finally 段 `stop()` 哨兵请求与 pytest-asyncio loop 关闭的 µs 级库竞态，**非会话泄漏、非产品缺陷**（DECISIONS.md D3 有完整取证链与后续建议）。

## 改动清单（Architecture & Files）

- WP2：页号 `<text>` 字体族改 CJK 优先常量 `_PAGE_NUMBER_FONT_FAMILY = "'Noto Sans CJK SC','Noto Sans CJK JP',sans-serif"`——整串单字体 run 后空格是真实字形，任意 fontconfig 环境下提取稳定；格式 `第 n / N 页` 与真实空格不变，阈值/断言不放宽。CJK 缺席时回退 sans-serif 不硬失败。
- WP3：`estimate_json_bytes` 的 dict/list 小容器循环内联标量叶子（预算仅在被访问且 >0 时 -1，与入口早退分支一致；估计值逐字节等价——19 类载荷 × 8 档预算对账 0 差异、0 异常差异）；`_sampled` 除零防护（无样本时以 `_probe_weight` 结构权重充当未采样字节贡献）。
- WP4：原用例改钉「透传分支」（`canvas busy` 进 ACK）+ 新增「引擎无 error → 兜底 `export_failed`」用例，两个分支都锁进契约。
- 新增：`tests/cartography/atlas_batch/test_page_compiler_and_qa.py::test_page_compiler_number_font_family_and_format`（页号格式 + CJK 优先族两不变量）。
- 修改（最小接触面）：`app/services/atlas_batch/page_compiler.py`、`app/lib/json_size.py`、`frontend/components/map/map-action-handler.test.tsx`、`tests/cartography/atlas_batch/test_page_compiler_and_qa.py`。
- 不触碰：工作流文件、派生文件、`requirements.lock`、基线文件、`CHANGELOG.md`、P2/P4/P5/P6/P7 占用面。

## 验证命令与输出摘要（Test Evidence）

- WP2 修复实验（三字体族变体 × 双 fontconfig）：CI-sim 下 baseline=`第2 / 13 页`（复现红灯）、fix=「第 2 / 13 页」✓。
  - 命令：`FONTCONFIG_FILE=/tmp/wp2-exp/fonts/fonts.conf python -I /tmp/wp2-exp/exp_fix.py`
- WP2 回归：`pytest tests/cartography/atlas_batch/test_page_compiler_and_qa.py -q --no-cov` → **10 passed ×2**（WP7 两遍 4.35s / 4.32s）。
- WP2 端到端：`FONTCONFIG_FILE=… pytest tests/cartography/atlas_batch/test_atlas_flagship_12_districts.py -x -q --no-cov` → **1 passed**（CI-sim fontconfig，21.58s；本地默认 fontconfig 亦 1 passed，122.68s）。**页号实际渲染文本：`第 2 / 13 页`**（CI-sim 提取，与规范一致）。
- WP3 等价性：`python -I /tmp/wp2-exp/verify_equiv3.py` → value diffs 0 / exception diffs 0 / 预期除零修复 7（19 载荷 × 8 预算 vs HEAD 版本）。
- WP3 三遍（连续、串行，阈值未改）：`pytest tests/benchmarks/test_dispatch_stall_perf.py -m perf --no-cov --timeout=180 --timeout-method=thread -q` → **14 passed ×3**（11.16s / 11.45s / 11.07s）；walker 同载荷中位数三次测量 **10.87 / 10.94 / 11.00 ms**（阈值 15.0ms，余量 ~30%+）；优化前 HEAD 中位数 11.41ms（max 18.34）→ 优化后 10.34ms（max 11.30，方差显著收紧）。CI 等效 ~13.5ms < 15.0。
- 估计器单测：`pytest tests/unit/test_json_size_estimate.py tests/unit/test_perf_optimizations.py -q --no-cov` → **15 passed**。
- WP4：`npx vitest run components/map/map-action-handler.test.tsx` → **71 passed ×2**（新增兜底分支用例后 70→71）。
- WP5：`pytest <四用例节点> -q --no-cov` → **4 passed**（零改动复核）。
- WP3-B：探针取证命令与 6 次全量 lane 数据记录于 DECISIONS.md D3。
- 收尾门：`pnpm run typecheck` 退出码 **0**（1 次）；`pnpm run lint`（`eslint . --max-warnings 0`）退出码 **0**（1 次）；`ruff check app/ tests/ main.py manage.py` → **All checks passed!** 退出码 0（各 1 次，符合节流纪律）。
- 关键 Oracle 验证连续两遍一致：page_compiler 单测 10 passed ×2；map-action-handler 71 passed ×2；perf 三遍 14 passed；旗舰双环境各 1 passed。
- 2026-12-20 追加 hardening：page_compiler 用例改 XML 精确解析后 10 passed；perf 文件新增 `test_wide_container_budget_one_does_not_divide_by_zero` 后 **15 passed**（13.36s）；旗舰 CI-sim fontconfig 再跑 1 passed。页题字体扩面实验失败后已撤回（DECISIONS D1），未改变已验证的页号修复。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读，与实现者隔离；自建 33 载荷 × 9 预算 = 297 组合差分对账独立复验等价性）；结论：**ACCEPT**（P0 ×0 / P1 ×0 / P2 ×2 / P3 ×3）。
- 逐条清偿：
  - `P2-1` 同类注入文本裸 sans-serif（同一丢空格机制）→ 记录为已知限制入 DECISIONS.md D1；2026-12-20 追加实验证明单一 CJK 字体栈仍不能恢复页题中间点两侧空格，已撤回扩面，后续须单独设计；
  - `P2-2` 回归用例缺字体族顺序断言 → 已修复：新增 ③ 顺序契约断言（CJK 在 fallback 前，防 Ubuntu runner 排序复发），10 passed 重验；
  - `P3-1` 零样本兜底漏 `+ remaining` → 已修复：补齐与兄弟分支一致，重跑等价性 0 差异 + 单测 15 passed + perf 第四遍 14 passed（40 null 估值 162→202，真值 240）；
  - `P3-2` 测试解析在病态输入下可能误选元素 → 已修复（2026-12-20）：改用 ElementTree 精确匹配页号元素文本；
  - `P3-3` REVIEW.md 缺失 → 已落盘（引用闭环）。
- 未清偿项：无。
- 审查者独立验证：json_size 等价性 297 组合 0 差异 + HEAD 11 处 ZeroDivisionError 全修复、旗舰/perf/单测/前端/typecheck 全绿重跑、ElementTree XML 合法性、溯源抽查（e7276987 源码 / D02 diff / exportCommands 契约行）全部与声明一致。全文见 REVIEW.md。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部为 additive/内部等价改动——页号 SVG 属性变化（视觉同族、渲染语义不变）；估计器估计值逐字节等价（对外契约面 `estimate_json_bytes`/`is_args_oversized`/`make_cache_key` 行为不变，除零路径从崩溃变可用）；前端测试文件不改产品代码。
- 回滚：单提交粒度，`git revert` 即可整体回退；无 schema/DB/flag/配置变更，无派生物再生成需求。

## 时长画像与后续建议（WP6 摘要）

- 墙钟 4.88h、自/墙 0.84、排队合计 61.06h——瓶颈在依赖链（镜像构建 → 分片 → 聚合）与慢作业占道，不在作业自身时长。
- 建议（不改工作流，供 P1 采纳）：Ruff（1.1min）并入 config-gates 层提前反馈；Cartography Gate 与镜像构建同层并行；DB Migration 与 Real Services Smoke 服务复用；Backend 六分片保持不合并；PR/push 运行并发分组解决 push 运行永远被取代问题。全文见 DECISIONS.md D4。
