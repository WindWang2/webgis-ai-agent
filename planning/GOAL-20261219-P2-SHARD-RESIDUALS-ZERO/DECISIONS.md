# DECISIONS — 2026-12-19 P2 分片残余归零

## D1 WP2：Pi 对话链 7 例全部分诊为「测试过期」，产品零改动

**引入 commit 双双为 2026-12-18 23:24 的 qa-openapi 修复（随 #2474 合并列车入 master）；#2474 本体（78ddd1561，vendor Pi v1.8.0→v1.10.0）不是任何一例的根因：**

- **D04 = `31119bbcd`**「空 final answer 不再伪装成成功 task_complete」：流式泵在 `agent_settled` 且无用户可见正文（reasoning 不计）时抑制 `task_complete`、改发 `task_error(error_class=empty_result)`，settle cause 归一 `model_error` → kernel status `failed`。落点 `app/agent_pi_bridge.py:4652-4662`（置位）、`4767-4776`（task_error 下发）、`_settle_turn_outcome` 新增 `empty_completion`（2438/2488/2499）、`app/services/harness_kernel/settle.py:201`。该 commit 自带新契约集成测试（`test_stream_prompt_empty_final_answer_is_task_error_not_success`），但未同步 4 个旧测试文件。
- **D03 = `3b6b67b8d`**「只读工具不再推进 unchanged_map/workflow 硬停连击」：`GisProgressTracker.record_call` 对 `is_read_only` 早退（`app/services/chat/no_progress.py:296-306`），只同步 epoch 基线。

**逐例分诊（7/7 = 测试过期；修复 = 夹具同步新契约，断言零改动）：**

| 例 | 根因 | 修复 |
|---|---|---|
| sse_idempotency::test_duplicate_agent_settled_single_terminal | 无正文结算 → empty_result；**去重闩本身完好**（kernel_ends 恰 1） | 脚本补 text_delta |
| sse_idempotency::test_map_turn_still_finalizes | 同上；map_finalization 照发（D04 注释「地图完成态仍照常下发」） | 脚本补 text_delta |
| parity::host_closing_precedes_task_complete | 同 D04 → 无 task_complete → StopIteration；先序机制（bridge:4720-4728）完好 | fake_request 补 text_delta |
| turn_state_machine::tool_wait_phase | 同 D04（首断言 task_complete 缺失）；相位入账 observe_tool_event（bridge:4520）正常 | `_feed_tool_turn` 补 text_delta |
| nested_no_progress::control_hard_stops / nested_no_advance | D03：fixture 的 `qa_read` 是 pure → is_read_only 早退 → 连击恒 0 → 硬停永不触发；测试前提「只读顶层调用硬停」正是 D03 刻意删除的行为（Open-6 合法轮询误杀） | fixture 增设 `qa_mutate`(state_mutation) 供顶层路径，嵌套保持 pure 只读 |
| settle_timeout_bridge[True] | D04 只改流式泵：无正文 → failed 而非 completed；协调者拒答降级腿只在 `status=="completed"` 可达（settle.py:845-849）→ 拒答停滞从未进入。[False] 绿因非流式 `prompt` 不设 empty_completion | 流式脚本补 text_delta |

**附带披露（不属本失败，留 D04 owner 决策）：** ① 无正文但产出地图的 turn 现以 task_error 收尾（客户端见地图 + 错误泡）——是否豁免 `_turn_map_product is not None` 待产品拍板；② D04 未覆盖非流式 `prompt` 路径（stream/non-stream parity 残差）。

## D2 WP3：worker 丢失清扫与过期清扫同 cutoff 口径；竞态用例确定性重排

- **根因**：#2469（`f468d5666`）把 stale 阈值唯一所有权移入 `sweep_stale`（自算 cutoff、SELECT 与条件 UPDATE 共用同一 `require_heartbeat_before=cutoff` 心跳复查），chaos 注入层 `_hyper_stale_find`（`tests/fixtures/chaos.py:645`）签名未跟进 → `TypeError: ... unexpected keyword argument 'cutoff'`。产品路径（store.py sweep_stale、app/main.py:759 周期清扫）本身正确。
- **修复口径**：夹具补 `cutoff` 形参并**同口径转发**；「worker 心跳已停更久」由播种数据承担（`heartbeat_age_s=2×DEFAULT_STALE_AFTER_S`，heartbeat_at 与 started_at 同步回填）而非强制 stale_after_s=0——强制超陈旧会让 SELECT 命中、条件 UPDATE 匹配 0 行（复查谓词拒绝），恰是被测契约的失效形态。legacy 直调（无 cutoff）保持 stale_after_s=0 强制。
- **竞态用例**：`test_sweep_loses_race_to_concurrent_heartbeat`——沿 find_stale seam 注入确定性重排（与 chaos fault 同款 seam）：SELECT 命中陈旧 job → 心跳刷到 now → 条件 UPDATE 必须匹配 0 行 → 活 job 不被并发清扫误杀。权威缝隙覆盖另有 `tests/unit/test_job_stale_heartbeat_fence.py`（SELECT 后心跳刷新的 monkeypatch 缝隙法 + SQL 字面量断言）；本用例补 sweep_stale 层到端集成。备选方案（subagent 提议：注入点上移 patch sweep_stale 强制 stale_after_s=0）被否——它绕开 #2469 复查谓词，弱化被测契约。

## D3 WP4：补算法链 = 扩既有描述符 tool_candidates（零派生漂移）

- **误声明构成**：三个物化工具（materialize_dataset / materialize_remote_raster_asset / read_coverage_subset）声明 `dataset_materialization`，而该 capability 的算法派生面只有 `public.observation.materialize`（GBIF/Open-Meteo，输出 geojson_fc/json）；工具真实输出 `ref` ∉ 派生面 → suspected_misdeclaration 17→20。声明由 8f60eeeae（12-12 富化批量）晚于基线加入。
- **路径裁决**：
  - 新增 AlgorithmDescriptor（`public.data.remote_materialize`）：**否**——目录文档 `docs/science/ALGORITHM_CATALOG.md` 的 generate() 投影逐算法 bullet + 统计行 `algos.count`，新增描述符必改变字节 → 派生漂移扩散。
  - 修 output_semantic_type ref→geojson_fc/json：**否**——谎报输出面，`output_semantic_type` 有真实消费方（capability_availability:340 / execution_catalog:411 / runtime_manifest:295 的规划与地图模型路由）。
  - **采纳**：扩既有 `public.observation.materialize.tool_candidates` += 三工具。目录 bullet 不投影 tool_candidates、无新增描述符 → 目录文档字节不变、算法计数 276 不变（G02 oracle pin 不动）。三工具均已注册（validate 的 native 工具存在性可过）。语义成立：capability 描述符自述即「materialize_dataset / materialize_remote_raster_asset / read_coverage_subset 声明」——算法链登记让声明 ↔ 派生面一致。
- **结果**：suspected_misdeclaration 20→**17**（=棘轮上限，未上调）。

## D4 WP5：角色预算表移出 spawn 说明，改按需发现（根除 import 顺序耦合）

- **762 构成**：固定前缀 169 + 角色预算块 593（基础 13 角色 463 → 说明 632；agent_swarm import 期注入 4 专家角色 +130 → 762）。护栏 640。分片红/单文件绿的根源 = `ensure_subagent_roles_registered`（`app/services/agent_swarm/__init__.py:25` import 期执行）使说明长度依赖同 worker 是否先 import 了 agent_swarm——**真实生产形态**（生产启动必 import）。
- **路径裁决**：压缩（删墙钟 ~160 chars → 602）**否**——非结构性：每新增一个角色 +20 chars 必复发，且不消除顺序耦合；删墙钟还丢真实预算信息。新增 `list_subagent_roles` 查询工具**否**——新工具触发 findings 棘轮（TOOL_UNTESTED 0 基线）、tool catalog、dispatch 覆盖多面涟漪，本波不扩面。**采纳：移出 + 既有按需面**——role 参数说明列出主要角色 + 未知 role fail-closed 报错列出全部可用角色（`subagent_roles.py:351-356`，模型可见）+ 逐角色预算由服务端注册表强制执行。说明不再读全局 `SUBAGENT_ROLES` → 两种 import 顺序**字节等长**。
- **契约测试同步**（不弱化）：`test_spawn_tool_description_documents_role_budgets` 改钉「说明 ≤640 + 按需发现指引 + 报错清单列出全部角色」；`test_spawn_tool_description_renders_new_roles` 改钉「注册后报错清单自动含新角色 + 专家只读约束在角色对象上」。
- **结果**：注入态 762→**220**（基线单文件态 632→220）。

## D5 派生文件再生：本波自己的漂移自己再生（#2477 先例）

- **事实链**：stash 对照证明干净 `d8cd41025` 账本**全鲜**（`check_generated_staleness.py` = up to date）+ manifest gate 绿；本波改动后 stale ×7 = QUALITY_MANIFEST.md、quality-manifest.json（app+tests 编辑）、certifications ×4（测试引用输入：chaos fixture、chaos_v3、review_settle_timeout_bridge 等）、BENCHMARK_MANIFEST.md。
- **边界解读**：「P1 占派生文件」指派生管线与 P1 自身漂移的再生归 P1（含基线文件禁触）；本波产品改动引入的 stale 若不清理，等于给六分片添 7+ 个有归属新红，与「残余归零」目标直接冲突。先例：#2477（12-18 同型 P2 波）diff 即含 QUALITY_MANIFEST / quality-manifest.json / quality-report.json / generated-artifacts.json 再生。
- **顺带清偿**：BENCHMARK_MANIFEST.md 再生同时修复其字节 parity 闸（12-19 红灯清单中唯一残余的 foundation_v2_infra 失败，原归 P1 再生）——按 #2476/#2477 清偿 certification 表的同一口径披露。
- **不变式**：debt_ratchet 基线 JSON、结构性能门 baseline、requirements.lock 零接触。

## D6 WP6 worker 崩溃取证设计

- 12-17 与 12-19 两度转储均为 GC pass 内段错误，落点漂移（注册期 / 纯 pytest 栈）→ 进程级损坏，非单点。已排除假设沿用 12-18 波 D10（registry 无 __del__/weakref/atexit、非断言失败、非调度超时、非本波引入）。
- 本波取证：分片 1 诊断遍（`PYTHONMALLOC=debug` + `PYTHONFAULTHANDLER=1` + `ulimit -c unlimited`，默认 GC 配置不启用 freeze）先行后台运行；若复现 → 分配栈/原生 backtrace 定位损坏对象；若不复现 → 以收尾分片 1 两遍（无崩溃口径）+ 取证方法披露收束。

## D7 WP6 根因定论：PyTorch CUDA 13 wheel × 本机 glibc 动态链接器断言（环境侧，非产品回归）

- **取证链**：普通配置与 `PYTHONMALLOC=debug` 均在 shard 1 尾部同一簇（`tests/integration/modelops/*` + `test_rag_embedding_offline`）复现；最小 xdist（5 文件）7 秒确定性复现；faulthandler 直写 0 字节 → 非 Python 层异常；`LD_DEBUG=libs,reloc` 抓到终帧：
  `relocation processing: .../torch/lib/libtorch_cpu.so` →
  `Inconsistency detected by ld.so: ... elf_machine_rela_relative: Assertion 'ELFW(R_TYPE) (reloc->r_info) == R_X86_64_RELATIVE' failed!`，进程 exit 127。
- **独立复现**：`.venv/bin/python -c 'import torch'` 同样 exit 127；换回上一波已验证的 `torch==2.16.0+cu132` 构建后 import 正常，原失败两例 2 passed，毒源簇 xdist 21 passed / 1 skipped / 0 crash。
- **根因**：本 worktree 按 lock 从 PyPI 装到 `torch==2.16.0`（CUDA 13 wheel），该 wheel 的 `libtorch_cpu.so` 在本机 glibc 上触发动态链接器重定位断言；上一波可用环境为同版本 `2.16.0+cu132`（CUDA 13.2 wheel）。模型后端 lazy probe（`app/lib/modelops/backends.py:122-130`）按设计 import torch，但 glibc assert 直接 abort 进程，Python `except Exception` 无法捕获 → xdist `node down`。**不是 GC 损坏、不是产品代码回归、不是本波 diff 引入。**
- **修复**：仅修复执行环境（`uv pip install --reinstall --no-deps torch==2.16.0+cu132 --index-url https://download.pytorch.org/whl/cu132`）；`requirements.lock` 与仓库代码零改动。CI/其他环境若装到可用 wheel 不受影响；本机后续分片使用修正环境。
- **历史缓解评价**：`PYTEST_GC_FREEZE=1` 不能规避 native loader abort（本波双遍 freeze 仍 9 node down），因此不再作为本根因的验收缓解；验收以修正环境 + 分片 1 两遍零崩溃为准。

## D8 WP7 新披露 P6 日期炸弹：按禁触边界留红，不改测试或产品

- 分片 5 唯一失败 `test_session_fork_merge::test_merge_decisions_appended_by_ts_with_source_annotation` 在当前头单文件同红，纯净 `d8cd41025` 同红。断言 `original_ts.startswith("2026-12-1")` 对 fork 诞生条目（真实时钟）在 2026-12-20 起必然失败；排序与来源注解断言本身通过，失败点是测试日期炸弹。
- 处置裁决：不改 `tests/unit/test_session_fork_merge.py` 与 `app/services/chat/session_fork.py`（P6 禁触面），不把 P6 日期断言改宽；在红灯清单与 PR body 如实留红归属。备选「把前缀改成 ISO 解析」被否——虽可加强，但越 P6 所有权边界且超出 16 项任务面。
- 结果：最终六分片失败并集 2 = P1 debt ratchet + P6 日期炸弹；无归属 = 0。

## D9 分片 4 首轮 manage CLI 子进程 `-11`：保留记录，不宣称根治

- 首次分片观测 `test_create_admin_unreachable_postgres_fails_without_traceback` 子进程 SIGSEGV；非 xdist worker 崩溃，无 faulthandler/core 转储。隔离单例 PASS、全文件 7 passed，最终分片 4 复跑 5891 passed / 0 failed。
- 口径：不把「后续绿」写成根因已消除；无原生转储，无法区分瞬时 native teardown 崩溃与环境因素。首轮记录保留，最终读数采用完整分片复跑，不修改测试或产品。
