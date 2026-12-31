# REVIEW — GOAL-20261230-A QA-25 特性闭合与生成文件交付全链

- **Reviewer**：独立只读子代理（Explore，63 次工具调用，`git diff/show/log` + Read + grep，未跑测试、未读 CI），独立于实现者
- **对象**：`zcode/a-20261230-b2494b95b` @ `9522218af` vs `origin/master` @ `b2494b95b`（61 文件 +3754/-42，19 新文件）
- **结论**：**ACCEPT-AFTER-FIXES** → 清偿后 **ACCEPT**
- **计数**：P0 ×0 / P1 ×8 / P2 ×14（P1 8/8 清偿；P2 10/14 清偿，4 项如实归属）

## P0

未发现。无正确性破坏、无安全泄漏、无红线触碰。

## P1（8/8 清偿）

| # | 标题 | 证据 | 清偿 | 验证 |
|---|---|---|---|---|
| P1-1a | `frame-viewport.test.tsx:175` 排中律恒真 `every(f => f.errorCode !== null \|\| f.errorCode === null)` | 新增行 | 删；改 `resolvedSpecRevision toBe(-1)` + `getLayer('layer-bad')` 被查询 | frame-viewport 11 passed |
| P1-1b | `test_generated_files_tools.py:200` `"不" in desc` 恒真；`TestCheckDownloadEligibilityTool` **从未 dispatch** | 新增行 | 新增模块级 `test_check_download_eligibility_dispatch_is_refs_only`：真实 `registry.dispatch` + patch `resolve_file_detail`/`get_thread_async_engine`，断言**精确键集** + 零凭据面（download_url/sig/服务器路径/sha256） | tools 6 passed |
| P1-1c | `test_analysis_rerun_route.py:324` `\|\| True` 恒真 | 新增行 | 改 `radius_m in message` + `半径 not in message` | rerun 15 passed |
| P1-2 | B5 门控 `map.getStyle().layers` 在 per-reconcile 热路径——#462 不变式明禁（深克隆整份样式） | `frame-viewport.tsx:195-197`；`hotpath-getstyle.test.ts:9-16` | 改逐层 `map.getLayer(id)`（O(k) 零克隆，与 runtime-evidence 口径同源）；删 P2 回退死代码；新增源码级不变式测试 `#462：FrameViewport 源码内零 getStyle()`（**突变验证**：注入 `getStyle(` → 1 failed；恢复 → 11 passed） | frame-viewport 11 passed |
| P1-3 | C2 账本注释虚假（"观察层经 getLayerAddFailures() 读取"——runtime-evidence 从未调用）；对 MapLibre 静默拒绝路径永不记录 | `runtime.ts:214`、`runtime.ts:1164`、maplibre `style.ts:1194-1195` | 注释改为真实口径边界（账本只收**抛错**路径；静默拒绝由 `map.getLayer` 实测捕获）；runtime-evidence 新增 `not_in_style` 原因档（样式已载、源在、无 reconcile 错误、层不在地图）——零 `unknown` 兜底 | runtime-evidence 13 passed |
| P1-4 | `frame-grid.test.tsx:281` `toBeGreaterThanOrEqual(4)` 不能区分 r27/r4 漂移；`if (btn)` 可跳过全部 mutation 断言；FETCH_LOG 调试残留 | 新增行 | 改精确 `toBe(liveGen)`（store emit 计数——精确断言暴露了 generation 是跨测试累加而非 r4）+ `expect(btn).toBeNull()`（活帧无激活按钮，真实 UI 事实）+ `mutations.length toBe(0)` 无条件；删 FETCH_LOG | frame-grid 10 passed |
| P1-5 | `test_group_expansion_dedup_and_skip_invariants` 名实不符（只 pin 常量/id 形态） | `qa25_closure.py:179-199` | 改名 `test_group_id_shape_and_batch_caps`，docstring 指向真实行为测试（producers/tools） | closure 14 passed |
| P1-6 | j105 `toHaveCount(0)` 于 `img[src*=".svg"]…`——面板对**任何**格式都无内联面，对 svg 零区分力 | `j105:65` | 改鉴权 fetch 取字节（`authorization` 头存在）+ 零主框架导航 + URL 不变 | j105 passed |

## P2（10/14 清偿）

| # | 标题 | 清偿 |
|---|---|---|
| P2-1 | B5 回退分支生产死代码（`styleLayerIds.size > 0`） | 删（随 P1-2） |
| P2-2 | frame-grid 条件断言 + 调试残留 | 清（随 P1-4） |
| P2-3 | j97 `opts.taskId` 类型缺字段 | 补 `taskId?: string` |
| P2-4 | j99 注释"addLayer 抛错"失实；registry j99 标题"悬停弹窗链路健康"失实 | 改"静默 return 不入样式"；标题改真实旅程面；describe 名去 popup |
| P2-5 | j103 "字节兼容对照"措辞过度（mock 档两端点同出 world） | 改为可证事实："旧端点仍被调用且含条目；后端字节等价由 closure 测试锁定" |
| P2-6 | `split_optional_analysis` `already` 不随 admitted 增长（optional 内重复项会重复注入） | `admitted.append` 后 `already.add(extra)` |
| P2-7 | panel retry 闭包陈旧；在途下载点 retry 通知被清而未重试 | thunk 点击时按 id 从目录重取；`disabled={downloading \|\| batchBusy}`；typecheck 顺带抓出 member 路径第二站点未同步——一并修 |
| P2-8 | 迁移 0133 缺 §4 共存守卫 | 补 `_table_exists` 守卫（对齐 0123/0132 仓约定：表+索引同守卫，ORM `Index` 声明让 create_all 同建）；往返 + 预建表路径实跑通过 |
| P2-9 | `ProductExpressionAudit` 未入 `__all__` | 补 |
| P2-10 | 4 连续空行 | → 2 |

### P2 未清偿（4 项，如实归属）

| # | 标题 | 理由 / 归属 |
|---|---|---|
| P2-11 | `analytical_density` 不在 `DENSITY_OPT_IN_CAPABILITIES`（`recipes.py:1095` optional_analysis 含它） | 是否纳入 opt-in 门是产品语义判断（它是否属"密度主表达"）；本 PR 门集合按 #2570 产品决策 2 的 `kde_density/hotspot` 两能力定义。**归属：产品确认后另 PR**。影响面：含 `analytical_density` 的 recipe 在展示型 query 下仍会计划该分析 |
| P2-12 | `_temporal_total_job_count` O(N) 无界（每次 catalog glob + read_json 全部 state.json） | 与 `store.list_jobs` 同布局同口径（D3 显式截断的正确性依赖精确计数）；加帽会让 truncated 判定重新失真。**归属：temporal store 线所有者**（store 自身不改是本 PR 边界） |
| P2-13 | `hover-tooltip-overlay.test.tsx:129-135` 负断言与初始态不可区分 | 固有弱负断言；L85-109 命中测试是精确的。**归属：后续补 mouseout 后再 mousemove 的转换断言**（需要 fake map 事件序列） |
| P2-14 | 提交信息过度声明（"logging_config 整段剥 query"——文件未改；"二进制地理格式仅下载"——preview.py 未改仅 pin） | **清偿方式**：PR 正文如实表述——`TransportQueryFilter` 为 master 既有设施，本 PR 加 2 个 pin 测试；F3 仅 pin 既有行为；提交信息在 PR 正文纠正（不重写历史） |

## 越界发现（本 PR 不修，归属他线）

1. **`CategoricalLegend` 缺 `categories` 崩图**：后端 `legend_spec` 为无类型 `Dict`，categorical 图例缺 `categories` 可上线；`categorical-legend.tsx` 直接 `categories.map` → 整图落入地图错误边界。`components/map/legends/` 非本 PR 所有权。j97 夹具按 schema 全形修正。
2. **flat-id spec 层 `interactiveIds` 空**：仅经 mapspec 挂载的 flat-id 层（无 `__` 子层）入 HUD 后 `interactiveIds` 仍 `[]`——`queryRenderedFeatures` 命中但悬停无弹窗。`map-panel.tsx`/`interactive-ids.ts` 非本 PR 所有权。仓库无既有旅程在浏览器级驱动过 HoverTooltipOverlay。

## 核实无问题项（覆盖面证明）

4 红线零改动（requirements.*/package.json/pnpm-lock/workflows/ci-local.sh/CHANGELOG.md）· 61 文件全在所有权清单内 · 禁用词 0 · 六旅程零 `waitForTimeout` · 6 旅程全部 registry 登记 · `split_optional_analysis` 三情形（空 query/密度 query/已在 present）与原逻辑等价、memo 键含 query 正确分键 · `check_download_eligibility` 返回键 refs-only · `logging_config.py` 未改（`TransportQueryFilter` L74-89 master 既有，只剥 uvicorn.access/WebSocket query，恒 return True）· panel retry 闭包对重铸无害（铸票只用 file.id）· 迁移 0133 并行三叉（0132/0133/0134 → 0131）为合法并行形态（号各异非撞号，§6.1 不适用；本分支单头；收敛义务在后合入者按 §6.2 merge revision）· pytest 断言精确（cluster_user_wins 含密度正例锚点、design_overlay 幂等 + typed、converter 含用户工具正例对照）· e2e 断言精确（j104 `mintAttempts toBe(2)`、j98 字符串全等 + `not_observed` 全等、j99 `missing_layers=ly-bad`、j97 负断言配对正断言）· 后端安全端到端（test_f1 inline→`inline_downgraded`、兑换头 attachment/nosniff/CSP sandbox）· 单测真实（panel 409→retry→`toHaveBeenCalledTimes(2)`、slider 422 三参数名精确、runtime-evidence C1 三原因精确）
