# DECISIONS — P1 后端门禁确定性红灯清零

## D1 venv 复用与 PostGIS 缺位

- 系统 python3.14 违反 `requires-python <3.14`；`wt-20261204-p1` 的 3.12.15 venv 的 requirements-dev/lock 与基线逐字节一致 → `cp -a` 复制（已验证无 editable 安装残留、import ok），免去 6.2G 重装。
- 本机无 docker / postgres server。CI DB Migration Gate 的测试本体（`test_deploy_migration_wiring.py`）在 SQLite 上跑迁移链 drift check；`alembic upgrade head` 本地以 SQLite fresh DB 验证 + `sqlite_master` 内省代替 `psql \d`；真实 PostGIS 归 CI lane。偏差已在此记录，不属验收弱化（同一测试双环境跑）。

## D2 debt_ratchet「check 退出码 0」oracle 的边界裁决（WP5）

**事实链**：① 基线 JSON 最后重锚于 `ea76c74c2`（2026-10-23）；② d73b0d47d（12-05）CI 完整 run 47507562442 的 Code Quality Check 日志显示 **380 条违规、横跨全部类别**（frontend_explicit_any 23 文件、except_silent 96、god_modules 17、unannotated_defs 221、dict_str_any 1、assertless_tests 18）——非 assertless 类别是早于本目标的跨波陈债；③ goal「已核对事实」只转录了 assertless_tests 子集。
**裁决**：check 全绿 oracle 与文件所有权边界物理冲突（frontend_explicit_any 需改 `frontend/**` = P2 独占；except_silent/unannotated/god 需改 `app/tools/registry.py`、`app/services/chat/**` 等 = P4/P5 独占，越界即不合格）。本目标达标口径收敛为：**`x assertless_tests` 违规行归零 + 基线 JSON 零改动 + 其余类别较基线零恶化**；全类别清零交后续专项波次。PR body 显著披露。

## D3 assertless 清单以 fdb208fb4 实测为准（19 文件 > goal 的 11 文件）

goal 事实采集于 `f1ae2449`；其后 #2355/#2357/#2359/#2358/#2354 五合并又引入 8 个新 assertless 文件（strict_annotation_dispatch_probes +15、temporal_network_models +11 等）。按「确定性红灯清零」的目标方向，验收取 fdb208fb4 实测全集 19 文件（清单见 BASELINE/LEDGER），强于任务书清单。

## D4 WP1 全量挂模、零新增 EXCLUSIONS（据 subagent A 审计）

22 端点经源码级审计均**非**流式/二进制（无 StreamingResponse/FileResponse；custom Response 均为 application/json）。goal 预想的「publications shared data|features、/map 等流式」实际是裸 GeoJSON/信封 JSON 透传。按「非流式端点不得豁免」执行：全部挂 response_model；对直接 return Response 的端点，response_model 仅进 OpenAPI（FastAPI 跳过序列化），ETag/304 字节语义零风险。`_contract_util.py` EXCLUSIONS 预期零新增。

## D5 map_comparison ref 端点挂 `dict[str, object]`（同文件先例）

`get_candidate_preview`（map_comparison.py:56-59）已挂 `response_model=dict[str, object]`；ref 端点同族（GeoJSON bytes + ETag/304 定制 Response）照搬，不新造宽 schema，不进 EXCLUSIONS。
