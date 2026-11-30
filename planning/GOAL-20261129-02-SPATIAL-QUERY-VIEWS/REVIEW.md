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

**VERDICT: blocked**（1×P1 新引入回归 + 5×P3）。

R1 七项实质关闭全部核实（评审者重推 P1-1 守卫逻辑确认无静默丢失路径；
P1-2 语义含 fingerprint 稳定性核实）。新问题：

- **P1（修复自身引入）**：delete 必填 expected_revision 后前端未接线
  —— 面板删除按钮 422（vitest mock 客户端 + j28 无删除腿掩盖）。
- P3-2：两项声称关闭未落地（schema docstring 替换未对准文件实态；
  工具侧 cache_key 守卫只改了路由侧）。
- P3-3/4：幂等复用路径不推进锚（同内容覆写场景粘性 stale 残窗）；
  扫描中 revision 变更 + confirm_stale 会把中间态内容钉到新锚（建议改为拒绝）。
- P3-5/6：事务内复检路径无回归覆盖（预检即拦）；两处格式拼接残留。

## R2 修复（commit 2407b5f05）

- P1：deleteQueryView 客户端/面板接线 CAS 令牌；j28 增删除腿
  （waitForRequest 断言 query param）；api-stubs DELETE 处理。
- P3-2a/b、P3-3（advance_anchor：只前进 + fingerprint CAS + 并发先行
  幂等）、P3-4（采纳更安全方案：mid-scan 变更即使 confirm 也拒绝）、
  P3-5（monkeypatch 行窗口回归：status+delete 双路径事务内复检）、
  P3-6 全部关闭。

回归：后端本线 112 passed + R1/R2 回归 8 passed；j28 passed（含删除腿）；
panel vitest 5 passed。

## R3（终审，评审 commit 2407b5f05）

**VERDICT: mergeable**（4×P3 记录，无阻断）。

R2 关闭全部核实（P1 前端 delete CAS 三处接线含 journey 网络断言、
P3-2a/b、advance_anchor 单调+CAS 语义、mid-scan 拒绝、事务内复检回归、
格式清理）。独立复跑：后端 98 + perf 2 + 门禁 14 + vitest 5 +
j28 3 连过。剩余 P3：
1. j28 一次不稳定性观察（后续 3 连过；真因实为 `test.use` 误置于
   describe 组内导致强制新 worker —— 已在收尾 commit 修正为顶层声明）。
2. 格式拼接残留在修复自身新代码复现（materialize.py 复用路径条件行）
   —— 收尾 commit 已清理。
3. mid-scan 拒绝路径无回归 —— 收尾 commit 已补
   （test_mid_scan_revision_change_rejects_even_confirmed：monkeypatch
   get_ref_descriptor 令复查探到再次前进，即使 confirm_stale 也拒绝，
   且行不钉中间态 snapshot）。
4. 复用路径的 preview 标记覆盖差异证据列（与物化既有约定一致，记录接受）。

## 最终

- R1→R2→R3 三轮全部 PASS（R1/R2 的 blocked 均已真实关闭并回归钉住）。
- PR 创建：见 LEDGER/PR_BODY。CI not_waited（仓内纪律）。
