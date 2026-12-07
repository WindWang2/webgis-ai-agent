# LEDGER — GOAL-20261207-P5（goal-loop 记账；不改共享台账）

格式：`轮 | 改动 | 验证 | 判定 | 下一步`

1 | worktree `../wt-20261207-p5` + vendor v1.8.0 构建 + .venv（uv lock） | pi_doctor 六域 PASS（基线 458/179/637=94.8%） | 通过 | 三读
2 | 开局三读（master 无前移；#2379 P1/#2380 P3 open；P1 对 usage_ledger 只注解、nightly 指向本波测试文件但不改） | gh pr list + diff --name-only | 通过 | 审计 subagent
3 | 实测 179 optout 裸节点分布（127 items 位 / 51 根位 / 1 混合；157 纯 {"type":"object"} 等） | .venv python 扫描 | 通过 | subagent A/B 启动
4 | WP4-1 主循环入账（execution_engine 两调用点 record_out_of_band_call caller=legacy_host_engine_main_loop；无双计面：persist_turn_records 无生产调用方） | 代码路径核实 | 通过 | WP4-2
5 | WP4-2 窗口归一 `_window_cutoff_utc`（aware→naive-UTC）+ coverage 词迁移（legacy → recorded；not_included 只剩 compaction） | 新测试文件 | 通过 | WP4-3
6 | WP4-3 + WP1 宿主解析：上限可配置（PI_STRICT_FALLBACK_LINE_CAP 同键两侧）+ reason= 组 + parse_strict_observation + record_vendor_strict_observation + fallback_signal_stats | 代码 | 通过 | WP1 扩展
7 | WP1 扩展（index.mjs）：message_end 分类 + per-tool 剥除 + 升级收敛 + strict-observed 观测 + 上报行上限截断；kill-switch/整剥回退保留 | node --check | 通过 | 测试
8 | 重写 test_pi_vendor_strict_fallback.py（11 用例：分类 6 面 + 上限 + 观测 + decision_log） | pytest 11 passed | 通过 | strict 三件套
9 | test_pi_provider_strict_upload + chaos | pytest 18 passed | 通过 | WP2
10 | WP2 投影：strict_schema_types 四别名 + scenario×2 + linked×2（3 文件 8 行 items type-array） | node/pytest | 通过 | manifest
11 | manifest 重生成（585/672；optout 52）+ 锚点测试换 webgis_design_spec_create + 反向锚 buffer_analysis | pytest manifest/projection/native_surface 71 passed 1 failed（基线既有红，见轮 12） | 通过 | 清偿
12 | D10：master 既有红测试清偿（长尾披露守卫改合成裸 schema 钉——基线 4a73b6787 实测同红复现） | native_surface 15 passed；/tmp 基线 worktree 对照后已删 | 通过 | artifacts
13 | generated-artifacts.json 外科手术（只保留 manifest 指纹；13 个非本波条目恢复 HEAD = P1 占用面） | git diff 2 行 | 通过 | 集成对
14 | 集成对（vendor contract + coercion golden） | 23 passed (137s) | 通过 | doctor
15 | pi_doctor 六域 PASS：585/672、ratio 0.871、94.8%、enabled | doctor 输出贴 PR body | 通过 | WP3
16 | WP3 restore_continuation + 探针 vendor_persisted_sessions_enabled（spawn 旗标单一事实源）+ typed 披露 | node | 通过 | WP3 测试
17 | WP3 测试 8 用例（absent/resumed/map 漂移/ref 漂移/store 故障/未知版本/spawn 翻转/never-raise；修 3 处：session_data 替身、explode store alias、step_id 键） | pytest 28 passed（含既有 continuation 20） | 通过 | WP4 测试
18 | WP4 测试 5 用例（cutoff 归一 aware/naive、跨 UTC 边界、coverage 词、legacy caller 入账；修 2 处测试前提：cutoff 期望值、oob 行不走日窗） | pytest 5 passed | 通过 | WP5
19 | WP5 fixture 闸 F4（真实 rpc-entry + 探针扩展 appendUsage billed/catalog；修 probe JS 两处语法） | pytest 1 passed | 通过 | WP6
20 | WP6 旅程 3 断言面（用量入账/strict 回落/compaction 事实） | 2 skipped（无凭据诚实 skip） | 通过 | WP7
21 | WP7：doctor 两指标（strict_upload_eligible_ratio=0.871 / fallback_signal_precision=unavailable）+ 矩阵 C20/§4.8 + ADR-0335 + 契约 §18 | doctor PASS | 通过 | WP8
22 | WP8 哨兵 v1.8.0→main（后台，隔离构建 PASS + doctor 五域 PASS+vendor WARN + 契约 23 passed；协议四文档全零 diff；pin/floor 未动） | SENTINEL_REPORT.md + docs §5 | 通过 | 收尾验证
23 | ruff + 新增子集两遍 + 边界守卫 + 提交 | 见验收输出 | 待验证 | review + PR
24 | 独立 review（subagent C）：P0×0 / P1×1 / P2×12 | ACCEPT-AFTER-FIXES | 通过 | 清偿
25 | P1-1 doctor 假 ratio 修复 + P2×10 修复（复位前置/措辞/披露句/BASELINE 重写）+ P2×2 披露（REVIEW.md） | 全子集复跑两遍 164 passed + 2 skipped；doctor 0.871 不变；ruff 全绿 | 通过 | 提交
26 | 提交 + push + PR #2382（未合并、未等 CI）；master 无前移（push 前复核 4a73b6787） | PR https://github.com/WindWang2/webgis-ai-agent/pull/2382 | 完结 | —
