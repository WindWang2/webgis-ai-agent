# REVIEW — GOAL-20261129-02（独立评审轮次记录）

评审者 C 独立于实现（未参与本线任何实现工作）；每轮读取全量 diff 与
关键上下游，输出 P0-P3 findings + VERDICT。修复轮后复评。

## R1（2026-11-30，commit 覆盖 d67c2b758..675fbb4ec）

**VERDICT: blocked**（2×P1 + 5×P2 + 8×P3）。

- **P1-1** distance_within 预筛反经线假阴性：UTM 包络逆变换拉平后不含
  真邻域，真匹配被预筛丢弃且 total_exact 仍宣称精确（评审者独立 repro
  数值对账：谓词 (179.99,-17)、要素 (-179.97,-17)、5000m → UTM 32760
  真距 4263m = 匹配，却被包络 (179.93,…,180.05) 拒绝）。
- **P1-2** 源锚存裸 alias：alias 可重绑（plan/workspace/planning 服务
  均如此），指向 revision 碰巧相同的另一数据集 → 绕过 stale 门执行
  错误数据集且 receipt 自洽。
- P2-3 粘性 stale（确认切换后行锚不前进，每次物化重复索要 confirm）；
  P2-4 物化×update_view TOCTOU（旧定义 snapshot 挂到新定义行）；
  P2-5 preview lost-update（回写旧 snapshot 指针）；P2-6 status/delete
  偏离 G46 CAS 纪律；P2-7 源 revision 先读后取数（不安全向 TOCTOU）。
- P3：越界所有权改动（raster_tile_service 导入）、commands.json 整表
  重排、response schema 死代码 + docstring 失实、模板双入口不可达、
  D5/D10 文档失实、condition_note 漏内部 JSON、若干计数/缓存 nit。
- R1 同时核实（非虚报）：科学口径披露纪律、会话隔离、TESTS.md 证据
  真实性（复跑 45 单测 + 基线 2 失败复现）、scope/迁移/能力绑定一致。

## R1 修复（commit b308616f4）

全部 findings 关闭（明细见 commit message）；新增
`tests/integration/test_sqv_r1_regressions.py` 6 项钉住关闭形态
（评审 repro 对账、canonical 锚免疫、锚推进、snapshot CAS、preview
列隔离、status CAS）。修复中额外发现并修复：`import shapely` 不带
`shapely.ops`（裸解释器实态）、终态包络校验需含 padding
（R1 检测建议在原始角点上做，repro 的原始角点全 <180 不触发——
修复改为对补 padding 后的包络校验）。

回归：本线全家桶 **113 passed**（唯一 2 失败 = master 基线既有
tool_meta_contract extension 项，R1 已核实同因）；panel vitest 5 passed；
j28 Playwright passed。

## R2（2026-11-30，评审 commit b308616f4）

（进行中。）

## R3（终审）

（待 R2。）
