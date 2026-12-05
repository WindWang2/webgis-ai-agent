# PLAN — P1 master 门禁回绿与文档真相收口（2026-12-04，基线 d73b0d47d）

五包顺序执行，goal-loop 纪律：每轮「读 LEDGER → 评估差距 → 单一改动 → 亲自验证 → 记账」；记账只写本目录 LEDGER.md；验收不过不结束回合；关键验证跑两遍；迭代上限 15 轮。

## WP1 字段契约快照回绿（唯一所有者：api_contract_fields.json）

1. 基线复现：`pytest tests/unit/api_contract/test_field_contract.py --no-cov -q` 红（9 条端点新增）。
2. `API_CONTRACT_FIELDS_UPDATE=1` 刷新；复跑必须绿；`git diff --stat` 仅新增（67 insertions / 0 deletions）。
3. TS 镜像逐条核对（9 端点）；缺者补 `frontend/lib/api/*.ts`（只加类型与客户端函数，不改组件）；`pnpm run typecheck` 绿。
4. `pytest tests/quality/test_api_compatibility.py --no-cov -q` 绿。

## WP2 quality-e2e 冒烟诊断

1. 按 `.github/workflows/quality-e2e.yml` 原命令本地复现（`--workers=1`）；录 journey 文件 + 断言 + 截图/trace。
2. 判定：确定性缺陷 → 修复 + 回归；环境型 → 不改产品代码，BASELINE 记证据与可执行修复单，允许把诊断输出补进脚本（不改断言）。
3. 通过口径：修复面本地全绿；环境型以「本地复现 + 修复单」披露。

## WP3 ADR 撞号重编号（0320/0321/0322 本单专用）

1. 只读 subagent 引用计数 + 逐处消歧审计 → 裁决表。
2. `git mv` ×3（slug 不变）；败者标题改号；保留者 batch 标题格式统一；27 处引用改写（精确匹配断言脚本）。
3. 新增 `tests/test_adr_numbering.py`（唯一性 + 标题—文件名棘轮，存量豁免清单只减不增）；扩展 `test_renumbering_map_matches_reality` 号段断言（0231–0273 ∪ 0320–0322）。
4. RENUMBERING_MAP.md 追加「2026-12-04 增补」；RELEASE_READINESS 双生成物移除消亡条目（D7）。

## WP4 文档真相

1. 26 行 file 协议绝对链接（file 冒号 + 三斜线形态）全部改仓库相对（含 .log 证据文件与字面量散文，D8）；新增 `tests/test_docs_no_absolute_file_links.py`。
2. README.md Phase 6 → ✅ + 承载模块清单；`docs/技术方案说明书.md` 同表述校准（只改这两处状态描述）。
3. CHANGELOG `## [0.1.6] - 2026-12-04`：14 条合并按主题分组，条目数 = `git log --merges --first-parent bf00e4a10..origin/master | wc -l`。

## WP5 pydantic 弃用告警（条件保留）

1. `app/schemas/lakehouse_schema.py` `min_items/max_items` → `min_length/max_length`（全文件 30 处，D10）。
2. 新增等价测试 `tests/unit/test_lakehouse_schema_bounds.py`；任一既有测试行为变化即回退本包。

## 收尾

ruff 全绿 → 新增 pytest 子集两遍绿 → 独立 review（subagent，P0/P1 清零）→ `git fetch && rebase origin/master` → 重刷快照 → push → `gh pr create`（不合并、不等 CI）→ planning 目录七件套落盘。
