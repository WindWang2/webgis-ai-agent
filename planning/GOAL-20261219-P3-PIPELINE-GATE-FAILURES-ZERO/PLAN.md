# PLAN — P3 流水线闸门失败归零（2026-12-19）

执行顺序与波次（并行度 ≤2，构建节流：单文件定向命令、10 分钟超时、perf 串行 ≤3 遍、前端只定向单测）。

## WP1 逐项复核 ✅
- 10 项失败逐一定向复核（4 项本地复现/仍红，5 项已绿，1 项 Ruff 归主干修复）→ 对账表入 BASELINE.md。

## WP2 制图闭环闸门 ✅
1. 复现：本地 fontconfig 覆盖（sans-serif→DejaVu 优先，模拟 Ubuntu runner）→ 提取 `第2 / 13 页` 100% 复现。
2. 根因链：page_compiler SVG 文本（含空格）→ weasyprint 对 SVG `<text>` **逐字符**布局绘制 → CI fontconfig 把 Latin 字形给 DejaVu Sans → CJK→Latin 字体 run 切换边界处 pypdf 位移推断丢空格。
3. 修复：页号 `<text>` 字体族 CJK 优先（`'Noto Sans CJK SC','Noto Sans CJK JP',sans-serif`）→ 整串单字体 run，空格为真实字形。双环境（本地/CI-sim）实验验证通过。
4. 回归用例：`test_page_compiler_number_font_family_and_format`（格式字符串 + CJK 优先族两个不变量）。
5. 端到端：旗舰测试在 CI-sim fontconfig 下通过。

## WP3 性能闸门 ✅（泄漏面见 DECISIONS）
1. 定位：失败断言只计 walker 耗时；`json_size.py` 在 CI 运行后零改动 → 纯机速差异（本地 11.4ms × CI 机速比 ~1.29 ≈ 15.17ms）。
2. 修复：`estimate_json_bytes` dict/list 遍历循环内联标量叶子（预算仅在被访问且 >0 时 -1，与原入口早退分支一致）；估计值逐字节等价（对账语料 19 载荷 × 8 预算，0 差异、0 异常差异）。
3. 顺带修复：`_sampled` 在宽容器以 budget==1 进入时 `cost/sampled` 除零（HEAD 即存在的潜在崩溃，等价性语料实证；防护 = 无样本时以结构权重直接充当字节贡献）。
4. 验证：`test_dispatch_stall_perf.py -m perf` 连续三遍 14/14 通过；本地 walker 中位数 10.3–11.0ms（阈值 15.0）。
5. 「Event loop is closed」：根因分析 + 探针取证（179 连接全正确关闭、无滞留 worker）→ 结论与后续建议入 DECISIONS.md。

## WP4 前端闸门 ✅
1. 本地复现 ✓。根因 = 测试期望过期（D02 `11ee02de1` 契约变更，非产品缺陷）。
2. 修复：原用例改期望 `canvas busy`（透传分支）+ 新增 `{ok:false}` 无 error → 兜底 `export_failed` 分支用例。定向运行 71/71 通过。

## WP5 注册表顺序与预算计数 ✅（零改动）
四用例当前头部全绿；钉值来源提交 `ed9f2cac8`（O12 计数 274→276、D09 pi_activation 前缀、hexbin_extrusion 顺序）记录入 BASELINE.md。

## WP6 流水线时长画像 ✅
样本运行（run 50377399420）21 作业统计 + 合并后形态对比 → DECISIONS.md。

## WP7 回归保护
本波修改的测试文件各再跑两遍：`test_page_compiler_and_qa.py`、`test_dispatch_stall_perf.py`（已三遍）、`map-action-handler.test.tsx`、加上旗舰文件在 CI-sim 与本地双环境。

## 收尾
- `pnpm run typecheck` + `pnpm run lint`（各 1 次）、`ruff check app/ tests/ main.py manage.py`。
- 独立对抗 review（1 个只读 subagent）→ REVIEW.md；P0/P1 处理。
- PR body 按 `docs/dev/pr-body-template.md`；建 PR 不合并。
