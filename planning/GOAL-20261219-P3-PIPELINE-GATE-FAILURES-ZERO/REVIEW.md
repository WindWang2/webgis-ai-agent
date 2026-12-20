# REVIEW — 独立对抗审查（P3，2026-12-19）

- Reviewer：独立 review subagent（只读，与实现者隔离，未参与任何实现决策）。
- 审查对象：wt-20261219-p3 未提交 diff（4 代码文件 +85/−5）+ planning 五文档。
- 总结论：**ACCEPT**（无 P0 / 无 P1）。

## 审查者独立实证（非转述实现者数据）

| 验证 | 结果 |
|---|---|
| `git status` / `git diff` / `--stat` | 恰 4 文件 +85/−5 + planning 目录；无越界面 |
| 等价性差分对账（审查者自建：HEAD vs worktree，**33 载荷 × 9 预算 = 297 组合**） | 0 值差异、0 预算终态差异；HEAD 上 **11 组合抛 ZeroDivisionError** 全修复（独立复现「HEAD 预存崩溃」成立） |
| `pytest tests/unit/test_json_size_estimate.py` | 8 passed |
| `pytest tests/unit/test_perf_optimizations.py` | 7 passed |
| `pytest tests/benchmarks/test_dispatch_stall_perf.py -m perf` | 14 passed（2026-12-20 新增零样本回归后 15 passed） |
| `pytest tests/cartography/atlas_batch/test_page_compiler_and_qa.py` | 10 passed |
| `pytest tests/cartography/atlas_batch/test_atlas_flagship_12_districts.py` | 1 passed（24.3s） |
| `pnpm vitest run components/map/map-action-handler.test.tsx` | 71 passed |
| `pnpm run typecheck`（tsc ×2） | 退出码 0 |
| ElementTree 解析注入 SVG（含 subtitle/note 变体） | XML well-formed，font-family 属性原样保留 |
| 溯源抽查（e7276987 源码空格 / json_size git log / exportCommands.ts:147 / D02 `11ee02de1` diff） | 全部与 planning 声明一致 |
| font-family 断言全仓搜索 | 无任何测试钉旧页号 sans-serif（不会引发隐性变红） |

## 问题清单与逐条清偿

### P0（阻塞合并）：无

### P1（须修复或明确豁免）：无

### P2（建议）×2 —— 均已清偿/记录

1. **同类注入文本（title/subtitle/note/网格整饰块）仍裸 `sans-serif`，同一丢空格机制适用**（`page_compiler.py:78,84,101,142,145`）。
   → **处置：记录为已知限制，不在本波扩面**。2026-12-20 追加实验把上述文本也切到 CJK 优先栈，页题提取仍为「图册·双流区」（中间点两侧空格丢），证明单一字体栈不足；已撤回扩面并写入 DECISIONS.md D1。后续若需保证这些文本层空格，须单独设计文本切分/标注层方案。
2. **回归用例缺顺序断言**：`font-family="sans-serif,'Noto Sans CJK SC'"` 可绕过在场断言而 CI bug 复发。
   → **处置：已修复**。用例新增 ③ 顺序契约断言（`cjk_pos < fallback_pos`，注释注明 Ubuntu runner 复发机制）；重跑 10 passed。

### P3（吹毛求疵）×3 —— 1 清偿、2 记录

1. **零样本兜底分支漏 `+ remaining` 分隔符余量**（`json_size.py:262`），40 null 实测 162 vs 真值 ~201 系统性轻微低估。
   → **处置：已修复**。补齐 `+ remaining` 与兄弟分支一致；重跑等价性（0 差异，7 处预期除零修复不变）+ 估计器单测 15 passed + perf 第四遍 14 passed；40 null 估值 202（真值 240，同量级且更近）。
2. **`out.split("<text")` 在 title/subtitle 恰含页号串时可能误选元素**——当前输入自控，审查者实测 subtitle 在场仍稳定取到页号元素。
   → **处置：已修复（2026-12-20 追加）**。回归用例改为 `xml.etree.ElementTree` 解析，并精确匹配 `element.text == "第 2 / 13 页"`，不再依赖字符串分块；page_compiler 单测重跑 10 passed。
3. **PR_BODY.md 引用 REVIEW.md 尚不存在**。
   → **处置：本文档即产出，引用闭环**。

## 审查者未能独立复核的项（如实披露）

- `ruff check` / `pnpm run lint`（审查环境无 ruff，未跑 lint）——主 agent 已跑：ruff「All checks passed!」/ lint 退出码 0 / typecheck 退出码 0（LEDGER 第 12 轮）。
- WP2 的 CI-sim fontconfig 复现实验（需专用字体配置）——审查者核对了文档链自洽 + 本地默认环境旗舰通过；复现实验的命令与输出在 BASELINE/DECISIONS D1 可追溯。

## 结论

实现与 planning 文档高度一致，等价性纪律（估计器逐字节对账）经审查者独立 297 组合复验成立，两处建议均已当场清偿，无未处理 P0/P1。**ACCEPT → 进入提交与 PR 流程。**
