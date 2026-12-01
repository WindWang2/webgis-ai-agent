# REVIEW_R1 — 独立评审记录（R1）

- 冻结候选：commit `6ac0bb5e`（R1 输入）；修复落地：`3f96b490`
- 评审人：独立 subagent A（正确性/架构/GIS 语义）与 B（安全/并发/资源/契约），均未参与实现；主 Agent 逐条复核后分类修复。

## A（正确性/架构）发现与处置

| # | sev | 摘要 | 处置 |
|---|---|---|---|
| 1 | P0 | axes 模式 submit 产空 manifest → 必 MANIFEST_EMPTY | **修复**：build_manifest 经合同层 expand_children 物化（计划/执行同一展开）；新增 axes e2e 回归（buf_m=300/600 全成功 + key 断言） |
| 2 | P1 | 轴值 token 折叠碰撞（"a 1" vs "a_1"）→ 同 key 同 session → supersede 假失败 | **修复**：展开后重复 key 检测，typed DUPLICATE_CHILD_KEY；回归测试 |
| 3 | P1 | 并发 child-retry 丢更新 + session 名固定 0 碰撞 | **修复**：合并 FOR UPDATE 行锁；会话序数 = manifest 下标透传；succeeded-child 重试守卫（CHILD_ALREADY_SUCCEEDED → 409） |
| 4 | P1 | Pi status/cancel/retry/results 无属主校验（跨租户读写/取消/代烧） | **修复**：`_owned_job_or_none`（creator_id/owner_token 谓词，session 内存活期读取）；四工具全部先验；results 永不无谓词列举；回归测试（攻击者 origin → not_found） |
| 5 | P1 | summary 度量回退到其他输出/输入载荷（错误值冒充度量） | **修复**：只认 output_refs（声明 node_id → 字段同名），否则 typed `output_ref_missing`；单测断言不回退 |
| 6 | P2 | 三源对账死代码（run_sync 在 loop 内必炸被吞） | **修复**：_load_prior_receipts async 化（await session 读） |
| 7 | P2 | reconcile 投影丢 summary_ref + prior receipts（crash 序列证据丢失） | **修复**：reconcile 写保留 summary_ref/summary + 合并未验证 receipts |
| 8 | P2 | 可比性门与文档不一致（单位闸对声明单位恒真） | **修复**：docstring/ADR 措辞对齐实际实现（声明单位一致 + disjoint + 全量齐备） |
| 9 | P2 | retry 后 batch.summary stale 且 succeeded 重试无守卫 | **修复**：merge 标记 summary_stale + succeeded 守卫（见 3） |
| 10 | P2 | manifest 只存可驱逐 session store（耐久性缺口） | **记录为已知限制**（ADR-0313 后果节）：session TTL 24h ≫ 队列时延；durable 列改造留后续 |
| 11 | P2 | gather 首异常孤儿化兄弟/在跑实例 | **修复**：return_exceptions=True + 异常 child 证据化 receipt（CHILD_DRIVER_ERROR） |
| 12-16 | P3 | children_total 口径/env 注释/demand 词表/cancel 窗口/views error 字段 | **修复** 12/13/15/16；14 保持 typed 硬拒（规划期不可证伪即拒）+ 文档措辞 |

## B（安全/并发/契约）发现与处置

| # | sev | 摘要 | 处置 |
|---|---|---|---|
| 1 | P1 | 同 A#1 | 同上 |
| 2 | P1 | 同 A#4（补 results 工具 owner_scope=None 回退漏洞） | 同上（永不 None 谓词） |
| 3 | P2 | 同 A#3a | 同上（FOR UPDATE） |
| 4 | P2 | children 分页 clamp-256 静默截断 + total_returned 误名 | **修复**：store cap 512；响应加 `total` 真值字段；total_returned 语义注释 |
| 5-13 | P3 | env 死代码/取消探针密度/物化放大/str 计长/scope 族标签等 | **修复** 6/9/10/12/13（探针改内存 token、键词法文案、estimate 类、skill-jobs/series-production 归 jobs 族）；#8 manifest 耐久同 A#10 记录；#11 物化放大接受（fail-open + session 字节帽既有约束，注明） |

## 显式核可（两评审员独立确认）

REST 租户链（404 不泄漏/TOCTOU 无跨会话能力）、幂等键稳定性与原子认领、acks_late 重投防护、owner_scope 一致性、资源上界（cap/clamp/deadline/digests）、stop_on_fatal 分类、OpenAPI 无模型名碰撞、0111 迁移对称/单头、J1-J3 真实 oracle 断言非空转。

## R1 后验证

- 后端：`pytest tests/unit/batch_production/ tests/integration/test_pi_batch_production_journey.py tests/unit/workflow_runtime/ tests/jobs/ tests/unit/model_authoring/ tests/test_adr_numbering_contract.py tests/test_api_docs_drift.py tests/test_endpoint_scope_matrix.py tests/quality/test_api_compatibility.py` → **全绿**（批次 89→含 R1 回归；总 925+，质量门全过，OpenAPI 快照刷新）
- 前端：`pnpm vitest run components/batch test/i18n components/sidebar` → 450 passed
- perf：plan_100=9.7ms；100×4 e2e=11.2s（有界）
- ruff/mypy：我的文件全净；其余为 master 既有债（25 ruff / 1 mypy / debt ratchet / dep bounds 与基线逐字一致）
