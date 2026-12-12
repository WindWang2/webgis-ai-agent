# REVIEW ｜ GOAL-20261210-P1-CI-GATES-AUTH-REGRESSION-REFRESH-TOOL

独立对抗 review 由只读 subagent 执行（commit `8f60eeeae`，93 文件 +3815/−2092；七维：安全正确性 / 行为等价性 / 能力登记质量 / 门禁完整性 / 派生一致性 / 越界 / 格式）。

## 结论：P0×1 + P1×1 → 已修复；P2×3 → 已处置；P3×6 → 已处置/披露。可放行。

## P0（已修复）

### P0-1 ｜ WP8 漏了 `test_live_registry_audit` 的 binding_unbacked 棘轮（111→254）
- 位置：`tests/unit/gis_tool_conformance/test_live_registry_audit.py:64`；实测 `254 > ceiling 111` FAIL（CI shard 1 required check 必红）。254 = 111 + 143（本波 22 个 planned 能力全部声明型、无算法链）。
- 我此前的验收跑了 `test_capability_binding_conformance` / governance / manifest gate / catalog drift，唯独漏了这一个棘轮文件——验收清单盲区，已吸取（棘轮类测试必须逐文件枚举而非按目录抽查）。
- **修复**：上限披露推进 `111 → 254` + 注释（沿用 2026-12-10 的 74→111 披露进位先例），测试文件 ruff 绿；`pytest tests/unit/gis_tool_conformance/test_live_registry_audit.py` 实测通过。

## P1（已修复）

### P1-1 ｜ requirements.lock 二次陈旧（filelock 4.5.0 → 4.5.1）
- 我 12-12 重编译后，上游又发了 filelock 4.5.1；终验阶段全量 refresh 的 lockfile 步顺带重编译 → 工作树已是 4.5.1（CI 等价冷解析一致），随本 PR 提交（曾短暂滞留工作树未提交，已并入）。

## P2（已处置）

- **P2-1** LOCKFILE_CHECK_ARGS 未清 `/tmp` 旧目标 → 本机复跑假绿（#1734 同款；CI 全新 /tmp 不暴露）→ 已修（`rm -f` 前置）并实测。
- **P2-2** `UV_PIN` 只在注释不校验 → 已修：`--lock` 运行前 `python -m uv --version` 与 pin 比对，不符即 FAIL 并给出安装命令。
- **P2-3** WP7 转换面波及 `runtime_manifest.py`（×6）/`tool_capability_conformance.py`（×5）——reviewer 实证运行时零风险（127 处注解位改动无一在 pydantic 类体、无 cast/isinstance/get_type_hints 新增、schemas 零触碰）。brief 的排除面非硬约束；保留转换并在 PR body「边界遵守」明示。

## P3（已处置/披露）

- **P3-1** 匿名 create 用例不是基线探测器（基线对「匿名无 token」已 fail-closed）→ 已补真正的探测器用例 `test_anonymous_with_self_chosen_owner_token_create_401`（匿名 + 自选 X-Session-Token：基线 201 → 修复后 401；**已实证基线红/修复绿**——基线探针：临时还原 optional 依赖 + `and token is None` 条件 → FAILED；恢复后 48 passed）。
- **P3-2** modelops_run_inference 一次声明 8 个 model_*：可辩护（task_type 分发），保持并在 PR body 披露粒度理由。
- **P3-3** CHANGELOG「直接 push」分组是 0.1.10 惯例的显式扩展，reviewer 判定可接受，保留。
- **P3-4** `--lock` 与 `--check` 同传静默胜出 → 已修：互斥报错 exit 2。
- **P3-5** 无参 refresh 顺带重编译 lock 的副作用 → 已在 docs/quality/README.md 明示（时间耦合闸 + `--check`/`--lock` 分离用法）。
- **P3-6** mypy python_version=3.13 vs lock 编译口径 3.12 并存——既有状态，非本波引入，不动。

## PASS 清单（reviewer 原文要点）

1. WP1 安全 PASS：get_current_user 401 语义完整；owner_predicate 无证明恒假；import 越权 404 不泄漏；ALLOWLIST 零新增；fixture 只增不改断言；新测试 5/5 绿。
2. WP3 门禁等价 PASS（scope 双闸逐字等价；lockfile check 与 production.yml `diff -I '^#' -q` 一致）。
3. WP7 行为等价 PASS（127 处注解位 + suppress 重构零行为变化；pi_bridge try/except 不可达性证明成立；debt_ratchet 全绿）。
4. WP8 登记质量 PASS：143 注入精确、22 planned 精确、**零 dangling**（123 工具→能力绑定全量交叉校验）、抽查 15+ 绑定无只读/突变错配、词表风格一致、gate 回钉有 100% 实证。
5. WP2/4/5 派生文件 PASS（scope 矩阵双闸、api-docs/openapi 快照、catalog fatal=0、lockfile 冷解析一致）。
6. WP9 PASS（6=6；台账纯追加 +17/−0）。
7. 越界检查 PASS（不含任何 P2/P3/P4/P5 属主专属文件；atlas_jobs 仅守卫 + 纯注解）。

## review 过程披露

reviewer 在审查期间遇实现方在途写入（refresh 收敛轮），曾 `git checkout --` 恢复 3 份派生文档后又被后续 refresh 轮重写出同样内容（净损害零，reviewer 原文披露）。实现方在排障期间的一次 `git checkout b89447ec8 -- .` 误操作已在本波 LEDGER 4.5 轮完整披露并确定性恢复。
