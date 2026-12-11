# PR: feat(goal-20261210-p5): Pi 可观测面板 + provider 故障切换演练 + cache 命中率 + 工具描述瘦身 + 决策摘要分页全量 + 模型目录刷新工作流 + 哨兵复跑（ADR-0339）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 GOAL-20261210-P5-PI-OBSERVABILITY-CACHE-SCHEMA-SLIMMING（方向：完成与最新 Pi 的结合——可观测、成本与上下文预算；八工作包 WP1–WP8）。
- Baseline：`origin/master @ 6c8d87af5`（2026-12-12 执行时实测）。任务书快照为 `19c9039c5`，master 已前移 4 个 first-parent commit（本地制图波：触及 `app/tools/local_stats.py`/`terrain_measurements.py` 等）→ 按协议重新核对事实：pi_doctor 六域基线复测一致（strict_ratio=637/672=94.8%），context schema 基线按 12-12 清洁实测重锚。
- Dedup：open PR #2411（P1：鉴权/scope 矩阵/Mypy 棘轮/`app/agent_pi_bridge.py` 债务回调）与 #2410（本地制图，即 6c8d87af5 来源）。本 PR 与 P1 无文件交叠（P1 改 Mypy 注解面；本 PR 只动 `app/tools/**` 的 tier/domains/description 与 `tool_catalog.py` 投影面）；`agent_pi_bridge.py` 零改动（边界红线，`git diff --name-only` 复核）；ADR 0339 空闲编号（0338 归 P4）。

## 根因与证据（Problem Evidence）

1. **可观测无统一面**：provider 健康表（`app/services/chat/model_runtime/health.py:48-63`）、strict 回落台账（`strict_compat.py:292-294`）、用量台账（`usage_ledger.py:1118`）、检查点四态（`continuation_checkpoint.py:507`）各有读取面，但无 owner-scoped 聚合端点/面板——运行时状态「看得见」要跨四个面拼。
2. **provider 切换静默**：路由降级链切换模型时只有 trace `EVENT_FALLBACK`（`routing.py` observe()，仅失败路径、进程内、不落 decision_log）——跨模型切换在持久面上零披露，「不得静默降级」缺切换时刻的落账。
3. **cache 字段在、比率不在**：`USAGE_TOTAL_FIELDS` 已含 cache_read/cache_write（`pi_usage_ledger.py:67`），但无命中率指标，分母 0 语义未定义。
4. **schema 基线非确定性 + 体积冗余**：`tool_catalog.py:499-507` 的 set 迭代序（PYTHONHASHSEED）经 pop+reinsert 传染粘性域裁剪 `list(decayed)[-4:]` → multi case count 实测 63~71 波动（基线记录的可能是哈希幸运值）；投影含 pydantic 注解键（title 134 个/defaults）、11 件低频重工具恒占 tier1。
5. **导出决策摘要只有尾窗**：`portable_session.py:230`（改造前）只携带最后 16 条——导出包摘要与决策日志不一致。
6. **模型目录漂移无人值守**：上游聚合器 digest 已从 pin 的 `3f775249b6724b8b` 变为 `843110b7616ae3bb`（v1.9.x 起）；无监视面。

## 改动清单（Architecture & Files）

- **WP1 可观测端点 + 面板**：`GET /chat/sessions/{id}/pi-observability`（`session_model_views.py`；`require_owned_session` 同源 404；只读零写入；五块 = 健康表白名单/strict 回落计数/provider_switched 披露/用量与 cache 命中率/检查点四态；块不可用 `available=false+reason` typed 降级）+ `PiObservabilityResponse`（`extra="allow"`，OpenAPI 加性）+ `frontend/components/chat/pi-observability-panel.tsx`（原生 SVG 徽标/条形、真实 button 键盘可达、拉取失败整卡隐藏）+ chat-tab 挂载 + `chat.json` 两语种 `piObservability` 块（`messages.ts` 零改动）。
- **WP2 故障切换披露**：`routing.record_provider_switch`（direction fallback/failback × trigger cooldown/capability/rate_limit/recovery/health 闭合词表）+ `resolve_config` 挂点（健康驱动理由码在场才记；prefer_model 常规换型不披露；failback from_model=上次切换落点）+ 进程台账 + decision_log 结构化事件（`recovery_action=provider_switched`）双面同源。
- **WP3 cache 命中率**：`usage_ledger.cache_hit_rate_view`（`= cache_read/(input+cache_read)`；分母 0 → `rate=None + state=unknown` 不写假值）进 session/project 汇总加性视图（TypedDict 只增不改）+ doctor surface 域 `cache_hit_rate`（DB 台账实测）/`provider_switch_count`（decision_log JSONL 防御性扫描）。
- **WP4 瘦身**：`sorted(fresh)` 确定性 tie-break + 投影层剥 `title`/`default`（annotation 非 assertion；ADR-0237 minimal 档纪律延伸；strict 谓词只读约束键不受影响；pi_native_surface 指纹走独立管线不受影响）+ 11 件 tier1→2（`poi`/`spatial_ops` 紧词表新激活域；propose_plan 保持 tier1）+ tier2 预算 22→18KB（防 L1 瘦身被预算回填吃掉）。
- **WP5 决策摘要分页全量**：流式逐行全量扫描（`total_decisions` 恒与日志一致）+ 分页携带（256×16 上界，`truncated` 如实披露）+ `recent`（≤16）bundle v1 兼容面。
- **WP6 模型目录刷新**：`.github/workflows/model-catalog-refresh.yml`（周一 03:17 UTC + dispatch；隔离 pin 永不改动）+ `scripts/model_catalog_drift_check.py`（只报告：键漂移 → issue，exit 0/2/3）。
- **WP7 哨兵**：三跑（main/v1.9.0/v1.9.1）+ `PI_UPSTREAM_SENTINEL.md` §7（六步评估表；v1.9.0 构建失败=评估环境 models.dev 拉取超时，非上游代码；v1.9.1 全绿）。
- **WP8 文档**：矩阵 C20 行第七波补记 + §4.10（H15–H21）+ `docs/adr/0339-*.md` + `PI_RUNTIME_CONTRACT.md` §20.1–20.4。
- 新增：上述两个新脚本/workflow、面板两文件、ADR、4 个测试文件、planning 目录、SENTINEL_REPORT×3。
- 修改：`session_model_views.py`（+新端点）、`session_context_views_schema.py`（+response model）、`routing.py`（+披露记录器）、`usage_ledger.py`（+视图）、`pi_doctor.py`（surface 域 +2 指标）、`tool_catalog.py`（确定性+剥离+预算）、`portable_session.py`（摘要投影重写）、9 个 `app/tools/*.py`（tier/domains/description）、`chat-tab.tsx`（+4 行挂载）、`chat.json`×2（+键）、`structural_baselines.json`（重锚下调）、`test_audit4_catalog_and_discovery.py`（预算测试显式钉 24KB）。

## 验证命令与输出摘要（Test Evidence）

- `bash scripts/build-vendor-pi.sh` → EXIT=0；`git -C vendor/pi describe --tags` → `v1.8.0`（pin 未动）。
- `python scripts/pi_doctor.py` → 六域 PASS；surface 域含
  `cache_hit_rate=unavailable (OperationalError)`（本地无运行时 DB，诚实缺席）与
  `provider_switch_count=0 (decision_log)`；种子演示 DB（2 turn，标注非生产数据）：
  `cache_hit_rate=0.5263 (1000/1900 tokens; turns=2)`。完整行：
  `✔ surface PASS 672 tools; strict_ratio=637/672 (94.8%); strict_upload_eligible=637 optout_transform_unsafe=0; provider_strict_upload=enabled; strict_fallbacks_observed=0; fallback_signal_precision=1.0 (chaos 15/15; sample_source=chaos); cache_hit_rate=…; provider_switch_count=…`
- 新 pytest 子集终版（cache 指标 6 + 端点 7 + chaos 12〔含 review 清偿 5 用例〕+ 摘要全量 4 + 回归 usage/portable/strict-chaos/runtime-view/结构门/audit4/native-surface/tool-catalog，14 文件 143 用例）→ **两遍完全一致：141 passed + 1 pre-existing failed + 1 skipped**（唯一失败 = 下文披露的 master 既有失败，pristine 同败双重复现）。中间版（清偿前）两遍亦一致：104 passed。
- context schema 前后对比（`pytest tests/quality/test_structural_perf_gates.py`，PYTHONHASHSEED 0/7/12345 三种子一致；对抗 review P1-5 后终值）：
  - no_domain_first_turn：34800/43 → **20195/34**（chars **-42.0%**、count **-20.9%**）
  - network_turn：56884/62 → **35755/50**（chars **-37.1%**、count **-19.4%**）
  - multi_domain_turn：57318/64 → **36210/52**（chars **-36.8%**、count **-18.8%**）
  - **vs 提交前基线**（37057/49、57223/69、61616/72，即「基线只允许下调」的对照面）：chars **-37.5%~-45.5%**、count **-27.5%~-30.6%** —— 双指标全部 ≥20%；vs 12-05 实测基线（57625/76）达 -65%~-73%。
  - network/multi 的 count 相对本波清洁实测略低于 -20%（P1-5 交互恒在性回退所致）——如实披露，不以后调预算硬凑。
  - 基线重锚**只降不升**（vs 提交前值）；门测两遍 7 passed。
- 故障切换 chaos：切换/三面披露同源/回切/kill-switch 零切换/capability_mismatch 不开冷却/session 绑定 6 用例全过。
- `pnpm vitest run components/chat/pi-observability-panel.test.tsx …` → 面板 6 + continuation 7 + key-completeness 12 + chat-tab 回归 4 全过。
- `pnpm run lint` EXIT=0；`pnpm run typecheck` EXIT=0；`ruff check app/ tests/ scripts/ main.py manage.py` → All checks passed。
- `python scripts/refresh_derived_artifacts.py`（无 --check 全刷新）→ 全量刷新跑通（quality 链 + 快照 + scope 矩阵 + api-docs + generated-artifacts 账本 --update 收敛）；`--check` 复核 → `refresh_derived_artifacts.py --check` 退出码 0（**全部派生文件 fresh ✓**，含 RELEASE_READINESS 自指环按账本不动点迭代收敛）；OpenAPI BREAKING=0（新端点加性；见 `docs/quality/contract-drift-report.json`）。
- 工具注册完整性（回归教训）：批量降档曾致 3 模块「keyword argument repeated」加载失败丢 8 件 → 修复后 `registry 685=pristine 685`、doctor `672 tools / strict 637/672 (94.8%)` 恢复基线值；`test_pi_native_surface.py` 15 passed（strict manifest 双闸零漂移）。
- 回归基线既有失败（非本波引入，pristine `6c8d87af5` 同口径复现）：`test_tool_catalog.py::test_statistics_domain_activates_count_phrasings`（webgis_map_product 经 harness deferred 注册，#715 断言在 deferred 迁移后失效；本波 L1/L3/L4/预算四改动对该查询的可见性逐档扫描均无影响）。
- 纪律：本地串行（并行度 ≤2）；`--no-cov`；不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读，审计全 diff）；结论：**ACCEPT-AFTER-FIXES**（逐条清偿记录 = planning/…/REVIEW.md）
- 计数：P0 ×<n> / P1 ×<n> / P2 ×<n>
- 逐条清偿：P1-1 failback 三重误报 → 披露状态机重构（角色自属 from_model / 主模型降级码抑制 / failback 不归属观察会话），新增 3 用例；P1-2 端点空串事件泄漏 → session_events 严格过滤 + 无归属事件只进全局 total，测试补断言；P1-3 turn_strategy 直调绕过披露 → 披露点下沉 `ModelRouter.route()` 变更检测（全直调方同面覆盖），新增用例；P1-4 摘要保最旧弃最新 → 保尾截断（recent 恒真实最后 ≤16 条），测试补 3 断言；P1-5 两件交互工具回退 tier1（恒在性优先，对齐 propose_plan 纪律），文档措辞改 9 件 + 回退记录，基线重锚后双指标 vs 提交前基线仍全部 ≥20%。P2：#1 去重✅ #2 进程锁✅ #3 docstring 披露✅ #4 口径披露 + CacheBar 视觉钳制✅ #5 既有裁决披露✅ #6 接受（测试同款用法）✅ #7 label 兜底 + issue 去重 + typed exit 3✅ #8 extra=allow 惯例披露✅ #9 弱断言改精确 + 补 4 用例✅
- 未清偿项：无未处理 P0/P1。P2 未逐项改代码的 4 项（#3/#5/#6/#8）均为既有裁决或惯例的如实披露，无行为缺陷。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部加性——新端点/新事件词表/新指标块（`extra="allow"` + TypedDict 只增）；`title/default` 剥离是投影展示面（JSON Schema annotation；服务端 pydantic 校验不受影响；ADR-0237 既有裁决）；tier2 预算下调与 11 件降档改变默认面（自救通道/阶段 preferred 豁免/域激活不变）；bundle v1 读面（`recent`）保留。
- 回滚开关：`TOOL_SCHEMA_TIER2_BUDGET_KB=22`（预算回滚，env 即时）；`MODEL_ROUTER_ENABLED=0`（切换披露整体关闭=零切换零披露）；pi_doctor 两指标读取失败自动 unavailable（无硬依赖）。schema 剥离/降档回滚 = revert 对应 commit（基线文件随 revert 还原）。
- 残余风险：饱和轮默认少 2-3 件 tier2（设计意图，线上路由质量如回退先查此项）；provider_switched 的 session 绑定依赖 runtime context（非 chat_stream 路径 session_id 为空串，如实不归属）；决策摘要 >4096 条截断（`truncated` 披露）。

## Out of Scope

- 不升 vendor pin（v1.9.0/v1.9.1 评估记录于 SENTINEL §7；升 pin 须矩阵 §3 六步 + journey E2E + release notes 甄别）。
- 不动 floor（`v1.5.1`）、不改 `vendor/pi` gitlink、不改 `scripts/build-vendor-pi.sh`。
- 不修 `test_statistics_domain_activates_count_phrasings` 前越权损坏（deferred 注册面归属制图/harness 波次）。
- 不触碰：`index.mjs`、`app/agent_pi_bridge.py`、`app/services/workflow_runtime/**`、atlas、`frontend/lib/i18n/messages.ts`、`frontend/e2e/**`、`quality-e2e.yml`、`production.yml`、`CHANGELOG.md`（并行波次所有权）。
- real-provider nightly arming（`LLM_API_KEY` secret 缺席，仓库管理员动作）。
