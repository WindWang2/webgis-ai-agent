# LEDGER — GOAL-20261207-P1-CI-GATES-DEBT-DERIVED-FILES

- 第1轮 | 开局：worktree wt-20261207-p1 @ 4a73b6787（master 无前移）；三读完成（open PR=0；CI run 47839297392/47839297511 确认 contract+pipeline 红）；subagent A（债务逐项方案）/ B（hotspot 语义审计）放出 | planning 骨架 + BASELINE 落盘 | 通过 | —
- 第2轮 | WP7：nightly-matrix 接线 PI_REAL_PROVIDER_JOURNEY（setup-node 钉版 + vendor 构建前置 + asgi-lifespan extras + not_run 摘要双检测）；YAML safe_load 通过 | production.yml | 通过 | —
- 第3轮 | WP6：GIS_MANIFEST_STRICT 移除（runtime_manifest fatal 无条件 RuntimeError、main.py 注释、docs ×4 含 ADR-0079/ABI design/compat matrix/architecture；rg 0 命中）；capability_binding_conformance + xfail_ledger 20 passed | app/lib/gis/runtime_manifest.py、app/main.py、docs×4 | 通过 | —
- 第4轮 | WP4：uv==0.13.1 从零重编译 requirements.lock（freshness 等价命令 exit 0，filelock 4.2.8→4.3.3 纯解析器输出）；pip-audit 全锁 0 CVE；test_dependency_consistency 5 passed | requirements.lock | 通过 | 逐行核对 77 版本前移 + pytz/six 移除 + kernels/tomlkit 新增，全部为 #2374-#2377 扩窗的解析结果
- 第5轮 | WP8：CHANGELOG [0.1.9] 落盘（14 条合并 = git log --merges --first-parent c8b93d7b4..origin/master 实测数；分组沿用 0.1.8 格式） | CHANGELOG.md | 通过 | —
- 第6轮 | WP5：fallback_v3 加参 declared_degraded_disclosure + compiler 四条触发门；护栏 66 passed；三语料切片 3 passed；性能门等价命令 131 passed（PERF_GATE_EXIT=0） | workflow_compiler.py、fallback_v3.py | 通过 | 720 行参考场景仿真恰好翻转目标 1 行（subagent B）
- 第7轮 | WP3a：Tier-A 路由注解 290 处（排除 workflow_*×3 与 data_fabric）+ P4/P5 精注解 21 处；app.main 导入 OK | app/api/routes ×31+4、usage_ledger 等 | 通过 | measure: unannotated 2201→1919→1898
- 第8轮 | WP3b：dict[str, Any]→object 52 文件 1257 处（排除 schemas/pydantic/APIRouter/禁区树）；孤儿 Any import 清理；ruff 全绿 | app/services+app/lib ×52 | 通过 | dict 10820→9564（净减 1256 ≥1077）
- 第9轮 | WP3c：except_silent 82 处补 debug 日志（16 文件；executor.py:337 为 return-None 体本就不计数，跳过正确）；task_tracker 补模块 logger | app ×16 | 通过 | except 443→361
- 第10轮 | WP3d：assertless 10 处补真实断言（8 文件；返回契约逐一核实） | tests/unit ×8 | 通过 | assertless 68→58
- 第11轮 | 回归批 A-F：workflow+usage 79 / 断言面 235 / geo+session 113 / 路由+executor 121 / collab+mapspec+network 192 / engine 相邻 346 全绿；9 失败 + 1 失败经 stash A/B 证明为干净 master 同错（SHARD_RED_LIST §二.A 本地环境面） | — | 通过 | 失败归属：本地环境面（P2 波已披露清单）
- 第12轮 | D5：session_redis_shared 冷调用 NameError（12-06 P1 拆分遗漏初始化行）1 行修复；stash A/B 证 master 同错；issue_1626 文件 5 passed | session_redis_shared.py | 通过 | 唯一越灾修复，文件不在任何占用面
- 第13轮 | WP3f：baseline 重生成（361/1898/7.4/9564/58 + frontend 383 与 god 19/55630 KEEP）→ check 退出码 0；五类 ×0.9 验算全 OK；非豁免 per-file 回归 0 | debt_ratchet_baseline.json | 通过 | geoparquet 5→6 唯一豁免条目
- 第14轮 | WP1/WP2：API_SNAPSHOT_UPDATE 快照 +178/−0 纯加性（atlas 两端点）；字段契约 refresh 后 1 passed；scope 矩阵 +2 行；api-docs 由 gen_api_docs.py 重生成（926→928 = openapi operations 实测）；drift 3 passed；四联验收 29 passed | snapshots/openapi.json、endpoint-scope-matrix.csv、api-docs.md | 通过 | —
- 第15轮 | 终验：全仓 ruff exit 0；验收子集连续两遍 54 passed ×2；api_contract 目录 62 passed；`git diff --check` 干净；所有权审计 0 触碰 P2/P3 硬边界；性能门第二遍 131 passed（PERF_PASS2_EXIT=0） | — | 通过 | 两遍 Oracle 一致
- 第16轮 | 独立对抗 review（只读 subagent，95 工具调用）：**ACCEPT-AFTER-FIXES**，P0×0/P1×0/P2×3/P3×8 | 清偿：P2-1 保留 L580 收窄（任务书明文指定）+ 注释成文 + PR body 拆分口径（test_p4_schedules 18 passed）；P2-2 planning 工件全量入库；P2-3 越面修复上移显式豁免；P3-8 asgi-lifespan==2.1.0 钉版（YAML 复验 OK）；P3-1 快照口径措辞补记 | REVIEW.md、DECISIONS D3、PR_BODY | 通过 | P3-2/3-7 风格性保留（理由见 REVIEW）
