# LEDGER — GOAL-20261129-01

> 恢复协议：任何上下文恢复先读本文件 + `git log --oneline -10` + `git status`。
> Oracle（goal-loop 纪律）：§7 完成条件全绿（WP1-WP6 验收 + ≥2 真实旅程 +
> R1→R2→R3 review PASS + 门禁命令/退出码留痕）才创建 ready PR。

## 环境事实

- worktree：`/home/kevin/projects/webgis/webgis-pi-evidence-continuity-20261129-20261129T140105Z`
- branch：`zcode/goal-pi-evidence-continuity-20261129-20261129T140105Z`（upstream 已 unset）
- venv：`.venv`（Python 3.12.15，uv 安装 requirements-dev + requirements.lock + ruff==0.16.8）
- 测试环境变量：JWT_SECRET_KEY/ENV/LLM_API_KEY（同 ci-local.sh），OMP/BLAS=1
- vendor 构建：`bash scripts/build-vendor-pi.sh`（重任务前 flock /tmp/webgis-goal-build.lock）

## 基线证据（BASE=5c3d95a4f，全部实测 2026-11-29）

| 项 | 结果 | 备注 |
|---|---|---|
| ruff 全仓 | **26 errors**（BASE 既有） | 全在本线 ownership 外；见 DECISIONS D2 |
| Pi 核心单元（5 文件） | **56 passed**（25.04s） | state machine/sse idempotency/runtime mode/surface refresh/durable cancel |
| manifest strict | **14 dangling → 修复后 0** | commit 8b7e697ef；conformance 20 passed |
| tests/unit/gis/ | 53 failed+4 errors（BASE 既有 56+4） | stash 对照；共享故障 D2 |
| `get_session_stats` | 已有消费点 session_model_views.py:337 | D3 修正 |

## 进展

| # | 轮次 | 改动 | 验证 | 通过? | 下一步 |
|---|---|---|---|---|---|
| 1 | 启动审计 | worktree/分支创建 | rev-parse/gitlink 160000 核验 | ✅ | — |
| 2 | 基线 | 5 个 planned capability descriptor（8b7e697ef） | fatal 14→0；conformance 20 passed | ✅ | WP1 |
| 3 | 规划 | BASELINE/OWNERSHIP/PLAN/DECISIONS/LEDGER 入库（a203912e1） | — | ✅ | WP1 vendor 构建 |

## Agent A 现状清单要点（已完成 2026-11-29，全文见会话记录）

- compaction 事件面全在（C23 契约 + 扩展 hook），宿主只发两条 SSE 行、语义丢弃 → WP3 缺口
- 版本化续作检查点不存在（事实分散 4 处）→ WP2 缺口
- resume_verify 词表 live/stale/unknown → WP4 需对齐任务书 5 词表
- 前端无 runtime_mode 徽章、无四态任务位置 UI → WP5 缺口
- `session_before_compact` 扩展只记账 return {}（ADR-0288 W09）→ 保持，不注入自定义 summary

## 进展补录（2026-11-29/30）

| # | 轮次 | 改动 | 验证 | 通过? |
|---|---|---|---|---|
| 4 | WP2 | 检查点投影+settle seam（74f4fb496） | 11 passed + 结算邻接 86 passed | ✅ |
| 5 | WP3 | compaction 语义消费+token 可见性（c29b57410） | 9 passed + 邻接 51 passed | ✅ |
| 6 | WP4 | 再验证词表+typed 计划（f3d6b797a） | 8 passed（28 全车道） | ✅ |
| 7 | WP5 | native 工具+路由 flag+UI 面板（d69aed9be） | 5 passed + vitest 3 + eslint/typecheck/i18n | ✅ |
| 8 | WP6 | 全真旅程+窗口投影修复+perf（cd54f2bed） | KA/KB/KC 全真旅程 EXIT=0；perf 3 passed；窗口投影单测 2 | ✅ |
| 9 | ADR | ADR-0308 + 0306 撞号消解 + 矩阵 §8（95c8ab969/deccc49e5） | numbering contract 3 passed（BASE 红→绿；R1 P3-4 勘误：该文件共 3 个
  测试用例） | ✅ |

### WP6 旅程证据（2026-11-30 实测，PI_JOURNEY_E2E=1 + LLM_CONTEXT_WINDOW=24000）

- KA：descriptor 24k 窗口 → 长文本 turn 内 **真实自动压缩**（reason=threshold，
  tokensBefore 28471 → estimatedTokensAfter 27306）→ 检查点 compaction 事实
  落账 + 序列 1→6
- KB：SIGKILL vendor 子进程 → 首轮诚实 task_error（respawn 退避）→ 重试在新
  vendor 进程 settle；检查点存续 sequence_3=8 ≥ KA 的 6
- KC：无 token 404 fail-closed；新会话检查点诚实（completed=0/pending=0）；
  revalidate ok；verdicts 封闭词表；plan 四桶齐备
- perf：small/medium/large build 0.20/0.22/0.33ms；inspect 0.13ms；
  revalidate 0.15ms；est tokens 785/2117/2120（3 passed）

### 旅程暴露并修复的产品缺陷

1. models.json 未投影 descriptor contextWindow → vendor 自动压缩按默认 128k
   跑（与真实窗口脱钩）→ 已修（缺席不写键）
2. mid-turn 压缩事实被同 turn settle 刷新抹掉 → compaction 向前携带已修

## 待办（依序）

- [ ] WP1：上游 stable 双源核查 → vendor 构建 + doctor + 契约车道 → pin 裁决
- [ ] WP2：continuation checkpoint 投影（failing tests 先行）
- [ ] WP3：compaction 消费 + token 报告
- [ ] WP4：再验证词表 + CAS gate
- [ ] WP5：UI + 工具
- [x] WP1：pin 裁决 + doctor 六域 + 契约 22
- [x] WP2：检查点投影 + settle seam（74f4fb496）
- [x] WP3：压缩消费 + token 可见性（c29b57410）
- [x] WP4：再验证 + typed 计划（f3d6b797a）
- [x] WP5：工具 + 路由 flag + UI（d69aed9be）
- [x] WP6：三旅程 + 基准（cd54f2bed）
- [x] R1 review → fix（b9e819c8c：P1×3/P2×3/P3 关闭）→ R2 **mergeable**
- [x] R2 残余处理（28c491f2f：P2-b to_thread / P3-a 注释 / P3-c 本整理）
- [x] R3 final：**PASS**（可创建 ready PR）
- [x] PR 创建：**#2301**（2026-11-30，base master @ 5c3d95a4f 零漂移；CI not_waited）

## 交付终态

- HEAD：`5ea333817`（PR #2301）；BASE：`5c3d95a4f`；vendor/pi pin：v1.7.0（fb0fe823，未动）
- 16 commits；R1 needs-fixes → R2 mergeable → R3 **PASS**（无 P0/P1 残留）
- worktree 保留：`/home/kevin/projects/webgis/webgis-pi-evidence-continuity-20261129-20261129T140105Z`（不删，供 review 响应）

## Token 记录

- 主会话 token 用量：未知（平台未暴露精确计量）；Agent A 深读约 7.8M tokens（subagent 报告值）。
- 不刷 token；按价值推进。
