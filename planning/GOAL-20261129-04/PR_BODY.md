# GOAL-20261129-04｜可执行制图验收、诊断修复与用户可控成图 Harness

分支 `zcode/goal-carto-actionable-acceptance-20261129-20261129T163658Z`，基线 origin/master `5c3d95a4f9`（#2299 已合并，无漂移）。7 commits，35 文件 +5470/-41。

## 用户旅程

制图完成后（#2295 的四态验收已就位）：`POST /chat/sessions/{sid}/cartography-remediation/plan` 把**验收 finding** 编译为证据绑定的修复候选（每条绑定 finding id/revision/指纹、能力引用=既有真实执行面、requires_user 分级、风险与预期不变量；数据口径/资源缺口/固有格式限制诚实分级为不可自动执行）；`preview` 给出组件 before/after 槽位投影（零修改）；UI/Pi 显式批准后 `apply` 顺序 CAS 提交（expected_revision + 幂等 `remed:{plan}:{cand}` mutation id、首败即停如实报部分状态、用户锁双道门拒绝）；`reject` 入账决策（下轮计划如实标注 previously_rejected）。导出类候选经共享 dispatcher 派发 `webgis_map_export`（blocking+CAS）→ 真实产物字节实测 → **实测回执持久关联到会话 lineage**（#2295 跟进项②闭环：export 条目不再恒 artifact_not_verified）→ 验收投影可升 verified。live 帧行接入会话认证指纹（跟进项①闭环：帧级验收不再恒 unknown）。AcceptancePanel 修复事务区（两步批准门：应用→确认执行，无一键执行）；Pi 工具 `webgis_map_remediation_plan/apply`（inspect < plan/preview < apply 权限层级，refs-only bounded receipt）。

## 实跑发现并修复的真实缺陷（#2295 遗留）

1. `_inline_feature_count` 只读 `data` 键——schema 权威是 `inlineData`：**空数据门在真实 lifecycle spec 上从不触发**（J2 口径失效）。修正 + 回退兼容。
2. 验收投影产物实测判定与 `ArtifactCheckRow` 行级契约矛盾（warning 失败被当 blocking）——纯几何 PDF 无文本层被永久阻塞。修正为 error 级才阻塞、warning 披露。
3. `layout_conflict` 未列入组件级 repairability 词表。补齐。
4. acceptance i18n `{{var}}` 双括号非法 ICU → 真实 UI 渲染裸键（vitest mock 掩盖）；`remediation.kind.*` 扁平点键；messages.ts en-US 漏登记 acceptance。全部修复 + 新增 `acceptance-real-translator.test.ts`（全键真 translator 回归闸）。
5. export_lineage 回执落章在空 gis_chapter 会话静默跳过 → 空 session 的导出永不产生 receipt。最小加性容器初始化。

## 真实旅程与证据（全实跑，无 mock 顶替核心链）

- **成都小学全链（后端真链，6 用例）**：真实 lifecycle 种子（学校点+区级统计 legend_spec+出版件）→ 人为图例缺位+同槽遮挡（真实观察 finding）→ plan → 预览零突变 → 批准应用（+2 revision，图例落库、遮挡方挪到空闲槽位）→ dispatcher 派发出版链 PDF → 字节实测 → lineage 持久 → 新观察 → 验收：缺位条目消失、无新遮挡、vector_pdf **verified**；跨代 diff 如实不可比；plan/apply 时延有界断言；Pi 工具同面贯通。
- **J2 用户锁/undo**：锁定的图例候选被拒（user-wins），agent 只挪未锁方；用户迟到编辑 → agent undo typed 拒绝（AGENT_UNDO_CONFLICT=保护用户编辑）；用户撤销自身编辑后 agent 段干净 undo。stale plan → 409。
- **J3 对抗**：伪造观察指纹 → 报告 stale → 候选全部降级不可执行 → NOTHING_TO_APPLY；重复 apply → 409；跨会话提案隔离；空数据层 needs_user_data 不可执行。
- **浏览器真实旅程（Playwright Chromium + 生产 Next + 真实后端 8011）**：j19 REAL PASS（面板真实投影驱动 + 两步批准门断言）；j20 REAL PASS 且幂等重跑两轮（生成计划 → 真实候选「需确认」→ 应用武装 → 确认执行 → 真实 apply（lifecycle CAS）→ 回执「已应用 1 项」→ 重新检查 → 新投影，跨轮 revision 单调推进）。

## 实际文件（35）

后端：`app/lib/cartography/{acceptance_projection,remediation_planning}.py`、`app/services/cartography_{acceptance,remediation}.py`、`app/api/routes/cartography_acceptance.py`、`app/tools/acceptance_tools.py`、`app/services/export_lineage.py`（最小 adapter：空章节容器初始化）；前端：`acceptance-panel.tsx(+test)`、`lib/api/cartography-acceptance.ts(+test)`、`lib/cartography/frame-observation.ts(+test)`、`lib/i18n/messages.ts`、`messages/{zh-CN,en-US}/{acceptance,publication}.json`、`next.config.mjs`（显式 turbopack root，worktree checkout 解析修复）、`e2e/journeys/{j19,j20}`、`e2e/helpers/registry.ts`、`test/i18n/*`；测试：`tests/cartography/test_remediation_{planning,service,export_loop,journeys_chengdu}.py`、`test_acceptance_required_components.py`、`tests/unit/tools/test_acceptance_tools.py`；planning 台账。

## 非目标（不重做）

模板库、验收投影核心语义、通用 visual healer（四类呈现面仍走 webgis_visual_repair_*）、系列地图、发布系统；不建第二 mutation 入口/验收状态机/Agent loop。

## 兼容、迁移与回退

- 无 DB 迁移；`_remediation_plans`/`_remediation_decisions`/`export_artifact_verifications` 均为会话态加性键（≤4/≤16/≤16 FIFO，latest-wins per 链）。
- verify-artifact 默认持久化（响应加 `persisted/targets/vector_chain` 加性字段）；`persist=false` 完整恢复旧行为。
- 帧指纹缺认证来源时保持 null（fail-closed → unknown，与 #2295 语义一致）。
- 投影新增 `layout:required_component:*` 条目为加性（不覆盖既有条目）；行级 severity 对齐后 warning 失败不再误阻塞。

## 测试命令与退出码（全部本地实跑；venv Python 3.12.15，xdist -n2，OMP=1）

| 命令（worktree 根 / frontend） | 结果 | 退出码 |
|---|---|---|
| `pytest tests/cartography/ tests/unit/tools/test_acceptance_tools.py tests/unit/gis_harness/test_cartography_acceptance_endpoint.py tests/unit/gis_harness/test_visual_repair_endpoint.py -q -n 2 --dist loadgroup --no-cov` | **4242 passed / 5 failed / 6 skipped / 2 xfailed / 1 xpassed**（5 failed=master 基线逐条一致：component_variants×3+label_authoring+scale_portrayal corpus；R2 独立复验） | 0 |
| `pytest tests/cartography/test_remediation_{planning,service,export_loop,journeys_chengdu}.py tests/cartography/test_acceptance_required_components.py -q --no-cov` | 51 passed | 0 |
| `vitest run acceptance-panel / cartography-acceptance / frame-observation / acceptance-real-translator` | 46 passed | 0 |
| `vitest run test/i18n/`（key-completeness/no-raw-cjk/pseudo-locale） | 全绿（本线登记 27 配额 + 最小修 master 既有红 publication.author.copy） | 0 |
| `vitest run tests/e2e-lanes/changed-lanes.test.ts`（journey registry 门） | 20 passed | 0 |
| `tsc --noEmit` | 0 新错误（2 个 master 既有 mdast-util 缺失，BASE 披露） | 0 |
| `eslint`（本线全部触及文件） | 0 错误 0 警告 | 0 |
| `ruff check`（本线全部触及后端文件） | All checks passed | 0 |
| Playwright `j19 + j20`（E2E_MODE=real） | **2 passed** | 0 |

## 性能有界证据

plan <10s 断言（实测亚秒）；apply 每 mutation 顺序 CAS、数量 = 可执行候选 ≤12（MAX_CANDIDATES）、计划 ≤4 FIFO、决策 ≤16；verify 实测沿用 Semaphore(2)+48MB 预算。

## Review 轮次（独立身份 C，未参与实现；详见 planning/GOAL-20261129-04/REVIEW.md）

- **R1：需修复后合并**——8 发现（P1×1 + P2×3 + P3×4）。P1（持久产物实测跨 revision 被消费为 verified，reviewer 本地 repro 实证）+ P2（否决被同 id 重 plan 洗掉后 auto-safe 零交互应用；幽灵工具引用；j20 计划失败漂洗成 skip）+ P3×4。全部处置（commit e1fa8caa8）。
- **R2：可合并**——8/8 CLOSED；P1 经同一攻击序列 repro 复验确认封死；C 独立实跑后端全量 4242/5（=master 基线）+ 针对性 145 passed、前端 66 passed；修复提交零新问题。3 条 P3 级非阻塞观察裁决接受并披露（无 revision 行声明式放行契约 / 否决门对同批候选的保守外溢 / kind↔catalog 声明式棘轮）。
- **R3：终验确认**——R2 后零修复改动（HEAD 未变），无 delta。评审闭环。

终态 HEAD：`bdf1e2582`（review 记录 commit）。

## 基线与环境披露

- master 基线 5 failed（模板/语料域，BASE 逐条核对与本线零交集）+ 2 tsc mdast 错误，如实继承披露。
- 浏览器旅程后端以文档化逃生门 `GIS_MANIFEST_STRICT=0` 启动：14 条 dangling capability 与 #2298 PR 披露完全一致（paper_scale/diagram_symbol/scenario，他线所有权）；**不构成 strict 口径生产通过声明**。pytest 面不受影响。
- Pi bundled rpc-entry 未构建 → UI 内新建会话不可用；浏览器旅程使用真实 HTTP 种子链（admin tools/execute + client mutation 面）+ 预种子会话；Pi 工具面由真实 ToolRegistry.dispatch 测试覆盖（无 Pi host 进程，如实标注 stub 语义）。
- 未等待线上 CI、未触发/rerun 线上 workflow；不自动 merge。

## 残留风险

- `export_then_verify` 的 svg/png 分支对纯矢量 spec typed 拒绝（mixed 链需数值栅格，矢量 spec 应走 pdf 链或 #2294 reader 发布面）——回执如实披露 EXPORT_UNSUPPORTED。
- 收敛硬停与 healer 账本为进程内（lifecycle_engine 既有语义，#2298 披露），重启清账（有界性不受影响）。
