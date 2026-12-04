# Pi 上游版本哨兵报告与运行基线（WP4）

> **边界声明**：本文件为 [`scripts/pi_upstream_sentinel.py`](file:///home/kevin/projects/webgis/wt-p6/scripts/pi_upstream_sentinel.py) 的独立哨兵说明与前瞻扫描落盘文档；**不修改 [`docs/PI_UPSTREAM_COMPAT_MATRIX.md`](file:///home/kevin/projects/webgis/wt-p6/docs/PI_UPSTREAM_COMPAT_MATRIX.md)**，**不修改 `vendor/pi` gitlink pin（`v1.7.0` / `fb0fe823539f6d04850f6e34748c01f01f212e1f`）**，**不修改协议底线 `PI_MIN_VENDOR_TAG`（`v1.5.1`）**。

## 1. 哨兵工具用法

[`scripts/pi_upstream_sentinel.py`](file:///home/kevin/projects/webgis/wt-p6/scripts/pi_upstream_sentinel.py) 用于在不污染工作区 `vendor/pi` gitlink 与构建产物的前提下，对任意 `--from <tag> --to <tag|rev>` 执行矩阵 §3 / §4.6 规定的标准化检查并生成 Markdown 报告：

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
   - **注 2（既有契约隔离限制）**：既有契约测试 [`tests/integration/test_pi_vendor_contract.py`](file:///home/kevin/projects/webgis/wt-p6/tests/integration/test_pi_vendor_contract.py#L696-L700) 中 `test_deployed_bundle_loads_extension_without_builder_dependencies` 直接读取主仓 `REPO_ROOT / "vendor/pi/packages/coding-agent/package.json"` 与 `node_modules/jiti` 而未读取 `PI_VENDOR_DIR`，该部分跨版本元数据校验属范围外既有约束（未改该契约测试）。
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
