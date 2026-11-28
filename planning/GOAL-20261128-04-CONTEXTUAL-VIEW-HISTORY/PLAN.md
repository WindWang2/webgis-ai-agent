# GOAL-20261128-04｜情境化视图历史、多轮指代与交互恢复 Harness — 任务计划

- 分支：`zcode/goal-contextual-view-history-20261128`
- worktree：`/home/kevin/projects/webgis/webgis-contextual-view-history-20261128`
- 基线：origin/master `c8d27ebb268ea598a34c8a2042b5cccec5155361`（=任务书参考 commit）
- 参考契约：`docs/SITUATED_WORKBENCH_CONTRACT.md` §2.3（视口史代「不在本契约，留待后续」）、
  `docs/adr/0297-*.md` Consequences（「不建视口史代——留待后续」）→ 本线即该后续。

## 总体裁决（Phase 1 设计核心）

1. **自动视图史 = IR ledger 纯投影**（镜像 `selection_history.py` 纪律）：
   新模块 `app/services/gis_situation/view_history.py`，从
   `map_state._interaction_ir_ledger` 的 `viewport_settled` 事件投影有界
   view epoch（≤8 条）。零 IO 纯函数、server_seq 驱动、不读时钟、不猜。
   显著性合并：只有「显著」视口变化开新代（确定性阈值：|Δzoom|≥0.5 或
   中心位移≥当前 span 的 25% 或 |Δbearing|≥15° 或 |Δpitch|≥10°），微动只
   原地更新当前代——中间帧不占历史。
2. **provenance 三分**：viewport_settled 载荷新增 additive 白名单键
   `origin` ∈ {user, agent, restore}（旧事件缺席=user 兼容；前端只对
   originalEvent/程序性相机应用分路发射）。用户手势=origin:user；Agent
   set_viewport/fly 命令落相机=origin:agent；restore 命令=origin:restore。
   恢复不进导航游标计算、不与用户代混排 →「返回上一视图」无无限环。
3. **命名锚点 = map_state 独立键有界注册表**（scenario_harness/store.py
   同款模式）：`_situation_view_anchors`，pydantic extra=forbid，≤12 条，
   会话锁内写。锚点保存 epoch 的有界快照（不引用环内活体，环淘汰不影响
   锚点）；删除/清理只影响锚点本身，绝不触数据 artifact。
4. **历史 scope 解析与再验证**：`resolve_view_ref`（纯函数，词表
   current/previous/<epoch_seq>/anchor:<label>）→ 经既有
   `validate_analysis_scope` 同族五链再验证（owner/session/ref/version/
   存活/CRS）；数据模式显式二选一 `current_in_extent` vs `pinned`，版本
   不可用 → typed 拒绝 + 替代建议，绝不静默换数据。历史 handle 不进
   prompt 全量，只有有界候选摘要（候选 ≤6、每条 ≤200B 面）。
5. **恢复语义**：`webgis_view_restore(view_ref, mode)` —
   `view`：仅相机/范围（既有 set_viewport mutation CAS 链，不动图层/锁/
   科学结果）；`content`：显式走既有 checkpoint/MapSpec CAS/确认链，
   preview 零突变。恢复前重验证；frame 缺失/图层删除/权限撤销 → 只恢复
   视图/重绑定新版本/unavailable 三选，不暗中重建。
6. **共享投影**：GISSituation `geographic` 增加 `view_history` additive
   fact（有界：最近代+锚点+被采用指代摘要）；turn context 投影同面；
   REST `GET/POST/DELETE /chat/sessions/{sid}/view-history...` 只读+锚点
   管理面；前端工作台历史面板最小接线（回退/前进/命名/定位/按范围分析/
   删除），与对话同一 typed command。

## WP 拆解与状态

- [ ] WP1 有界视图历史契约与事件投影（view_history.py 纯投影+显著性合并+
      origin 词表+ledger 兼容+回放金标语料）
- [ ] WP2 历史指代解析与可执行范围再验证（resolve_view_ref + view scope
      工具 + pinned/current 模式 + 澄清/负例）
- [ ] WP3 视图导航、命名锚点与可控恢复（restore 工具 + anchors 工具 +
      REST 端点 + 导航游标无环）
- [ ] WP4 Agent—地图—用户共享情境投影（situation fact + turn context +
      REST + 前端面板接线 + i18n + a11y）
- [ ] WP5 真实旅程 J1–J8 + 性能（replay 语料 property test + 路由/工具
      journey + E2E + 有界字节/事件率基线）

## 边界（不可越）

- 不改 vendor/pi、provider router、科学算法、成图验收/渲染器、GeoCompute
  分区、01 线 Pi host 协议/pin。
- 不新建平行 timeline/agent state/store；复用 `_interaction_ir_ledger`、
  map_state、analysis_scope、set_viewport mutation、checkpoint。
- selection 真相仍在 selection_history；view history 只引用
  selection_epoch/verified scope，不复制 id 集。
- MapSpec 变更一律既有 CAS/user-wins；preview 零突变。
