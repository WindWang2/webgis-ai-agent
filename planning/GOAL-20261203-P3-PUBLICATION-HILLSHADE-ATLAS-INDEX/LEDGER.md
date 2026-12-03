# LEDGER — GOAL-20261203-P3

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 1 | WP1 全链：render_diagnostics 两码+注册表；publication_hillshade.py（Horn 原生网格+灰度场重投影）；freeze_hillshade_bindings；mixed env 开关（调用时读）+绑定合并+哨兵（hillshade-unavailable→精确披露码）；mapspec_to_svg hillshade 三态分支+取消检查点+取消穿出 catch-all+退化视图 raster-dem bounds 兜底；publication_export 页级检查点；RASTER_ERROR_CODES +3 码；verification.py HILLSHADE_DISCLOSURE_CODES | 新增 10 测全绿；回归批 227 全绿（dead-code gate/mixed publication/mapspec_to_svg） | 通过 | WP2 索引页 |
| 2 | WP2 全链：AtlasPolicy.include_index + PageLayoutIR.index_members + INDEX_PAGE_ID 保留字 + plan_publication_pages 结构页插入（成员≥3，成员数守卫）；_render_index_svg（inset locator 网格）+ compile index 分支 + TOC 成员过滤；planner 绑定/指纹、page_compiler 页头豁免、qa 第 5 门 verify_index_page + 门3/4 结构页豁免、executor 接线、manifest/views/pages/operations/schema 帽与豁免（structural 字段） | 新增 8 测全绿；atlas/publication 回归批 103 全绿 | 通过 | WP3 文档 |
| 3 | 全量 tests/cartography 首跑 12 failed → 分流：4 IR golden（index_members 泄漏进 model_dump）+1 取消测试污染（glob 真实 exports）= 我方回归已修（exclude=True + monkeypatch 隔离，commit c505d3b52）；其余 7 条在干净 master worktree 复现 = 基线既有失败 | 全量复跑 4401 passed / 7 failed（全是基线）；验收子集两遍 320 绿；git diff --check=0；ruff=0；边界 diff 干净；旧表述 0 命中 | 通过 | 等 review C → PR |
| 4 | 自查加固：freeze_hillshade_bindings 补 resolve_scoped_raster_path（terrain-tiles 路由同款防御纵深）；会话级测试 DEM 落 owner_root（scoped root） | 子集复跑 320 绿；ruff 0 | 通过 | 等 review C → PR |
| 5 | review C 清偿：P0-1 no-cover 插入位+页码回填（+no-cover 回归测试）；P2-1 词表/2-2 投影测试/2-3 门健壮性/2-6 缓存键/3-1 kind/3-2 bool/3-8 勘误；ADR 补 2-5/3-6 披露 | 子集 325×2 两遍绿；回归批 381 绿；ruff 0 | 通过 | 最终全量确认 → PR |
| 6（结）| PR #2348 已创建（9 commits，rebase 于 ca20baee6，未合并/不等 CI）；最终全量确认 | 4406 passed / 7 failed（=master 基线同名单，零新增）；验收清单 10/10 条全过 | 通过 | — |
| 0 | worktree `../wt-p3`（基线 ca20baee6）+ 主 venv 增量（pypdf 7.2.0/fakeredis 2.41.0）+ WeasyPrint smoke 2273B | git diff bf00e4a10..master 相关文件 0 改动；PR 占用面清零 | 通过 | 等 A/B 审计 → WP1 |
