# LEDGER — GOAL-20261206-P2-BACKEND-TEST-SUITE-CONVERGENCE

基线：origin/master c8b93d7b4（2026-12-06）｜worktree：/home/kevin/projects/webgis/wt-20261206-p2｜分支：zcode/p2-backend-test-suite-convergence-20261206-c8b93d7b

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 1 | worktree + uv venv(3.12) + requirements-dev 安装；开局三读（master=c8b93d7b4 未前移，open PR=0，分片命令=scripts/backend_test_shards.py + pytest -n auto loadfile -m "not perf and not cartography and not real_services"）；派出 subagent A(WP1 分诊)/B(WP2+WP3 分诊) | 安装进行中 | 进行中 | 分诊结论回收后逐域修复 |
| 2 | WP4：geocompute 复用×2（caller 身份）+ 边界违规修复（apply_page_overrides 下沉 app/contracts/print_layout_pages.py，lib 不再引 services）+ corpus 语料域（KNN 族几何门放宽、reroute 收窄、冻结表显式重审计 od/rs-cube） | 单测：reuse 2 passed；边界 gate exit 0 + test_import_boundaries/test_contract_kernel/g34 114 passed；corpus 三片：data_/basemap_ 绿，science_ 仅剩 hotspot-line 1 例（审定级残余，DECISIONS#2）；perf 全量集 5 红→余 planner memo（顺序耦合待复验）+ ring stub（WP3） | 部分通过 | planner memo 全量复验；ring stub（等 subagent B）；WP1/WP2 |
| 3 | WP1+WP2+WP3 全域实施：产品侧（描述符簇 raster_object/planned/approximate/文献2/unit词表/uncertainty/conformance路径、geoparquet footer 包装、scenario state_hint、tool_catalog 域词表+finalize_display 豁免、redact_url query 值脱敏、data_import PreviewResponse 改名+快照再生）；测试侧（指纹28重钉、GeojsonUrlAdapter、composition admin 域、layer_ids 125、探针消息、2.3、memory override、review stub、mapspec skipif、auth 词表+allowlist+pin 收口、sanitize 子树契约、streaming/settlement mock 两相协议、patch 名修正、ring stub **kwargs、g31×2 seed editor+asyncio.run、executor v4 owner_scope、planner memo 缓存归位） | 逐文件验收进行中 | 大面积转绿 | 六分片两遍 |
| 4 | ruff(0.17.6 全绿) + 边界 gate OK + git diff --check OK；越界自检仅 tests/quality/snapshots/openapi.json（派生工件、标准命令再生、delta=消歧还原+既有陈旧补齐，DEDUP 已记录与 P1 的再生气口）；app/services/chat 零触碰（WP3 全部测试侧） | 六分片 pass1 后台运行 | 运行中 | pass2 + SHARD_RED_LIST + review + PR |
| 5 | 事故+恢复：stash 对照时工作区已干净（改动已提交）→ stash push 空操作、pop 弹出 11 月外来 stash → 全树 UU；`git reset --hard 92015aa23` + `git clean -fd .claude/` 完整恢复（sanity 32 passed）。教训：不再使用 stash 对照（外来 stash 污染），改用临时 detached worktree。分片 pass1 首跑（-n auto=16 worker）45 红经 stash 实证为干净基线同样红 → 判定本地并行度伪红（CI=2 核 runner，-n auto 实效 2），改用 -n 2 重验分片 1 | shard1 -n2 运行中 | 进行中 | 确认后全六分片 -n 2 |
