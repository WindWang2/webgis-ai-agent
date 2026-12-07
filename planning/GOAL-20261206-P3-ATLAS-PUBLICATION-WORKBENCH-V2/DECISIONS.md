# DECISIONS — GOAL-20261206-P3 图集出版工作台 v2

（完整决策叙事见 `docs/adr/0330-atlas-publication-workbench-v2.md`；本文件是 goal-loop 执行期的裁决台账。）

## D1 `includeIndex` 键名 = camelCase（与既有 REST 键一致）

与 `grid_sheeting`（snake_case 特例）不同：includeIndex 是**标量开关**，与
`includeCover` 同形同校验（伪布尔 typed 400）——camelCase 是这族键的既有
惯例；映射 `AtlasPolicy.include_index` 单一词表不设别名。

## D2 编辑提交 = ops 序列（`grid_edits`），不是编辑后计划 JSON

服务端重放纯函数是唯一权威：不可信客户端计划永不直入（几何/邻接/覆盖
全部服务端再证）。前端镜像（`grid-sheet-model.ts`）用「单元集合」语义做
UI 即时反馈，拒绝码与后端同词表。

## D3 禁用格 = `disabled` 字段留在 sheets 内

剔除会让索引页灰显示意失去几何；`union_covers_request` 过滤禁用格 +
QA 门 6 按启用格数 + 报告加性 `disabled_sheet_count` 三件套保证诚实。
整边行/列禁用 → 包络收缩 → 覆盖 fail-closed（不假绿）。

## D4 走廊 = Geod 测地 + 投影旋转矩形 + 鸭子类型同构计划

里程/方位角 WGS84 测地（仓库科学口径，无双轨制）；投影只做矩形构造。
`CorridorSheetingPlan` 复用 GridSheet（row=0/col=里程序/`bearing_deg`）+
`request.bbox_wgs84` 属性 → QA 门 6 / manifest / executor 全部鸭子类型
零分支复用。S-xxx 邻接不沿用 `expected_neighbors`（那是网格 A-01 词表）。

## D5 `centerline` 键名 + redaction 有界白名单（本目标最深的坑）

durable 参数脱敏把 `coordinates`（BULK_KEYS）摘要化 → executor 重建 spec
即损坏（探针实证 DB 行 `{'__omitted__': 'coordinates', 'count': 3}`）。
修复：请求键改名 `centerline`（全仓唯一）+ `BOUNDED_LIST_KEYS` 白名单
（≤200×2 数值原样保留，形状不符 fail-closed 走既有截断）+ 模型帽 200 点
（2.8KB < 8KB 参数帽双层保险）。**不改 BULK_KEYS 本身**（真实几何载荷的
保护语义不动）。

## D6 REST 分幅请求块统一 `model_dump(mode='json')`

pydantic 元组（bbox/坐标对）经 `Dict[str, Any]` 边界的重序列化伪影实测
（`{'__omitted__': ...}` dict）；JSON 原生形态与 DB 往返、agent 工具输入
同形态。

## D7 索引图渲染源 = result_summary 计划快照（稳定历史）

不重规划：会话 spec 后续变更不能让已交付图册的索引图漂移。代价 = 旧 job
无快照不能补导出（typed 409 如实披露）。快照经 `safe_result` 尺寸审计
（≤20 幅 × ~150B ≪ 16KB 结果帽）。

## D8 深层 a11y 扫描合并 = (ruleId, target) 去重联合

逐 tab 全页扫描共享 chrome 会重复计数；按节点唯一 target 去重联合 =
「并集覆盖深层 DOM 且不虚增计数」。≥3 tab 硬断言防退化成默认态单扫。

## D9 j65 旅程参数用 1:25,000（不是 1:15,000）

UI 比例尺枚举无 15,000 档（selectOption 永等）；25,000 下横向幅面
4750m ≥ 2000m 走廊宽、沿线 3 幅 —— mock 预览形状（1×5）是示意值，
提交断言（centerline/width/scale）与真实可行参数一致。

## D10 夜间旅程失败分诊归界

j30（i18n 裸键）与 j7（气泡计数）stash A/B 实证 master 既有 → 修复面在
P4 禁改文件（messages.ts / components/chat）→ 不越界修复，写可执行修复单
进 BASELINE.md；4 案 flaky（WebGL 长帧）不留代码改动。
