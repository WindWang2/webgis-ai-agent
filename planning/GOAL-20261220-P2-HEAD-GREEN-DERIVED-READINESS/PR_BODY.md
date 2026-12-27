# PR: p2: master 头部全绿验证——派生文件漂移归零 + 锁文件新鲜度 + 债务基线与日期断言两个残余 + 发布就绪度 + CHANGELOG 0.1.19

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261220-P2-HEAD-GREEN-DERIVED-READINESS 任务书（goal-loop 全自动执行，基础完善面）。前置：12-19 波七条（#2479–#2485、#2482）+ #2478 + #2486 已于 2026-12-20 全部合并，master 头部从未拿到完整门禁结论。
- Baseline：`origin/master @ 345d3c4aa`（2026-12-21 开局 fetch 实测无前移、open PR/issues 均为 0；续轮 10:00Z 复核仍未前移，在飞 PR 见「合并顺序」）。
- Dedup：两个残余测试已被在飞合并列车修复（#2486 债务棘轮、#2478 携带日期断言 346ee5136）——本波只做基线收紧与终态落盘、测试文件零改动；兄弟边界——P1（production.yml/ci-queue-triage/守卫脚本/README CI 节）、P3（app/tools+GIS+storymap+gis_harness+扩展+地图故事组件）、P4（python_exec+工作台前端）、P5（通知投递/面板/旅程）零触碰（`git diff --name-only` 机检 25 文件全在自有面：18 个仓库文件 + planning 目录 7 文件）。

## 根因与证据（Problem Evidence）

1. **派生漂移**：任务书 8 项为上一波分支时点快照；本头部实测 4 项（RELEASE_READINESS / QUALITY_MANIFEST / execution-catalog-docs / lockfile-freshness）——#2478 新增 3 工具（fetch_external_json / geodesy_overlay / storymap_author）未再生目录与 manifest，锁文件落后 soupsieve 4.1.6 一个补丁版，RR 快照停留在上一头部 `d8cd41025`。
2. **RR preflight 红项**：`docs/integration/RELEASE_READINESS.json` 的 integration_preflight fail，根因是 #2482/#2484 分配迁移 0124/0126 后未推进 `docs/integration/ownership.json` 簿记水位（123 < 126，报错信息自带处方「分配后未推进 ownership.migration_watermark？」）。
3. **QUALITY_MANIFEST 再生揭露真实 findings**：`TOOL_DESCRIPTOR_INCOMPLETE 2 > 基线 0`（fetch_external_json / geodesy_overlay 缺 `capabilities` 描述符，#2478 引入；修复面 `app/tools/**` 为 P3 并行占用，禁触）——如实留红归属，不上调基线、不加 waiver。
4. **债务基线**：#2486 已收敛 classify 注解回归（+1 unannotated 归零），但基线仍停留在 12-19 P1 波的收紧值——master 先前 PR 修了 frontend/test 代码没降基线（frontend_explicit_any 382 vs 实测 335 等五处余量）。

## 改动清单（Architecture & Files）

- **派生再生**（全加性/机械）：`docs/catalog/execution-catalog/*`（3 文件，+3 工具条目 / 0 移除，`provider_output_contract_divergence` 等计数同步）、`docs/quality/QUALITY_MANIFEST.md` + `quality-manifest.json`（tools 696→699；findings 棘轮 FAIL 诚实披露）、`docs/quality/QUALITY_REPORT.md` + `quality-report.json`（级联）、`docs/quality/generated-artifacts.json`（账本 --update）、`docs/integration/RELEASE_READINESS.{json,md}`（显式重生成）、`requirements.lock`（soupsieve 4.1.5→4.1.6 单行重编译，uv 0.13.1 与 CI 同版）。
- **依赖声明窗口（本 PR 唯一非派生、非文档的改动）**：`requirements.txt` 的 `pyarrow>=26.0.1` → `pyarrow>=26.0.1,<27`（加 2 行注释）。缘由：pyarrow **27.0.0 于 2026-12-21T09:57Z 发布**，无上界时 Lockfile Freshness 重编译会直接选中这个未经评审的大版本（仓库约定：大版本前移走显式升级评审，见 CHANGELOG 0.1.15 节与 12-19 P1 D2）。加上界后 `refresh_derived_artifacts.py --lock` 重编译的 lock 与此前**零 diff**（`pyarrow==26.0.1` 不变）——**零依赖变化**。要升 27：回退该行并重编译即可。详见 DECISIONS D14。
- **簿记清偿**：`docs/integration/ownership.json` 水位 123→126（**恰 1 行 diff**）→ integration_preflight fail→pass。
- **债务基线收紧**（只减不增，`min(基线,实测)` 逐键）：`scripts/debt_ratchet_baseline.json`——frontend_explicit_any 382→335（1 键下调 16→8 + 3 键归零删除）、assertless_tests 58→57、unannotated_defs_pct 6.97→6.93、god_modules 仅 semantic_checks.py 2608→2575；except_silent/unannotated_defs/dict_str_any 无空间不动；0 值死键清除不弱化棘轮（gate 对缺失路径按 0 处理，`scripts/debt_ratchet.py` 的 `base_map.get(path, 0)`）。
- **质量文档**：`docs/quality/MASTER_CI_STATUS.md` 追加 12-20/21 波节（第 1、2 次读取，全部 queued，不改写历史；相对 origin/master 纯追加）；`docs/quality/SHARD_RED_LIST.md` 残余两行（§一 分片 3/5 行）更新终态，其余零触碰（diff 2 insertions/2 deletions 机检）。
- **CHANGELOG 0.1.19**：`## [0.1.19] - 2026-12-20`，区间 `d8cd41025..origin/master` 全部 **9 个** first-parent 合并（12-19 规划波次 7 + 公开 API 高阶场景 1 + 质量修复 1），条目数 9 = `git log --merges --first-parent d8cd41025..origin/master | wc -l`。
- **共享台账**：`.goal-loop-ledger.md` 追加补账节（12-19 波七目录 7 完结行 + 1 核验行，diff 20 insertions / **0 deletions**）。
- 新增：`planning/GOAL-20261220-P2-HEAD-GREEN-DERIVED-READINESS/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`（7 文件）。
- 修改：无 app/、tests/、frontend/、工作流文件——**代码零改动**；`requirements.txt` 仅 pyarrow 加上界 1 行（+2 行注释，见上）。

## 验证命令与输出摘要（Test Evidence）

- `python scripts/refresh_derived_artifacts.py --check` → **exit 0**（两遍）：`refresh_derived_artifacts: 全部派生文件 fresh ✓（--check：零写入）`
- `python scripts/check_generated_staleness.py --check` → **exit 0**（两遍）：`generated artifacts up to date (input fingerprints match)`
- 锁文件新鲜度本地等价：`uv pip compile requirements.txt --python-version 3.12 -o <tmp>` + `diff -I '^#'` → 重编译后与入库 lock **零差异**；`python scripts/check_dependency_consistency.py` → **exit 0**（`OK: requirements 与 lock 一致（55 个需求全部被钉版满足）`）
- 锁文件新鲜度续轮（PR 创建后复验，2026-12-21T10:0xZ）：曾因 pyarrow 27.0.0 上游发布转红（流水线同口径重编译差异恰 1 行 `pyarrow 26.0.1→27.0.0`）；`requirements.txt` 加上界 `<27` 后 `refresh_derived_artifacts.py --lock` → **exit 0** 且 lock 零 diff，`check_dependency_consistency.py` → **0**，`check_dependency_bounds.py` → **0**，依赖闸 6 文件 `pytest` → **62 passed**，`refresh_derived_artifacts.py --check` → 回到 **exit 0**、`check_generated_staleness.py --check` → **exit 0**（上两条验收命令的续轮读数以此为准）
- `pytest tests/unit/test_debt_ratchet.py tests/unit/test_session_fork_merge.py -q --no-cov` → **87 passed**（两遍：174.8s / 207.6s；任务书路径 `tests/test_debt_ratchet.py` 实为 `tests/unit/test_debt_ratchet.py`，已按实际路径执行）
- `python scripts/debt_ratchet.py check` → **exit 0**（两遍）：`debt ratchet OK — 各指标未超基线`；基线前后值：frontend_explicit_any 382→335、except_silent 352→352、assertless_tests 58→57、unannotated_defs 1866→1866、pct 6.97→6.93、dict_str_any 9474→9474、god_modules 19→19（semantic_checks 2608→2575）
- `python scripts/check_integration_preflight.py --report` → **exit 0**（水位清偿后 0 个失败检查）
- 四项静态检查（退出码已入 BASELINE.md）：`ruff check app/ tests/ scripts/ main.py manage.py` → **0**（All checks passed!）；`python -m mypy` → **0**（Success: no issues found in 41 source files）；frontend 下 `corepack pnpm@10 install --frozen-lockfile --lockfile-only` → **0**（Done in 427ms，零文件改动）；`debt_ratchet.py check` → **0**
- 边界机检：`git diff --name-only origin/master...HEAD | grep -E "<P1/P3/P4/P5 占用面模式>"` → **无越界文件**；`git diff --check origin/master...HEAD` → 通过
- OpenAPI 快照：`tests/quality/test_api_compatibility.py`（refresh 内含 check）PASS——本波零端点改动，BREAKING = 0；续轮直接单文件取证 `pytest tests/quality/test_api_compatibility.py -q --no-cov` → **15 passed**，exit 0（`test_snapshot_matches_and_no_breaking_changes` 参数化全绿）
- 关键 Oracle 验证连续两遍一致：refresh --check / staleness --check / debt ratchet check / 定向 87 passed 均第二遍复跑通过
- 纪律：全程无前端构建、无后端全量测试；单条命令 10 分钟帽；并行度 ≤2；不等线上 CI、不使用 `gh pr checks --watch`

## 头部读取记录摘要（WP5）

**第 1 次读取**（2026-12-21T00:14Z 预读 / 00:23Z 落盘读取，结论一致）：`345d3c4aa` 三条运行——CI/CD Pipeline **50641360559**（16 job 物化：14 queued + 2 skipped）、contract **50641360657**（2 job queued）、CI Queue Triage **50641360529**（guarded queued + report skipped）——入队 9h19m 全部未开始执行，失败步骤与错误行「无」（未开始执行即无产物）。

**第 2 次读取**（2026-12-21T10:00Z，本 PR 创建后复读；头部未变）：三条 push 运行入队 **18h55m** 仍全部 queued、0 个 job 开始执行（`updatedAt` 停在 12-20T15:27Z）；同 sha 另有两条夜间 schedule 运行同样排队——CI/CD Pipeline **50759006106**（14 queued + 2 skipped）、quality-e2e **50768970817**（4 job 全 queued）。失败步骤与错误行「无」。补充实测：`gh run list --branch master --workflow "CI/CD Pipeline" --status success` 最近一条为 **2026-11-04T12:04Z**（run 41826057718）。同次读取全仓 queued 运行 15 条（master 5 / P1 分支 4 / P3 分支 3 / 本分支 3）、in_progress **0** 条——执行器未在消费队列。与 12-17/18/19 三波及第 1 次读取同型：账号级执行器容量问题，非代码红灯。两次读取均已追加 MASTER_CI_STATUS（不改写历史）。

## 发布就绪度逐项结论（WP4，详见 DECISIONS D6）

- verdict：**NOT-READY**（保持诚实——本 PR 无法自证 READY）
- `quality_manifest` **pass** / `contract_drift` **pass** / `integration_preflight` **pass**（水位 123→126 就地清偿后）/ `frontend_behavior` **pass**
- 车道 10 条 **not-run**（quick/backend 为发布政策必验）——「本地面未跑车道」的诚实报红，非真实未就绪项；READY 判定留待本地 `--runner-report` 运行或 CI release DAG
- 真实未就绪项（就地已清偿）：仅 preflight 迁移水位簿记一项
- violations 3→2：移除「gate integration_preflight 未通过」，保留两条 lane not-run

## 残余风险与红灯归属（如实披露）

1. **findings 棘轮 FAIL（2 例，#2478 引入）**：fetch_external_json / geodesy_overlay 缺 `capabilities` 描述符 → `TOOL_DESCRIPTOR_INCOMPLETE 2 > 基线 0`；`test_findings_ratchet_gate::test_ratchet_passes_against_committed_baseline` 在纯净 `345d3c4aa` 上同红（测量活 registry，与提交物无关，非本波引入）。修复面 `app/tools/**` 为 P3 并行占用面禁触——**留红归属 P3**；目录 conformance warning `capability_binding_unbacked` 270→271 同源同归属。本波拒绝以「上调 findings 基线 0→2」或「加 waiver」粉饰（基线只许下降、waiver 目标态是无需 waiver）。
2. 头部运行未完成（容量问题）：第 2 次读取（2026-12-21T10:00Z）三条 push 运行入队 18h55m 仍全部 queued，全仓 in_progress 0 条——执行器未在消费队列，master 门禁完整结论在容量恢复前拿不到；本波按纪律如实落盘，不预测、不监视、不代做队列治理（P1 面）。
3. 本机工具版本差（ruff 0.17.6 / mypy 2.4.1 vs CI pin 0.16.8 / 2.3.1）为常量，四项检查本机 exit 0，CI 以真实 lane 为准。
4. **移交下波（review P2-1/P2-2）**：共享红灯清单 `SHARD_RED_LIST.md` 对当前头部已过期——第三个红测试 `test_findings_ratchet_gate::test_ratchet_passes_against_committed_baseline`（#2478 引入的 findings 棘轮 2 例，残余风险第 1 条）未获共享清单新行；该测试进入 backend 分片收集面后 master CI 恢复执行时对应 shard 将红。下波应补红灯清单行（归属 P3 / #2478）并在分片归因时引用本条，避免误判为自身回归。本波授权面仅 §一 两行，不越权扩面。
5. **#2489（P3，在飞）按其当前 diff 不会自动清偿第 1 条的 2 例**（2026-12-21T10:00Z 续轮核对）：`capabilities` 直取各工具注册元数据的同名字段（`app/lib/quality/manifest.py`：`getattr(d, "capabilities", ())`，`GATE_FIELDS` 之一）；#2489 的 diff 中除一条新增测试的函数名外没有任何含 `capabilities` 的新增行，对 `fetch_external_json` / `geodesy_overlay` 补的是 `side_effect` / `data_mutations` / `output_semantic_type` 等其他元数据，也未触及 manifest.py。判断基于 diff 文本（未在其分支实跑 manifest，该 PR 合并前仍可能变化）。→ 本 PR 在 #2489 之后 rebase 再刷时，QUALITY_MANIFEST 的 findings 预期仍为 2，属已知留红；清偿需 P3 所有者显式补这两个工具的 `capabilities` 声明。
6. **pyarrow 上界 `<27` 是保守选择，不是结论**：27.0.0（2026-12-21 发布）未做任何验证；升级须走显式升级评审（至少后端全量测试——raster_sampling publish / materialize_geoparquet / sample_table 是 pyarrow 硬依赖面，见 `requirements.txt` 注释）。在此之前 Lockfile Freshness 在 26.x 内保持新鲜。`requirements.txt` 不在任务书所有权清单内、也不在任何并行波占用面——此项为披露的边界判断（DECISIONS D14），维护者若要直接升 27，回退该行并重编译即可。

## 合并顺序

**本 PR 最后合并**：其余 4 条并行波（P1/P3/P4/P5）合并后本 PR rebase 并再刷一次派生文件（`refresh_derived_artifacts.py` + `gen_release_readiness.py`）再更新本 PR。不合并、不等 CI。

续轮核对（2026-12-21T10:00Z）：master 仍为 `345d3c4aa`（未前移，暂无需 rebase）；在飞并行 PR 为 #2487（P1）与 #2489（P3），P4/P5 尚未开 PR。与本 PR 的文件重叠：#2487 同改 `docs/quality/MASTER_CI_STATUS.md`（双方都在文末追加本波读取节，后合并者 rebase 时会有文本冲突，解法 = 两节都保留）；#2489 同改 `docs/quality/generated-artifacts.json`（账本，rebase 后重跑 `refresh_derived_artifacts.py` 即消）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 subagent（只读，与实现者分离）；结论：**ACCEPT**
- 计数：P0 ×0 / P1 ×0 / P2 ×2 / P3 ×6
- Reviewer 独立复现：9 个派生闸 check 全 exit 0、债务基线 measure 与新基线逐路径相等且被删键实测 0、锁文件重编译逐字节吻合、四文档纯追加/2 行授权改动机检、gh 三运行与 9 merge 事实核对一致、定向 87 passed 复现、边界 grep 零命中
- 逐条清偿：P3-1（CHANGELOG「组内按合并顺序」与排列不符）→ 本回合重排 12-19 波组为真合并序；P3-2（读取批次措辞不一）→ 本回合统一落盘措辞。P2-1/P2-2 与 P3-3~P3-6 见「残余风险/Out of Scope」移交与保留说明。
- 未清偿项：无 P0/P1；P2 两项为下波移交（见残余风险第 4 条）
- 增量复核（review 之后的提交 f360adc7c..05103b864，续用同一 reviewer）：**ACCEPT**，P0×0 / P1×0 / P2 无新增 / P3×4（流程备注）
- 终轮复核（pyarrow 上界提交 05103b864..5d6aec925，同一 reviewer）：**ACCEPT**，P0×0 / P1×0 / P2×0 / P3×5；事实链与五道闸全部独立复现，两处约定引用逐字核实无曲解，边界处理定性为「已披露的保守判断」；P3-1 注释「零重编译」措辞瑕疵已修。详见 REVIEW.md

## 风险与回滚（Compatibility & Rollback）

- 兼容性：零代码改动；全部为派生文件机械再生 + 簿记 + 文档。锁文件仅 soupsieve 补丁前移（4.1.5→4.1.6，逐行核对无其他差异）。债务基线只减不增。RR verdict 语义不变（NOT-READY 保持）。
- 回滚方式：revert 单提交即完全退出（无 schema/DB/flag 变更）；派生文件可随时再生成。
- 残余风险：见上节六条。

## Out of Scope

- 不修 findings 棘轮 2 例（P3 面，归属 #2478 引入）；不上调任何基线、不加 waiver
- 不改 P1/P3/P4/P5 占用面（机检通过）；不改仓库分支保护设置
- 不等待头部三条运行、不合并本 PR；CHANGELOG 只收 0.1.19 区间（0.1.18 终点之后）
- 测试文件零改动（日期断言修复已由 #2478 在-master）
- 不做 pyarrow 27 大版本升级（本 PR 只加上界保鲜；升级须走显式升级评审，归属依赖波）；不代做 CI 队列治理（P1 面）
