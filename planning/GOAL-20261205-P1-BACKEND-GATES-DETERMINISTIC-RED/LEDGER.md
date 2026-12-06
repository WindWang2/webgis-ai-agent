# LEDGER — P1 后端门禁确定性红灯清零

worktree `../wt-20261205-p1` ｜ 基线 `fdb208fb4` ｜ 提交 `bc0cd95a0`

| 轮 | 动作 | 验证 | 结果 |
|---|---|---|---|
| 0 | worktree + venv 复制（wt-20261204-p1，requirements 逐字节一致）+ `.env`（CI 同款 4 键）+ 三读（open PR=0；d73b0d47d 完整 run 47507562442 日志取证） | `python --version` | 3.12.15 ✓ |
| 1 | 复现：debt_ratchet check 全类别红灯（assertless 19 文件 vs goal 供述 11——12-04 五合并新增 8 文件）；CI 日志定谳 Code Quality Check 在 master 全类别 380 条陈债（D2 裁决依据） | `check` exit 1 输出 | 复现 ✓ |
| 2 | 只读 subagent×2：22 端点形状审计（无一真流式/二进制）+ 四红灯根因审计 | — | 采纳 ✓ |
| 3 | WP4：`_lookup_export_principal` 下沉 `export_storage.export_owner_for_path`（解析/异常吞噬逐字保留），6 个 sign_path 调用点注入 principal；`test_export_sign_path_binds_principal_receipt` 重写为真实回查；boundary 测试 verify 侧对齐生产 map.py:922 显式 principal | 24 passed；回归网（static/raster_authoring/temporal_media/export_auth）9 failed 均为 master 既有（stash 对照），零新增 | ✓ |
| 4 | WP4：flag_registry 登记 `GIS_AVAILABILITY_RERANK` / `GIS_AVAILABILITY_DISPATCH_RECHECK`（stable/default_on=True，consult 实测） | test_hotpath_flag_registry 5 passed | ✓ |
| 5 | WP3：FK noop 契约登记 `skill_job_presets`/`chat_session_model_prefs`（g3001/g3701 已有迁移——goal「无迁移」供述被证据推翻）；启动水位 0103→0114（journey 根因 = 0111 列不在启动面 + create_all 见表跳过 → no such column）；cutover 断言同步 ×2 | fk_noop 6 passed；journey+cutover+workflow_session 12 passed | ✓ |
| 6 | WP3：迁移 drift 闸补方言原生目录索引名旁证（sqlite_master/pg_indexes）——SQLAlchemy 反射整体跳过表达式索引（SAWarning 实证），COALESCE 唯一索引 #2209 已由 0106 建好，非缺建 | deploy_migration+fk_noop 32 passed；`alembic upgrade head`/`downgrade -1`/`upgrade head` 可逆；heads 恰 1（0114） | ✓ |
| 7 | WP6：`SEED_ARTIFACT_TYPES` 登记 `event_table`（7fc734d76 范式；capability[region_events] 自 afc5b922c 悬空 8 天）+ execution catalog 重生成（diff +11/-6 为 12-04 合并的既有陈旧，stash 对照实证） | methodology 94 passed/3 skip；conformance 13 passed | ✓ |
| 8 | WP2：台账再生 10→9（`test_pi_native_surface` 幽灵行——231f7881a 摘标后未再生；「摘除」方向，subagent B 三证据） | `--check` exit 0；pytest 7 passed ×2 | ✓ |
| 9 | WP7-raster：fixture 注入 editor 角色（对齐 model_authoring/test_api.py F-SEC-01 范式；中间件 `_resolve_request_user` 尊重 dependency_overrides，鉴权语义零弱化）；pyarrow 依赖申报（requirements.txt `pyarrow>=14.0` + lock `pyarrow==26.0.1`，bounds 闸 0）——CI 日志实证 raster_sampling 全族 pyarrow 红灯自 G39 起潜伏 | 文件 7 passed；目录 74 passed | ✓ |
| 10 | WP7-runtime：掩蔽类用例调用者升 editor（持写 scope 才达 404 层，ADR-0139 分层），新增 viewer 403 INSUFFICIENT_SCOPE 契约用例 | 7 passed（6 原有 + 1 新增） | ✓ |
| 11 | WP5：19 文件逐个补真实断言（平台 17 委托→返回值断言；strict 注解 15 探针→判别字段保形往返；temporal 11+1→unwrapped[0] 类型断言；其余按行为语义）；顺带清偿 master 既有的 platform.surface-only 契约红（24 工具候选补账 + 测试侧镜像同步） | `check` 输出 assertless 行 **0**（master stash 对照 19→0，其余类别逐位不变）；基线 JSON diff 空 | ✓ |
| 12 | WP1：22 端点全量挂 response_model（print_layout ×2 / diagram ×3 新 schema / map_comparison dict 先例 / publications ×13（作者面 ApiResponse、读者面信封/GeoJSON docs-only）/ cube ×2 / model diff extra="forbid"）；EXCLUSIONS **零新增** | coverage 闸 4 passed | ✓ |
| 13 | WP1 快照链：gen_api_docs / generate_endpoint_scope_matrix / API_SNAPSHOT_UPDATE / API_CONTRACT_FIELDS_UPDATE | openapi diff 分解：+5 路径（P3 波次）+22 schema（13 波次 + 9 本目标）、0 删除、0 既有 schema 改动；field contract 验证态 1 passed | ✓ |
| 14 | WP8：CHANGELOG 0.1.7（6 条 = `git log --merges --first-parent d73b0d47d..fdb208fb4` 行数 6） | awk 节内计数 6 | ✓ |
| 15 | ruff（CI 钉版 0.16.8）：master 既有 F401（workflow_compare_routes，P3 波次遗留）一行清偿 | **All checks passed**（exit 0） | ✓ |
| 16 | 提交 bc0cd95a0（62 文件 +2767/-588）；边界自查 0 命中（frontend/.github/chat/tools/extensions/pi_doctor/baseline/atlas_jobs 全无） | git status 过滤 grep=0 | ✓ |
| 17 | 终验 A（第一遍）：api_contract 62 / 派生闸 29 / xfail --check 0 + pytest ×2 各 7 / 迁移 33 / 边界+flag 7 / methodology+conformance 107 / WP7 14 / assertless 0 / heads=1 / git diff --check 0 | 见上 | ✓ |
| 18 | 终验 B（第二遍）：api_contract 62 / 派生闸 29 / xfail --check 0 + 7 / 迁移 33 / 边界 7 / methodology 107 / WP7 14 / ruff All checks passed —— 与第一遍逐项一致 | 见 /tmp 日志 | ✓ |
| 19 | 独立对抗 review 回收：ACCEPT-AFTER-FIXES（P0×1/P1×2/P2×5）| REVIEW.md | ✓ |
| 20 | 清偿：P0-1 catalog HEAD 态重生成（drift 测试 3 passed）；P1-1 wire 披露 docstring；P1-2 forbid→allow + 快照三件套重刷；P2-1 旁证收窄（deploy_migration 26 passed）；P2-3/4/5 注记/换行/入库；P2-2 驳斥（grep 实证 4 端点走 _json_body 信封）| api_contract 62 / compat 28 / methodology+raster+runtime 124 / ruff 0 / diff --check 0 | ✓ |
| 21 | 收尾提交 + push + PR（不合并、不等 CI） | PR 链接见最终回复 | ✓ 完结 |

## 环境型 / 依赖型（不在本目标，交后续波次）

- 本机缺 `rsvg-convert`/`pdftoppm`/`ogr2ogr`：temporal_media/pdf/flow_publication_formats 局部失败（stash 对照 = master 既有）。
- Real Services Smoke 的 SSRF localhost 拦截、前端 Vitest/i18n、quality-e2e j9：master 既有。
- `check_generated_staleness` 9 个生成物陈旧（master 实测同列表；含 P4 独占 `strict-tool-manifest.json`，不动）。
- debt 非 assertless 类别（frontend_explicit_any/except_silent/god_modules/unannotated_defs/dict_str_any）：d73b0d47d CI 已红 380 条，基线自 10-23 未重锚，跨波所有权冲突（D2）——零恶化实证，待专项波次。
