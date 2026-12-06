# REVIEW — 独立对抗审查（bc0cd95a0 vs origin/master fdb208fb4）

- Reviewer：独立对抗 review subagent（只读；62 文件 diff 全量过目，关键结论以实际执行验证：生成器内存重跑比对、漂移闸实跑、FastAPI 0.162.0 挂模序列化实验）
- 结论：**ACCEPT-AFTER-FIXES**（P0×1 / P1×2 / P2×5，见下逐条处置）
- 审查确认的无问题面：signing 属主回查下沉（6 调用点逐字等价、验签侧 baseline 已显式、无遗漏调用方）；22 端点运行时 500 面（键集精确匹配/Response 短路旁路）；EXCLUSIONS 零新增（`_contract_util.py` 不在 diff）；迁移 0104-0114 无静默切换混入（0114 回填唯一性论证 + downgrade 拒绝重复）；测试改动零弱化（全部增强或环境适配）；边界零越界；除 P0-1 外派生文件 HEAD 代码内存重生成字节一致（无手改）；CHANGELOG 6=6；pyarrow lock/bounds 格式保真。

## 逐条处置

| # | 级别 | 内容 | 处置 | 验证 |
|---|---|---|---|---|
| P0-1 | P0 | execution-catalog 派生文件过期：platform.py 追加 23 候选晚于 catalog 再生成 → `test_execution_catalog_docs_fresh` 红 | **已修**：HEAD 态重跑 `python -m app.lib.gis.execution_catalog_docs`；chains:627 现含全部 59 候选；fingerprint `c957e9c5…`/warning 302/unbacked 127 | `test_execution_catalog_docs_drift.py` **3 passed**（修复前复现 FAILED） |
| P1-1 | P1 | diagram apply 并集模型挂模后 wire 形态变化：Optional 缺席字段补 `null` + 键序按模型序；schema docstring「逐字节一致」声明对 apply 不成立 | **已修**：模块与 ApplyResponse docstring 如实披露 wire 变化（absent→null + 键序），读取方指引改 `is not None`；语义内容零变化、无字节消费者；PR body 同步披露 | diagram inspect/plan 字节不变（review 实证）；api_contract 62 passed |
| P1-2 | P1 | `ModelDiffResponse` extra="forbid" 把 service 未来加性演进反转为端点 500（同 PR 其余 21 模型全 allow） | **已修**：forbid→allow（+注释记 review 依据），diff 回执加性透传 | api_contract 62 passed；快照三件套重刷（OpenAPI additionalProperties 变化随刷新入库） |
| P2-1 | P2 | drift 闸 raw_index_names 名字旁证对全部索引生效 → 同名不同列的漂移不再报（检查强度损失） | **已修**：旁证收窄到「模型索引含非 Column 表达式」（`model_idx.expressions` isinstance 判别）；普通列索引恢复列元组精确比对 | deploy_migration 26 passed（COALESCE 索引经表达式判别仍过；其余索引列比对不变） |
| P2-2 | P2 | 「publications 4 个读者端点挂 ApiResponse 但 wire 返回裸 payload → 快照记录虚构信封字段」 | **驳斥（不成立）**：4 端点（meta:350 / map:374 / features:531 / summary:626）全部经 `content=_json_body(...)` 返回，而 `_json_body` = `ApiResponse.ok(data).model_dump()` 序列化 → wire 体**就是** `{code,success,message,data}` 信封，response_model 如实描述。裸 payload 的只有 `.../data`（bare GeoJSON），已按 `GeoJSONFeatureCollectionResponse` 建模——与 reviewer 自己认定的正确范式一致 | grep 实证 + `_json_body` 定义（publications.py:76-85） |
| P2-3 | P2 | 0106 表达式唯一索引在脏数据上会把 IntegrityError 推进普通启动面（响亮失败，可接受但建议注明） | **已修**：`sqlite_schema.py` 水位 docstring 增补「需先清重再启动」注记 | 文档性；无测试面 |
| P2-4 | P2 | `cube_window_schema.py` / `publication_schema.py` 缺末尾换行 | **已修**：补 `\n` | `git diff --check` 0 |
| P2-5 | P2 | LEDGER.md / PR_BODY.md 未跟踪未提交 | **已修**：随收尾提交入库（REVIEW.md 同批） | git log |

## 清偿后复验（清偿补丁全部入树后）

- `tests/unit/test_execution_catalog_docs_drift.py` 3 passed（P0-1）
- `tests/test_deploy_migration_wiring.py` 26 passed（P2-1）
- `tests/unit/api_contract`（忽略 schemathesis）62 passed；compat/docs-drift/scope-matrix 28 passed（P1-2 快照重刷后）
- methodology + conformance + catalog drift + raster_sampling + project_runtime 124 passed
- `uvx ruff@0.16.8 check app/ tests/ scripts/ main.py manage.py` → All checks passed
- `git diff --check` → 0
