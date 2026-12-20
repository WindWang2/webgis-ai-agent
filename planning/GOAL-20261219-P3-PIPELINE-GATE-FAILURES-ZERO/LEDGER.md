# LEDGER — P3 流水线闸门失败归零（2026-12-19）

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 1 | 开局三读 + worktree + venv/pnpm 就绪；WP6 样本运行作业统计计算；WP2/WP4/WP5 源码与 CI 日志取证 | `gh run view` 时间戳全量取得；master 头部核对 `d8cd41025` 无前移 | 通过 | WP1 定向运行 |
| 2 | WP1 定向复核：旗舰测试（本地过）、perf `-m perf`（14/14 过）、WP5 四用例（4 过）；WP4 根因判定（`11ee02de1` 契约变更，测试期望过期）；WP2 复现实验设计 | 旗舰 1 passed（本地默认 fontconfig）；perf 14 passed | 通过（复现面未闭合） | WP2 fontconfig 复现 |
| 3 | WP2 复现：fontconfig 覆盖模拟 Ubuntu runner → `第2 / 13 页` 100% 复现；修复实验三变体 → CJK 优先族双环境全过 | `exp_fix.py`：baseline 复现 ✓，fix_cjk_first 双环境 ✓ | 通过 | 落地 page_compiler 修复 |
| 4 | WP2 落地：`page_compiler.py` 页号字体族 CJK 优先 + 回归用例 `test_page_compiler_number_font_family_and_format` | 单测 10 passed；旗舰 CI-sim fontconfig 下 1 passed（端到端） | 通过 | WP3 walker 优化 |
| 5 | WP3 定位：json_size.py CI 后零改动 → 机速差异；画像锁定 `_sampled` 每要素 11 次递归调用 | 本地 walker 中位数 11.76ms（阈值 15.0） | 通过 | 内联优化 |
| 6 | WP3 落地：dict/list 循环内联标量叶子（第一版无条件 -1）+ 等价性语料（19×8） | 等价性对账暴露预算终态差异（源：入口早退分支）→ **未通过** | 修正内联语义 | 第二版 |
| 7 | WP3 修正：预算仅在被访问且 >0 时 -1；顺带修复 `_sampled` budget==1 除零（HEAD 预存 bug，单测实证） | 等价性 0 值差异 0 异常差异（7 处为预期除零修复）；perf 3×14 passed；walker 中位数 10.34–11.00ms；估计器单测 15 passed | 通过 | 泄漏取证 |
| 8 | WP3-B 泄漏取证：单文件 bisect（18 文件全 0）；全量 lane 复现 1/6；探针插件（连接普查 179 全关闭、无滞留 worker、忠实 worker 复刻无现行） | 定性 = aiosqlite 0.22.1 close() 收尾 µs 竞态，非泄漏非产品缺陷 | 通过（定性记录） | WP4 |
| 9 | WP4 落地：测试期望按 D02 契约修正（`canvas busy` 透传）+ 新增兜底分支用例 | vitest 71/71 passed | 通过 | WP6 文档 |
| 10 | WP6 画像落盘 + WP1 对账表 + BASELINE/PLAN/DECISIONS/DEDUP_MATRIX/LEDGER 五文档 | 数据全部来自 gh API 实测 | 通过 | WP7 回归 |
| 11 | WP7 回归保护：page_compiler 单测 ×2、map-action-handler ×2（perf ×3 与旗舰双环境已在前轮覆盖） | 10 passed ×2；71 passed ×2 | 通过 | 收尾门 |
| 12 | 收尾门：`pnpm run typecheck`、`pnpm run lint`、`ruff check app/ tests/ main.py manage.py` 各 1 次 | 退出码 0 / 0 / 0（All checks passed!） | 通过 | 独立 review + PR |
| 13 | 相邻面回归：test_label_overrides / test_index_page / test_grid_atlas_batch / test_executor（inject_page_header 消费面） | 34 passed（285.86s） | 通过 | 等 review + 压测 |
| 14 | 独立对抗 review 返回：ACCEPT（P0×0/P1×0/P2×2/P3×3）；清偿 P2-2（顺序断言）+ P3-1（+remaining）；P2-1 记录为已知限制；REVIEW.md 落盘 | 10 passed / 15 passed / 等价性 0 差异 / perf 第四遍 14 passed（40 null 估值 202 vs 真值 240） | 通过 | 泄漏压测收尾 + 提交 PR |
| 15 | 泄漏压测（后台）：test_job_runtime_perf ×8 + 此前全量 lane ×6，仅首复现 1 次，其余全净 | 8/8 run 全过（9 passed ×8），probe/RT 全 0；竞态定性维持 DECISIONS D3（aiosqlite 0.22.1 close() 收尾 µs 竞态） | 通过（定性） | PR 已建（#2480），目标完结 |
| 16 | 2026-12-20 继续 hardening：页号回归改 ElementTree 精确解析（P3-2）；perf 文件新增零样本除零回归；尝试页题/副题/注记/网格统一 CJK 字体栈（P2-1） | 扩面实验页题仍提取「图册·双流区」→ 撤回；最终 page_compiler 10 passed、perf 15 passed、旗舰 CI-sim 1 passed；page_compiler/flagship 产品文件零新增 diff | 通过（实验阴性，限制已记录） | 收尾 ruff/diff-check + 追加提交 |
