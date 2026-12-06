# REVIEW — 独立对抗审查与清偿（2026-12-05）

- Reviewer：独立只读 subagent（与实现者不同上下文，基线同 `d73b0d47d`）
- 结论：初判 **FIX-FIRST**（P0 ×1 / P1 ×2 / P2 ×3 / P3 若干）→ 清偿后 **ACCEPT**
- 核查通过项（对抗性验证无发现）：j9 try/catch 语义等价不吞错、`ModelDiffResult` 与 diff.py 返回体逐字段吻合、lakehouse 30 处迁移语义等价、快照 9 端点与 TS 镜像全落实、**ADR 旧号残留零漏改零误改**、边界 9 个零改动区实测零改动、CHANGELOG 14 条逐条对应、README/技术方案说明书模块路径全部真实、必需套件复跑绿。

## P0（阻塞合并）

- **P0-1 自败守卫**：本 planning 目录 5 文件 9 行含三斜线字面量，`test_planning_markdown_has_no_absolute_file_links` 实测红（必需套件 1 failed / 28 passed）。
  → **已清偿**：9 行措辞改写为「file 协议绝对链接（file 冒号 + 三斜线形态）」，不放宽守卫匹配；复跑守卫绿（14 passed）。

## P1（应修）

- **P1-1 19 处改写链接仍死链**（剥前缀后未补 `../`，从 docs/adr/、docs/、planning/GOAL-*/ 解析不通）。
  → **已清偿**：按所在深度补前缀——`docs/PI_UPSTREAM_SENTINEL.md` 4 处（深度 1）、`docs/adr/0319-*` 10 处（深度 2）、`planning/GOAL-20261203-P6-*/REVIEW.md` 7 处（深度 2，初版误按 3 层，解析复核纠正）；脚本内逐链接 `resolved.exists()` 断言 + 全量复核三文件 `dead: NONE`（REVIEW_R1 里既有 `conversation://` 引用非本单改动、非文件链接，不涉及）。
- **P1-2 LEDGER 第 11 轮「pytest 2 passed」与清偿后现态脱节**。
  → **已清偿**：补第 16/17 轮记账（清偿轮 + 复跑轮），复跑实测 14 passed 记录在案。

## P2（建议，已顺手清偿）

- **P2-1** `0322` 编号自述缺「现 0322」注记 → 补注（分配时 0317、同日撞号裁决改 0322、指向 RENUMBERING_MAP 增补节）。
- **P2-2** 豁免清单无机械冻结 → 新增 `test_legacy_title_exempt_list_is_frozen`（`len == 108` + 全部真实存在 + 无重复；摘豁免时同步下调目标数）。
- **P2-3** 空文件致 IndexError → 改 `<空文件>` 占位。

## P3（备忘，不清偿/部分清偿）

- 守卫范围声明（只护 docs/** 与 planning/**/*.md；`file://host/` 变体不在匹配）——docstring 已声明，维持。
- lakehouse 静态检查 cwd 相对路径 → **已顺手清偿**（改 `__file__` 相对）。
- REVIEW.md 缺位 → 本文件即清偿。
- RENUMBERING_MAP「27 处」计数口径（含自述行 vs 纯外部引用）→ 维持量级表述，后续按「外部引用改写」显式计数。
- 已裁决残留（P2 所有权的 atlas_batch 两处注释、PI_UPSTREAM_SENTINEL 4 链接越界让步）维持披露口径。

## 清偿后终验（2026-12-05 复跑实测）

- 新增 pytest 子集：**14 passed**（含冻结断言）
- 字段契约闸 + compat 闸：**16 passed**
- ruff（0.17.6）：**All checks passed**
- `pnpm run typecheck`：**退出码 0**
- 守卫 oracle：file 协议绝对链接（file 冒号 + 三条斜线形态）在 docs+planning **0 命中**；本 planning 目录亦 0 命中
