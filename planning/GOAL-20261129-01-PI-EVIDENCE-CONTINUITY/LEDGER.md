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

## 待办（依序）

- [ ] WP1：上游 stable 双源核查 → vendor 构建 + doctor + 契约车道 → pin 裁决
- [ ] WP2：continuation checkpoint 投影（failing tests 先行）
- [ ] WP3：compaction 消费 + token 报告
- [ ] WP4：再验证词表 + CAS gate
- [ ] WP5：UI + 工具
- [ ] WP6：三旅程 + 基准
- [ ] R1→R2→R3 review
- [ ] PR

## Token 记录

- 主会话 token 用量：未知（平台未暴露精确计量）；Agent A 深读约 7.8M tokens（subagent 报告值）。
- 不刷 token；按价值推进。
