# REVIEW — GOAL-20261210-P2-SHARD-CONVERGENCE-B-EXTERNAL-DOMAIN

Reviewer：独立对抗 review subagent（只读、独立于实现者，与分片终验并行启动）。
结论：**ACCEPT**（无需修复即接受；P3 全部不阻塞）
计数：P0 ×0 / P1 ×0 / P2 ×0 / P3 ×4
Reviewer 验证：定位实证 + 61 个目标单测本地全绿（未跑全分片，避免与主 agent 终验争用）。

## 逐项审查结果

1. **断言强度 —— 无删断言/自证**：全 diff 移除的 assert 仅 8 行，逐行核对均为等价或更强回填（issue543 两行跨会话断言包进 bind_runtime_context 后真正命中 SQL 会话过滤；authz 匿名域进位与 reuse_index.py/executor.py 产品行为逐行对证；divide_zero isnan.all 严格强于旧析取；3 处负例升级为 _calc_outputs 全目录扫描）。bind_runtime_context 全部 11 处绑定值与调用值逐一相同；负例 test_no_session_honestly_fails 未包（NO_SESSION 钉死）。app.lib.runtime.context 与 app.core.runtime_context 为同一 ContextVar（前者 re-export 本体）。
2. **产品改动正确**：client.py 恢复的 proc.wait(timeout=5) 与 d8c855a94 前逐字等价；kill() 全部调用点核查（持锁 wait 最坏 5s、与回归前行为完全相同、无新死锁）。三个 tier 降级的域标注全部真实可达（DOMAIN_KEYWORDS dataset/mapspec/cartography/report/statistics 键逐一确认；list_available_tools 自救通道 tier=1 恒在）；tier-1 总数实测 40。
3. **越权 —— 零触碰**：atlas_jobs.py / session_model_views.py / requirements.lock / production.yml / CHANGELOG / quality 门 / frontend/e2e / quality-e2e.yml / SHARD_RED_LIST / atlas-workflow / chat / model_runtime / pi_* / index.mjs 均不在 diff。
4. **沙箱夹具安全、零仓库写入**：实测跑 5 个测试后 data/tmp_v3_tests mtime 不变；_numerical_owner_roots 在 chdir 之后解析 → 所有权根与沙箱一致；finally 清理在 chdir 还原前执行。
5. **tier_guardrail 随动 ≠ 改断言以变绿**：实证 dataset 域 137 工具、6 核心工具仍在注册表但确不进两条查询首轮投影（旧断言在本波之前已红，属 #981 预算填充产品演进）；新断言三重钉（整域激活 + 核心在注册表 + 显式点名可达）。
6. **conftest 4 键与 Settings 默认严格等价**（config.py:226/230/231/451 逐一对照）。
7. **其余核验**：invalidation_e2e project_id 同域对齐 c7d1feee8；fabric 夹具钉 settings 属性实时读取（守卫语义零改动）；refresh_routes editor 升级有 endpoint-scope-matrix.csv:629-638 + scopes.py:127-136 契约背书。

## P3 发现与处置（全部不阻塞）

- **P3-1** test_raster_runtime_v3.py 多处 `r` 在 try 内赋值、finally 引用 `r["output_path"]`：若 raster_calculator 意外抛错，finally 会 UnboundLocalError 掩盖原始异常（测试仍红，仅损失诊断信息）。**处置**：分片终验运行中不改测试文件（保证验证证据与提交内容一致）；建议后续波次 finally 内加 `r is not None` 守卫。
- **P3-2** tier_guardrail dataset 断言从「6 核心工具进投影」弱化为「整域交集 ≥1 + 注册表在场」：有实证合理性与补偿断言；「核心接入工具首轮投影」保证自此无测试钉，知会后续波次。**处置**：披露（PR body 同步）。
- **P3-3** client.py kill() 持锁 wait ≤5s：与回归前行为相同、有界，仅记录。
- **P3-4** 仓库 data/tmp_v3_tests 残留沙箱化之前的旧产物（非本 diff 运行产生；目录 gitignored）。**处置**：分片运行期间不清理（102/103 文件仍写该目录）；PR 前清理确认。

## Reviewer 覆盖面

git diff 全量比对（15 文件与任务清单完全一致）+ DECISIONS.md 交叉核对 + d8c855a94/f1a53effb/c7d1feee8/c3a9cad47 逐 commit 对证 + DOMAIN_KEYWORDS/Settings 默认值逐行对照 + 61 单测亲跑。

## rebase 增量自审（独立 review 之后新增，主 agent 自查 + 逐项验证）

review subagent 的 ACCEPT 覆盖 rebase 前的 15 文件面。rebase 到 master ec60e6d24 后新增以下改动，逐项自查：

1. **intent_semantic 规则**（指标名词 negative lookahead + explicit_distribution_map SPEC 29）：行为面仅影响含「分布图/比例符号」的查询分类；benchmark 全矩阵（≥300 例）+ test_intent 47 passed 两遍，无其它语义漂移。
2. **14 个类型注解**（atlas_jobs/workflow_schedules/workflow_templates/tool_catalog/map_operations.contracts）：纯注解，py_compile + 相关路由测试 + ruff 全绿；`from __future__ import annotations` 在位。
3. **local_yearbook 重复 title 键删除**：dict last-wins 语义不变（两键同值），test_yearbook_choropleth 1 passed。
4. **ADR 0336/0337/0338/0339 首行标题**：仅首行，正文零改动；adr_numbering 9 passed 两遍；0339 未引入术语表 section（白名单只进位 0336/0338）。
5. **meta 契约测试随 P5 enum 迁移**：断言改读 schema enum（机器消费面，强于字符串解析）；test_tool_meta_contract 5 passed 两遍。
6. **planner 文档串去工具字面量**：docstring 改写，行为零变化；golden orchestration 20 passed 两遍。
7. **strict-tool-manifest 再生**：`pi_strict_hygiene --dump-manifest` 后 7 passed 两遍。
8. **派生物一键 refresh**：refresh_derived_artifacts.py 全步骤（quality/science/catalog/build-info/账本）；RELEASE_READINESS 保持 P1 版；requirements.lock 零改动。
9. **import_commit 轮询窗 60s**：有界轮询纪律（同文件先例 30s 下限）；单跑两遍绿；分片内 a/b 翻转属负载顺序面（披露）。
10. **ruff 两处**（F601/F821）：语义零变化。

结论：增量面自审通过（无 P0/P1）；分片终验覆盖。
