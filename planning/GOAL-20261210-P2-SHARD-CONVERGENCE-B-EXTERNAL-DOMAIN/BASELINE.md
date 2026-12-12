# BASELINE — GOAL-20261210-P2-SHARD-CONVERGENCE-B-EXTERNAL-DOMAIN

- 任务书基线：origin/master `19c9039c5`（2026-12-10）。执行时 origin/master 已前移至 `6c8d87af5`（#2408/#2409 + ft_us 词表修复），按任务书协议「若 origin/master 已前移，先重新核对已核对事实」逐案复核：
  - #2408/#2409/6c8d87a 触碰面（cartography semantic_checks、renderer、local_yearbook、intent_semantic、terrain_contracts/terrain_measurements、quality-e2e、frontend e2e journey）与任务书 WP 域仅 WP7.1（terrain_profile 词表）交集 —— 本地复跑 `tests/unit/lib/test_terrain_measurements.py` 25 passed，任务书 WP7.1 枚举面已被 origin 清偿。
  - 分片成员（round-robin 按字母序轮转）随文件增减漂移：12-09 的「分片 5/6 所有权面」在当前清单中多数落分片 1（如 test_pi_extension_hardening、test_mapspec_store）。本波以「任务书枚举失败面全部清零 + 当前分片 1/5/6 两遍 0 失败」为准，不锚定旧分片归属。
- 本地环境：Python 3.12.15 venv（requirements-dev.txt @ requirements.lock）、GDAL 3.13.3、noto-cjk 已装、frontend pnpm install --frozen-lockfile 完成（jiti 探测面满足）。
- 开局复现（当前 tip，逐文件，pytest -q --no-cov）：
  - tests/unit/test_raster_runtime_v3.py — 8 failed（calc.tif #2132 参数短哈希命名 → 清理/断言路径未随动 + 仓库 data/ 直写）
  - tests/unit/test_fabric_arrow_lane.py — 6 failed（Section 44 本地读根 fail-closed，conftest 预占 DATA_FABRIC_LOCAL_FILE_ROOTS=""，夹具未钉根）
  - tests/unit/test_tier_guardrail_678.py — 3 failed（tier-1 43 > 40 棘轮）
  - tests/unit/spatial_events/test_invalidation_e2e.py — 3 failed
  - tests/unit/test_project_data_refresh_routes.py — 6 failed
  - tests/data/test_ingest_seam_v4.py — 5 failed
  - tests/test_issue543_tool_session_ownership.py — 6 failed
  - tests/unit/test_pi_extension_hardening.py — 1 failed（before_agent_start 前缀）
  - tests/unit/extensions_platform/test_worker_integration.py — 2 failed
  - tests/unit/test_env_hygiene.py — 1 failed（4 个 .env.example 键未钉扎）
  - tests/test_api_auth_required.py — 1 failed（mutating routes auth depends）
  - geocompute 组：后台复现中（见 LEDGER）
  - 已绿（无需改动）：ogc_tiles_discovery_v1、project_runtime_routes、project_data_refresh_merge/diff、export_geojson、mapspec_store（jiti 面 21 passed 无 skip）、lib/test_terrain_measurements（25 passed）、data_operations/test_scale 300k RSS（22s 过，12-09 基线红已被 origin 清偿）、env_template_parity、env_prod_template
