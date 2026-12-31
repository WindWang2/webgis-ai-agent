# DEDUP_MATRIX — GOAL-20261230-P-PI-V112-INTEGRATION

矩阵列 = 既有已合并工作 / 同波 P1、P2（分支未 push，收尾 `simulate_merge`
实测）/ 本波 P3（分支 `zcode/p-20261230-b2494b95b`）；行 = 共享文件面。

| 文件面 | 既有工作（master b2494b95b） | 同波 P1/P2 | 本波 P3 | 冲突判定 |
|---|---|---|---|---|
| `vendor/pi` gitlink | v1.11.0（#2503/ADR-0362） | 未占用（预分配 ADR 0363=P1 / 0364–0365=P2 均非 vendor 升级波） | → v1.12.0 `145f6b3a1f` | 唯一写者 = 本波 |
| `scripts/build-vendor-pi.sh` | ADR-0326（P5）缓存通道 | 未占用 | 仅缓存键校验段（复合键 + SOURCE + 迁移） | 唯一写者 = 本波（所有权明示） |
| `scripts/pi_upstream_sentinel.py` / `scripts/pi_doctor.py` | P5/P6 哨兵与七域 doctor | 未占用 | 哨兵播种来源绑定（doctor 零改动） | 唯一写者 = 本波 |
| `scripts/model_catalog_drift_check.py` | ADR-0339 WP6 | 未占用 | 复合键对账 + source_pin 校验 | 唯一写者 = 本波（所有权明示） |
| `app/agent_pi_bridge.py` | #2568 自愈 / #2544 F314 / G22-G43 序 | 未占用 | B2 账本/typed 进展/keepalive + B3 自愈观测挂点 | 唯一写者 = 本波 |
| `app/services/chat/pi_*.py`（新三件）+ `pi_decision_wiring.py` / `pi_surface_metrics.py` | ADR-0353/0355 决策辅助链 | 未占用 | 新增 `pi_turn_tool_ledger` / `pi_runtime_audit` / `pi_decision_observations`；wiring 观测点；metrics 自愈计数 | 唯一写者 = 本波 |
| `app/services/chat/model_runtime/session_model_service.py` | #2568（所有权明示占用） | 未占用 | **零改动**（C1 三栏表核对不手改） | 无接触 |
| `app/api/routes/session_model_views.py` + `app/schemas/session_context_views_schema.py` | ADR-0339 起 Pi 域共享面（p2/p4/p5 历史增量，DECISIONS D6） | 未占用（同波无记录） | 增量三可选只读块（typed 降级） | 增量接触；simulate_merge 实测（BLOCKED 则本分支消除） |
| `frontend/components/chat/pi-observability-panel.tsx` | ADR-0339/0347 | 未占用 | 三块渲染 + 类型 | 唯一写者 = 本波（所有权明示） |
| `frontend/messages/{zh-CN,en-US}/chat.json` | 各波 i18n 键 | 未占用（同波无记录） | +5 键（piObservability 段内） | 增量接触；同上实测 |
| `app/extensions/webgis-tools/strict-tool-manifest.json` | #2551 护栏链 | 未占用 | 按命令重生成（基线既有漂移清偿，+66/−6） | 唯一写者 = 本波（所有权明示） |
| `migrations/versions/0134_*.py` + `.alloc.json` P3 段位 | 链头 0131 | 实测：`zcode/f-20261230-b2494b95b` 已用 **0132**（modelops_lineage_owner，down=0131）；0133 未现 | 0134（B 组审计表，down=0131） | `simulate_merge` P-vs-F 判 **BLOCKED**（migration_forked_down：双方 down=0131）；段位互斥但挂点相叉。迁移 fork 无法在本分支内消除（改挂尚不存在的 0133 会断本支单头），按仓库既有集成收口纪律（P5 波 0127→0128 撞号重编先例）在合并时把 0134 的 down_revision 重挂到彼时链头（0132/0133 链尾），合并树上 `alloc_migration --check` + `alembic heads` 单头复验。本分支独立合入 master 时 down=0131 无冲突 |
| `frontend/e2e/helpers/registry.ts` | 至 j96 | j97–j100 / j103–j105（波内预分配，未 push 未见文件） | j101（j93 行前）/ j102（j92 行前）——任务书显式锚点 | 指定插入位置互斥 |
| `frontend/e2e/journeys/j101/j102-*.journey.ts` | 无 | 无 | 新增两文件 | 唯一写者 = 本波 |
| `requirements*` / `frontend/package.json` / `pnpm-lock.yaml` / `.github/workflows/**` / `scripts/ci-local.sh` / `CHANGELOG.md` | — | 本波零改动红线 | **零改动**（`git diff --name-only` 收尾复核） | 无接触 |
| `CHANGELOG.md` 条目 | P5 波经 PR body 草稿惯例 | — | CHANGELOG 草稿写入 PR body（不改文件） | 无接触 |

与既有 F 编号的关系：F314/F322/F386（R6，已由 #2544/#2550 修复）= 本波
回归不变量（B4 桥面交错测试 + B5 回归批），不重复修复；F289（12-25 review，
决策日志扫描伪装空摘要）= C2 账本设计对齐其口径（观测失败 typed 降级、
不产假值），不重复立案；QA-25 #2569/#2570 = 渲染/产品通道，不在本波 21 项
内，未触碰。
