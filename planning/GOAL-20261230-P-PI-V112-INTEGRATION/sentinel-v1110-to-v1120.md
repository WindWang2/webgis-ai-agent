# Pi 上游版本哨兵报告：`v1.11.0` → `v1.12.0`

- **生成时间 (UTC)**：`2026-12-30T15:37:48Z`
- **`--from` 解析**：`v1.11.0` → `968e93846beaa5c881d32ed95dd8b7be072e323f`
- **`--to` 解析**：`v1.12.0` → `145f6b3a1f9239e82e587ad60a17290227ae1b55`（describe=`v1.12.0`，release tags=`v1.12.0`）
- **当前仓库 gitlink pin**：`968e93846beaa5c881d32ed95dd8b7be072e323f`（未修改）
- **当前协议 floor (`PI_MIN_VENDOR_TAG`)**：`v1.5.1`（未修改）
- **元数据对照**：`coding-agent` `1.11.0` → `1.12.0`；`engines.node` `>=22.19.0` → `>=22.19.0`；`typescript` `7.1.1-rc` → `7.1.1-rc`

## 1. 协议四文档逐字节 Diff

| 文档 | from bytes | to bytes | 状态 | +行 | -行 | 变更总行数 |
|---|---:|---:|---|---:|---:|---:|
| `packages/coding-agent/docs/json.md` | 11106 | 11106 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc.md` | 9459 | 9459 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-commands.md` | 21688 | 21688 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-extension-ui.md` | 6174 | 6174 | 0-byte diff (一致) | 0 | 0 | 0 |

> **结论**：`packages/coding-agent/docs/{json,rpc,rpc-commands,rpc-extension-ui}.md` **全零逐字节 diff**。

## 2. 上游变更域分布（防 compare 规模误判）

- **领先提交数**：`600` commits；总变更文件数：`3308`

| 域 | 文件数 | +行 | -行 |
|---|---:|---:|---:|
| `apps_and_other` | 3274 | 81824 | 308837 |
| `coding_agent_core_ext` | 2 | 16 | 10 |
| `coding_agent_other` | 11 | 116 | 65 |
| `pi_ai_agent_codemode_schema` | 21 | 60 | 35 |

关键宿主关注文件变更（`modes/rpc` / `agent-session*` / `extensions/types.ts`）：

- `packages/coding-agent/package.json`: +8 / -8

## 3. 隔离目录构建 + `pi_doctor` + 两份契约测试

| 步骤 | 结果 | 退出码 | 耗时(s) | 摘要 |
|---|---|---:|---:|---|
| 隔离构建 (`build-vendor-pi.sh`) | PASS | 0 | 38.48 | PASS (rc=0, bundle=ready, cache seeded key 843110b7616ae3bb) |
| 诊断 (`pi_doctor.py --json`) | PASS | 0 | 27.6 | vendor=WARN, build=PASS, extension=PASS, surface=WARN, rpc=PASS, env=PASS, continuation=PASS (mode=native) |
| 两份契约测试 (`vendor_contract` + `coercion_golden`) | PASS | 0 | 139.87 | 23 passed, 2 warnings in 137.76s (0:02:17) |

## 4. 四栏裁决草稿（矩阵 §4 口径）

| 栏位 | 裁决草稿 |
|---|---|
| **已消费协议** | 协议四文档（json/rpc/rpc-commands/rpc-extension-ui）**全零逐字节 diff**；`modes/rpc` 源码亦无变更。 |
| **新能力** | 上游 `v1.12.0` 领先 `v1.11.0` 600 commits；涉及宿主关注核心路径：`packages/coding-agent/package.json`；待正式 release notes 发布后再对照 C 项逐一甄别（当前均为未发布候选）。 |
| **破坏性变化** | `engines.node`=>=22.19.0，`typescript`=7.1.1-rc；隔离构建状态：**PASS**（PASS (rc=0, bundle=ready, cache seeded key 843110b7616ae3bb)）；未触发协议四文档破坏性变化。 |
| **项目策略** | `v1.12.0` 已带正式 tag 且隔离验证通过，可进入人工评审与矩阵更新流程（本脚本不自动改 pin）。 |

## 5. 矩阵 §3 升级评估六步勾选

- [x] 1. 隔离目录 checkout `v1.12.0` (`145f6b3a1`) → `bash scripts/build-vendor-pi.sh`（PASS (rc=0, bundle=ready, cache seeded key 843110b7616ae3bb)）
- [x] 2. `python scripts/pi_doctor.py`（vendor=WARN, build=PASS, extension=PASS, surface=WARN, rpc=PASS, env=PASS, continuation=PASS (mode=native)）
- [x] 3. `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py`（23 passed, 2 warnings in 137.76s (0:02:17)）
- [ ] 4. `PI_JOURNEY_E2E=1 ... test_pi_stub_llm_journeys.py`（未在哨兵默认路径执行；进入升级 PR 前补跑）
- [ ] 5. 对照 C1–C26 协议文档与源码 diff 复核（四文档 0-byte diff=True；`coding_agent_core_ext` 有 2 个文件变更（含 1 个关键宿主路径），待对照 C 项逐一复核）
- [ ] 6. 发布守卫：已具正式 tag，待完整门禁后由升级 PR 决策
