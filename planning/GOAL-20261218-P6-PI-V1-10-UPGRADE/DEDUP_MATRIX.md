# DEDUP MATRIX

与其他并行波的文件所有权隔离（本波 = P6）。

| 面 | 所有者 | 本波动作 |
|---|---|---|
| `index.mjs` | 禁改（扩展侧适配另行成 PR） | 只读引用；WP4 实验用测试 fixture，不触生产扩展 |
| 工作流文件 / 派生基线 / `CHANGELOG.md` / 共享 `.goal-loop-ledger.md` | P1 | 不改；PR body 附 CHANGELOG 条目草稿 |
| P2 红灯清单用例 | P2 | 不改（Pi 文件仅错误会话 abort 标记相关路径可改——本波无此需求） |
| #2469/#2470/#2471 文件 | P3（已合入 master） | 不改 |
| `frontend/e2e/**` | P4 | 不改 |
| 数据访问契约 / PMTiles 元数据 | P5 | 不改 |
| `vendor/pi` gitlink、`.gitmodules`、`scripts/build-vendor-pi.sh`、`scripts/pi_*`、strict-tool-manifest.json、`tests/integration/test_pi_*`、`tests/unit/test_pi_*`、`tests/unit/test_strict_*`、`app/services/chat/model_runtime/**`、`pi_rpc_client.py`、`pi_compat.py`、`pi_decision_*`、`docs/PI_*` | **本波唯一所有者** | 升级 + 适配 + WP5/WP6 |
| open PR 冲突 | master 无 open PR（#2469-2471 已合入） | 无重叠风险 |

本波新增/预期触碰文件清单：

- `vendor/pi` gitlink（唯一提交承载）
- `app/services/chat/pi_compat.py`（能力版本表按消费裁决；`PI_MIN_VENDOR_TAG` 不动）
- `tests/unit/test_pi_vendor_capability_snapshot.py`（:387 checkout 钉版 v1.8.0 → v1.10.0）
- `app/extensions/webgis-tools/strict-tool-manifest.json`（仅当谓词面变化；预期零变化，重生成对账）
- `scripts/pi_tool_description_budget.py` + 参数护栏实现点（WP6①②）
- fork-merge 产物血缘重建点（WP6③）+ 决策日志索引实现点（WP6④）
- `app/services/chat/pi_decision.py` / `pi_decision_assist_transport.py`（WP5 缺省值，若达标）
- `docs/PI_UPSTREAM_SENTINEL.md`（§13 新节）、`docs/PI_UPSTREAM_COMPAT_MATRIX.md`（§4.15 + §5 pin 表）、`docs/PI_RUNTIME_CONTRACT.md`（§15）、`docs/adr/ADR-0353`（查实际 ADR 目录命名）
- planning/GOAL-20261218-P6-PI-V1-10-UPGRADE/*
