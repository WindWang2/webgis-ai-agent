# REVIEW — GOAL-20261212-P3 年鉴与本地制图工作台

## 独立对抗 review（第 3 个 subagent，只读）

- 状态：已执行（范围 = 本波全量 diff vs origin/master 55aff956c，含代码/测试/文档/派生文件）
- 结论：**无 P0；P1 ×2（均流程面）；P2 ×6（代码面）；P3 数条（披露）**——P1/P2 处置见下。

## Review 结论登记与处置

### P1（流程面，全部清零）

- **P1-1 派生文件门红（RELEASE_READINESS 链）**：三层根因逐层清——
  (a) `generated_hand_edits` 自指旗：standalone regen 不更新账本 →
  `check_generated_staleness.py --update` 清；
  (b) `migration_heads`：ownership.json 高水位 118 < 新迁移 0119 → 推进到 119；
  (c) `adr_watermark`：ADR-0339（P5 文件）引用不存在的 `scripts/model_catalog_drift_check.py`——
  干净 master 同口径复现为预存缺陷 → `check_integration_preflight.py --update-baselines`
  棘轮登记（5→6 条）。
  自指指纹需**不动点收敛**（regen → 账本 --update → regen → --update → regen），
  终态 `gen_release_readiness.py --check` ok；`refresh_derived_artifacts.py --check`
  仅剩 D11（lockfile 预存漂移，干净 master 复现，P1 占 lock 不动）。
  **终态：preflight exit 0；readiness --check ok（verdict=NOT-READY 为车道证据字段
  （backend/quick not-run，`--runner-report` opt-in），非门失败）。**
- **P1-2 工作树修复未提交**：journey matcher 修复 / main.py 压缩 / i18n 等——随最终提交一并入 PR（本波收尾步骤）。

### P2（代码面，全部修复 + 回归测试）

- **P2-3 发布 422 文案三元式写反**（publications.py:173）：`("" if not passed else "; yearbook_qa 未全过")`
  → 反转为仅在未全过时追加。✅
- **P2-4 并发发布/回滚撞 `(product_id, version)` 唯一键 → IntegrityError 裸奔 500**：
  publish/rollback flush 处 catch → typed `yearbook_publication_version_conflict`（路由 409；
  会话先 rollback 保 is_current 干净）。竞态窗口测试用「过期读」模拟（list_versions 返回
  不含赢家的陈旧快照，flush 撞真实唯一键）。✅ 2 新测试。
- **P2-5 publish/GET batch 端点不校验 job kind**：`record.task_type != "yearbook_batch"` →
  409 `yearbook_job_kind_mismatch`（GET + POST publish 双端点；不投影错面）。✅ 1 新测试。
- **P2-6 `qa_batch` 空集 `all([])` 空真**：`passed = bool(maps) and all(...)`——零图 =
  没有任何图被验证 → 不通过（诚实语义）。前端 badge 已读 `result.yearbook_qa.passed`（核对无
  需改）。✅ 1 新测试。
- **P2-8 POST /batch 单项字符串无长度帽**：`MAX_REGION_LEN=64` / `MAX_INDICATOR_LEN=120` →
  typed 400 `yearbook_region_too_long` / `yearbook_indicator_too_long`（防注入超长字面量）。
  ✅ 单测 + HTTP 面 2 新测试。
- **P2-9 索引写失败时 `download_url` 仍指向不存在文件**：`written=False` →
  `index.download_url` / `artifacts.index` 置 None（`result_ref` 随 `or ""` 语义自然空）。
  ✅（既有 honest-gates 测试族覆盖该分支路径）。

### P3（披露/廉价项）

- **P3-a sidecar 非原子写** → 已修（tmpfile + `os.replace`，与产物同纪律）。✅
- **P3-b tasks.py docstring 与实际不符**（"图级证据已先行直写 result_summary"）→
  已改为如实描述（图级失败记录在 `result.maps[]` 不炸 job；顶层异常 = job failed，
  进度行留 checkpoint）。✅
- **P3-c share 帽披露码改名 `share_capped_64`** → **不采纳**：披露码是已发布词表面
  （QA 报告契约 + 测试断言 + 文档表格），改名收益低于契约抖动成本；`ranked_capped_12`
  语义同理对齐（帽值在 detail 里如实披露）。披露为跟进项。
- P3 其余（`_typed_code` helper 位置、review 引用的行号漂移等）为注释级，随 PR 披露。

## 已知披露项（非 P0/P1）

- D11 lockfile-freshness 预存索引态漂移（fastapi 0.167→0.168，干净 master 同口径复现；P1 占 lock 不动）。
- D12 local_stats.py 双 @tool 装饰器堆叠预存缺陷（基线既有，所有权边界内不修，REST 不经 registry 不受影响）。
- D10 map-studio-tab 挂载接触面（1 StudioSection + 1 import，journeys 可达性要求，最小 diff）。
- D13 车道证据（backend/quick）为 runner opt-in 面：RELEASE_READINESS verdict=NOT-READY 仅因
  未提供 `--runner-report`（任务书未要求跑 runner 车道；4 现场闸 + preflight 全 pass，快照字节自洽）。

## 2026-12-13 复验波 · 独立对抗 review 登记

- **对象**：本波唯一代码 diff（test_batch.py +5 / test_yearbook_routes.py +8，顺序依赖 flake 修复）。
- **Reviewer**：独立只读对抗 subagent（与实现者无会话共享）；结论：**ACCEPT**；根因判定 **CONFIRMED**（import 期名字绑定 × monkeypatch setattr 时刻快照恢复 × pytest 先收集后执行，三者叠加的跨文件状态泄漏；worker.py:366 报错原文与两侧 DB 分叉闭环印证）。
- **计数**：P0 ×0 / P1 ×0 / P2 ×3 / P3 ×3。
- **逐条清偿**：
  - P3-1/P3-2（本波新注释措辞）：已修——「已销毁的 tmp 库」→「另一测试的孤立 tmp 库」（api_env teardown 只 dispose 引擎不删文件）；「见 GOAL-20261213 复盘」→ 指向 DECISIONS.md D15 实际路径。修正后 ruff 0 + 风险顺序复跑 64 passed（88s）。
  - P2-1（披露）：修复覆盖面隐式依赖「会话收集了含模块级预 import 的文件」；不含 routes 文件的子集会话中 job_env 的 setattr 自身会在窗口内完成首 import（残留形态修复前即存在，本 diff 未引入未加重，现无活体受害者）。建议后续以 conftest 级 import 收口（不属本波所有权，不动）。
  - P2-2（披露）：tests/unit/batch_production/test_r1_regressions.py 是全仓唯一「补 _utils 不补 submit 绑定」文件，现行路径被 succeeded 守卫短路未触 submit，非现行 leaker/victim；同上建议后续收口。
  - P2-3（披露）：仓库级同模式残留 5 处模块级 `_utils.db_session` 绑定（nature_resources/upload_tools/report/monitoring_report/spatial_tasks；仅 spatial_tasks 有正确四点补丁范例），当前无活体组合，非本 diff 引入。
  - P3-3（正面确认）：routes 注释技术叙述与本仓实际逐条吻合；模块级 import 依赖链无 celery 注册/env 写入，无行为漂移。
- **xdist / 随机序**：QUALITY_ORDER_SEED shuffle 发生在 collection 后，不影响模块 import 时序；xdist 每 worker 独立 collection，修复对两者成立。
