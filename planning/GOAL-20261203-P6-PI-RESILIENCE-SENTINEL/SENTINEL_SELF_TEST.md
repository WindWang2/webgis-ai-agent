# Pi 上游版本哨兵报告：`v1.7.0` → `v1.7.0`

- **生成时间 (UTC)**：`2026-12-03T16:35:26Z`
- **`--from` 解析**：`v1.7.0` → `fb0fe823539f6d04850f6e34748c01f01f212e1f`
- **`--to` 解析**：`v1.7.0` → `fb0fe823539f6d04850f6e34748c01f01f212e1f`（describe=`v1.7.0`，release tags=`v1.7.0`）
- **当前仓库 gitlink pin**：`fb0fe823539f6d04850f6e34748c01f01f212e1f`（未修改）
- **当前协议 floor (`PI_MIN_VENDOR_TAG`)**：`v1.5.1`（未修改）
- **元数据对照**：`coding-agent` `1.7.0` → `1.7.0`；`engines.node` `>=22.19.0` → `>=22.19.0`；`typescript` `7.0.2` → `7.0.2`

## 1. 协议四文档逐字节 Diff

| 文档 | from bytes | to bytes | 状态 | +行 | -行 | 变更总行数 |
|---|---:|---:|---|---:|---:|---:|
| `packages/coding-agent/docs/json.md` | 11106 | 11106 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc.md` | 9459 | 9459 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-commands.md` | 21688 | 21688 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-extension-ui.md` | 6174 | 6174 | 0-byte diff (一致) | 0 | 0 | 0 |

> **结论**：`packages/coding-agent/docs/{json,rpc,rpc-commands,rpc-extension-ui}.md` **全零逐字节 diff**。

## 2. 上游变更域分布（防 compare 规模误判）

- **领先提交数**：`0` commits；总变更文件数：`0`

## 3. 隔离目录构建 + `pi_doctor` + 两份契约测试

| 步骤 | 结果 | 退出码 | 耗时(s) | 摘要 |
|---|---|---:|---:|---|
| 隔离构建 (`build-vendor-pi.sh`) | PASS | 0 | 62.22 | PASS (bundle ready) |
| 诊断 (`pi_doctor.py --json`) | PASS | 0 | 18.77 | vendor=PASS, build=PASS, extension=PASS, surface=PASS, rpc=PASS, env=PASS (mode=native) |
| 两份契约测试 (`vendor_contract` + `coercion_golden`) | PASS | 0 | 153.07 | 22 passed, 2 warnings in 150.21s (0:02:30) |

## 4. 四栏裁决草稿（矩阵 §4 口径）

| 栏位 | 裁决草稿 |
|---|---|
| **已消费协议** | 协议四文档（json/rpc/rpc-commands/rpc-extension-ui）**全零逐字节 diff**；`modes/rpc` 源码亦无变更。 |
| **新能力** | 无（同版本自比对 `v1.7.0 → v1.7.0` 基线核验）。 |
| **破坏性变化** | 无（同版本自比对）。 |
| **项目策略** | **基线一致**（pin=`fb0fe8235`，floor=`v1.5.1`）。 |

## 5. 矩阵 §3 升级评估六步勾选

- [x] 1. 隔离目录 checkout `v1.7.0` (`fb0fe8235`) → `bash scripts/build-vendor-pi.sh`（PASS (bundle ready)）
- [x] 2. `python scripts/pi_doctor.py`（vendor=PASS, build=PASS, extension=PASS, surface=PASS, rpc=PASS, env=PASS (mode=native)）
- [x] 3. `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py`（22 passed, 2 warnings in 150.21s (0:02:30)）
- [ ] 4. `PI_JOURNEY_E2E=1 ... test_pi_stub_llm_journeys.py`（未在哨兵默认路径执行；进入升级 PR 前补跑）
- [x] 5. 对照 C1–C26 协议文档与源码 diff 复核（四文档 0-byte diff=True；`coding_agent_core_ext`=0 files / `watch_files`=0，均无源码变更）
- [x] 6. 发布守卫：自比对基线已确认，pin/floor 未变
