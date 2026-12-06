# REVIEW — GOAL-20261205-P4-PI-PROVIDER-STRICT-UPLOAD-FALLOUT

- Reviewer：只读对抗 review subagent（独立于实现者；方法含把 vendor v1.8.0
  `constrained-sampling.ts` 用自带 esbuild 打包后在 live surface 672 工具
  dump 上实跑 `makeStrictJsonSchema`）
- 结论：**FIX-FIRST → 已清偿后 ACCEPT**（P0/P1 修复 + 全量回归两遍全绿）
- 计数：P0 ×1 / P1 ×2 / P2 ×6

## P0

- **P0-1 vendor 变换闭合裸 object 开放字典**：strict 解析通过后请求发送
  `makeStrictJsonSchema` 变换后 schema；无 `properties` 的
  `{"type":"object"}` 节点被无条件闭合成 `required=[] +
  additionalProperties:false`（wire 面只接受 `{}`）——178 个 clean 工具
  （本波 Dict\* 翻转 39 + 既往波次已 clean 139）在强制 strict 上游会被
  缩水，本波 compat 改动是「通电」动作。**实现者亲手复核 vendor 源码
  确认机制成立**（`constrained-sampling.ts` 对象分支末尾两行赋值）。
  **清偿**：缺省改显式 opt-in（未设 = 关，models.json compat 合并空 dict
  字节面同 master，P0 引信拔除）；`provider_strict_upload` 缺省如实报
  `disabled`；ADR-0328 Decision 1 修订 + Consequences 增「启用前的强制
  门」+ DECISIONS D6 全记录。**Oracle 偏差声明**：任务书「默认启用 +
  enabled」前提被证伪，本 PR 交付缺省=disabled、enabled 为显式可达状态
  （验证中演示）。

## P1

- **P1-1 direct 通道 per-tool 剥离级联**：direct 通道发送原始 schema
  （无 vendor 变换补偿），上游 strict 校验覆盖全部 strict 工具 → 点名
  工具型 400 的单工具剥离在多 strict 工具请求上必 exhausted。
  **清偿**：回落改**整请求剥全部 strict**（单次；offending 仍入事件归因）；
  测试断言同步；ADR/§17 修订披露「原始 schema + strict 标记」的边界。
- **P1-2 能力表粒度 = transport 家族 + 全工具显式 `strict:false`**：启用后
  wire 面从零 strict 键变为每工具带 strict 键，拒未知字段的网关全量 400 化。
  **清偿**：由缺省 opt-in 关一并覆盖（缺省 wire 面零变化；启用语义写入
  ADR「启用前的强制门」；kill-switch 逐字节回退已被 review 核实）。

## P2（全部清偿）

1. WithJsonSchema 替换丢声明面 maxItems（paper_scale 32/8、scenario 24、
   goal_repair 8/8）→ 局部 Annotated 内联补齐（Field 运行时约束保留，
   声明与运行时对齐）；moving_object/raster_expression 原已内联。
2. `list[dict]`→`Dict[str,Any]` 键型收窄 → `strict_schema_types.py`
   OptDictListArg docstring 披露（JSON 工具调用面键恒 str，不可达）。
3. pi_doctor node 缺席时 `strict_fallbacks_observed` 假 0 → 台账读取前置
   （进程内必可读，与 node 无关）。
4. 回落事件同步写盘 → `background=True`（audit #822 同款；测试经
   monkeypatch 捕获不受影响）。
5. 计数口径 → ADR/DECISIONS D7 记录：manifest false→true 59 + 新注册
   clean 4 = 633；「60 工具注解」= 编辑触达数（含 export_atlas 回归修复）。
6. 回落请求上限披露 → ADR/§17 已注明有界（首试 + 单次回落；内层
   context-retrim 与 strict 分类互斥，review 已核 provider.py:71-76）。

## 未清偿项

- 无 P0/P1 遗留。P2-2 的「键型收窄不可达」属披露性说明（非缺陷）。
- 开放字典工具的 strict-safe 验证属**启用前运维动作**（ADR-0328 强制门），
  归后续波次/部署验证，不属本 PR 代码面。

## 复核结论（清偿后）

- opt-in 缺省下 wire 面、models.json、全部生产行为与 master 逐键一致；
  注解面（60 工具投影）运行时等价性经 review 8 点抽查 + 101 项拒绝实测
  + golden 零漂移确认；越界纪律干净（56 文件零禁区触碰）。
