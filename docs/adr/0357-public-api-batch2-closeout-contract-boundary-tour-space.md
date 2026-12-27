# ADR-0357：公开 API 第二批能力收口——新增工具契约与护栏 / fetch 取数边界 / 导览规格读取接口 / 页题空格根因与修复 / recharts v3 剖面联动失效修复

**Date:** 2026-12-20
**Status:** 已实现
**Branch:** `zcode/p3-public-api-batch2-closeout-20261220-345d3c4a`
**Baselines:** #2478（第二批公开 API 能力合入）· ADR-0347/0351（工具说明预算与参数描述护栏）· ADR-0202/0216（SSRF kernel 分层）· ADR-0330/0333（图集页号与整饰注入）· origin/master `345d3c4aa`

## Context

#2478（80 文件，外部代理一次性合入）带来六项新能力，但其登记、护栏与
回归面在主干上是缺口：

1. **工具登记缺口**：`geodesy_overlay` / `storymap_author` 未进
   `categories.py`（`test_every_tool_is_classified` 主干即红）；
   strict-tool-manifest（683 工具）不含三个新工具
   （`test_manifest_matches_live_predicate` 主干即红）；`fetch_external_json`
   缺 `output_semantic_type`、`geodesy_overlay` 缺 `data_mutations`
   （同族不一致）、`storymap_author` 缺 examples/anti_examples；无护栏级
   测试锁定新工具的说明预算与注册契约。
2. **取数边界缺口**：`fetch_external_json` 自述「内置主机白名单可由环境
   变量扩展」，但实现里 `_PUBLIC_DATA_HOSTS_BUILTIN` 只喂 fake-ip 豁免
   谓词——白名单门不存在（任意公网 https 主机都过）；重定向由 aiohttp
   默认全跟随（防线只剩连接期 IP 级钉扎，白名单外主机经一跳即可达）；
   16 MiB 帽只在**整包下载并解析之后**才生效；超时与重定向行为无用例。
3. **导览读取面缺口**：`GET /storymap/sessions/{id}/spec` 已有归属守卫与
   response_model，但无 scope 标注（ADR-0139 词汇的 `session:read`），
   且五个端点中 spec 读/写两支零 API 级测试；导览站点校验（夹取/拒绝）
   只有构造层零测。
4. **页题空格**：上一波修了页号并记录「同类注入文本丢空格，单一 CJK
   字体栈不能恢复」为已知限制——本波定位到确切环节并给出修复。
5. **新发现的存量缺陷（收口回归抓出的 P1）**：剖面 hover↔地图光标联动在
   **真实 recharts v3 下静默失效**——`extractHoveredPoint` 只认
   `number` 索引，而 v3 的 `activeTooltipIndex` 是字符串
   （`TooltipIndex = string | null`，`externalEventsMiddleware` 从 redux
   选择器投影）。全部既有单测以 props 捕获面 mock 掉 recharts，从未
   断言真实事件形状；j94 真浏览器实证 tooltip 已命中（"value : 650"）
   而 store 恒空。
6. **孤立面缺口**：registry 工具不经 HTTP 路由面——
   `test_owner_isolation_matrix`（FastAPI 资源端点矩阵）管辖不到三个新
   工具的跨用户写入面。

## Decision

### WP1 工具契约收口

- `categories.py` 补 `app.tools.geodesy_overlay_tools: analysis`（纯几何
  分析产出）与 `app.tools.storymap_tools: export`（会话成品资产编制，
  与 brief_tools 同域）；`public_fetch_tools: data_access` 已在。
- 三个工具的契约补齐：fetch 加 `output_semantic_type="json"`；
  geodesy 加 `data_mutations=["artifact_write"]`；storymap 加
  examples/anti_examples。
- strict-tool-manifest 按 `pi_strict_hygiene --dump-manifest` 重生成
  （683→686；`geodesy_overlay` 如实落 `bare` 桶——裸 Any 参数，谓词
  结果诚实，不粉饰）。`index.mjs` 零改动（清单是单向只读生成物）。
- 新增 `tests/unit/test_tool_description_guardrail.py`（7 例）：三工具
  说明 ≤640（tier-2）与参数描述分级、全注册面零违例、上限不上调
  （512/640/240/200/160）、能力声明与算法绑定在场、归类与 strict 清单
  成员契约。
- **预算对照（合并前 `5b3121885` ↔ 本分支，canonical 三查询逐位一致）**：
  `no_domain_first_turn` 0/18432；`network_turn` 16910，余量 **1522**；
  `multi_domain_turn` 23538，余量 **1038**。新工具不在这些查询的装入面，
  余量不低于合并前——无压缩需求。

### WP2 fetch 取数边界（四类钉子）

- **白名单门**（`validate_fetch_url`）：https-only 之后追加主机白名单
  检查——唯一事实源 = kernel `public_data_hosts()`（内置清单 ∪
  `DATA_FABRIC_PUBLIC_HOSTS` 环境扩展，`*.suffix` 通配）。默认清单不扩
  大（扩面属运维配置）；清单内容被
  `test_builtin_whitelist_pinned_exactly` 逐项钉住——**任何扩大多数都
  必须同时改测试**。
- **重定向门**（`tracked_provider_get` opt-in `redirect_gate`）：
  gate 在场 → `allow_redirects=False`，每一跳 Location 过门（与首跳
  同一 `validate_fetch_url`：https + 白名单 + SSRF），跳数帽 5，拒绝
  typed `RedirectBlocked`、超帽 `RedirectLoop`——绝不静默改道。gate
  缺席时显式 `allow_redirects=True` 与既有语义逐字节一致（其余消费方
  零变化）。
- **传输层字节帽**（opt-in `max_bytes`）：Content-Length 预检 + 有界读
  （`read(max_bytes+1)`），超帽在解析前 typed `PayloadTooLarge`——不再
  整包进内存后才发现超限。工具缝传 `MAX_PAYLOAD_BYTES`（16 MiB），
  工具层序列化后复查保留（纵深）。
- **超时**：`ClientTimeout(total=timeout)` 已在；测试以本地挂起 socket
  + 替换共享 client 实证 0.5s 帽墙钟生效（`error_type=TimeoutError`）。
- **私网/元数据拒绝**：literal IP、元数据主机名、`.local/.internal`、
  DNS 污染解析到 RFC1918（mock getaddrinfo fail-closed）、连接期钉扎
  （绕过预检直打 loopback → SafeResolver 拒绝）。
- 新增 `tests/unit/test_public_fetch_boundary.py`（27 例）。
- 错误映射：`PayloadTooLarge/RedirectBlocked/RedirectLoop` → 工具面
  typed codes（`payload_too_large`/`redirect_blocked`/`redirect_loop`），
  不塌缩成 `upstream_error`。

### WP5 导览规格读取接口与站点校验

- `GET /storymap/sessions/{id}/spec` 补 scope 标注：
  `Depends(require_scope("session:read", allow_anonymous_owner=True))`
  ——已登录用户须持 `session:read`；匿名分享回放面保留（属主仍由
  `require_owned_session` 收口）。无新增 mutating 端点，
  `PUBLIC_MUTATING_ALLOWLIST` 零新增。
- 新增 `tests/unit/test_storymap_tour_read_api.py`（14 例）：真实
  sqlite + 真实归属守卫链（404 统一面不泄漏存在性、跨用户 404、无资产
  404、损坏资产 typed 422、scope 403 `INSUFFICIENT_SCOPE`、写→读
  roundtrip）；站点校验夹取（zoom [0,18] / pitch [0,60] / bearing
  [-180,180]、center 文本/非法域、image_url 仅 http(s) + 长度帽、站数
  1~32、arc_role 默认弧线）。
- 存量矩阵补注（非本波引入）：`python_exec publish` 端点（#2484 合并
  时漏标）按真实接线补 `("python_exec","POST",.../publish): ("session",())`
  ——stash 后实测 master 同红，标注是对现状的真实记录。

### WP3/WP4 剖面联动与图例过滤回归 + recharts v3 失效修复

- **修复**（`chart-core.tsx` `extractHoveredPoint`）：接受 number 与
  纯数字字符串两种索引形状；其余（非数字/越界）一律 null。修复前后：
  tooltip 命中 `"value : 650"` 而 `profile-cursor-marker` 恒不出现 →
  修复后真实鼠标悬停即渲染脉冲光标（j94 实证）。
- 新增 `elevation-profile-panel.cursor-chain.test.tsx`（7 例）：真实
  ChartCore hover 翻译链（合法索引同步 / 越界复位 / mouseleave 复位 /
  卸载清孤儿）+ 空剖面三态（空数组 / 单点 / 坏条目剔除后不足 2 → 无
  统计行、无 hover 通道、store 不被触碰、降级状态如实可见）。
- `chart-core.hover.test.tsx` 补 v3 字符串索引回归（`"1"` 命中、
  `"99"`/`"x"` → null）。
- `categorical-legend.test.tsx` 补 4 例：多选（关两类 = 全集减二）、
  清除（逐个关到空集 = 诚实 `[]`，与 `resolveCategoryFilterState` 的
  「全量=清除 / 空集=全隐藏」对账）、spec 身份变化重置 + 重新上报全量
  键、`LegendStack→ThematicLegend→CategoricalLegend` 绑定链（handler
  逐层穿透 + map-panel 同款过滤状态合成）。
- `storymap.test.ts` 补 5 例：读取通道 GET 路径 + `X-Session-Token`
  ownerToken 头、200 读回（配图穿透 + 门卫通过）、404/跨用户 typed
  抛错不伪造空 spec、保存回执形状。

### WP7 页题空格——根因定位与修复

**丢空格的确切环节 = 绘制层，非文本整形 / 字体回退 / 属性拼接单一致因：**

1. weasyprint 对 SVG `<text>` **逐字符成框**（`svg/text.py` letters 循环，
   每字符独立 Pango layout）；
2. `draw_first_line`（`weasyprint/draw/text.py:90`）对「只含不可见字符」
   的框 `return []` —— **空格字形从不进入 PDF**，只留下 Tm 跳位；
3. 提取全靠 pypdf 的间隙推断
   （`moved_width >= (spacewidth + str_widths)`），其中 spacewidth 取自
   字体子集宽度表——**字体面相关、环境相关**。

实验矩阵（本地默认 fontconfig × 模拟 CI DejaVu-first，weasyprint 70.0
+ pypdf 7.3.1）：裸 `sans-serif` 标题 CI 复现丢空格（`图册· 双流区`）；
**SC-first 栈两环境全丢**（`图册·双流区`——SC 面给中点 U+00B7 全宽
advance，推断阈值失配；这就是 12-20 追加实验「单一 CJK 字体栈不能恢复」
的精确机理）；**JP-first / KR-first 栈两环境全过**。页号 `第 2 / 13 页`
无中点，SC-first 既有路径维持不动（既有测试锁定）。

**修复**：`page_compiler.py` 新增 `_HEADER_TEXT_FONT_FAMILY`
（`'Noto Sans CJK JP','Noto Sans CJK KR','Noto Sans CJK SC',sans-serif`），
注入文本全部换用（页题/副题/注记/图幅整饰两行/索引页全部裸无衬线文本，
18 处）——同类注入文本一并修正。

**回归**（`test_page_header_space_extraction.py`，5 例）：SVG 契约层
（JP→KR→SC→sans-serif 面序钉住，XML 逐元素）+ PDF 提取层（真实
`assemble_pages_pdf` 渲染 → pypdf 提取，默认与模拟 CI 两个 fontconfig
环境）。修复前后渲染文本：

- 修复前（模拟 CI，裸 sans-serif）：`图册 · 双流区` → 提取
  `图册· 双流区`；`第 2 / 13 页` → `第2 / 13 页`；SC-first 栈 →
  `图册·双流区`。
- 修复后（JP/KR-first）：两环境提取均 `图册 · 双流区`、`第 2 / 13 页`
  逐字保真。

### WP6 旅程

`frontend/e2e/journeys/j94-storymap-tour.journey.ts` 三段冒烟（registry
末尾仅追加 1 行，owner `p3-public-api-batch2-closeout-20261220`）：
① 打开故事页 → 导览站点逐站切换（scrubber 三站）→ 章节配图出现（3 枚
真实 `<img>`）→ 导览规格可读回（GET spec 200 + 已保存资产优先驱动编排
视图）；② 生成剖面（SSE 提交 MapSpec）→ 悬停 → 地图脉冲光标 → 统计行
（最高 1100 / 爬升 750）；③ 分类图例点击 → `aria-pressed` 翻转 → 再点
恢复全量。既有 j4 mock 档原样通过。

### 工具面跨用户隔离矩阵

新增 `tests/security/test_tool_session_isolation_matrix.py`（5 例）：
dispatch 层可信 `session_id` **覆盖**调用方注入（registry.py:1841-1843
语义）——fetch 载荷只落可信会话工作区 `fetched/`（含 `save_as` 遍历
收容）、storymap 资产只写可信会话 Conversation、geodesy 纯几何零 I/O、
session 注入缝元数据契约。与 HTTP 资源端点矩阵（owner_isolation_matrix）
合起来覆盖第二批能力的全部跨用户访问面。

## 边界（本波不做）

- **不扩大默认取数白名单**（扩面 = 运维 `DATA_FABRIC_PUBLIC_HOSTS`）；
  不放宽出站/私网限制。
- **不做交互式导览编辑器**（导览创作 = `storymap_author` 工具面，
  读取 = spec 读接口）。
- **不改 `index.mjs` 注册逻辑**（strict 清单是唯一重生成物）。
- 无新增前端依赖；`frontend/package.json` / `pnpm-lock.yaml` 不动。
- 新端点不进 `PUBLIC_MUTATING_ALLOWLIST`；PR 不合并、不等线上 CI。

## Consequences

- 主干上两处「合入即红」的工具登记测试转绿；strict 清单与 live registry
  重新对拍。
- fetch 工具从「任意公网 https」收敛为「白名单公开数据源」——与其
  「免 Key 公开接口专用」的自我描述一致；边界行为（白名单/重定向/大小/
  超时/私网）全部有测试钉子，后续任何放宽都必然改测试。
- 注入文本空格在任意 fontconfig 环境可提取（不再依赖 CI 与本地字体质
  一致）；页号路径既有行为与测试零变化。
- 剖面 hover 联动在真实 recharts v3 下恢复工作（此前生产静默失效）；
  图例过滤、导览读取、剖面联动、页题空格四个面各自有组件级 + 冒烟级
  双层回归。
