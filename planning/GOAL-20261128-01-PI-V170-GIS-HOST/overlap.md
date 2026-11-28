# Overlap / Ownership 排重账本

## 结论：无在途重复线。本线独占 vendor/pi 与 Pi host/adapter/build/compat。

| 相关 PR/线 | 状态 | 与本线边界 |
|---|---|---|
| #2276（zcode/goal-pi-native-gis-host-20261125） | merged 2026-11-26 | 原生 Host v1.6.1 基建（gitlink/构建/doctor/能力快照）——本线只做升级与新消费，不重做 |
| #2280（feat/pi-next-gis-host-20261124） | merged 2026-11-26 | 上代 host 深度融合——已被 #2276 线替代收口 |
| #2283（pi-native-decision-governance） | merged 2026-11-27 | 决策治理/schema 卫生/blockedKind 裁定——本线不重做，只保证 v1.7.0 下行为不变 |
| #2290（pi-adaptive-execution） | merged 2026-11-28 | provider 健康/attempt 链/预算投影——本线 WP3 复用其 sink，不建第二套路由 |
| #2288/#2281（codex 集成 PR） | merged | 集成仲裁已进 master；本线基于集成后 master |
| zcode/full-code-review-fixes | pushed（未合并） | root checkout 所在分支；其 vendor/pi 为 symlink 形态是审查线内实验；不碰，若它先合并造成冲突按 Phase 5 流程处理 |

## 独占面（本线可改）

- `vendor/pi` gitlink、`scripts/build-vendor-pi.sh`、`scripts/pi_doctor.py`、`docs/PI_UPSTREAM_COMPAT_MATRIX.md`、`docs/PI_RUNTIME_CONTRACT.md`、`docs/agent-runtime/pi-upgrade-runbook.md`、`app/services/chat/pi_compat.py`、`app/services/chat/pi_rpc_client.py`、`pi_event_mapper.py`、`pi_native_surface.py`、`app/agent_pi_bridge.py`、`app/extensions/webgis-tools/index.mjs`、Pi 相关 tests/integration。

## 禁改面（他线所有）

- GIS 科学算法库、制图验收、历史视图业务、GeoCompute 分区执行、MapSpec CAS 语义、迁移 allocator（若需新迁移走既有 allocator 编号）。
- 共享注册器/路由：只做最小 Host 接线；冲突时保他线代码语义。
