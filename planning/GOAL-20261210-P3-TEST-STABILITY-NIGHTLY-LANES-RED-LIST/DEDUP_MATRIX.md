# DEDUP_MATRIX — GOAL-20261210-P3

并行波次占用面核对（任务书边界 + 开局三读实测）。

## 本波唯一所有权

| 面 | 文件 | 说明 |
|---|---|---|
| 分片 4 flaky 测试文件 | tests/ 下分片 4 清单内的负载型 flaky 文件（只改测试与夹具） | WP1/WP3 |
| 测试 harness | `scripts/backend_test_shards.py`、pytest 配置、共享 fixture、顺序独立性校验 | WP2 |
| 红灯清单 | `docs/quality/SHARD_RED_LIST.md` | WP7 |
| e2e 旅程 | `frontend/e2e/**` | WP4/WP5 |
| 车道配置 | `.github/workflows/quality-e2e.yml` | WP6（gate 已上游落地，本波验证+补全） |
| 车道文档 | `docs/quality/README.md`（旅程车道节） | WP8 |
| messages.ts（仅缺键） | `frontend/lib/i18n/messages.ts` 只补 j30/j7 缺键 | WP5 |
| chat 组件（最小修复） | `frontend/components/chat/**` 仅旅程所需最小修复 | WP5 |

## 他波占用（禁改面）

| 波次 | 面 | 本波动作 |
|---|---|---|
| P1 (12-09) | 派生文件、`requirements.lock`、鉴权修复、Mypy/Debt Ratchet 棘轮、`CHANGELOG.md`、`.goal-loop-ledger.md`、`production.yml` | 零触碰；lane 接线需求写 PR body |
| P2 (12-09) | 外部域与分片 1/5/6 所有权测试（`test_pi_extension_hardening`、`test_mapspec_store`、issue543、scale 内存口径）及产品面 | 零触碰；红灯清单引用其结果 |
| P4 (12-09) | `frontend/components/{atlas,workflow}/**`、messages.ts 新增命名空间行 | messages.ts 只补 j30/j7 缺键，rebase 后保留 |
| P5 (12-09) | Pi 产品文件（`pi_*`） | `pi_issue2210`/`pi_surface_metrics` 只改测试等待与隔离 |
| #2410（在途） | 本地制图意图/年鉴分级图（app 产品面 + j3 旅程） | 不相交；rebase 时留意 j3 文件 |

## 跨片纪律

- 不删/弱化断言；不以 retries 掩盖 flaky；不改分片数与 marker 口径。
- `tests/integration/test_georeferencing_api.py` 的 12-07 记录的 3 例 401 红已在 master 清偿（本波实测 4 passed），无需处置。
- 本波不新增 ADR。
- **已知例外 1（跨波同步请求）**：`app/tools/ogc_service_tools.py` 异常分支顺序修复（20 行内）。
  P2 波在 `app/tools/` 的登记/descriptor 修正面出现过，本文件不在其清单；按 P2-F2 先例
  在 PR body 单列点名 + 可 revert 单 hunk。理由：不修则该例（goal_e2e scenario3）typed
  reason_code 断言无法以不弱化方式转绿。
- **已知例外 2（分片 1 既有文件）**：`tests/test_pytest_module_name_uniqueness.py` 追加
  dependency_overrides 清理纪律守卫（新用例 2 条）。该文件非 P2 外部域所有权测试，
  追加不新增模块 → 分片 4 清单不变（488 模块）；请 P2 owner 知悉。
- 禁改面（零触碰，已验证 diff）：`app/services/chat/**`、`model_runtime/**`、`pi_*`、
  `workflow_runtime/**`、P1 派生文件/lock/棘轮/`CHANGELOG.md`/`.goal-loop-ledger.md`/
  `production.yml`、P2 外部域与分片 1/5/6 所有权测试、P4 atlas/workflow 与 messages.ts 新命名空间。

## rebase 增记（2026-12-12 晚，#2410–#2413 合入后）

- **新清单分片 4 位移**：490 模块（原 488）。本波 5 个修复文件移出分片 4、多组既有外域红移入
  ——逐案基线复现判归属（见 SHARD_RED_LIST §二 rebase 小节）。
- **已知例外 3（#2410 跨波维护）**：`frontend/lib/map-kit/renderer.test.ts` 的 `MapMock` 类型
  表达修正（52 个 TS2339，纯净 ec60e6d24 基线同红）。文件属 #2410（本地制图线）合并带入，
  PR body 点名、可 revert 单 hunk。
- **已知例外 4（D7 夹具）**：三个受害测试文件（ABI profile/registry parity/workflow_guards）
  加 manifest 缓存 hermetic 夹具，均在新分片 4 清单内（本波 lane）。
