# Pi 上游版本哨兵报告：`v1.8.0` → `v1.9.0`

- **生成时间 (UTC)**：`2026-12-11T19:29:48Z`
- **`--from` 解析**：`v1.8.0` → `867444aa64f64a5dd69efe74a620530fa5fd37ea`
- **`--to` 解析**：`v1.9.0` → `1a6ac0bd5f435e21e35f1f9314ac24765664820d`（describe=`v1.9.0`，release tags=`v1.9.0`）
- **当前仓库 gitlink pin**：`867444aa64f64a5dd69efe74a620530fa5fd37ea`（未修改）
- **当前协议 floor (`PI_MIN_VENDOR_TAG`)**：`v1.5.1`（未修改）
- **元数据对照**：`coding-agent` `1.8.0` → `1.9.0`；`engines.node` `>=22.19.0` → `>=22.19.0`；`typescript` `7.0.2` → `7.0.2`

## 1. 协议四文档逐字节 Diff

| 文档 | from bytes | to bytes | 状态 | +行 | -行 | 变更总行数 |
|---|---:|---:|---|---:|---:|---:|
| `packages/coding-agent/docs/json.md` | 11106 | 11106 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc.md` | 9459 | 9459 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-commands.md` | 21688 | 21688 | 0-byte diff (一致) | 0 | 0 | 0 |
| `packages/coding-agent/docs/rpc-extension-ui.md` | 6174 | 6174 | 0-byte diff (一致) | 0 | 0 | 0 |

> **结论**：`packages/coding-agent/docs/{json,rpc,rpc-commands,rpc-extension-ui}.md` **全零逐字节 diff**。

## 2. 上游变更域分布（防 compare 规模误判）

- **领先提交数**：`1539` commits；总变更文件数：`3384`

| 域 | 文件数 | +行 | -行 |
|---|---:|---:|---:|
| `apps_and_other` | 3278 | 385738 | 225769 |
| `coding_agent_core_ext` | 20 | 524 | 755 |
| `coding_agent_other` | 36 | 830 | 483 |
| `pi_ai_agent_codemode_schema` | 50 | 3513 | 41 |

关键宿主关注文件变更（`modes/rpc` / `agent-session*` / `extensions/types.ts`）：

- `packages/coding-agent/package.json`: +7 / -7
- `packages/coding-agent/src/core/agent-session.ts`: +2 / -1
- `packages/coding-agent/src/core/extensions/types.ts`: +10 / -58

## 3. 隔离目录构建 + `pi_doctor` + 两份契约测试

| 步骤 | 结果 | 退出码 | 耗时(s) | 摘要 |
|---|---|---:|---:|---|
| 隔离构建 (`build-vendor-pi.sh`) | FAIL | 1 | 28.19 | FAIL (rc=1, bundle=missing, cache seed skipped: no host cache for key 843110b7616ae3bb) |
| 诊断 (`pi_doctor.py --json`) | FAIL | 1 | 6.51 | vendor=WARN, build=FAIL, extension=PASS, surface=PASS, rpc=SKIP, env=PASS, continuation=PASS (mode=unavailable) |
| 两份契约测试 (`vendor_contract` + `coercion_golden`) | FAIL | 0 | 6.01 | blocked by build failure (1 passed, 22 skipped, 2 warnings in 4.40s) |

### build-vendor-pi.sh 失败摘要

```text
      at onConnectTimeout (node:internal/deps/undici/undici:1991:23)
      at Immediate._onImmediate (node:internal/deps/undici/undici:1972:11)
      at process.processImmediate (node:internal/timers:574:21) {
    code: 'UND_ERR_CONNECT_TIMEOUT'
  }
}
npm error Lifecycle script `generate-models` failed with error:
npm error code 1
npm error path /tmp/pi-upstream-sentinel-2jmlvyt_/vendor/pi/packages/ai
npm error workspace @earendil-works/pi-ai@1.9.0
npm error location /tmp/pi-upstream-sentinel-2jmlvyt_/vendor/pi/packages/ai
npm error command failed
npm error command sh -c node catalog/generate.ts --strict
npm error Lifecycle script `build` failed with error:
npm error code 1
npm error path /tmp/pi-upstream-sentinel-2jmlvyt_/vendor/pi/packages/ai
npm error workspace @earendil-works/pi-ai@1.9.0
npm error location /tmp/pi-upstream-sentinel-2jmlvyt_/vendor/pi/packages/ai
npm error command failed
npm error command sh -c npm run generate-models && npm run build:offline
```

### pi_doctor.py 失败摘要

```text
/home/kevin/projects/webgis/wt-20261210-p5/.venv/lib/python3.12/site-packages/pydantic/main.py:280: UserWarning: JWT_SECRET_KEY is not set. A random secret has been generated. Set JWT_SECRET_KEY in .env for persistent sessions.
  validated_self = self.__pydantic_validator__.validate_python(data, self_instance=self)
JWT_SECRET_KEY not set, generated random secret for this session
LLM_API_KEY is set to placeholder value 'your-api-key-here'. LLM calls will fail. Set LLM_API_KEY in .env for full functionality.
Skipping README.md: no 'name' in frontmatter
Skipping README.md: no 'name' in frontmatter
/home/kevin/projects/webgis/wt-20261210-p5/app/schemas/session_context_views_schema.py:178: UserWarning: Field name "schema" in "SourcePolicyView" shadows an attribute in parent "BaseModel"
  class SourcePolicyView(BaseModel):
/home/kevin/projects/webgis/wt-20261210-p5/app/schemas/session_context_views_schema.py:212: UserWarning: Field name "schema" in "ContextPreviewResponse" shadows an attribute in parent "BaseModel"
  class ContextPreviewResponse(BaseModel):
```

### contract_tests 失败摘要

```text
 RPC entry not built — run `bash scripts/build-vendor-pi.sh` (explicit skip, never silent-green)
SKIPPED [1] tests/integration/test_pi_vendor_contract.py:1250: vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` (explicit skip, never silent-green)
SKIPPED [1] tests/integration/test_pi_vendor_contract.py:1286: vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` (explicit skip, never silent-green)
SKIPPED [1] tests/integration/test_pi_vendor_contract.py:1315: vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` (explicit skip, never silent-green)
SKIPPED [1] tests/integration/test_pi_vendor_contract.py:1406: vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` (explicit skip, never silent-green)
SKIPPED [1] tests/integration/test_pi_vendor_contract.py:1481: vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` (explicit skip, never silent-green)
SKIPPED [1] tests/integration/test_pi_schema_coercion_golden.py:195: vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` (live coercion comparison skipped explicitly, never silent-green)
1 passed, 22 skipped, 2 warnings in 4.40s
```

## 4. 四栏裁决草稿（矩阵 §4 口径）

| 栏位 | 裁决草稿 |
|---|---|
| **已消费协议** | 协议四文档（json/rpc/rpc-commands/rpc-extension-ui）**全零逐字节 diff**；`modes/rpc` 源码亦无变更。 |
| **新能力** | 上游 `v1.9.0` 领先 `v1.8.0` 1539 commits；涉及宿主关注核心路径：`packages/coding-agent/package.json`, `packages/coding-agent/src/core/agent-session.ts`, `packages/coding-agent/src/core/extensions/types.ts`；待正式 release notes 发布后再对照 C 项逐一甄别（当前均为未发布候选）。 |
| **破坏性变化** | `engines.node`=>=22.19.0，`typescript`=7.0.2；隔离构建状态：**FAIL**（FAIL (rc=1, bundle=missing, cache seed skipped: no host cache for key 843110b7616ae3bb)）；未触发协议四文档破坏性变化。 |
| **项目策略** | **暂缓升 pin**：隔离构建/诊断/契约存在失败，修复复测前保持 `867444aa6`。 |

## 5. 矩阵 §3 升级评估六步勾选

- [ ] 1. 隔离目录 checkout `v1.9.0` (`1a6ac0bd5`) → `bash scripts/build-vendor-pi.sh`（FAIL (rc=1, bundle=missing, cache seed skipped: no host cache for key 843110b7616ae3bb)）
- [ ] 2. `python scripts/pi_doctor.py`（vendor=WARN, build=FAIL, extension=PASS, surface=PASS, rpc=SKIP, env=PASS, continuation=PASS (mode=unavailable)）
- [ ] 3. `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py`（blocked by build failure (1 passed, 22 skipped, 2 warnings in 4.40s)）
- [ ] 4. `PI_JOURNEY_E2E=1 ... test_pi_stub_llm_journeys.py`（未在哨兵默认路径执行；进入升级 PR 前补跑）
- [ ] 5. 对照 C1–C26 协议文档与源码 diff 复核（四文档 0-byte diff=True；`coding_agent_core_ext` 有 20 个文件变更（含 3 个关键宿主路径），待对照 C 项逐一复核）
- [ ] 6. 发布守卫：已具正式 tag，待完整门禁后由升级 PR 决策
