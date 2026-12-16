# DEDUP MATRIX — GOAL-20261215-P2-SHARD-REDLIST-FINAL

## 与并行 prompt 的占用面隔离（`git diff --name-only origin/master` 全集核对）

| 占用面（任务书边界） | 本波 diff 是否触碰 | 核对 |
|---|---|---|
| P1：依赖文件（requirements*.txt / requirements.lock） | **否**（refresh 链两次重写 lock 均已还原） | `git status --porcelain -- requirements.lock` = 空 |
| P1：前端（frontend/**） | 否 | diff 无 frontend/ |
| P1：派生文件（账本/快照类） | 部分（见下「派生面」） | 按合并顺序 P1 之后重放，冲突以 P1 为准 |
| P1：Debt Ratchet / Mypy 棘轮基线（scripts/debt_ratchet_baseline.json 等） | **否** | diff 无该文件 |
| P1：`app/main.py`、`CHANGELOG.md`、`.goal-loop-ledger.md` | **否** | diff 无 |
| P3：python_exec 接口与前端 | 否 | diff 无 |
| P4：色带编辑器与审批会签（atlas_batch/**、workflow_runtime/** 审批段） | 否 | diff 无（debt 记录只引用其文件名，不改） |
| P5：Pi 文件（model_runtime/**、pi_*、tool_catalog.py） | **否**（唯一 pi 接触是 `tests/unit/test_pi_surface_metrics.py`——任务书明示例外：「对应的测试文件如需隔离修复，只改测试与夹具」） | diff 无产品 Pi 文件 |

## 本波 diff 全集（17 文件 + planning 六件套）

| 文件 | 性质 | 归属 WP |
|---|---|---|
| tests/unit/test_pi_surface_metrics.py | 测试（夹具 + 2 守卫） | WP2/WP5 |
| tests/test_pypdf_lock_compatibility.py | 测试（契约重钉） | WP4 |
| tests/test_dependency_runtime_compatibility.py | 测试（契约重钉） | WP4 |
| scripts/gen_frontend_behavior.py | 质量扫描器上限修复（既有缺陷） | WP1 派生链 |
| tests/unit/test_model_catalog_drift_check.py | 测试（REPO 笔误，潜伏 NameError） | ruff 存量 |
| tests/unit/chat/test_session_fork_tree_endpoint.py | 测试（F401） | ruff 存量 |
| tests/unit/test_data_fabric_pagination_contract.py | 测试（F401） | ruff 存量 |
| tests/unit/test_pi_continuation_restore.py | 测试（F401 ×2） | ruff 存量 |
| docs/quality/{QUALITY_MANIFEST.md,quality-manifest.json,quality-report.json,generated-artifacts.json} | 派生（本波测试改动指纹同步） | 派生面 |
| docs/integration/{RELEASE_READINESS.json,RELEASE_READINESS.md,frontend-behavior.json} | 派生（同上 + behavior 产物如实恢复） | 派生面 |
| docs/catalog/execution-catalog/{execution-catalog.manifest.json,summary.md} | 派生（账本刷新连带） | 派生面 |
| planning/GOAL-20261215-P2-SHARD-REDLIST-FINAL/*.md | 过程文档 | 全部 WP |

## 与 12-14 各 PR 的重复劳动排除

- 52 项中 39 项「已由 #2438/#2440 消除」：只做定向复跑归属，不重复修复。
- live_registry 上限进位：#2443 已做（254→256 披露进位 + 逐名比对证据）——本波只复跑确认，不重复进位。
- structural 基线 39459→39467：#2443 已做——本波不改基线。
- golden_surface：12-10/12-12/12-14 三波均为「披露不改」——本波按任务书升级为根治，修复形状
  沿用 12-12 D7 先例（受害文件失效夹具），未重复其任何改动。
- 依赖波升级本身：#2448–#2451/#2455 已做——本波只做测试面兼容复核与两闸重钉。
