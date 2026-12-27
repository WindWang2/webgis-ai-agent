# PR: p3(goal-20261220-public-api-batch2-closeout): 公开 API 第二批能力收口——新增工具契约与护栏 + 取数边界 + 剖面联动与图例过滤回归 + StoryMap 受控导览 + 中文页题空格（ADR-0357）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261220-P3-PUBLIC-API-BATCH2-CLOSEOUT`（把
  #2478 已合入的第二批公开 API 能力补上契约、护栏与回归，九个工作包）。
- Baseline：`origin/master @ 345d3c4aaabd17eed823218cb354dd3df40ef1244`
  （2026-12-20，执行时实测 HEAD 一致，与任务书快照比对**无漂移**；rebase
  后仍为 master HEAD）。
- Dedup：执行开始时 open PR / open issues 为 0（实测）；收尾时兄弟波次
  已开 #2487（P1 流水线）与 #2488（P2 派生文件漂移归零）——文件级重叠
  核对：P1 **零重叠**；P2 仅 `docs/quality/generated-artifacts.json` 一处
  （双方均为「按命令重跑 `--update`」型账本刷新，后合并者按命令重跑即可
  平 Resolve）。兄弟波次边界：P1（CI 工作流/守卫）、P2（派生文件/生成
  脚本/lock/changelog）、P4（python_exec/工作台前端）、P5（通知出站/
  j93）——本波**零接触**（逐项核对见 planning/GOAL-20261220-P3-PUBLIC-
  API-BATCH2-CLOSEOUT/DEDUP_MATRIX.md）。

## 根因与证据（Problem Evidence）

1. **工具登记断链（主干即红）**：`app/tools/categories.py:41` 只有
   `public_fetch_tools`；`geodesy_overlay` / `storymap_author` 落
   uncategorized → `tests/unit/test_tool_registry_rationalization.py::
   test_every_tool_is_classified` 在干净 master 上失败（实测）；strict
   清单 683 工具无三新工具 → `test_strict_tool_manifest.py::
   test_manifest_matches_live_predicate` 同样主干即红（实测）。
2. **取数边界名实不符**：工具自述「内置主机白名单可由环境变量扩展」，
   但实现里 `_PUBLIC_DATA_HOSTS_BUILTIN`（app/core/ssrf_http.py:131）
   只喂 fake-ip 豁免谓词——**白名单门不存在**，任意公网 https 主机都过；
   重定向由 aiohttp 默认全跟随（防线只剩连接期 IP 级钉扎）；16 MiB 帽
   只在整包下载并解析后生效（app/tools/public_fetch_tools.py 原 247 行）。
3. **导览读取面零测试**：`GET /storymap/sessions/{id}/spec` 有归属守卫
   与 response_model，但无 scope 标注且 spec 读/写两支零 API 级测试
   （tests/ 下唯一 storymap API 测试只覆盖 compile/export 两端点）。
4. **页题空格已知限制**（planning/GOAL-20261219-P3-PIPELINE-GATE-FAILURES-
   ZERO/DECISIONS.md）：注入文本 CJK 与中点间空格在裸无衬线下丢失，
   「单一 CJK 字体栈不能恢复」——上一波已定位页号路径并修复，本波给出
   同类注入文本的根因与修复（见改动清单 WP7）。
5. **新发现的存量 P1（收口回归抓出）**：recharts v3 的
   `activeTooltipIndex` 是字符串（`TooltipIndex = string | null`，
   node_modules/recharts/types/state/tooltipSlice.d.ts:41），而
   `chart-core.tsx` 的 `extractHoveredPoint` 只认 number → **剖面
   hover↔地图光标联动在真实 recharts v3 下静默失效**。全部既有单测以
   props 捕获面 mock 掉 recharts，从未断言真实事件形状；j94 真浏览器
   实证：tooltip 已命中（"value : 650"）而 store 恒空。

## 改动清单（Architecture & Files）

- **WP1 工具契约收口**：categories.py 补 `geodesy_overlay_tools:
  analysis`、`storymap_tools: export`；三工具契约补齐（fetch 加
  `output_semantic_type="json"`、geodesy 加 `data_mutations`、storymap
  加 examples/anti_examples）；strict-tool-manifest 重生成 **683→686**
  （`pi_strict_hygiene --dump-manifest`；geodesy_overlay 如实落 bare 桶；
  index.mjs 零改动）；新建 `tests/unit/test_tool_description_guardrail.py`
  ×7。预算对照（canonical 三查询，合并前 `5b3121885` ↔ 本分支**逐位
  一致**）：`no_domain_first_turn` 0/18432；`network_turn` used 16910 /
  **余量 1522**；`multi_domain_turn` used 23538 / **余量 1038**（上限
  18432/24576 未上调）。
- **WP2 取数边界**（`tests/unit/test_public_fetch_boundary.py` ×27）：
  - 白名单门：kernel 新增公开谓词 `public_data_hosts()` /
    `is_public_data_host()`（app/core/ssrf_http.py，内置 23 主机 ∪
    `DATA_FABRIC_PUBLIC_HOSTS` env 扩展，`*.suffix` 通配）；
    `validate_fetch_url` 在 https-only 后强制主机在名单内；清单被
    `test_builtin_whitelist_pinned_exactly` 逐项钉住——**扩大多数必须
    同时改测试**。
  - 重定向门：`tracked_provider_get` opt-in `redirect_gate`——gate 在场
    则 `allow_redirects=False`，每一跳 Location 过与首跳同一道门，跳数
    帽 5，typed `RedirectBlocked` / `RedirectLoop`；gate 缺席时显式
    `allow_redirects=True` 与既有语义逐字节一致（既有消费方零变化；
    boundary 参数仅非 None 传参，兼容既有 fake 替身）。
  - 传输层字节帽：opt-in `max_bytes`——Content-Length 预检 + 有界读
    `read(max_bytes+1)`，超帽在解析前 typed `PayloadTooLarge`（不再整包
    进内存后才拒绝）；工具缝传 16 MiB，工具层序列化复查保留。
  - 超时/私网/元数据：`ClientTimeout(total)` 墙钟实证（0.5s 帽挂起
    socket < 10s 返回 TimeoutError）；literal IP / 元数据主机名 /
    `.local/.internal` / DNS 污染解析 RFC1918（fail-closed）/ 连接期
    SafeResolver 钉扎逐项钉住。
- **WP5 导览读取接口**：GET spec 补
  `Depends(require_scope("session:read", allow_anonymous_owner=True))`
  （匿名回放保留、属主仍由 require_owned_session 收口）；新建
  `tests/unit/test_storymap_tour_read_api.py` ×14（真实 sqlite + 真实
  守卫链：未认证 401/404、跨用户 404 统一面、无资产 404、损坏 422
  `story_asset_corrupt`、scope 403 `INSUFFICIENT_SCOPE`、POST→GET
  roundtrip、站点校验夹取 zoom[0,18]/pitch[0,60]/bearing[-180,180]、
  非法配图拒绝、站数 1~32、弧线默认）。**PUBLIC_MUTATING_ALLOWLIST 零
  新增**（唯一新端点语义面为既有 GET）。`tests/security/
  test_owner_isolation_matrix.py` 补 1 条真实标注：python_exec publish
  端点（#2484 漏标，干净 master 同红——stash 实测，非本波回归）。
- **WP3/WP4 回归 + v3 修复**：`extractHoveredPoint` 接受 number 与纯
  数字字符串索引（其余一律 null）；`chart-core.hover.test.tsx` 补 v3
  形状回归（`"1"` 命中 / `"99"`、`"x"` → null）；新建
  `elevation-profile-panel.cursor-chain.test.tsx` ×7（真实 ChartCore
  翻译链：悬停同步 / 越界复位 / mouseleave / 卸载清孤儿 / 空剖面三态：
  无统计行、无 hover 通道、store 不被触碰、降级态如实可见）；
  `categorical-legend.test.tsx` 补 ×4（多选 = 全集减二、逐个关到空集 =
  诚实 `[]`、spec 身份变化重置 + 重新上报全量键、LegendStack→
  ThematicLegend→CategoricalLegend 绑定链 + map-panel 同款过滤状态
  合成）；`storymap.test.ts` 补 ×5（读取通道 GET 路径 + ownerToken 头、
  200 读回配图穿透、404/跨用户 typed 抛错不伪造空 spec、保存回执）。
- **WP7 页题空格**：根因 = weasyprint SVG 文本逐字符成框 +
  `draw_first_line`（draw/text.py:90）跳过纯空白框 → **空格字形从不进
  PDF**，提取依赖 pypdf 面相关宽度表推断；SC 面给 U+00B7 全宽 advance
  使推断失配（即「单一 CJK 字体栈不能恢复」的精确机理）。修复：
  `page_compiler.py` 新增 `_HEADER_TEXT_FONT_FAMILY`（JP→KR→SC→
  sans-serif）替换注入面 18 处裸无衬线文本（页题/副题/注记/图幅整饰/
  索引页）；**页号既有 SC-first 路径与其测试零变化**。回归
  `test_page_header_space_extraction.py` ×5（SVG 契约层面序 + 真实
  `assemble_pages_pdf` 渲染提取 × 默认/模拟 CI 两个 fontconfig）。
  **修复前后渲染文本**：修复前（模拟 CI DejaVu-first）`图册 · 双流区` →
  提取 `图册· 双流区`，`第 2 / 13 页` → `第2 / 13 页`，SC-first 栈 →
  `图册·双流区`；修复后两环境提取均 `图册 · 双流区`、`第 2 / 13 页`
  逐字保真。
- **WP6 旅程**：新建 `frontend/e2e/journeys/j94-storymap-tour.journey.ts`
  三段（① 打开故事页 → scrubber 逐站切换 → 3 枚章节配图 → 导览规格
  可读回 GET spec 200 + 已保存资产优先驱动编排视图；② SSE 提交剖面 →
  真实鼠标悬停 → 地图脉冲光标 → 统计行 1100/750；③ 分类图例点击
  aria-pressed 翻转 → 再点恢复）；`registry.ts` **末尾仅追加 1 行**
  （j94，owner `p3-public-api-batch2-closeout-20261220`）；j4 mock 原样
  通过。
- **WP9 文档**：ADR-0357（`docs/adr/0357-public-api-batch2-closeout-
  contract-boundary-tour-space.md`，Status: 已实现）；StoryMap 导览用户
  指南（`docs/user-guide/storymap-tour.md`，新建）；词表两行
  （UBIQUITOUS_LANGUAGE.md：导览站点 / 取数白名单）；CONTEXT.md 新节
  （Public API batch-2 closeout）。
- **测试计数**：后端新增 **58**（取数边界 27 / 导览 14 / 守卫 7 / 隔离
  矩阵 5 / 页题 5）≥36；前端 vitest 新增 **17**（剖面链 7 / 图例 4 /
  导览读取 5 / v3 索引回归 1）≥14。新建
  `tests/security/test_tool_session_isolation_matrix.py` ×5（dispatch
  可信 session_id **覆盖**调用方注入语义、fetch 工作区收容、storymap
  资产只写可信会话、geodesy 纯几何零 I/O）。

## 验证命令与输出摘要（Test Evidence）

- `python -m ruff check app/ tests/ main.py manage.py` → **All checks
  passed!**（含清掉 master 存量 2 处：legend-authored-items 未用 `screen`、
  profile-cursor-overlay `require()`——`--max-warnings 0` 下 master 本身
  红，stash 实测）
- `pnpm run typecheck` → 退出码 **0**
- `pnpm run lint` → 退出码 **0**（master 红 → 本波清零，第三处为本波
  j94 未用参数）
- `pnpm run test:ci --maxWorkers=2` → **834 files / 7771 tests passed +
  1 expected fail，EXIT:0**
- `pnpm run build` → **✓ Compiled successfully，BUILD_EXIT:0**
- `python scripts/pi_doctor.py` → 七域 **PASS / no FAIL**（surface:
  686 tools；tier2_budget=16910/18432 headroom=1522；首跑 build FAIL 为
  新 worktree 缺 vendor 构建物，`git submodule update --init vendor/pi` +
  `bash scripts/build-vendor-pi.sh` 后复跑记录终态）
- `pytest tests/unit/test_public_fetch_boundary.py
  tests/unit/test_storymap_tour_read_api.py
  tests/unit/test_tool_description_guardrail.py
  tests/security/test_tool_session_isolation_matrix.py
  tests/cartography/atlas_batch/test_page_header_space_extraction.py -q`
  → **58 passed**（第二遍复跑同 58 —— 关键 Oracle 两遍一致）
- `pytest tests/test_api_auth_required.py tests/security -q` → **69
  passed**（rebase 后复跑 69 passed）
- `pytest tests/quality/test_structural_perf_gates.py -q`、
  `python scripts/pi_tool_description_budget.py --check` → description
  guardrail: OK（tier1<=512, tier2<=640; param<=240/200/160）
- `pnpm exec playwright test --project=journeys --workers=1 e2e/journeys/
  j94-storymap-tour.journey.ts` → **3 passed**；`e2e/journeys/
  j4-storymap-share.journey.ts -g mock` → **1 passed**
- `python scripts/refresh_derived_artifacts.py --check` → 6 项漂移，甄别：
  **本波新增 2 项已按命令刷新**（openapi-snapshot 显式闸 `API_SNAPSHOT_
  UPDATE=1`——breaking=0、additive=1 即 scope 标注；generated-artifacts.json
  账本 `check_generated_staleness.py --update` 后复核 up to date）；
  **归属 P2 共 4 项存量**（RELEASE_READINESS.json / QUALITY_MANIFEST.md /
  execution-catalog-docs / lockfile-freshness——干净 master 同样 4 项，
  实测）+ 4 份 stale 质量内容文档（CONTRACT_DRIFT_REPORT.md /
  QUALITY_MANIFEST.md / contract-drift-report.json / quality-manifest.json
  ——再生成须跑 P2 占用的 gen 脚本、写 P2 占用的派生文件，本波不越界）
- `rg -n ": any"` 对本波新增/修改的 13 个前端文件 → **0 命中**
- 纪律：本地串行；pytest `--no-cov`；中间过程单文件定向；全量
  typecheck/lint/test:ci/build 各 1 次；Playwright 单 worker；不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗评审 subagent（与实现者分离）；结论：**ACCEPT**。
- 计数：P0 ×0 / P1 ×0 / P2 ×9（详见 planning/GOAL-20261220-P3-PUBLIC-
  API-BATCH2-CLOSEOUT/REVIEW.md）。
- 逐条清偿（P2 内本波已修 3 项）：`RedirectLoop 停止路径补 ht.record_error`
  → 修复 + boundary 27 例复跑全绿；`BASELINE.md 笔误 25→23 主机` → 修复；
  `手动重定向 POST 方法语义 / max_bytes 与 json_content_type 互斥` → 语义
  注释块写入 provider_health。其余 6 项（通配条目宽度、端口白名单、存量
  窄 claim token、ver 校验开销、redirect_target 回显）为记录跟进/披露，
  无一阻断。
- 未清偿项：P2-1/P2-3/P2-9 记录为后续跟进（不阻断合入，理由见 REVIEW.md）。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：strict 清单 additive（686 项，两新工具 strict-clean、一工具
  如实 bare 桶）；provider_health/public_api_cache 新参数 opt-in、缺省
  None = 既有行为（既有单测全绿佐证）；storymap GET 端点新增 scope 仅
  对「已登录但无 session:read」用户收紧（viewer/editor 默认持有，
  anonymous 回放保留）；openapi 快照 additive 变化（breaking=0）；前端
  字体族变化限于图集注入文本（页号路径不动）。
- 回滚：单 commit revert 即整体回滚；取数边界门可用
  `DATA_FABRIC_PUBLIC_HOSTS` env 运维级放宽（不动代码）。
- 残余风险：已登录但持**显式窄 scopes claim**（缺 `session:read`）的
  存量 token 回放 /story 将收到 403 `INSUFFICIENT_SCOPE`（矩阵 CSV 早已
  声明该契约，本次为运行时追平；普通 viewer/editor 与匿名回放不受影响）。
  `geodesy_overlay` 在 strict 清单为 bare 桶（裸 Any 参数），
  不享受 constrainedSampling——如实披露，收口不做参数模型改造（超出本
  波语义）；CI runner 字体若缺 Noto CJK ttc（任务书系统依赖已声明
  fonts-noto-cjk），页题路径退化为既有 sans-serif 行为（不劣于修复前）。

## Out of Scope

- 不扩大默认取数白名单（扩面 = 运维 `DATA_FABRIC_PUBLIC_HOSTS` 配置）；
  不放宽出站/私网限制。
- 不做交互式导览编辑器（创作 = storymap_author 工具面，读取 = spec 接口）。
- 不改 `index.mjs` 注册逻辑；不新增前端依赖；`PUBLIC_MUTATING_ALLOWLIST`
  零新增。
- P2 派生内容文档的再生成（QUALITY_MANIFEST 等，见漂移甄别）；P4
  python_exec publish 端点本体的矩阵条目已在测试侧补注，端点代码归 P4。
