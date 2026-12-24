# DEDUP_MATRIX — 与同波 P1/P2/P3/P5 及既有面的去重

| 面 | P1（质量运行器/派生/CHANGELOG） | P2（既有测试与旅程/四专项目录） | P3（StoryMap/j96/registry） | P5（vendor/pi/model_runtime） | 本波触碰 | 冲突处置 |
|---|---|---|---|---|---|---|
| `app/services/workflow_runtime/notification*.py` | — | — | — | — | 唯一所有者 | 无重叠 |
| `notification_channels/**`（新目录） | — | — | — | — | 唯一所有者 | 无重叠 |
| `app/models/workflow_notification_outbound.py` | — | — | — | — | 唯一所有者 | 无重叠 |
| 通知路由/schema | — | — | — | — | 唯一所有者 | 无重叠 |
| 通知面板段测试（SubscriptionPanel/DeliveryHealthPanel/新 Channel 测试） | — | 明确除外 | — | — | 唯一所有者 | 无重叠 |
| `frontend/lib/workflow/governance.ts` 通知 wire 段 | — | — | — | — | 唯一所有者（既有 wire 的 additive 扩展） | 无重叠 |
| `frontend/messages/*/workflowSchedule.json` | — | — | — | — | 仅新增键（19+1） | 无重叠（键集两侧同步） |
| 迁移 0129（预分配 0130 预留） | — | — | — | — | 唯一所有者 | 段位已登记 .alloc.json；simulate_merge 对 p2/p3 均 OK |
| ADR-0361 | — | — | P3=0360 | P5=0362 | 预分配唯一所有者 | 编号不撞 |
| `tests/test_adr_numbering.py` | — | — | 另一插入位置 | — | 0340 行后一条 | 不同位置，git 自动合并（simulate_merge OK 复核） |
| `UBIQUITOUS_LANGUAGE.md` / `CONTEXT.md` | — | — | — | — | 仅 WP9 指定位置插入 | 无重叠 |
| `tests/conftest.py` 环境钉扎 | — | — | — | — | GIS_SMTP_* 六键 setdefault | 追加式，无重叠 |
| `pyproject.toml`（ruff per-file DTZ001 一条） | — | — | — | — | 追加式 | 不在任一波占用清单 |
| 派生文件 | **所有者（合并后统一再生成）** | — | — | — | 零触碰（只取证） | 无冲突 |
| `frontend/e2e/helpers/registry.ts` | — | — | 所有者 | — | **零改动** | 无冲突 |
| 旅程 j92/j93 | — | — | — | — | 原样通过（零改动） | 无冲突 |
| CHANGELOG.md | 所有者 | — | — | — | 零改动（条目草稿入 PR body） | 无冲突 |
| 共享 `.goal-loop-ledger.md` | 所有者 | — | — | — | 零改动（本波只写 planning 目录 LEDGER） | 无冲突 |

结论：与已开放的 p2/p3 分支 simulate_merge 均判定 OK（migration 同文件/序号撞号/forked down/registry/algorithm/capability id/shared writer 各轴 clear）。
