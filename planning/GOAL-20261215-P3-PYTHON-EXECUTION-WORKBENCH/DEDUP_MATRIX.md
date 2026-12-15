# DEDUP_MATRIX — GOAL-20261215-P3

| 占用面 | 归属 | 本目标动作 |
|---|---|---|
| 依赖文件 / 前端全局检查 / 派生基线 | P1 | 不触碰；派生刷新只按本目标新端点必要面 |
| `app/main.py` 限流中间件段 | P1 | 只加 1 行 include_router + 对应 import（import 行属同一改动单元） |
| 六分片残余测试与 harness | P2 | 不触碰 |
| `atlas_batch/**`、`workflow_runtime/**` 审批段、`frontend/components/{atlas,workflow}/**` | P4 | 只读消费（workflow_compiler 参数模板化口径） |
| Pi 文件 | P5 | 不触碰 |
| `app/services/python_exec/_sandbox_entry.py`、`runner.py` | 本目标只读 | 不改沙箱语义 |
| `app/tools/python_tools.py` | 本目标只读 | 不改工具契约 |
| ADR 0345 | 本目标 | 独占；0346=P4、0347=P5 顺延不冲突 |
| 迁移 0121 | 本目标 | segments 新登记，无其他分支占用 |
| `migrations/.alloc.json` | 多线共享 | 只追加本分支段位 + reservation（append-only，无碰撞） |
| `frontend/package.json` / `pnpm-lock.yaml` / eslint.config.mjs / playwright.config.ts | 禁改 | diff 零命中 |
