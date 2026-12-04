# REVIEW — GOAL-20261204-P4-PI-CONSTRAINED-SAMPLING-LONGTAIL

> 独立对抗 review（subagent C，只读，独立于实现者；实测复核了 pi_doctor
> --json、golden/契约 22 用例、干净 master 对照（git archive）、机械全量
> 约束丢失/Any 收窄扫描（45 文件全覆盖）、dispatch 级投影验证）。

## Reviewer 结论

**ACCEPT-AFTER-FIXES**（P0 ×0 / P1 ×3 / P2 ×2 / P3 ×6）
→ 三项 P1 与两项 P2 当轮全部清偿完毕（见下），复验通过。

## 逐条清偿

| # | 发现（证据） | 清偿 | 复验证据 |
|---|---|---|---|
| P1-1 | cube_window 三个 `variables` 字段的 `maxItems:4` 从公告契约消失（共享别名 `_OptStrList` 未带约束；自家「漏搬=放宽」规则违反） | `_OptStrList` 的 WithJsonSchema 并入 `"maxItems": 4` | dump 实测 schema 带 maxItems:4；strict-clean 不变、manifest 字节稳定 |
| P1-2 | local_osm `bbox` 从无注解（Any，服务层 `_parse_bbox` 接受数字字符串 bbox）收窄为 `NumListArg`——合法输入被砍 | 新增 `BboxArg`（`str \| List[float]`，schema `["string","array"]`+items:number+min/maxItems 4）并替换注解 | dispatch 实测：字符串与列表 bbox 双形态都到达工具体（业务级错误，非 VALIDATION_ERROR）；投影用例补 BboxArg 正例（含 `[104.0, 30.6, 105.0, 31.0]` 与 `"104.0,30.6,105.0,31.0"`） |
| P1-3 | chaos 声称语义在 strict 工具线上唯一通路（vendor RPC）不可达：provider-obs 无 body、`classify_retry_error_text` 词表无 strict → 400 落 unknown 进冷却 | `agent_pi_bridge.classify_retry_error_text` 增补 strict/json schema/tool schema → `invalid_tool_schema`（errorMessage 文本可达宿主；免冷却 + capability_mismatch 语义接通）；ADR/DECISIONS 补 vendor 通道披露 | 分类实测：strict 两类文本 → invalid_tool_schema、429/503/timeout/plain-400 行为零变化；chaos 用例新增 vendor 通道断言 |
| P2-1 | 新别名等价用例覆盖 10/17（`NumListArg/StrOrNumListArg` 等真收窄别名无对抗用例） | `_CASES` 补 NumListArg/NumArrayArg/OptNumArrayArg/StrOrNumListArg/StrOrListArg/BareListArg/OptBareListArg/BboxArg 共 8 别名（24 别名全覆盖） | test_strict_projection_types 48 参数化用例全过（补用例直接暴露并钉死 P1-2 的输入面问题） |
| P2-2 | manifest 闸在 node-less 环境整体 skip（模块级 pytestmark 误伤纯 Python 闸①） | skipif 下移到两个 node harness 用例 | 无 node 时闸①（committed==现算）仍执行 |
| P3-1 | 文件数口径（跟踪 45 非 46；注解面 34 非 41） | PR_BODY/DECISIONS 已更正 | `git status` 复核 |
| P3-2 | `registry._tools` 存 partial 包装（探针伪象，非生产问题） | 无需改动 | — |
| P3-3 | templates/cartography geojson list 形态错误通道前移（模块惯例披露模式内，全库无 list 调用方） | 已在 DECISIONS D3 tier 表披露 | — |
| P3-4 | `_SCHEMA_HINTS` 单词 "strict" 较宽 | 备忘（现有 400 分类测试零翻红；实际 400 含 strict 基本即 strict 相关） | — |
| P3-5 | goal_repair/moving_object 等签名注解对 args_model= 工具是纯文档 | 如实（D3「双声明形态」已成文） | — |
| P3-6 | 在线 rpc 域本轮未复核（离线 SKIP） | 全量 pi_doctor（含 rpc）已跑：六域 PASS | BASELINE.md 与本文件验证节 |

## 清偿后复验（本轮实测）

- `pytest tests/unit/test_strict_projection_types.py tests/unit/test_strict_tool_manifest.py tests/unit/chat/test_pi_strict_rejection_chaos.py tests/unit/test_pi_native_surface.py tests/unit/test_strict_annotation_dispatch_probes.py tests/unit/test_linked_exploration_tool_annotations.py --no-cov -q` → **96 passed**（含 8 个新别名用例 + vendor 通道新断言）
- manifest 重生成：`strict_clean=570/668 (85.3%)`，文件字节稳定（strict_clean 集合不变）
- `ruff check app/ tests/ scripts/ main.py manage.py` → All checks passed!
- pi_doctor 六域 PASS（含在线 rpc 域）：strict_ratio=570/668 (85.3%)、enabled=true、ratio=570/570 (100.0%)

## 未清偿项与归属

- 无 P0/P1 未清偿。
- P3-3/P3-4 备忘项：无需本波动作（披露于 DECISIONS/本文件）。
- provider 层 strict 真实上送（strict-capable compat）：后续波次（ADR-0325 Out of Scope 成文）。
