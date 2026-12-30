# Pi 上游版本哨兵报告与运行基线（WP4）

> **边界声明**：本文件为 [`scripts/pi_upstream_sentinel.py`](../scripts/pi_upstream_sentinel.py) 的独立哨兵说明与前瞻扫描落盘文档；**不修改 [`docs/PI_UPSTREAM_COMPAT_MATRIX.md`](PI_UPSTREAM_COMPAT_MATRIX.md)**，**不修改 `vendor/pi` gitlink pin（`v1.7.0` / `fb0fe823539f6d04850f6e34748c01f01f212e1f`）**，**不修改协议底线 `PI_MIN_VENDOR_TAG`（`v1.5.1`）**。

## 1. 哨兵工具用法

[`scripts/pi_upstream_sentinel.py`](../scripts/pi_upstream_sentinel.py) 用于在不污染工作区 `vendor/pi` gitlink 与构建产物的前提下，对任意 `--from <tag> --to <tag|rev>` 执行矩阵 §3 / §4.6 规定的标准化检查并生成 Markdown 报告：

```bash
python scripts/pi_upstream_sentinel.py --from v1.7.0 --to v1.7.0 --output <path>
python scripts/pi_upstream_sentinel.py --from v1.7.0 --to main   --output <path>
```

可选参数：`--skip-build`（仅输出 diff 与域统计，构建/诊断/契约步骤诚实标为 `SKIPPED` 且不勾选完成）、`--timeout-build <sec>`（默认 `600`）、`--timeout-tests <sec>`（默认 `600`）。

执行流水线固定包含五段（在 `TemporaryDirectory` 隔离克隆中串行执行，失败/跳过绝不静默标绿）：

1. **协议四文档逐字节 Diff**：比对 `packages/coding-agent/docs/` 下 `json.md`、`rpc.md`、`rpc-commands.md`、`rpc-extension-ui.md` 的字节数、增删行数与 0-byte 一致性（矩阵 §4.6 口径）。
2. **上游变更域分布**：统计领先提交数与总变更文件数，按 6 个路径桶（`protocol_docs`、`coding_agent_rpc`、`coding_agent_core_ext`、`coding_agent_other`、`pi_ai_agent_codemode_schema`、`apps_and_other`）归类统计（空桶在报告表中省略），并单独列出 `modes/rpc`、`agent-session*`、`extensions/types.ts`、`package.json` 等关键宿主关注文件。
3. **隔离目录构建 + 诊断 + 契约测试**：串行 checkout 目标 rev → `bash scripts/build-vendor-pi.sh` → `python scripts/pi_doctor.py --json` → `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py --no-cov`。
   - **注 1（`vendor=WARN` 口径）**：当 `--to` 指向非主仓 gitlink pin 的上游提交（例如 `main`）时，隔离目录中 `pi_doctor.py` 的 `vendor` 域报告 `WARN`（反映隔离 checkout 与主仓 pin 不一致）；其余五域（`build` / `extension` / `surface` / `rpc` / `env`）均针对隔离产物真实执行。
   - **注 2（既有契约隔离限制）**：既有契约测试 [`tests/integration/test_pi_vendor_contract.py`](../tests/integration/test_pi_vendor_contract.py#L696-L700) 中 `test_deployed_bundle_loads_extension_without_builder_dependencies` 直接读取主仓 `REPO_ROOT / "vendor/pi/packages/coding-agent/package.json"` 与 `node_modules/jiti` 而未读取 `PI_VENDOR_DIR`，该部分跨版本元数据校验属范围外既有约束（未改该契约测试）。
4. **四栏裁决草稿（矩阵 §4 口径）**：生成「已消费协议 / 新能力 / 破坏性变化 / 项目策略」四栏评估草稿。
5. **矩阵 §3 升级评估六步勾选**：逐项核验 §3 六步状态；第 4 步 `PI_JOURNEY_E2E=1` 默认未执行保留 `[ ]`；第 5 步仅在协议四文档全零 diff 且 `coding_agent_core_ext` / `watch_files` 均零变更时自动勾选 `[x]`，否则保留 `[ ]` 待人工对照 C 项逐一复核。

---

## 2. 基线自比对实证：`v1.7.0` → `v1.7.0`

- **实测时间 (UTC)**：`2026-12-03T16:35:26Z`
- **解析结果**：`v1.7.0` (`fb0fe823539f6d04850f6e34748c01f01f212e1f`) → `v1.7.0` (`fb0fe823539f6d04850f6e34748c01f01f212e1f`)
- **协议四文档 Diff**：`json.md` (`11106` B)、`rpc.md` (`9459` B)、`rpc-commands.md` (`21688` B)、`rpc-extension-ui.md` (`6174` B) **全零逐字节 diff**（0 commits，0 files）。
- **隔离构建 / 诊断 / 契约**：
  - `build-vendor-pi.sh`：`PASS`（exit `0`，`62.22s`，`PASS (bundle ready)`）
  - `pi_doctor.py --json`：`PASS`（exit `0`，`18.77s`，`vendor=PASS, build=PASS, extension=PASS, surface=PASS, rpc=PASS, env=PASS (mode=native)`）
  - 两份契约测试：`PASS`（exit `0`，`153.07s`，`22 passed, 2 warnings in 150.21s`）
- **自比对结论**：基线一致性成立，哨兵脚本零误报；另实测 `--skip-build` 正确标为 `SKIPPED` 且第 1–3、6 步保持 `[ ]`。

---

## 3. 前瞻扫描报告：`v1.7.0` → `main`

- **实测时间 (UTC)**：`2026-12-03T16:50:13Z`
- **`--from` 解析**：`v1.7.0` → `fb0fe823539f6d04850f6e34748c01f01f212e1f`
- **`--to` 解析**：`main` → `5b9dd6c955b9b2d49e2884aa6cdebc44a42b16e2`（`describe=v1.8.0-58-g5b9dd6c95`，目标 rev 本身无 release tag；祖先链路含 `v1.8.0` / `867444aa6`）
- **当前仓库 gitlink pin**：`fb0fe823539f6d04850f6e34748c01f01f212e1f`（**未修改**）
- **当前协议 floor (`PI_MIN_VENDOR_TAG`)**：`v1.5.1`（**未修改**）
- **元数据对照**：`coding-agent` `1.7.0` → `1.8.0`；`engines.node` `>=22.19.0` → `>=22.19.0`；`typescript` `7.0.2` → `7.0.2`

### 3.1 协议四文档逐字节 Diff

| 文档 | from bytes | to bytes | 状态 | +行 | -行 | 变更总行数 |
|---|---:|---:|---|---:|---:|---:|
| `packages/coding-agent/docs/json.md` | 11106 | 11106 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc.md` | 9459 | 9459 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-commands.md` | 21688 | 21688 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-extension-ui.md` | 6174 | 6174 | 0-byte diff (一致) | 0 | 0 | 0 |

> **结论**：`packages/coding-agent/docs/{json,rpc,rpc-commands,rpc-extension-ui}.md` **全零逐字节 diff**，`packages/coding-agent/src/modes/rpc` 源码亦无变更。

### 3.2 上游变更域分布与关键宿主关注提交

- **领先提交数**：`1426` commits；总变更文件数：`2346`（按 6 域统计规则归类，本次仅以下 4 域非零；`protocol_docs` 与 `coding_agent_rpc` 均为空）：

| 域 | 文件数 | +行 | -行 |
|---|---:|---:|---:|
| `apps_and_other` | 2163 | 292729 | 13531 |
| `coding_agent_core_ext` | 24 | 608 | 201 |
| `coding_agent_other` | 86 | 2858 | 414 |
| `pi_ai_agent_codemode_schema` | 73 | 1494 | 824 |

关键宿主关注路径（5 个，均位于 `v1.7.0..v1.8.0` 链路；`v1.8.0..main` 的 58 个提交未修改 `src/core/` / `docs/` / `package.json`）：

- `packages/coding-agent/package.json` (`+9 / -8`)：`867444aa6` `Release v1.8.0`、依赖更新与模型目录调整
- `packages/coding-agent/src/core/agent-session-runtime.ts` (`+14 / -5`)：`9063e9d1f` 保留自定义 session directory（`#12702`）
- `packages/coding-agent/src/core/agent-session.ts` (`+88 / -51`)：`c0b022eb1` 并发 prompt 入队竞态修复（`#12708`）、`49e0b0065` 扩展用量记录 API `pi.appendUsage()`、`12a7ca7ee` 树导航摘要修复（`#12577`）（注：`402b2134e` `#12701` 终端丢失退出清理改动位于 `coding_agent_other` 下的 `crash-log.ts` 与 `interactive-mode.ts`）
- `packages/coding-agent/src/core/extensions/types.ts` (`+13 / -0`)：`49e0b0065` 增加 `pi.appendUsage()` 类型声明
- `packages/coding-agent/src/core/session-manager.ts` (`+32 / -17`)：`12a7ca7ee` 树导航选择 prompt 摘要修复等

### 3.3 隔离目录构建 + `pi_doctor` + 两份契约测试实测

| 步骤 | 结果 | 退出码 | 耗时(s) | 摘要 |
|---|---|---:|---:|---|
| 隔离构建 (`build-vendor-pi.sh`) | PASS | 0 | 32.83 | PASS (bundle ready) |
| 诊断 (`pi_doctor.py --json`) | PASS | 0 | 18.04 | `vendor=WARN, build=PASS, extension=PASS, surface=PASS, rpc=PASS, env=PASS (mode=native)` |
| 两份契约测试 (`vendor_contract` + `coercion_golden`) | PASS | 0 | 141.82 | `22 passed, 2 warnings in 140.12s (0:02:20)` |

> **上游非离线构建观察**：在一次中间复测（`2026-12-03T16:36:41Z`）中，上游 `@earendil-works/pi-ai@1.8.0` 的 `npm run build` 触发 `npm run generate-models`（`node catalog/generate.ts --strict`）访问外部 `integrate.api.nvidia.com` 超时/失败，导致隔离构建退回 `FAIL`（连带 `doctor` 与契约标红/blocked）；随后在 `16:50:13Z` 复跑成功。若后续考虑升级至 `v1.8.0+`，须注意其构建过程默认依赖外网模型目录抓取的非纯离线风险。

### 3.4 四栏裁决草稿（矩阵 §4 口径）

| 栏位 | 裁决草稿 |
|---|---|
| **已消费协议** | 协议四文档（`json.md` / `rpc.md` / `rpc-commands.md` / `rpc-extension-ui.md`）**全零逐字节 diff**；`modes/rpc` 源码亦无变更。 |
| **新能力** | 上游 `main` 领先 `v1.7.0` 1426 commits（已包含 `v1.8.0` tag 及其后 58 commits），宿主关注文件包括 prompt 入队修复 (`#12708`)、自定义 session directory 修复 (`#12702`) 与 `pi.appendUsage()` (`49e0b0065`) 等；**当前未消费任何未发布 API**。 |
| **破坏性变化** | `engines.node` 维持 `>=22.19.0`，`typescript` 维持 `7.0.2`；隔离构建 **PASS**（`bundle ready`，注：`pi-ai@1.8.0` 构建链含外网 `generate-models`）；两份契约测试 **22 passed**；未见协议四文档破坏性变化。 |
| **项目策略** | **保持现有 pin（`v1.7.0` / `fb0fe8235`）与 floor（`v1.5.1`）不变**：`main`（`5b9dd6c95`）为未发布 rev，严格遵守矩阵 §3 第 6 条「未发布前不升 pin / 不消费未发布 API」。若后续团队决定评估升级至正式 release tag `v1.8.0`，应单独开启升级 PR、排查 `generate-models` 离线构建策略并补跑 §3 第 4 步 `PI_JOURNEY_E2E=1` 与兼容矩阵更新。 |

### 3.5 矩阵 §3 升级评估六步勾选

- [x] 1. 隔离目录 checkout `main` (`5b9dd6c95`) → `bash scripts/build-vendor-pi.sh`（`PASS (bundle ready)`）
- [x] 2. `python scripts/pi_doctor.py`（`vendor=WARN, build=PASS, extension=PASS, surface=PASS, rpc=PASS, env=PASS (mode=native)`）
- [x] 3. `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py`（`22 passed, 2 warnings in 140.12s (0:02:20)`）
- [ ] 4. `PI_JOURNEY_E2E=1 ... test_pi_stub_llm_journeys.py`（未在哨兵默认路径执行；进入升级 PR 前补跑）
- [ ] 5. 对照 C1–C26 协议文档与源码 diff 复核（四文档 0-byte diff=True；`coding_agent_core_ext` 有 24 个文件变更（含 5 个关键宿主路径），待对照 C 项逐一复核）
- [x] 6. 发布守卫：未发布 rev 禁止升 pin，已保持 `v1.7.0` 与 floor `v1.5.1`
---

## 4. 正式升级记录：`v1.7.0` → `v1.8.0`（ADR-0326，goal-p5-pi-v180-upgrade-usage-20261204）

> 执行时间（本机）：2026-12-04/05；基线 origin/master `d73b0d47d`；worktree
> `wt-20261204-p5`；升级 commit：gitlink `fb0fe8235` → `867444aa6`（mode
> 160000 保持）。哨兵流水线报告（--from v1.7.0 --to v1.8.0，含缓存播种）
> 见 `planning/GOAL-20261204-P5-PI-V180-UPGRADE-USAGE/SENTINEL_V180.md`。

### 4.1 矩阵 §3 六步逐项证据

- [x] **1. gitlink 切 `867444aa6` → `bash scripts/build-vendor-pi.sh`**：三情形全绿——
  - 联网：EXIT=0（lockfile 过期守卫自动 `npm ci` → 在线构建 → 缓存收割 key `3f775249b6724b8b`；manifest `model_data online`）；
  - 断网+缓存命中：EXIT=0（`NODE_OPTIONS=--require <fetch-block 预载>` 把全局 fetch 置为必败的反证口径下走缓存离线通道：`model-data cache hit ... (sha256-verified; model-data segment offline …)` + 官方 `build:offline` 链；零联网指 model-data 段——安装树过期时 lockfile 守卫的 npm ci 仍可能联网，属 D3 预期）；
  - 断网+缓存缺失：EXIT=1 且 stderr 打印「模型目录不可用：请联网构建一次或放置缓存」（诚实失败，无占位数据）。
- [x] **2. `python scripts/pi_doctor.py`**：EXIT=0 **六域全 PASS 零 WARN**——
  `vendor PASS pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; version 1.8.0 (entry_probe); manifest consistent; capabilities 17/17`；
  `build PASS rpc entry ready (bundle); node v24.21.0`；`extension PASS loads clean; registers 2 tools`；
  `surface PASS 668 tools; native 7/7; strict_ratio=456/668 (68.3%)`；
  `rpc PASS handshake/turn/settled ok`（事件词表全量 10 事件，`agent_settled` 终判无漂移）；`env PASS`。
- [x] **3. 两份契约测试**：`test_pi_vendor_contract.py` + `test_pi_schema_coercion_golden.py` →
  **23 passed**（22 既有全绿 + 新增 `test_v180_extension_types_declare_append_usage`；
  含 deployed-bundle 隔离口径修正后复跑）。哨兵隔离目录口径（`PI_VENDOR_DIR` +
  宿主缓存播种 `cache seeded key 3f775249b6724b8b` → 离线构建 14.88s）同样
  **23 passed**（隔离构建/doctor/契约三段全 PASS）。
- [x] **4. `PI_JOURNEY_E2E=1` stub 旅程**：`test_pi_stub_llm_journeys.py` → **1 passed**。
- [x] **5. 对照 C 项逐一复核**：C1–C32 **保持零漂移**（协议四文档逐字节零 diff +
  `modes/rpc` 零变更，哨兵流水线复跑确认；`agent-session.ts` 的 +88/−51 全部落在本波次消费/记账面，见 4.3）。
- [x] **6. 发布守卫**：`v1.8.0` = 正式 release tag（`867444aa6`，无 prerelease/draft；
  `git cat-file -t v1.8.0` = commit 即 lightweight tag 直指）；零未发布 API 消费
  （`main` = `5b9dd6c95` = `v1.8.0-58` 仍不 pin）。

### 4.2 上游变更域分布（哨兵实测）

`v1.7.0..v1.8.0` 1368 commits / 2314 files；`protocol_docs` 与 `coding_agent_rpc`
两域 **零变更**；`coding_agent_core_ext` 24 files（+608/−201）—— 关键宿主关注
5 路径：`extensions/types.ts` (+13/−0，appendUsage)、`agent-session.ts`
(+88/−51)、`session-manager.ts` (+32/−17)、`agent-session-runtime.ts`
(+14/−5)、`coding-agent/package.json` (+9/−8)。

### 4.3 四栏裁决（矩阵 §4 口径）

| 栏位 | 裁决 |
|---|---|
| **已消费协议** | 协议四文档（json/rpc/rpc-commands/rpc-extension-ui）**逐字节零 diff**；`modes/rpc` 零变更 → C1–C10 wire/事件词表/disposition、C17/C18/C21 生命周期、C23 compaction、C24 provider 可观测、C25/C26 全保持。 |
| **新能力（本仓消费）** | **C33（consume）**：`pi.appendUsage()` —— 扩展侧 `usage_recorder.mjs` 记录管道（能力探测+形状校验+幂等）+ 宿主 `pi_usage_ledger` 台账（entry_appended 透传通道；cache_warm 自 v1.7.0 起活数据）+ 检查点 usage 块 + runtime `continuation.last_usage`；能力位 `EXTENSION_USAGE_API`（min v1.8.0，快照 16→17 项）。 |
| **破坏性变化（评估不触及本仓消费面）** | **C34（compatible）**：并发 prompt 入队竞态修复 #12708（宿主 prompt 串行边界发送，无行为依赖）；**C35（no-consumer）**：树导航摘要修复 #12577（interactive UI）、自定义 session directory 保留 #12702（宿主不用自定义 session 目录）、catalog 漂移与依赖更新（宿主 models.json 显式 pin + openai-completions 自建端点；构建期新增 `@earendil-works/pi-images@0.1.1` 外部依赖 —— 已由 lockfile 过期守卫结构化消化）。 |
| **项目策略** | **升级 pin v1.7.0 → v1.8.0**（`867444aa6`）；floor **维持 v1.5.1**（唯一 v1.8.0-only 面已 feature 门控，见 4.4）；构建可重复性同步落地（官方 `build:offline` 通道 + `vendor-build-cache/models` + lockfile 过期守卫，ADR-0326 §2）。 |

### 4.4 floor 决策：`PI_MIN_VENDOR_TAG` 维持 `v1.5.1`

依据（ADR-0326 D1）：①v1.8.0 协议面零新增（四文档零 diff）——floor 是「已消费
协议的最低下限」，无上调事由；②唯一 v1.8.0-only 的 `pi.appendUsage` 已按
feature 门控消费（扩展能力探测 + 宿主能力位），v1.7.0 checkout 经
`PI_VENDOR_DIR` 仍可用且 `last_usage` 诚实披露 `usage_recorder_unavailable`；
③能力快照边界由契约测试锁定（v1.7.0 → `unsupported_names()` 含
`extension_usage_api`；v1.8.0 → 17/17）。**不为了上调而上调。**

### 4.5 哨兵工具适配（本波次）

- `_seed_model_data_cache`：隔离克隆构建前播种宿主 model-data 缓存（缓存是
  gitignored，`git clone` 天然缺失；不播种则哨兵每次都要赌六个在线目录的
  可用性 —— radius TLS 抖动已在矩阵 §4.6 与本波次两次实测）。宿主无缓存时
  如实 skip 并走在线路径（诚实降级，不掩盖）。
- 哨兵报告落盘：`planning/GOAL-20261204-P5-PI-V180-UPGRADE-USAGE/SENTINEL_V180.md`。

## 5. 前瞻扫描报告：`v1.8.0` → `main`（2026-12-07，ADR-0335 WP8）

复跑命令：`python scripts/pi_upstream_sentinel.py --from v1.8.0 --to main
--output planning/GOAL-20261207-P5-PI-STRICT-PRECISION-TREE-RESTORE-COVERAGE/SENTINEL_REPORT.md`。
**pin 与 floor 未动**：gitlink 保持 `867444aa6`（v1.8.0），`PI_MIN_VENDOR_TAG`
保持 `v1.5.1`（本节为前瞻记录，不构成升级决议 —— 矩阵 §3 第 6 条）。

- **`--to` 快照**：`main` = `ba1fcafef`（`v1.8.0-834-gba1fcafef`，无正式
  release tag —— 未发布 rev，禁止升 pin）；`coding-agent` 元数据 `1.8.0` →
  `1.8.0`、`engines.node`/`typescript` 均无漂移。
- **协议四文档（json/rpc/rpc-commands/rpc-extension-ui）逐字节全零 diff**；
  `modes/rpc` 零变更 —— 已消费协议面（C1–C26/C33）零漂移。
- 上游领先 834 commits / 2526 files；宿主关注路径仅两处小变更：
  `agent-session.ts`（+2/−1）、`extensions/types.ts`（+3/−3），归属待正式
  release notes 发布后甄别（当前均为未发布候选，本仓不消费未发布 API）。
- **隔离验证三步全 PASS**：隔离构建（rc=0，bundle ready，缓存播种命中）→
  `pi_doctor --json`（vendor=WARN 为隔离 checkout tag 漂移的预期披露，其余
  五域 PASS）→ 两份契约测试（23 passed / 144s）。
- **四栏裁决草稿**：已消费协议 = 零漂移；新能力 = 待发布后甄别；破坏性 =
  未触及本仓消费面；项目策略 = **不升 pin、不动 floor**。

## 6. 前瞻扫描报告：`v1.8.0` → `main`（2026-12-09，GOAL-20261209-P5 / ADR-0337 WP6）

复跑命令：`python scripts/pi_upstream_sentinel.py --from v1.8.0 --to main
--output planning/GOAL-20261209-P5-PI-ELIGIBILITY-PRECISION-RESTORE-ENTRY-PORTABLE-SESSION/SENTINEL_REPORT.md`。
**pin 与 floor 未动**：gitlink 保持 `867444aa6`（v1.8.0），`PI_MIN_VENDOR_TAG`
保持 `v1.5.1`（本节为前瞻记录，不构成升级决议 —— 矩阵 §3 第 6 条）。

- **`--to` 快照**：`main` = `1d72819de`（`v1.8.0-1513-g1d72819de`，无正式
  release tag —— 未发布 rev，禁止升 pin）；`coding-agent` 元数据
  `1.8.0` → `1.8.0`、`engines.node`/`typescript` 均无漂移。
- **协议四文档（json/rpc/rpc-commands/rpc-extension-ui）逐字节全零 diff**；
  `modes/rpc` 零变更 —— 已消费协议面（C1–C26/C33）零漂移。
- 上游领先 1513 commits / 3263 files；宿主关注路径仅两处小变更：
  `agent-session.ts`（+2/−1）、`extensions/types.ts`（+10/−58），归属待
  正式 release notes 发布后甄别（当前均为未发布候选，本仓不消费未发布 API）。
- **隔离验证三步全 PASS**（缓存播种 `3f775249b6724b8b` 命中）：隔离构建
  （rc=0，15.37s，bundle ready）→ `pi_doctor --json`（vendor=WARN 为隔离
  checkout tag 漂移的预期披露，其余六域 PASS 含 continuation）→ 两份契约
  测试（23 passed / 136.51s）。
- **四栏裁决草稿**：已消费协议 = 零漂移；新能力 = 待发布后甄别；破坏性 =
  未触及本仓消费面；项目策略 = **不升 pin、不动 floor**。
- **上游无 v1.9.0**（`git -C vendor/pi tag --sort=-creatordate` 最新仍
  `v1.8.0`，2026-12-10 实测）→ 本波无 §3 六步升级评估义务；下一步评估
  触发条件 = 上游发布正式 release tag。

## 7. 前瞻扫描 + v1.9.0/v1.9.1 六步评估（2026-12-12，GOAL-20261210-P5 / ADR-0339 WP7）

复跑命令（报告落 `planning/GOAL-20261210-P5-PI-OBSERVABILITY-CACHE-SCHEMA-SLIMMING/`）：
`python scripts/pi_upstream_sentinel.py --from v1.8.0 --to main
--output …/SENTINEL_REPORT.md`；
`… --from v1.8.0 --to v1.9.0 --output …/SENTINEL_REPORT_V190.md`；
`… --from v1.9.0 --to v1.9.1 --output …/SENTINEL_REPORT_V191.md`。
**pin 与 floor 未动**：gitlink 保持 `867444aa6`（v1.8.0），`PI_MIN_VENDOR_TAG`
保持 `v1.5.1`（本节为评估记录，不构成升级决议 —— 矩阵 §3 第 6 条）。

- **触发条件成立**：§6 记录的「下一步评估触发条件 = 上游发布正式
  release tag」已满足 —— 上游已发布 `v1.9.0`（`1a6ac0bd5`）与
  `v1.9.1`（`85d8aa110`）；`main` = `ddae3d4d0`（`v1.9.1-177`，未发布
  rev，禁止升 pin）。
- **模型目录漂移信号（WP6 工作流的监视对象）**：上游聚合器
  `packages/ai/src/models.generated.ts` 的 sha256-16 已从 pin 的
  `3f775249b6724b8b` 变为 `843110b7616ae3bb`（v1.9.x 起）—— 即上游
  模型目录已漂移；本仓 pin 内目录未变（本地
  `scripts/model_catalog_drift_check.py` 实测 NO DRIFT）。
- **六步评估（矩阵 §3，隔离执行，不切 gitlink）**：

  | 步骤 | v1.9.0 | v1.9.1 |
  |---|---|---|
  | 1. 隔离 checkout + `build-vendor-pi.sh` | **FAIL**（rc=1：`generate-models` 在线拉 models.dev `UND_ERR_CONNECT_TIMEOUT` —— **网络超时**，非上游代码失败；新聚合器键 `843110b7616ae3bb` 无宿主缓存可播种） | **PASS**（rc=0，bundle ready，29.5s） |
  | 2. `pi_doctor --json` | FAIL（build 域连坐；其余域 PASS） | PASS（六域 PASS） |
  | 3. 两份契约测试（vendor_contract + coercion_golden） | blocked（build 失败连坐） | **23 passed / 137s** |
  | 4. `PI_JOURNEY_E2E=1` stub 旅程 | 未执行（升 pin 前补跑义务） | 未执行（升 pin 前补跑义务） |
  | 5. C 项对照 | 协议四文档（json/rpc/rpc-commands/rpc-extension-ui）**逐字节零 diff**，`modes/rpc` 零变更；宿主关注路径 `agent-session.ts` / `extensions/types.ts` 有变更（+1539 commits 规模），待升级 PR 逐项甄别 | 同左（v1.9.0→v1.9.1 又 131 commits，同两文件） |
  | 6. 发布守卫 | v1.9.0 = 正式 release tag；本仓不消费未发布 API、不升 pin | 同左 |

- **四栏裁决草稿**：已消费协议 = 零漂移（四文档逐字节一致）；新能力 =
  待升级 PR 按 release notes 甄别（v1.9.x 变更集中在
  agent-session/extensions 类型面，未触协议文档）；破坏性 = 未触发
  （engines/typescript 无漂移）；项目策略 = **不升 pin（`867444aa6`）、
  不动 floor（`v1.5.1`）**。
- **升级建议（记录性，非决议）**：若未来升级，直接评估 **v1.9.1+**
  （跳过 v1.9.0 单独验证义务不可免 —— 本次 v1.9.0 构建失败是评估环境
  网络超时，不能据此断言 v1.9.0 不可构建；升级 PR 须在缓存播种
  `843110b7616ae3bb` 后复跑第 1–4 步）。

## 8. 前瞻扫描 + v1.10.0 六步评估（2026-12-13，GOAL-20261212-P5 / ADR-0342 WP7）

> 工具：`scripts/pi_upstream_sentinel.py`（隔离克隆，串行；报告原文见
> `planning/GOAL-20261212-P5-PI-SESSION-FORK-ATTRIBUTION-ADAPTIVE-TIER2/
> sentinel-v1.8.0-to-main-20261213.md` 与
> `sentinel-v1.8.0-to-v1.10.0-20261213.md`）。pin（`867444aa6` / v1.8.0）
> 与 floor（`v1.5.1`）**均不变**。

### 8.1 上游事实（2026-12-13 实测）

- 已发布 tag：v1.9.0 / v1.9.1（12-10 已评估，§7）→ **v1.10.0**（本波新
  评估，隔离 checkout `23b38e60d`）；`main` = `cd45ff1aa`，领先 v1.8.0
  **2004 commits**（均为未发布候选 + v1.9.x/v1.10.0 已发布段）；
- **协议四文档（json/rpc/rpc-commands/rpc-extension-ui）逐字节零 diff**
  （v1.8.0 → main 与 v1.8.0 → v1.10.0 双向实测一致）；`modes/rpc` 源码
  无变更；
- 关键宿主关注文件有变更：`packages/coding-agent/package.json`
  （`engines.node >= 22.19.0`、`typescript 7.0.2`）、
  `core/agent-session.ts`、`extensions/types.ts`（main 面待 release
  notes 对照 C 项逐一甄别）。

### 8.2 隔离验证实测

| 步骤 | v1.8.0 → main | v1.8.0 → v1.10.0 |
|---|---|---|
| 1. 隔离构建 | PASS（rc=0, bundle=ready） | PASS（rc=0, bundle=ready） |
| 2. pi_doctor | vendor=WARN（隔离 checkout 与主仓 pin 不一致的预期口径）+ build/extension/surface/rpc/env/continuation 全 PASS | 同左（全 PASS） |
| 3. 契约测试 | 23 passed | 23 passed |
| 4. PI_JOURNEY_E2E | 未在哨兵默认路径执行（进入升级 PR 前补跑） | 同左 |
| 5. C 项逐条复核 | 四文档 0-byte diff=true；core_ext 变更待人工对照（保留 `[ ]`） | 同左（30 文件，含 3 个关键宿主路径） |
| 6. 发布守卫 | main 无正式 tag → 禁止升 pin | 已具正式 tag，**本波裁决：不升 pin**（无消费需求 + 零协议 diff） |

### 8.3 四栏裁决（矩阵 §4 口径）

- **已消费协议**：零 diff —— v1.8.0 消费面（C17–C20、C33/C34 用量通道）
  在 v1.9.0/v1.9.1/v1.10.0/main 全部保持；
- **新能力**：无已确认的宿主必接能力（v1.10.0 release notes 细节待上游
  发布页核对；`coding_agent_core_ext` 的 30 文件变更无协议文档佐证破坏）；
- **破坏性变化**：无（协议面）；`engines.node>=22.19.0` 是构建环境事实
  （本机 node v24.21.0 满足）；
- **项目策略**：**不升 pin、不改 floor**。升级到 v1.10.0 的前置 = 矩阵
  §3 六步全绿 + 升级 PR（当前第 4/5 步未完成，义务未清）。
## 9. 线上 fallback_signal_precision 样本读取说明（ADR-0342 WP6，管道就绪）

**状态（2026-12-13）**：仓库 secret 仍无真实 `LLM_API_KEY` —— nightly
real-provider lane 维持诚实 `not_run`（不伪造）。本节是**armed 即生效**
的读取说明：secret 配置后 nightly 自动开始落盘线上样本，无需再改代码。

**落盘位置**：`planning/PI_FALLBACK_SIGNAL_LIVE_SAMPLES/latest.md`
（由 `tests/integration/test_continuation_real_provider.py::test_
fallback_signal_live_sample_capture` 在 armed 运行时写入，每次覆盖）。

**读取方式**：

1. `sample_source: live` → 文件内 `precision` 即**线上精度**（来源 =
   `strict_compat` 进程台账；pi_doctor 同指标的线上口径）；
   `fallbacks_observed` 是本进程观测到的回落事件数；
2. `sample_source: none_observed` → 本轮真实 provider 旅程未触发任何
   400 观测（**非失败**）—— 诚实空态，chaos 兜底口径
   （`sample_source=chaos`，五类 ×≥11）由 pi_doctor surface 域承担，
   **不与线上样本混装**；
3. 混装禁令不变：pi_doctor 线上台账非空时优先 `live`，合成值降为披露性
   事实（ADR-0337 WP2 既有口径）。

**chaos 语料现状（本波 WP6 扩容）**：五类 ×11 例（55 条），
`fallback_signal_precision=1.0 (chaos 55/55; sample_source=chaos)`；
逐类 ≥10 的钉子测试在 `tests/unit/chat/test_fallback_signal_precision.py`。


## 10. 哨兵复跑：`v1.8.0` → `main` 与 `v1.8.0` → `v1.10.0`（2026-12-15，GOAL-20261214-P5 / ADR-0344 WP6）

> 工具：`scripts/pi_upstream_sentinel.py`（隔离克隆，串行；报告原文见
> `planning/GOAL-20261214-P5-PI-FORK-FAMILY-V2/sentinel-v1.8.0-to-main-20261215.md`
> 与 `sentinel-v1.8.0-to-v1.10.0-20261215.md`）。pin（`867444aa6` /
> v1.8.0）与 floor（`v1.5.1`）**均不变**。工具顺带修正：报告的四栏裁决
> 版本标签此前硬编码 `v1.7.0`（未随 v1.8.0 pin 上移漂移）—— 改为从
> gitlink 实测派生（SHA 为准，tag 为披露）。

### 10.1 上游事实（2026-12-15 实测）

- 已发布 tag 仍为 v1.9.0 / v1.9.1 / v1.10.0；`main` = `036562183`
  （`v1.10.0-1040-g036562183`，**无正式 release tag —— 未发布 rev，禁止
  升 pin**）；v1.8.0 → main 领先 **2919 commits** / 4939 files，
  v1.8.0 → v1.10.0 领先 **1879 commits** / 4248 files；
- **协议四文档（json/rpc/rpc-commands/rpc-extension-ui）逐字节零 diff**
  （两向实测一致）；`modes/rpc` 源码无变更 —— 已消费协议面
  （C1–C26/C33/C34）零漂移；
- `coding-agent` 元数据 `1.8.0` → `1.10.0`；`engines.node >=22.19.0` 与
  `typescript 7.0.2` 均无漂移（本机 node v24.21.0 满足）。

### 10.2 隔离验证实测

| 步骤 | v1.8.0 → main | v1.8.0 → v1.10.0 |
|---|---|---|
| 1. 隔离构建 | PASS（rc=0, bundle=ready, 40.95s） | PASS（rc=0, bundle=ready, 41s 级） |
| 2. pi_doctor | vendor=WARN（隔离 checkout 与主仓 pin 不一致的预期口径）+ build/extension/surface/rpc/env/continuation 全 PASS | 同左（全 PASS） |
| 3. 契约测试 | 23 passed / 140.33s | 23 passed / 139.14s |
| 4. PI_JOURNEY_E2E | 未在哨兵默认路径执行（进入升级 PR 前补跑） | 同左 |
| 5. C 项逐条复核 | 四文档 0-byte diff=true；宿主关注路径 `agent-session.ts`（+28/−4）、`agent-session-runtime.ts`（+17/−4）、`extensions/types.ts`（+44/−59）、`session-manager.ts`（+18/−7）、`package.json`（+7/−7）等待 release notes 甄别（保留 `[ ]`） | 同左（v1.10.0 为正式 tag；`agent-session.ts`（+28/−4）/ `extensions/types.ts` 等核心路径变更待升级 PR 甄别） |
| 6. 发布守卫 | main 无正式 tag → 禁止升 pin | 已具正式 tag，**本波裁决：不升 pin**（无消费需求 + 零协议 diff） |

### 10.3 四栏裁决（矩阵 §4 口径）

- **已消费协议**：零 diff —— v1.8.0 消费面（C1–C26、C33/C34 用量通道）
  在 v1.9.x/v1.10.0/main 全部保持；
- **新能力**：无已确认的宿主必接能力（`coding_agent_core_ext` 变更无
  协议文档佐证破坏；release notes 甄别义务挂在升级 PR）；
- **破坏性变化**：无（协议面）；`engines.node>=22.19.0` 是构建环境事实；
- **项目策略**：**不升 pin、不改 floor**。升级到 v1.10.0+ 的前置 = 矩阵
  §3 六步全绿 + 升级 PR（当前第 4 步未完成，义务未清）。

## 11. 哨兵复跑：`v1.8.0` → `main`（2026-12-16，GOAL-20261215-P5 / ADR-0347 WP7）

> 工具：`scripts/pi_upstream_sentinel.py --from v1.8.0 --to main`（隔离克隆，
> 串行）。报告原文 =
> `planning/GOAL-20261215-P5-PI-BUDGET-GOVERNANCE-FORK-MERGE/sentinel-v1.8.0-to-main-20261216.md`。
> pin（`867444aa6` / v1.8.0）与 floor（`v1.5.1`）**均不变**。

### 11.1 上游事实（2026-12-16 实测，报告生成 2026-12-15T19:40:04Z）

- 已发布 tag 仍为 v1.9.0 / v1.9.1 / v1.10.0（自 §10 以来**无新正式 release**）；
  `main` = `43445a305`（`v1.10.0-1586-g43445a305`，**无正式 release tag ——
  未发布 rev，禁止升 pin**）；v1.8.0 → main 领先 **3465 commits** /
  5734 files（§10 时为 2919 commits，上游持续前移）；
- **协议四文档（json/rpc/rpc-commands/rpc-extension-ui）逐字节零 diff**；
  `modes/rpc` 源码无变更 —— 已消费协议面（C1–C26/C33/C34）零漂移；
- `coding-agent` 元数据 `1.8.0` → `1.10.0`；`engines.node >=22.19.0` 与
  `typescript 7.0.2` 均无漂移（本机 node v24.21.0 满足）。

### 11.2 隔离验证实测

| 步骤 | v1.8.0 → main |
|---|---|
| 1. 隔离构建 | PASS（rc=0, bundle=ready, 25.22s；model-data 缓存键 `843110b7616ae3bb` 主仓无缓存 → 在线路径成功） |
| 2. pi_doctor | vendor=WARN（隔离 checkout 与主仓 pin 不一致的预期口径）+ build/extension/surface/rpc/env/continuation 全 PASS（mode=native） |
| 3. 契约测试 | 23 passed / 139.99s |
| 4. PI_JOURNEY_E2E | 未在哨兵默认路径执行（进入升级 PR 前补跑） |
| 5. C 项逐条复核 | 四文档 0-byte diff=true；`coding_agent_core_ext` 41 文件（含 5 个关键宿主路径：`agent-session.ts` +28/−4、`extensions/types.ts` +44/−59 等）待正式 release notes 甄别（保留 `[ ]`） |
| 6. 发布守卫 | main 无正式 tag → 禁止升 pin |

### 11.3 四栏裁决与六步义务（矩阵 §3/§4 口径）

- **已消费协议**：零 diff —— v1.8.0 消费面在 v1.9.x / v1.10.0 / main 全部
  保持；
- **新能力**：无已确认的宿主必接能力（`coding_agent_core_ext` 变更待
  release notes；甄别义务挂在升级 PR）；
- **破坏性变化**：无（协议面）；`engines.node>=22.19.0` 是构建环境事实；
- **项目策略**：**不升 pin（`867444aa6`）、不改 floor（`v1.5.1`）**。
  v1.9.0 触发的 §3 六步评估义务已于 §7（v1.9.0/v1.9.1）与 §8/§10
  （v1.10.0）清偿；本波复跑确认自 §10 以来无新正式 release tag —— 无新
  升级对象，义务不新增。

---

## 12. 哨兵复跑：`v1.8.0` → `main`（2026-12-17，GOAL-20261217-P6 / ADR-0351 WP6）

> 工具：`python scripts/pi_upstream_sentinel.py --from v1.8.0 --to main`
> （隔离克隆，串行；报告原文 =
> `planning/GOAL-20261217-P6-PI-BUDGET-BYPASS-TAIL-ACTIVATION-INDEX/sentinel-v1.8.0-to-main-20261217.md`）。
> pin（`867444aa6` / v1.8.0）与 floor（`v1.5.1`）**均不变**。

### 12.1 上游事实（2026-12-17 实测，报告生成 2026-12-17T17:23:48Z）

- 已发布 tag 仍为 v1.9.0 / v1.9.1 / v1.10.0（自 §11 以来**无新正式 release**）；
  `main` = `fd7f04d39`（`v1.10.0-2543-gfd7f04d39`，**无正式 release tag ——
  未发布 rev，禁止升 pin**）；v1.8.0 → main 领先 **4422 commits** /
  6744 files（§11 时为 3465 commits，上游持续前移）；
- **协议四文档（json/rpc/rpc-commands/rpc-extension-ui）逐字节零 diff**；
  `modes/rpc` 源码无变更 —— 已消费协议面零漂移；
- `coding-agent` 元数据 `1.8.0` → `1.10.0`；`engines.node >=22.19.0` 不变；
  `typescript 7.0.2` → `7.1.1-rc` 是上游构建输入漂移（隔离构建实测 PASS），
  不构成宿主协议破坏。

### 12.2 隔离验证实测

| 步骤 | v1.8.0 → main |
|---|---|
| 1. 隔离构建 | PASS（rc=0, bundle=ready, 56.84s；model-data 缓存键 `843110b7616ae3bb` 主仓无缓存 → 在线路径成功） |
| 2. pi_doctor | vendor=WARN（隔离 checkout 与主仓 pin 不一致的预期口径）+ build/extension/surface/rpc/env/continuation 全 PASS（mode=native） |
| 3. 契约测试 | 23 passed / 140.97s |
| 4. PI_JOURNEY_E2E | 未在哨兵默认路径执行（进入升级 PR 前补跑） |
| 5. C 项逐条复核 | 四文档 0-byte diff=true；`coding_agent_core_ext` 43 文件（含 5 个关键宿主路径：`agent-session.ts` +69/−12、`agent-session-runtime.ts` +17/−4、`extensions/types.ts` +54/−60、`session-manager.ts` +18/−7、`package.json` +9/−9）待正式 release notes 甄别（保留 `[ ]`） |
| 6. 发布守卫 | main 无正式 tag → 禁止升 pin |

### 12.3 四栏裁决与六步义务（矩阵 §3/§4 口径）

- **已消费协议**：零 diff —— v1.8.0 消费面在 v1.9.x / v1.10.0 / main 全部
  保持；
- **新能力**：无已确认的宿主必接能力（`coding_agent_core_ext` 变更待
  release notes；甄别义务挂在升级 PR）；
- **破坏性变化**：无协议面破坏；`typescript 7.1.1-rc` 仅记录为上游构建
  输入漂移，隔离构建/诊断/契约已实测通过；
- **项目策略**：**不升 pin（`867444aa6`）、不改 floor（`v1.5.1`）**。
  v1.9.x 与 v1.10.0 的 §3 六步义务已分别于 §7 与 §8/§10 清偿；本波复跑
  确认自 §11 以来无新正式 release tag —— 无新升级对象，义务不新增。

## 13. v1.8.0 → v1.10.0 正式升级 + 哨兵复跑：`v1.10.0` → `main`（2026-12-19，GOAL-20261218-P6 / ADR-0353）

> 本节双职责：①记录 **pin 正式升级** v1.8.0 → v1.10.0 的六步证据
> （§12 的「待正式 release notes 甄别」义务在此清偿）；②升级后哨兵复跑
> `--from v1.10.0 --to main`（隔离克隆，串行；报告原文 =
> `planning/GOAL-20261218-P6-PI-V1-10-UPGRADE/sentinel-v1.10.0-to-main-20261219.md`）。

### 13.1 升级六步证据（2026-12-19 实测）

1. **gitlink**：`867444aa6` → `23b38e60d3506a7fefc2b31db65e680f4d7a8350`
   （v1.10.0 标签提交，mode 160000 保持；`git -C vendor/pi describe --tags`
   = `v1.10.0`）；`PI_MIN_VENDOR_TAG` 不动（`v1.5.1`）。上游 pin 落后三个
   正式版本（v1.9.0 / v1.9.1 / v1.10.0，逐版本接口梳理后单步升级）。
   `bash scripts/build-vendor-pi.sh` EXIT=0（aggregator 键
   `843110b7616ae3bb` 缓存缺失 → 在线 1 次 + 缓存收割；lockfile 过期守卫
   触发 npm ci；entry sha16 `4b1b16518f3704fe`）。
2. **pi_doctor**：无 FAIL，各域 PASS（vendor 域在升级提交前 WARN gitlink
   drift = 预期口径，提交后消除；surface 683 tools / strict 639/683 /
   capabilities 17/17；rpc 域活体事件词表全量）。预算字段与升级前逐字节
   一致（tier2 16910/18432 headroom=1522 / surface 31396/32768 headroom=1372）。
3. **两份契约测试**：23 passed；**golden 零变化**（coercion golden 无一处
   改动 —— constrained-sampling.ts 零 diff 的旁证）。
4. **`PI_JOURNEY_E2E=1` stub 旅程**：1 passed（36.78s）。
5. **C 项逐条复核**：C1–C35 保持零漂移。本机 `git diff --shortstat` 空输出
   自证：协议四文档（867444aa..v1.9.0..v1.9.1..v1.10.0 四区间）、
   `modes/rpc`、`constrained-sampling.ts` 全部零 diff；`appendUsage`
   （types.ts:1830）/fork/get_tree/事件词表零变化。扩展 API 纯新增：
   `ToolInfo.outputSchema`（1.9.0，no-consumer）、`SystemPromptModel`
   导出（1.9.1，no-consumer）、`registerPendingNamespace`/
   `getPendingNamespaces`/`PendingNamespace`（1.10.0，记账 **C36**，
   受控实验后 no-consumer —— 矩阵 §4.15 H45）。1.10.0 唯一行为性
   Breaking（codemode `reachesTools` 返回空）不触及宿主：宿主扩展
   load() 一次性注册全部工具、非晚期注册（`rg reachesTools
   app/extensions/` 零命中），发现/嵌套/发现面由契约测与旅程绿自证。
   发布守卫：零未发布 API 消费（`directCallError` 属 main，禁止）。
6. **发布守卫**：v1.10.0 = 正式 release tag（`23b38e60d`，无
   prerelease/draft；上游 coding-agent 元数据 1.8.0 → 1.10.0）。

### 13.2 升级后哨兵复跑（`--from v1.10.0 --to main`，报告生成 2026-12-18T17:44:33Z）

- 已发布 tag 仍以 v1.10.0 为最新（无 v1.10.x 后继）；`main` =
  `1d5e811fe6dd6abcb798d21867c873f2989622fe`（`v1.10.0-2829-g1d5e811fe`，
  **无正式 release tag —— 未发布 rev，禁止升 pin**，本波不再继续升）；
- 协议四文档逐字节零 diff（四文档 0-byte diff，11106/9459/21688/6174
  bytes 两侧一致）；`coding-agent` 元数据 `1.10.0` → `1.10.0`；
  `engines.node` 不变；`typescript 7.0.2` → `7.1.1-rc` 是 main 构建输入
  漂移（隔离构建实测 PASS，不构成宿主协议破坏）；
- 隔离验证：build PASS（rc=0，bundle=ready，缓存键 `843110b7616ae3bb`
  播种）+ pi_doctor 全 PASS（mode=native）+ 双契约测试 23 passed
  （137.58s）；PI_JOURNEY_E2E 已在本仓升级车道实测（13.1 第 4 步）；
- `coding_agent_core_ext` 30 文件变更（含 `agent-session.ts`、
  `agent-session-runtime.ts`、`extensions/types.ts`、`session-manager.ts`
  等关键宿主路径）待正式 release notes 甄别 —— 挂下一波升级评估；
- **四栏裁决**：已消费协议零漂移；新能力无已确认必接（全部未发布候选）；
  破坏性变化无协议面破坏；项目策略 = pin 保持 `23b38e60d`/v1.10.0、
  floor 保持 `v1.5.1`。

## 14. 哨兵复跑：`v1.10.0` → `main`（2026-12-19，GOAL-20261219-P6 / ADR-0355 WP6）

> 工具：`python scripts/pi_upstream_sentinel.py --from v1.10.0 --to main`
> （隔离克隆，串行；报告原文 =
> `planning/GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX/sentinel-v1.10.0-to-main-20261219.md`）。
> pin（`23b38e60d` / v1.10.0）与 floor（`v1.5.1`）**均不变**。
> 本波修正哨兵解析语义：`--to main` 优先 `origin/main`，本地陈旧
> `main` 不得抢先；本节数据以远端主干 `c7b378863` 为准。

### 14.1 上游事实（2026-12-19 实测，报告生成 2026-12-19T14:41:45Z）

- 已发布 tag 仍以 **v1.10.0** 为最新（`git tag --sort=-version:refname`
  前四：v1.10.0 / v1.9.1 / v1.9.0 / v1.8.0；**无 v1.10.x 后继或 v1.11+**）；
  `origin/main` = `c7b378863ce470e8224c479f6f8eb3f8df391dc1`
  （`v1.10.0-2950-gc7b378863`，**无正式 release tag —— 未发布 rev，
  禁止升 pin**）；v1.10.0 → main 领先 **2950 commits** / 5063 files；
- **协议四文档（json/rpc/rpc-commands/rpc-extension-ui）逐字节零 diff**；
  `modes/rpc` 源码无变更 —— 已消费协议面零漂移；
- `coding-agent` 元数据 `1.10.0` → `1.10.0`；`engines.node >=22.19.0`
  不变；`typescript 7.0.2` → `7.1.1-rc` 是 main 构建输入漂移（隔离构建
  实测 PASS，不构成宿主协议破坏）。

### 14.2 隔离验证实测

| 步骤 | v1.10.0 → main |
|---|---|
| 1. 隔离构建 | PASS（rc=0，bundle=ready，18.05s；model-data 缓存键 `843110b7616ae3bb` 播种） |
| 2. pi_doctor | vendor=WARN（隔离 checkout 与主仓 pin 不一致的预期口径）+ build/extension/surface/rpc/env/continuation 全 PASS（mode=native，25.49s） |
| 3. 契约测试 | 23 passed / 138.27s（总步骤 140.66s） |
| 4. PI_JOURNEY_E2E | 未在哨兵默认路径执行（进入升级 PR 前补跑） |
| 5. C 项逐条复核 | 四文档 0-byte diff=true；`coding_agent_core_ext` 31 文件（含 `agent-session.ts` +41/−8、`agent-session-runtime.ts` +17/−4、`extensions/types.ts` +10/−1、`session-manager.ts` +18/−7、`package.json` +2/−2）待正式 release notes 甄别（保留 `[ ]`） |
| 6. 发布守卫 | main 无正式 tag → 禁止升 pin |

### 14.3 四栏裁决与六步义务（矩阵 §3/§4 口径）

- **已消费协议**：零 diff —— v1.10.0 消费面在当前 main 全部保持；
- **新能力**：无已确认的宿主必接能力（`coding_agent_core_ext` 变更全部
  仍属未发布候选，待正式 release notes 甄别）；
- **破坏性变化**：无协议面破坏；`typescript 7.1.1-rc` 仅记录为上游构建
  输入漂移，隔离构建/诊断/契约已实测通过；
- **项目策略**：**不升 pin（`23b38e60d` / v1.10.0）、不改 floor
  （`v1.5.1`）**。自 §13 以来无新正式 release tag —— 无新升级对象，
  矩阵 §3 六步义务不新增；若后续发布 v1.10.x 后继或 v1.11+，另出评估
  报告，本波不继续升级。

## 15. 正式升级：`v1.10.0` → `v1.11.0` + 哨兵复跑（2026-12-23，GOAL-20261222-P5 / ADR-0362）

> 本节双职责：①记录 pin 正式升级 v1.10.0 → v1.11.0 的哨兵侧证据与
> **v1.11.0 发布说明四段逐条甄别**（§14 挂起的「待正式 release notes
> 甄别」义务在此清偿）；②升级前哨兵复跑 `--from v1.10.0 --to v1.11.0`
> （报告原文 =
> `planning/GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION/sentinel-v1.10.0-to-v1.11.0-20261223.md`）。
> 升级六步执行记录见矩阵 §3（ADR-0362 节）。

### 15.1 上游事实（2026-12-23 实测，报告生成 2026-12-22T19:20:31Z）

- `v1.11.0` = `968e93846beaa5c881d32ed95dd8b7be072e323f`（`Release
  v1.11.0`，lightweight tag；GitHub API：`prerelease=false`/`draft=false`、
  published 2026-12-21T22:24:09Z；npmmirror `pi-coding-agent@1.11.0`
  发布 2026-12-21T22:22:18Z 佐证）；v1.10.0 → v1.11.0 领先 **3329
  commits** / 7844 files；
- 协议四文档（json/rpc/rpc-commands/rpc-extension-ui）**逐字节零 diff**
  （11106/9459/21688/6174 bytes 两侧一致）；`modes/rpc` 零变更；
  `constrained-sampling.ts`（实际路径 `packages/ai/src/api/`）零 diff；
- `coding-agent` 元数据 `1.10.0` → `1.11.0`；`engines.node >=22.19.0`
  不变；`typescript 7.0.2` → `7.1.1-rc`（构建输入漂移，隔离构建实测
  PASS）；
- **上游取数口径（D4）**：本机网络路径下 `earendil-works/pi` 的 git
  端点返回陈旧镜像（main 停在 2026-12-01、无 v1.11.0 tag、"not our
  ref"），`badlogic/pi-mono` git 端点为真身（tag/commit 与 release
  页、GitHub API、npm 元数据三方一致）——vendor 对象 fetch 按显式 URL
  走真身，不改 `.gitmodules`。

### 15.2 隔离验证实测

| 步骤 | v1.10.0 → v1.11.0 |
|---|---|
| 1. 隔离构建 | PASS（rc=0，bundle=ready，12.55s；缓存键 `843110b7616ae3bb` 播种 = pi-ai@1.11.0 tarball 提取数据） |
| 2. pi_doctor | vendor=WARN（隔离 checkout 与主仓 pin 不一致的预期口径）+ build/extension/surface/rpc/env/continuation 全 PASS（mode=native，18.01s） |
| 3. 契约测试 | 23 passed / 136.52s |
| 4. PI_JOURNEY_E2E | 未在哨兵默认路径执行（升级车道实测 1 passed / 28.78s） |
| 5. C 项逐条复核 | 四文档 0-byte diff=true；`coding_agent_core_ext` 33 文件（含 `agent-session.ts` +41/−8、`agent-session-runtime.ts` +17/−4、`extensions/types.ts` +15/−1、`session-manager.ts` +18/−7、`package.json` +9/−9）→ 下表逐条甄别清偿 |
| 6. 发布守卫 | `v1.11.0` 已具正式 tag（API 实测无 prerelease/draft）→ 进入升级 PR |

### 15.3 v1.11.0 发布说明四段逐条甄别（宿主影响标注）

**New Features（6 条）**

| 条目 | 宿主影响 |
|---|---|
| 决策/图像模型进 models.json（type/classifierModelOverrides/imageModelOverrides） | 消费评估 §4.17 H56 → 不消费（触发条件在案）；宿主注入 chat 条目零回归 |
| 新模型 Claude Opus 5.6 / Sonnet 5.6 / Gemini Helium | 模型数据存在性核对（WP5）在架；宿主模型目录投影不自动暴露 |
| Radius 默认模型 + 计费 footer | Radius provider，宿主不消费 |
| `@` 文件补全插纯路径 | TUI 编辑器，宿主 headless 不触及 |
| 长转录/长输入渲染性能 | TUI 渲染，不触及 |
| Markdown 文件链接可点 + `markdown.showLinkUrls` | TUI，不触及 |

**Added（9 条）**

| 条目 | 宿主影响 |
|---|---|
| `markdown.showLinkUrls` 设置 | TUI，no-consumer |
| `ModelRuntime.dispose()`（#11692） | C38 记账，vendor 内部生命周期，no-consumer（§4.17 H58） |
| 决策/图像模型 models.json 条目（#12140） | 同 New Features 第 1 条（C39 记账） |
| `imageModelOverrides`/`classifierModelOverrides`（#11223） | 同上 |
| `ToolDefinition.directCallError(name, loadout)` | **消费**（C37，WP4 落地，§4.17 H57） |
| Claude Opus 5.6 / Sonnet 5.6（anthropic，effort low–max） | 模型数据核对在架 |
| Clef 2 决策模型（Workers AI） | 决策模型目录，宿主无消费 |
| Radius 浏览器登录粘贴 redirect URL | Radius，no-consumer |
| Radius footer `(sub)`/`(payg)` | Radius，no-consumer |

**Changed（9 条）**

| 条目 | 宿主影响 |
|---|---|
| `@` 补全插纯路径（#12758） | TUI，不触及 |
| powershell `POWERSHELL_TELEMETRY_OPTOUT` | Windows 工具，不触及 |
| 扩展/资源路径 Unicode 空格不再替换 + `normalizeUnicodeSpaces` 移除 | C40 记账：宿主代码零命中，不触及 |
| `read` 工具图片结果带文件名 | vendor 内置工具（宿主 `--no-builtin-tools` 不加载），不触及 |
| codemode 生效时直呼仅脚本可达工具的明确报错文本 | vendor 行为改进（C37 关联），宿主 codemode defaultActive:false |
| codemode 工具描述补「无 Node/browser API」 | 同上，记录 |
| Google AI Ultra 默认 Gemini Helium | 订阅计划默认，不触及 |
| Radius 默认按账号推荐模型 | no-consumer |
| OAuth 登录页跟随亮暗色 | TUI/UI，不触及 |

**Fixed（与本仓相关者全录；其余为 TUI/平台项，逐条归入「不触及」）**

| 条目 | 宿主影响 |
|---|---|
| 文件工具保留前导 `@` + Unicode 空格（#12758，as-written + readCandidates） | C40：宿主不加载内置文件工具，不触及 |
| `models.json` 覆盖项 `headers` 最后生效 | H61：宿主零 `headers` 使用，不触及 |
| Claude Opus/Sonnet 5.6 非 JSON Schema 关键字 schema 非严格发送 + 重试；`schema_enforcement_failed` 可重试 | C41/H60：与 constrained-sampling.ts 零耦合，宿主 strict 治理零改动 |
| llama.cpp API 路由（`Provider.chatApis/classifierApis/imageApis`）+ 决策模型 provider 实现缺失报错 | C39 关联：宿主不用 llama.cpp，记录 |
| OAuth 退出丢登录（#11692）/ provider auth 刷新过期 token | vendor 内部 auth 生命周期，不触及 |
| Gemini 无版本号 ID 的 compat 修复 / `gemini-flash-latest` 档位与价格 | 模型数据侧，记录（WP5 核对口径） |
| 思考档位选择器去 token 预算 | TUI，不触及 |
| 长转录 CPU / 编辑器光标与 undo / 全屏复制与滚动 / Mermaid lexer / Markdown 链接 / 主题缓存 / footer 会话名 / 自动补全 stale item（#12758）/ 模型搜索排序 / ssh BatchMode / compaction 提示 | TUI 渲染与 UX，全部不触及 |

### 15.4 四栏裁决与六步义务（矩阵 §3/§4 口径）

- **已消费协议**：零 diff —— v1.10.0 消费面在 v1.11.0 全部保持；
- **新能力**：`directCallError` 正式发布 → **消费**（C37，§4.17 H57）；
  其余全部 no-consumer（触发条件逐项在案，§4.17 H56/H58–H61）；
- **破坏性变化**：无协议面破坏；`typescript 7.1.1-rc` 构建输入漂移实测
  PASS；
- **项目策略**：**升 pin（`23b38e60d` → `968e93846`）、floor 不动
  （`v1.5.1`）**；升级提交 `cdb1a5d12`，消费提交 `e3ba06890`。

## 16. 哨兵复跑：`v1.10.0` → `main`（2026-12-23，GOAL-20261222-P5 / ADR-0362）

> 工具：`python scripts/pi_upstream_sentinel.py --from v1.10.0 --to main`
> （隔离克隆，串行；报告原文 =
> `planning/GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION/sentinel-v1.10.0-to-main-20261223.md`）。
> 本节数据以远端主干 `origin/main`（D4 真身 URL 取数）为准。

### 16.1 上游事实（报告生成 2026-12-22T19:23:49Z）

- `origin/main` = `9df9d5dfa92bc2dfec393969a0f74efcf26d4213`
  （`v1.11.0-52-g9df9d5dfa9`，**无正式 release tag —— 未发布 rev，
  禁止升 pin**）；v1.10.0 → main 领先 **3381 commits** / 7921 files；
- 协议四文档**逐字节零 diff**；`modes/rpc` 零变更；
- `coding-agent` 元数据 `1.11.0`；`engines.node` 不变；`typescript
  7.1.1-rc` 延续（构建输入漂移）。

### 16.2 隔离验证实测

| 步骤 | v1.10.0 → main |
|---|---|
| 1. 隔离构建 | PASS（rc=0，bundle=ready，13.18s；缓存键 `843110b7616ae3bb` 播种） |
| 2. pi_doctor | vendor=WARN（预期口径）+ 其余六域全 PASS（mode=native，18.30s） |
| 3. 契约测试 | PASS（与 §15 同代际 23 passed 口径） |
| 4. PI_JOURNEY_E2E | 未在哨兵默认路径执行（升级车道已实测） |
| 5. C 项逐条复核 | 四文档 0-byte diff=true；`coding_agent_core_ext` 34 文件（相对 v1.11.0 再 +1）—— 全部属未发布 rev 候选，挂下一波 release-notes 甄别 |
| 6. 发布守卫 | main 无正式 tag → 禁止升 pin |

### 16.3 四栏裁决与六步义务（矩阵 §3/§4 口径）

- **已消费协议**：零 diff —— 消费面在当前 main 全部保持；
- **新能力**：无已确认必接（v1.11.0 之后 main 的增量全部属未发布候选）；
- **破坏性变化**：无协议面破坏；
- **项目策略**：**不升到 main（pin = `968e93846` / v1.11.0）、floor 不动
  （`v1.5.1`）**；若后续发布 v1.11.x 后继或 v1.12+，另出评估报告。

## 17. 正式升级：`v1.11.0` → `v1.12.0` + 哨兵复跑（2026-12-30，GOAL-20261230-P / ADR-0366）

> 工具：`python scripts/pi_upstream_sentinel.py --from v1.11.0 --to v1.12.0`
> （隔离克隆，串行；报告原文 =
> `planning/GOAL-20261230-P-PI-V112-INTEGRATION/sentinel-v1110-to-v1120.md`）。
> 双职责：本节同时是哨兵复跑记录与正式升级六步执行记录（六步全量证据 =
> 矩阵 §3 `v1.12.0` 小节与 `planning/GOAL-20261230-P-PI-V112-INTEGRATION/`）。

### 17.1 上游事实（报告生成 2026-12-30T15:37:48Z）

- `v1.12.0` = `145f6b3a1f9239e82e587ad60a17290227ae1b55`
  （lightweight tag 直指提交，commit "Release v1.12.0"，2026-12-25 19:26:38 +0100）；
  release 页（web_reader 服务器侧取数，D4 口径）佐证：github-actions 于
  2026-12-25 18:51 发布，badge=Latest，无 Pre-release/Draft 标记
  （prerelease=false、draft=false），"66 commits to main since this release"；
- v1.11.0 → v1.12.0 领先 **600 commits** / 3308 files；
- 协议四文档**逐字节零 diff**（json/rpc/rpc-commands/rpc-extension-ui 四份全 0-byte）；
- `modes/rpc` 零变更；`constrained-sampling.ts`
  （`packages/ai/src/api/constrained-sampling.ts`）逐字节零 diff（人工 `git diff` 核对，
  哨兵自动核对仅覆盖 ai 桶计数）；
- 源码变更全量甄别（宿主关注面）：`coding-agent` core/ext 仅 3 文件——
  `client-identity.ts`（纯注释，Pi Roam 共享 OAuth client 说明）、
  `preferred-providers.ts`（**删除**，整体迁 `packages/ai/src/providers/preferred.ts`，
  消费方仅 TUI 交互模式 `oauth-selector.ts`/`interactive-mode.ts`，RPC/扩展面零消费）、
  `tools/bash.ts`（#11613 超时计时起点修复，详见 §17.3）；
- `coding-agent` 元数据 `1.11.0` → `1.12.0`；`engines.node >=22.19.0` 不变；
  `typescript 7.1.1-rc` 延续（构建输入漂移）；
- 上游取数口径：v1.12.0 对象与 tag 在本机 submodule 对象库已备
  （此前会话按 D4 显式 URL 自真身取数），本次复跑零 fetch。

### 17.2 隔离验证实测

| 步骤 | v1.11.0 → v1.12.0 |
|---|---|
| 1. 隔离构建 | PASS（rc=0，bundle=ready，38.48s；缓存键 `843110b7616ae3bb` 播种命中 → build:offline） |
| 2. pi_doctor | vendor=WARN（隔离目录对宿主 gitlink 的预期口径）+ 其余六域全 PASS（mode=native，27.6s） |
| 3. 契约测试 | PASS（23 passed，137.76s） |
| 4. PI_JOURNEY_E2E | 升级车道实测 1 passed（34.50s，`test_pi_stub_llm_journeys.py`） |
| 5. C 项逐条复核 | 四文档 0-byte diff=true；core_ext 3 文件甄别见 §17.1；host 侧 directCallError 8 面/事件词表/扩展加载/registerTool 形状零漂移（`tests/unit/chat/test_pi_v1110_direct_call_error.py` + 活体旅程 6 passed） |
| 6. 发布守卫 | 正式 tag（release 页佐证 prerelease=false/draft=false）→ 许升 pin |

### 17.3 v1.12.0 发布说明四段逐条甄别（宿主影响标注）

发布说明无 New Features / Added 段；仅 Changed / Fixed 各两项：

Changed（2）：

| 条目 | 宿主影响 |
|---|---|
| Changed the Radius MCP install description | 无。`packages/ai/src/auth/oauth/radius.ts` 安装描述文案（+7 行）；宿主不经上游 OAuth 选择器装 MCP（RPC 模式 + 宿主自有 models.json），零消费 |
| Changed the Google AI Ultra plan's expired sign-in and sign-in errors to say "Please sign in again" instead of "Run /login to sign in again" | 无。`google-ai-ultra.ts` 登录过期文案（17 行 diff，另 `client-identity.ts` 纯注释）；宿主不用上游 Google OAuth TUI 流程，零消费 |

Fixed（2）：

| 条目 | 宿主影响 |
|---|---|
| Fixed a moderate ReDoS in version range parsing by updating `semver` to 7.8.6 (GHSA-rfgr-cjwv-66j6) | 供应链收益。vendor 锁 `package-lock.json`：semver `7.8.5`（v1.11.0）→ `7.8.6`（v1.12.0），本次 `--reinstall` 构建后 `node_modules/semver` 实装 7.8.6。宿主零改动（vendor 内部依赖） |
| Fixed the `bash` tool's timeout message for a shell that had already exited counting the shell's run time from after the setup … (#11613) | 无宿主解析面影响。`tools/bash.ts` 计时起点从 setup 后移到 `spawn()` 返回（`timeoutMs - (performance.now() - startedAt)`），消息词形不变（"exited with code N after X seconds"）；宿主错误分类只做泛子串匹配（`app/agent_pi_bridge.py:2089-2090` "timed out"/"timeout"），不受计时起点影响 |

### 17.4 四栏裁决与六步义务（矩阵 §3/§4 口径）

- **已消费协议**：协议四文档 + `modes/rpc` + constrained-sampling.ts 零 diff —— 全部
  消费面在 v1.12.0 保持（directCallError / dispose() / constrained_sampling 语义不变）；
- **新能力**：无（Changed/Fixed 均非新 API；preferred.ts 迁移属上游内部重组，消费方
  仅上游 TUI）；
- **破坏性变化**：无协议面破坏；`engines.node`/`typescript` 构建输入漂移实测 PASS；
- **项目策略**：**升 pin（`968e93846` → `145f6b3a1f`）、floor 不动（`v1.5.1`）**；
  升级落地 = 本波 A 组提交（分支 `zcode/p-20261230-b2494b95b`，gitlink
  `vendor/pi` mode 160000 指向 `145f6b3a1f9239e82e587ad60a17290227ae1b55`）。

## 18. 哨兵复跑：`v1.11.0` → `main`（2026-12-30，GOAL-20261230-P / ADR-0366）

> 工具：`python scripts/pi_upstream_sentinel.py --from v1.11.0 --to main`
> （隔离克隆，串行；报告原文 =
> `planning/GOAL-20261230-P-PI-V112-INTEGRATION/sentinel-v1110-to-main.md`）。
> 本节数据以远端主干 `origin/main`（D4 真身 URL 取数，本机对象库已同步至
> 2026-12-30 02:00 +0100）为准。

### 18.1 上游事实（报告生成 2026-12-30T15:52:50Z 区间）

- `origin/main` = `6549fef836a13f6e9e8a073761c809616e5dd19a`
  （`v1.11.0-666-g6549fef83` = `v1.12.0-66-g6549fef83`，**无正式 release tag ——
  未发布 rev，禁止升 pin**）；v1.11.0 → main 领先 **666 commits** / 3685 files；
- 协议四文档**逐字节零 diff**；`modes/rpc` 零变更；
- `coding-agent` 元数据 `1.12.0`；`engines.node` 不变；`typescript 7.1.1-rc` 延续。

### 18.2 隔离验证实测

| 步骤 | v1.11.0 → main |
|---|---|
| 1. 隔离构建 | PASS（rc=0，bundle=ready，12.91s；缓存键 `843110b7616ae3bb` 播种命中） |
| 2. pi_doctor | vendor=WARN（预期口径）+ 其余六域全 PASS（mode=native，23.62s） |
| 3. 契约测试 | PASS（23 passed，139.01s） |
| 4. PI_JOURNEY_E2E | 未在哨兵默认路径执行（升级车道已在 §17 实测） |
| 5. C 项逐条复核 | 四文档 0-byte diff=true；`coding_agent_core_ext` 相对 v1.12.0 的 main 增量全部属未发布候选，挂下一波 release-notes 甄别 |
| 6. 发布守卫 | main 无正式 tag → 禁止升 pin |

### 18.3 四栏裁决与六步义务（矩阵 §3/§4 口径）

- **已消费协议**：零 diff —— 消费面在当前 main 全部保持；
- **新能力**：无已确认必接（v1.12.0 之后 main 的 66 commits 全部属未发布候选）；
- **破坏性变化**：无协议面破坏；
- **项目策略**：**不升到 main（pin = `145f6b3a1f` / v1.12.0）、floor 不动
  （`v1.5.1`）**；main 后续增量挂下一波哨兵复跑。
