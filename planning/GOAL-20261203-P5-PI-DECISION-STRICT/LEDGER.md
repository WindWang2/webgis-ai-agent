# LEDGER — GOAL-20261203-P5-PI-DECISION-STRICT

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 0 | worktree `../wt-p5`（基于 origin/master `ca20baee6`——任务书快照 bf00e4a10 已前移，merge-base 相同；vendor submodule v1.7.0 init + `build-vendor-pi.sh` 串行一次 BUILD_EXIT=0） | pi_doctor 六域 PASS（668 tools / native 7 / deferred 661）；BASELINE.md 落盘 | 通过 | 三读 + 审计 |
| 1 | 三读：master 日志 / open PR（#2347/#2348，与目标零交集；#2344/#2343/#2345 已合入）/ 关键文件（pi_decision.py 协议、wiring、native_surface 测试、矩阵 C20、pi_doctor、上游 constrained-sampling.ts） | 谓词事实实测：单节点 type 数组合法（isObjectSchema 只匹配字面量）；query_local_poi 仅剩 other 桶 7 节点 | 通过 | 启动审计 A/B |
| 2 | 审计 A（长尾分桶）+ B（classify 传输方案）并行；期间实测 WithJsonSchema 等价投影（bbox 语义抽查全等价） | 审计 A：668 工具 369 净/299 违规（bare=188）；候选 5 族 88 违规。审计 B：无 response_format；SPATIAL 角色；call_llm egress 全覆盖 | 通过 | WP1 实现 |
| 3 | WP1：新增 `pi_decision_assist_transport.py`（HostDecisionTransport + build_host_transport 工厂 + kill-switch）；wiring 装配处接工厂 + additive 披露（decision_assist_unavailable / gate 双记） | `pytest tests/unit/chat/... + test_pi_decision_wiring + test_pi_decision` → **69 passed**（既有精确 dict 断言零改动通过） | 通过 | WP1 完成 → WP2 |
| 4 | WP2：`QueryLocalPoiArgs` bbox/subtype WithJsonSchema 等价投影（description 幸存、运行时等价抽查 8/8）；前门 xfail 摘除 → 「bare/keyword 恒空 + 全净工具 other 恒空 + typed_non_strict 精确白名单」重构 | `test_pi_native_surface + test_pi_schema_poi_typed` → **30 passed, 0 xfail**（纯宿主侧判定，不依赖扩展开关） | 通过 | 五族注解 |
| 5 | 新增 `strict_schema_types.py`（8 个投影别名）+ `test_strict_projection_types.py` 等价锁定（初版 minItems 投影被抓不等价 → 移除——空数组空认可语义） | 12 passed（6 别名 × 等价+strict-clean 自证） | 通过 | 五族替换 |
| 6 | 五族注解：spatial_stats 34 / advanced_spatial 30 / network_tools 8 / point_pattern 8 / chinese_maps 9（含 List 导入修复、多行签名补替换、未用导入清理） | 全量扫描：**457/668 clean（68.4%）**，五族 0 违规；族相关套件 104+83 passed | 通过 | pi_doctor 指标 |
| 7 | 谓词上移 `pi_strict_hygiene.py`（共享防漂移，测试薄再导出；中途删行事故当场修复）+ pi_doctor surface 域 `strict_ratio` + `constrained_sampling_enabled`（文件级探针） | pi_doctor 六域 PASS：`strict_ratio=457/668 (68.4%); constrained_sampling_enabled=false`；契约 22 passed；ruff 0 | 通过 | WP3 文档 |
| 8 | WP3：矩阵 C20 段（:46 行 + §6 C22 传输状态修正 + §6 schema 卫生收尾）、ADR-0318（Status: 已实现）、PI_RUNTIME_CONTRACT §15、DECISIONS.md（逐桶 fallout）、DEDUP_MATRIX.md | diff 范围自查：无越界文件 | 通过 | 独立 review |
| 9 | 独立对抗 review（subagent 3 只读） | 待回 | 进行中 | 处理 P0/P1 → PR |
