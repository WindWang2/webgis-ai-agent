# DEDUP_MATRIX — 需求 × 现有能力 × 已合 PR × 残余缺口 × 裁决

| 需求（任务书） | 现有能力（path:line） | 已交付 PR | 残余缺口 | 裁决 |
|---|---|---|---|---|
| Pi v1.7.0 pin / 配置诊断 / --agent-dir / OSC token 剥离 | gitlink fb0fe823 + pi_doctor vendor 域 | #2298 | 无（本次双源复验 stable 未变） | 不重复交付；WP1 只记录复核证据 |
| continuation checkpoint / 压缩事件 / 重启续作 | pi_turn_context / checkpoint | #2301 | 无 | 只读消费（revalidate 标记），不扩写 engine |
| Provider health/attempt/预算 | model_runtime/health.py、turn attempts | #2290 | 无 | 只增关联证据，不改权威 |
| 有界决策 / schema 卫生 | decision、pi_tool_spec v1 | #2283 | 无 | 消费既有规范 |
| registry 代漂移 → turn 边界回收 | agent_pi_bridge.py:2486-2603 | #2276/#2280 系 | 技能动态注册**不触发** generation 重算（G1） | **本任务交付**：anchored refresh + 诚实两层报告对账 |
| config 代漂移 → 换代 | agent_pi_bridge.py:2573-2603 + config.py:131 | #2061/ADR-0288 | 无行为缺口；补多 worker 证据 | 测试补强（WP3） |
| dump v4（exposure/namespace/annotations） | pi_native_surface.py:506-582 | ADR-0288 | manifest 投影对 schema/side-effect/permission 变化不敏感（G2） | **本任务交付**：descriptor_fingerprint 入投影，MANIFEST_VERSION 4→5 |
| echo/stale gate + discovery grant | pi_bridge_surface_gate.py:201 | ADR-0224/0288 | 无 | WP3/WP4 只加负例证据 |
| 技能锁/quarantine/AST 校验 | skills.py:570-589 | #1337 等 | 无 | 消费 |
| 结构化技能库 + skill jobs | gis_harness/skills、skill_job_tools | #2277 系 | 两条真实旅程 + 版本切换证据（任务书 WP4 要求） | **本任务交付**：旅程级证据测试 |
| 模型包 publish/resolve | workflow_runtime/registry.py:74、model_authoring service | #2277 | **deprecate 无服务入口**（词表就绪） | **本任务交付**：最小 deprecate 方法 + 工具 + 弃用语义证据 |
| 扩展生命周期/吊销/认证 | extensions_platform host | ADR-0243 系 | 激活→generation 位移证据链（投影钩子已重算 manifest，无观测记录） | **本任务交付**：epoch transition 记录 + 生命周期证据测试 |
| 运行时端点/doctor/digest/runtime_mode | session_model_views.py:289、pi_doctor、metrics.py | 多线 | **能力代际状态无投影**（desired/spawned/stale/pending 用户与运维面） | **本任务交付**：runtime 端点 bounded 块 + digest epoch 段 + 最小前端 |
| surface 指标/recycle 计数 | pi_surface_metrics.py | ADR-0253 | 无 generation 变更历史/变更证据 ring | **本任务交付**：有界 transition ring（≤32） |
| runbook | docs/agent-runtime/pi-upgrade-runbook.md、tool-surface.md | #2298 系 | 新/升级/撤销工具生效步骤 + 未知代际应对 + 阈值 | **本任务交付**：runbook 增补 |
| 多 worker 一致性证据 | PiBridgePool（默认 1 worker） | V5-B | A/B/C 并发场景真实证据 | **本任务交付**：pool=2 集成测试 + 真实 rpc journey |
| 性能预算 | benchmarks/test_pi_perf.py | 既有 | 1k descriptors 下 generation 计算/传播延迟实测 | **本任务交付**：benchmark + 阈值 |

## 不做（排重裁决）

- 不升级 gitlink（stable=v1.7.0=当前 pin；上游 main 351 commits 未发布且为桌面壳向）。
- 不新建第二个 recycle 服务 / manifest 缓存 / 工具目录 / registry（全部消费既有）。
- 不动 generated-files（02 线）、属性表/字段（03）、print-layout（04）、批量父层（05）。
- 不重写 ToolRegistry/ToolDispatch/durable jobs/ref。
- 不把 `.agents/skills/`（开发流程文档）接入运行时技能面（现状即正确隔离）。
