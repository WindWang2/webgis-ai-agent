# PR: p5(goal-20261204-p5): vendor Pi v1.7.0→v1.8.0（矩阵 §3 六步正式记录）+ pi.appendUsage() 用量记账 + 构建可重复性（ADR-0326）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P5 ｜ 最新 Pi 结合」（并行波次 p；基线 origin/master d73b0d47d，2026-12-04；前置：哨兵 §3 前瞻扫描 #2352 已落盘 v1.8.0 事实）
- Baseline：`origin/master @ d73b0d47d735975e441d10e9489915fe2d8bd54a`（2026-12-05 执行时实测未前移；与任务书快照比对：无漂移）
- Dedup：open PR #2354/#2355/#2356 文件清单逐一对照（DEDUP_MATRIX.md）；#2354 的 39 文件零触碰（本目标不新增路由、契约快照零漂移）；P4 尚未开 PR（其 `index.mjs` registerTool 投影区 / `scripts/pi_doctor.py` / 矩阵 C20 行本目标零触碰）；ADR 编号按波次共识取 0326

## 根因与证据（Problem Evidence）

1. **pin 落后一个正式版**：上游 v1.8.0（`867444aa6`，2026-12-03 发布，lightweight tag）协议四文档逐字节零 diff（哨兵实测表），宿主可安全升级；新增扩展 API `pi.appendUsage`（`types.ts` +13，`49e0b0065`/#12654）。
2. **构建不可重复**：上游 `packages/ai` build 首段 `generate-models --strict` 裸 fetch 六个在线目录、无超时无重试 —— nvidia 超时致隔离构建 FAIL（哨兵 §3.3 实证）、radius TLS 抖动两次实证（矩阵 §4.6 + 本波次哨兵复跑）；上游无任何跳过开关（`git grep process.env` catalog/ 与 scripts/ 为空；`--data-only` 亦联网）。
3. **pin 变更的安装树陷阱**：v1.8.0 `packages/durable` 新增外部依赖 `@earendil-works/pi-images@0.1.1`；旧 `node_modules`（v1.7.0 lockfile 产物）+ 现脚本「node_modules 存在即跳过安装」→ durable TS2307 构建失败（本波次首次 v1.8.0 构建实证，`/tmp` 证据留档于 LEDGER 第 3 轮）。
4. **用量观测缺口**：`entry_appended`（vendor UsageEntry 事件；cache_warm 自 v1.7.0 即到达）被 `pi_event_mapper.KNOWN_UNMAPPED_EVENTS`（:152）静默跳过；`git grep appendUsage|usage_ledger` 在 app/services/chat 与 app/lib/harness 零命中；`GET /chat/sessions/{id}/runtime` 无用量投影。
5. **契约隔离缺口**：`test_deployed_bundle_loads_extension_without_builder_dependencies` 直读主仓 `REPO_ROOT/vendor/pi/...`（哨兵注 2），哨兵隔离目录下跨版本读错内容。

## 改动清单（Architecture & Files）

- **WP1 升级**：gitlink `fb0fe8235` → `867444aa6`（mode 160000 保持）；矩阵 §3 六步勾选（逐项证据 = SENTINEL 新节）+ §5 pin 表行 + 头注；floor `PI_MIN_VENDOR_TAG=v1.5.1` **维持不动**（D1：唯一 v1.8.0-only 面 appendUsage 已按 feature 门控）。
- **WP2 构建可重复性**（`scripts/build-vendor-pi.sh` 重写）：默认缓存路径 `vendor-build-cache/models/<agg-sha16>`（sha256 校验 + seed → 上游官方 `build:offline` 通道，零联网）；缓存缺失 → 8s 有界探针 → 在线构建一次 → 收割缓存；断网缺缓存 → exit 1 并打印「模型目录不可用：请联网构建一次或放置缓存」；`--refresh-models`/`PI_VENDOR_MODEL_DATA_ONLINE=1` 显式联网；lockfile 过期自动 `npm ci`；`.build-manifest.json` 增 `model_data_mode/model_data_cache_key`；`scripts/pi_upstream_sentinel.py` 隔离构建前播种宿主缓存（缓存是 gitignored，clone 天然缺失——否则哨兵每次赌在线目录可用性）。
- **WP3 用量记账**：新 `app/extensions/webgis-tools/usage_recorder.mjs`（能力探测/完整 Usage 形状校验/usageKey 幂等/never-throw；vendor 无校验无幂等——坏账会在 usage-totals 聚合炸出）+ `index.mjs` import/注册区 3 行（不触 registerTool 投影区）；新 `app/services/chat/pi_usage_ledger.py`（闭合词表 `usage_recorded`/`usage_unknown`/`usage_recorder_unavailable`；per-session LRU ≤64 + entry-id 幂等环 ≤512）；`pi_event_mapper` 摘除 `entry_appended` 静默跳过 → 闭合词表事实块（纯函数；不入 SSE）+ 进程台账；`continuation_checkpoint` usage 块（compaction 块同款向前携带）+ bridge drain 双挂点；`GET /chat/sessions/{id}/runtime` `continuation.last_usage` 加性字段（Dict[str,Any]，OpenAPI/字段快照零漂移，ADR-0319 同款）；`pi_compat` 能力位 `EXTENSION_USAGE_API` min v1.8.0（唯一映射点）。
- **WP4 契约隔离**：deployed-bundle 测试经 `pi_vendor_identity().vendor_dir`（`PI_VENDOR_DIR` 优先）；扩展按**目录**部署断言（Dockerfile.prod `COPY app/ ./app/`——伴生 usage_recorder.mjs 随目录整体到位；node_modules=jiti 白名单断言不变）。
- **WP5 文档**：新 `docs/adr/0326-*.md`（Status: 已实现）；`docs/PI_UPSTREAM_SENTINEL.md` 新节「v1.7.0 → v1.8.0 正式升级记录」；`docs/PI_RUNTIME_CONTRACT.md` §16 用量记账段；矩阵头/§3/§5。
- 新增：`usage_recorder.mjs`、`pi_usage_ledger.py`、`tests/test_build_vendor_pi_script.py`、`tests/unit/chat/test_pi_usage_ledger.py`、`docs/adr/0326-*.md`、`planning/GOAL-20261204-P5-PI-V180-UPGRADE-USAGE/**`
- 修改：`vendor/pi`（gitlink）、`scripts/build-vendor-pi.sh`、`scripts/pi_upstream_sentinel.py`（缓存播种）、`pi_event_mapper.py`、`continuation_checkpoint.py`、`agent_pi_bridge.py`（两处 +15 行挂点）、`session_model_views.py`（加性投影）、`pi_compat.py`（+2 能力位行）、`index.mjs`（3 行）、`test_pi_vendor_contract.py`、`test_pi_vendor_capability_snapshot.py`、两份文档、`.gitignore`（+2 行）

## 验证命令与输出摘要（Test Evidence）

- `bash scripts/build-vendor-pi.sh`（联网）→ **EXIT=0**（staleness 自动 npm ci + 在线构建 + 缓存收割 key `3f775249b6724b8b`，manifest `model_data online`）
- `NODE_OPTIONS=--require <fetch-block-preload> bash scripts/build-vendor-pi.sh`（fetch 全量必败的断网模拟）+ 缓存命中 → **EXIT=0**（`model-data cache hit ... zero network`）
- 同断网模拟 + 缓存缺失 → **EXIT≠0** 且 stderr 打印「模型目录不可用：请联网构建一次或放置缓存」
- `pytest tests/test_build_vendor_pi_script.py` → **7 passed ×2 遍**（缓存命中零联网/缺缓存断网非零退出/联网收割/坏缓存诚实失败/过期安装树自动 ci/未知参数拒绝/bash -n）
- `python scripts/pi_doctor.py` → **EXIT=0 六域全 PASS**：`vendor PASS pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; version 1.8.0 (entry_probe); manifest consistent; capabilities 17/17`（v1.7.0 基线为 16/16）
- `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py --no-cov` → **23 passed**（22 既有 + 新增 appendUsage 类型声明回归；deployed-bundle 修正后）×2 遍
- `PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_stub_llm_journeys.py --no-cov` → **1 passed** ×2 遍
- `pytest tests/unit/chat/test_pi_usage_ledger.py` → **6 passed ×2 遍**；受影响回归集（chat/ + compaction/continuation/bridge/v16x/能力快照）**99 passed**
- 哨兵：`python scripts/pi_upstream_sentinel.py --from v1.7.0 --to v1.8.0` → 隔离构建 PASS（缓存播种，离线通道）+ doctor 六域 PASS + 两份契约（结果见 SENTINEL_V180.md 落盘）
- `ruff check app/ tests/ scripts/ main.py manage.py` → **exit 0**
- 字段契约闸（`test_field_contract.py`）：**继承基线红** —— 干净 `origin/master` 临时 worktree 同口径复测**同败**（9 个端点新增与本目标无关：map-comparison/workflows/model-authoring 域，均非本目标产物；本目标未新增路由、未触 `tests/quality/snapshots/*`——`git diff origin/master -- <snapshots>` 为空）。该闸回绿归 P1 PR #2356（"master 门禁回绿…字段契约快照"）；本目标合并后如基线已绿，本闸零漂移直接通过。
- 纪律：本地串行（构建/哨兵/doctor/契约逐个）；`--no-cov`；不等线上 CI；关键 Oracle 两遍一致。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 subagent（与实现者不同上下文）；结论：<待 review 后填>
- 计数：<待填>
- 逐条清偿：<待填>
- 未清偿项：<待填>

## 风险与回滚（Compatibility & Rollback）

- 兼容性：API 纯加性（`continuation.last_usage` 新键；无路由变更/无 schema 变更/无 DB 迁移）；协议零消费变更（四文档零 diff）；扩展侧对 v1.7.0 能力探测 no-op。
- 回滚：gitlink 回 `fb0fe8235` + `bash scripts/build-vendor-pi.sh --reinstall` + doctor/契约复跑（floor 不动）；用量链路自动降级（能力位 unsupported、cache_warm 仍入台账、扩展探测 no-op）；构建脚本回滚 = revert 单 commit（缓存目录 gitignored 可整体删除）。
- 残余风险：缓存模式下模型目录冻结在缓存时刻（新模型不出现；运行时不读网络目录，无会话行为影响）；联网刷新用 `--refresh-models`。

## Out of Scope

- registerTool 投影区 / `app/tools/**` / `scripts/pi_doctor.py` / 矩阵 C20 行（P4）；`workflow_runtime/**`、`frontend/**`（P3）；`atlas_batch/**`（P2）；`CHANGELOG.md`、`README.md`、既有 ADR（P1）；#2354 的 39 文件。
- `usage_recorder_unavailable` stderr 诊断行的 typed 投影（C25 分类器扩展，后续 PR）；webgis 扩展首个带外模型调用接入 `recordUsage`（当前无调用点——管道就绪，活数据路径 = vendor cache_warm 条目）。
- 线上 CI 观察与合并（本 PR 不合并、不等 CI）。
