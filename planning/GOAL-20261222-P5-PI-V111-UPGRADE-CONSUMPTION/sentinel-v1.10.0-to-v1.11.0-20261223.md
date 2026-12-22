# Pi 上游版本哨兵报告：`v1.10.0` → `v1.11.0`

- **生成时间 (UTC)**：`2026-12-22T19:20:31Z`
- **`--from` 解析**：`v1.10.0` → `23b38e60d3506a7fefc2b31db65e680f4d7a8350`
- **`--to` 解析**：`v1.11.0` → `968e93846beaa5c881d32ed95dd8b7be072e323f`（describe=`v1.11.0`，release tags=`v1.11.0`）
- **当前仓库 gitlink pin**：`23b38e60d3506a7fefc2b31db65e680f4d7a8350`（未修改）
- **当前协议 floor (`PI_MIN_VENDOR_TAG`)**：`v1.5.1`（未修改）
- **元数据对照**：`coding-agent` `1.10.0` → `1.11.0`；`engines.node` `>=22.19.0` → `>=22.19.0`；`typescript` `7.0.2` → `7.1.1-rc`

## 1. 协议四文档逐字节 Diff

| 文档 | from bytes | to bytes | 状态 | +行 | -行 | 变更总行数 |
|---|---:|---:|---|---:|---:|---:|
| `packages/coding-agent/docs/json.md` | 11106 | 11106 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc.md` | 9459 | 9459 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-commands.md` | 21688 | 21688 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-extension-ui.md` | 6174 | 6174 | 0-byte diff (一致) | 0 | 0 | 0 |

> **结论**：`packages/coding-agent/docs/{json,rpc,rpc-commands,rpc-extension-ui}.md` **全零逐字节 diff**。

## 2. 上游变更域分布（防 compare 规模误判）

- **领先提交数**：`3329` commits；总变更文件数：`7844`

| 域 | 文件数 | +行 | -行 |
|---|---:|---:|---:|
| `apps_and_other` | 7625 | 871863 | 322999 |
| `coding_agent_core_ext` | 33 | 1193 | 367 |
| `coding_agent_other` | 75 | 4300 | 411 |
| `pi_ai_agent_codemode_schema` | 111 | 2206 | 662 |

关键宿主关注文件变更（`modes/rpc` / `agent-session*` / `extensions/types.ts`）：

- `packages/coding-agent/package.json`: +9 / -9
- `packages/coding-agent/src/core/agent-session-runtime.ts`: +17 / -4
- `packages/coding-agent/src/core/agent-session.ts`: +41 / -8
- `packages/coding-agent/src/core/extensions/types.ts`: +15 / -1
- `packages/coding-agent/src/core/session-manager.ts`: +18 / -7

## 3. 隔离目录构建 + `pi_doctor` + 两份契约测试

| 步骤 | 结果 | 退出码 | 耗时(s) | 摘要 |
|---|---|---:|---:|---|
| 隔离构建 (`build-vendor-pi.sh`) | PASS | 0 | 12.55 | PASS (rc=0, bundle=ready, cache seeded key 843110b7616ae3bb) |
| 诊断 (`pi_doctor.py --json`) | PASS | 0 | 18.01 | vendor=WARN, build=PASS, extension=PASS, surface=PASS, rpc=PASS, env=PASS, continuation=PASS (mode=native) |
| 两份契约测试 (`vendor_contract` + `coercion_golden`) | PASS | 0 | 138.55 | 23 passed, 2 warnings in 136.52s (0:02:16) |

## 4. 四栏裁决草稿（矩阵 §4 口径）

| 栏位 | 裁决草稿 |
|---|---|
| **已消费协议** | 协议四文档（json/rpc/rpc-commands/rpc-extension-ui）**全零逐字节 diff**；`modes/rpc` 源码亦无变更。 |
| **新能力** | 上游 `v1.11.0` 领先 `v1.10.0` 3329 commits；涉及宿主关注核心路径：`packages/coding-agent/package.json`, `packages/coding-agent/src/core/agent-session-runtime.ts`, `packages/coding-agent/src/core/agent-session.ts`, `packages/coding-agent/src/core/extensions/types.ts`, `packages/coding-agent/src/core/session-manager.ts`；待正式 release notes 发布后再对照 C 项逐一甄别（当前均为未发布候选）。 |
| **破坏性变化** | `engines.node`=>=22.19.0，`typescript`=7.1.1-rc；隔离构建状态：**PASS**（PASS (rc=0, bundle=ready, cache seeded key 843110b7616ae3bb)）；未触发协议四文档破坏性变化。 |
| **项目策略** | `v1.11.0` 已带正式 tag 且隔离验证通过，可进入人工评审与矩阵更新流程（本脚本不自动改 pin）。 |

## 5. 矩阵 §3 升级评估六步勾选

- [x] 1. 隔离目录 checkout `v1.11.0` (`968e93846`) → `bash scripts/build-vendor-pi.sh`（PASS (rc=0, bundle=ready, cache seeded key 843110b7616ae3bb)）
- [x] 2. `python scripts/pi_doctor.py`（vendor=WARN, build=PASS, extension=PASS, surface=PASS, rpc=PASS, env=PASS, continuation=PASS (mode=native)）
- [x] 3. `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py`（23 passed, 2 warnings in 136.52s (0:02:16)）
- [ ] 4. `PI_JOURNEY_E2E=1 ... test_pi_stub_llm_journeys.py`（未在哨兵默认路径执行；进入升级 PR 前补跑）
- [ ] 5. 对照 C1–C26 协议文档与源码 diff 复核（四文档 0-byte diff=True；`coding_agent_core_ext` 有 33 个文件变更（含 5 个关键宿主路径），待对照 C 项逐一复核）
- [ ] 6. 发布守卫：已具正式 tag，待完整门禁后由升级 PR 决策
