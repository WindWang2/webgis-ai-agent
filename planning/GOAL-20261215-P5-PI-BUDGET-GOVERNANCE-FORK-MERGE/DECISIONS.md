# DECISIONS — GOAL-20261215-P5-PI-BUDGET-GOVERNANCE-FORK-MERGE

## D1 预算口径勘误（WP1）

- 两道预算量纲是**字符数**（`len(json.dumps(..., ensure_ascii=False))`，
  `registry.schema_size` #1062 注册期缓存同量纲），任务书与 #2446 的
  "18 KB / 32 KB" 实为 18432/32768 字符。tier-2 是自适应预算（ADR-0342
  WP5：base + min((n_relevant−1)×2KB, +6KB)），canonical 单域轮 = 18432。
- #2446 时代 `strict_upload_eligible=637/672` 在本树（`314a441fa`）实测
  为 638/675 —— 以代码实测为准。
- 实测数字（改动前）：tier-2 network 余量 158 / multi 142 / mapspec 264；
  动态面 network 18 / no_domain 75 / multi 121 / golden_export 348。
  审计 agent 的独立测量与本机复测逐位一致。

## D2 「余量 ≥1KB」为何走保留带而非纯压缩（WP2 核心裁决）

纯压缩不可达，数学上被贪心回填钳死：按序贪心（skip-not-break）把预算
填到「最小未装入候选 schema」以内。实测各面最小未装候选 schema：
tier-2 network 716（network_temporal_inspect）、mapspec 284
（webgis_layer_remove）、动态面 network 561（fetch_dem）、golden 424-523
—— 即压缩把余量推过任一阈值就会装入新候选、余量回落到新阈值以下，
**均衡余量 < min(未装候选) 恒成立**，任何有候选的面都到不了 1024。
（逐面实测验证过，包括 #2446 原口径的边缘查询。）

因此把「临界余量」治理为**预算的常设保留带**：贪心在 `预算 − reserve`
收口 → `预算 − 占用 ≥ reserve` **按构造成立**，单件说明变长 ≤1KB 不再
挤掉任何已装入工具（正是任务书原文的保护语义「任何工具说明变长都可能
挤掉后面的工具」的解除）。任务书标题「把临界余量变成可维护预算」即此。

- 代价如实披露：密集面尾部 1-2 件 tier-2 不进首轮投影（候选仍在注册
  面，list_available_tools 自救 + tool_search 发现不变）。这与
  ADR-0339 WP4「预算 22→18KB 下调让瘦身真实落到 face」同方向，且不删
  任何注册能力（「不删能力换预算」边界不触：被挤出的是投影面尾部候选，
  非注册面工具）。
- 双回滚开关：`TOOL_SCHEMA_TIER2_HEADROOM_RESERVE_KB=0` /
  `PI_SURFACE_HEADROOM_RESERVE_KB=0` → 精确既有行为（有测试钉住）。

## D3 压缩对象与语义保持（WP2）

三件护栏违例（tier-2 上限 640）：`webgis_component_update` 1307→615、
`spawn_subagent` 1009→压缩、`vector_change_proposal_create` 804→压缩。
语义保持手段：字段级细节已由 Args Field descriptions 承载（压缩前核对）；
spawn_subagent 的 role 预算清单移入 role 参数描述（模型仍可见，说明与
参数同在 schema 内）；中英双语去重保留英文检索词句（switch_base_layer
先例：BM25 检索词是有意写入）；`finalize_display`（冻结注释）与
`webgis_map_intent`/`webgis_map_product` 的护栏句未动。
structural gate multi 回绿（39336 ≤ 39467）主要来自保留带（count 55 不
变、字节约 −604），压缩是次级贡献。

## D4 分叉族合并的幂等机制（WP5）

三面的幂等键各取既有权威：
- 用量行：DB 唯一约束兜底 + 确定性派生 id `mg-<sha256[:16]>`（
  `ChatTurnRuntime.turn_id` 是全局唯一列，不能跨会话复用原 id —— 测试
  首轮即撞 UNIQUE 约束暴露此点）；派生只依赖原 id → 同行重复合并得同
  id；真实 id 空间（turn-/oob:/uuid）无 `mg-` 前缀，反向碰撞可忽略。
- 产物：registry 同 artifact_id 跳过（merge_session_artifacts 纯幂等）。
- 决策日志 JSONL 无唯一键 → 自建 `session-fork:merge-index` alias 记
  per-source「内容+扫描序位置」sha256 指纹（≤512/来源）；位置入指纹使
  同秒同工具的真实重复条目不被误吞（有专测）。

检查点不合并的契约依据：PI_RUNTIME_CONTRACT §18.2（恢复不继承 alias）/
§21.3（每会话单一 latest + 单调 sequence）—— 写入外部检查点会覆盖主会
话自己的续作位置。披露面：`checkpoint_revalidate`（只读
`revalidate_continuation`，typed 四态）+ `checkpoint_merged=false` 显式
在场 + 决策日志合并事件携带 `checkpoints_merged=false`。

## D5 merge_session_artifacts 落点（WP5）

新增在 `artifact_registry.py`（本波新触文件，P1–P4 均不占）：不动
`register_artifact` 公共语义（其对终态记录会验尸/复活、对新记录置
valid——不适合「以来源登记为准」），独立合并路径原样搬运条目（status/
replaces/created_at/inputs 保留），复用既有 `_load_records/_save_records/
_evict/mutation_session_lock`。

## D6 WP3 测量单一来源与四个消费方

`pi_surface_budget_report`（新模块）用 spy 包装真实贪心（tier-2 包
`_enforce_schema_budget`、动态面包 `apply_surface_byte_budget`），不复制
贪心逻辑。消费方：护栏脚本、pi_doctor surface facts（--json）、
pi-observability `tool_budget` 块、质量闸测试。doctor/端点复用已注入
registry（参数注入 + 桥临时注入还原），不二次 init。

## D7 已知边界（诚实披露）

- 保留带默认开启改变 dense face 尾部组成（每面 −0~2 件候选进首轮），
  canonical 可达性钉（#713/#715/#978、golden 必达工具）全量回归验证
  未破。
- 决策日志合并按白名单投影追加（ts/tool_chosen/result_quality/
  recovery_action + 来源标注），不携带自由文本（投影纪律同 §21.2）。
- 动态面 `dropped` 报告为重钉前口径（贪心原始挤出；重钉回补见
  finalize/分布工具机制）—— 报告与披露口径一致并已注明。
- pi_doctor/端点的预算块观测查询 = canonical 单域代表（代码树治理面，
  非会话事实），面板已注明口径。
