# PLAN — GOAL-20261207-P1

| WP | 内容 | 状态 |
|----|------|------|
| WP1 | OpenAPI 快照刷新（+178/−0 纯加性，BREAKING=0）+ 字段契约 + scope 矩阵（+2） | ✅（四联 29 passed ×2） |
| WP2 | docs/api-docs.md 由 gen_api_docs.py 真重生成（926→928 = openapi operations） | ✅（drift 3 passed） |
| WP3 | 五类再收敛 361/1898/7.4/9564/58 全部 ≤ ×0.9；+17 逐项清零；基线下调 check=0；非豁免 per-file 回归 0 | ✅（回归批 A–F 全绿） |
| WP4 | lock 重编译（uv==0.13.1 CI 同版）freshness exit 0；filelock 4.3.3；pip-audit 0 CVE；consistency 5 passed | ✅ |
| WP5 | hotspot 四条触发门 + fallback_v3 加参；720 行仿真恰翻 1 行；性能门 131 passed ×2 | ✅ |
| WP6 | GIS_MANIFEST_STRICT 全仓 0 命中；fatal 无条件 RuntimeError；capability+xfail 20 passed | ✅ |
| WP7 | nightly 接线 + not_run 摘要；YAML 可解析 | ✅ |
| WP8 | CHANGELOG [0.1.9]（14 条 = 实测合并数） | ✅ |
| WP9 | 共享台账补账 19 行（PR 创建后第二提交追加，含本 PR 号） | ⏳（终步） |

## 顺序（已执行）

1. 代码/配置面：WP6 → WP7 → WP5（subagent B 审计支撑）→ WP3a-d（subagent A 方案支撑）→ 回归批。
2. WP3f 基线下调 + check。
3. 派生文件最后：WP1 → WP2（反映最终 schema）。
4. WP4/WP8 随手收口；终验 + review + PR + WP9 第二提交。

## 纪律遵守

派生文件只用生成器刷新；基线只减不增（geoparquet 5→6 为任务书明文豁免并披露）；无门禁断言删弱（debt_ratchet.py 本体零改动）；不等线上 CI；并行度 ≤2；关键验证两遍。
