# ADR-0344：Pi 会话分叉族 v2（逐 turn 检查点保留 + 任意 turn 真实恢复点 + 分叉族树读面）与 #2428/#2429 清偿、上游哨兵复跑

**Date:** 2026-12-15（基线 2026-12-14）
**Status:** 已实现
**Branch:** `zcode/p5-pi-fork-family-v2-20261214-8e78987a`
**Baselines:** ADR-0342（会话分叉产品化）· ADR-0337（恢复入口）· ADR-0335（恢复接缝）· origin/master `8e78987a1` · vendor pin v1.8.0（gitlink `867444aa6`，不变）· floor v1.5.1（不变）

## Context

ADR-0342 落地的会话分叉有一个结构性残余（其 PR_BODY「已知残余」如实披露）：

1. **只有最新 turn 有恢复点**：检查点存储走 `session_data_manager` 别名
   `continuation-checkpoint:latest`，且 `save_continuation_checkpoint`
   对已解析 ref 是**原地覆写** —— 历史 turn 的检查点序列物理上不保留。
   非 latest turn 分叉只能得到 typed `absent`
   （`checkpoint_absent_for_turn`），不伪造恢复点 —— 诚实，但「任意
   turn 分叉」的产品语义没有真实恢复点支撑；
2. **#2428（Medium）**：`abort_active_pi_turn` 只要 `PiBridge.abort`
   不抛异常就记 `aborted=True`；桥接在错会话、控制门超时、目标 turn
   已交接三类跳过路径上返回空字典 `{}`（未发送任何取消 RPC），取消
   接缝把 `{}` 冒充成已中止 —— Pi 子进程与在飞工具仍可能继续；
3. **#2429（Low）**：`harness_kernel/settle.py` 的 `_pending_end_turns`
   没有硬顶（同文件收据缓存与 turn 键锁上限 256）；调用方异常退出或
   重复超时键堆积时字典可无限增长（#2390 L1 的残留）；
4. **债务**：`session_fork.py` 含 15 处 `dict[str, Any]`（CI Debt
   Ratchet 的 dict_str_any 计数归本文件的部分）；
5. **上游哨兵义务**：v1.10.0 已发布（12-13 已评估）且 main 持续前移 ——
   按 `PI_UPSTREAM_SENTINEL.md` 第 8 节口径复跑。

## Decision

1. **逐 turn 检查点保留（WP1）**：`continuation-checkpoint:latest`
   最新指针语义**不变**（现有恢复路径零影响）；同一载荷在 turn 结算
   写入点（`save_continuation_checkpoint` → `refresh_after_settle` 生产
   seam）另落**独立新 ref** + 逐 turn 别名 `continuation-checkpoint:<turn_id>`
   （latest 是原地覆写，共享 ref 会抹掉历史序列 —— 独立 ref 是保留语义
   的物理前提）。保留索引 `continuation-checkpoint:index` 按写入顺序记账，
   每会话保留最近 **8** 个（`MAX_RETAINED_TURN_CHECKPOINTS`）；写入第 9
   个时从最旧端清理（生产后端 `delete_ref` 同款语义：删 ref 连带删指向
   它的全部别名）；索引读失败/损坏按 `[]` 处理（下轮写入重建，清理面是
   增值投影，never-raise）。别名保留字守卫：turn_id 命中 `latest`/`index`
   （或空串）不落逐 turn 别名 —— 避免与既有别名空间碰撞（生产 turn_id
   形如 `turn-<hex12>`，守卫只对异常输入生效）。容量/字节 LRU 淘汰、
   Redis TTL、悬空 alias 自愈均为既有存储事实，保留数 < 8 时如实降级
   （读面 typed absent，不冒充）。

2. **任意 turn 分叉的真实恢复点（WP2）**：
   `load_continuation_checkpoint_at_turn` 先查逐 turn 别名，命中即返回
   该 turn 结算时刻的真实恢复点；缺席回落「latest `task.turn_id` 匹配」
   （功能上线前既有会话的兼容面）；两路都缺席 → `None`。分叉
   （`fork_session_from_turn`）按既有恢复口径得到 `resumed` /
   `requires_replan`；`blocked` 两态（unavailable / unknown_version）
   不变。**revalidate 语义修正**：`revalidate_continuation` 增加
   `checkpoint` 显式参数 —— 分叉核验**分叉点时刻的检查点**（此前核验
   source 的 latest；source 在分叉 turn 之后继续演进时，latest 与分叉
   点漂移，verdict 会张冠李戴）。分叉响应形状不变（加性扩展仅检查点
   继承命中率的语义变化：absent → resumed/requires_replan）。

3. **分叉族树读面（WP3）**：`GET /api/v1/chat/sessions/{id}/fork-tree`
   （只读；新文件 `app/api/routes/session_fork_views.py` 独立挂载，
   **不在** `session_model_views.py` 追加端点 —— 该文件共享形状正下沉
   `app/contracts`）。族判定沿 fork meta 链上行到无 meta 的会话（环
   防护 + 链深上限 32），自族根向下按 fork index BFS；成员为「创建时
   快照」披露（fork meta 的 restore / checkpoint_found / created_at /
   forked_from_turn），不重算 revalidate；成员可见性 = Conversation 行
   存在且归属调用者（`verify_session_owner` 同谓词；缺席/越权如实跳过，
   存在性不泄漏）；成员触界 64 时 `truncated=true`（不静默丢节点）。
   前端 `frontend/components/chat/fork-tree-panel.tsx`（零新依赖）：非
   分叉族（单族根）/拉取失败整卡隐藏；节点点击走宿主注入的
   `onOpenSession`（page 的 `selectSession` 链路 —— 会话切换的所有权
   与地图状态恢复都在宿主侧，面板不发明导航）；ContinuationPanel 分叉
   成功广播 `webgis:fork-tree-changed`，族树面板监听即时重拉。分叉入口
   补全：ContinuationPanel 在宿主未传 `forkTurnId` 时从同一视图的
   `turn_id`（runtime 加性键，ADR-0342 WP3）派生分叉 turn —— 仍是
   服务器投影事实，面板不发明 turn。

4. **#2428 清偿（WP4）**：桥接三类跳过路径返回显式标记
   `{"skipped": True, "reason_code": ...}`（`abort_skip_wrong_session` /
   `abort_skip_gate_timeout` / `abort_skip_turn_handed_over`），不改
   RPC 协议与成功路径（成功路径 `result or {}` 保留 —— vendor 静默响应
   时取消 RPC 已发出且本地取消效果已应用，接缝按「已发送取消 RPC」口径
   如实报告）。取消接缝区分「已发送取消 RPC 并确认」（非 skipped →
   `aborted=True`）与「桥接跳过」（skipped → `aborted=False` +
   `skipped=True` + `reason_code`），调用方据此决定重试或上报。

5. **#2429 清偿（WP4）**：`_pending_end_turns` 硬顶
   `_PENDING_END_TURNS_MAX = 256`（与收据缓存 / turn 锁同量级）。超限
   时**拒绝新的挂起**（取消本次 end_turn 任务 + 如实失败收据
   `pending_end_turns_saturated` + 日志），**绝不驱逐已挂起的 Future**
   （`complete_settlement` 仍会等待它们）；同键重试不触发拒绝（覆盖
   自身条目是既有语义）。

6. **类型化（WP5）**：`session_fork.py` 的 15 处 `dict[str, Any]` /
   `Dict[str, Any]` 全部改为 TypedDict 结构（`ForkMeta` / `ForkIndexEntry`
   / `RestoreBlock` / `ForkResult` / `UsageDisclosure` / `CompareSide` /
   `ForkCompareResult` 等）；对外 JSON 形状不变；开放投影键（totals /
   plan / verdicts）用 `object` / 具体基型，不新增 Any 计数。

7. **契约文档（WP5）**：`docs/PI_RUNTIME_CONTRACT.md` §22「会话分叉族」
   收口逐 turn 别名与保留上限、恢复结果词表、拒绝词表、fork-tree 端点。

8. **上游哨兵复跑（WP6）**：按哨兵第 8 节口径复跑 v1.8.0 → main 与
   v1.8.0 → v1.10.0（`scripts/pi_upstream_sentinel.py`，隔离构建 +
   pi_doctor + 双契约测试全 PASS）；**pin 保持 v1.8.0（gitlink
   `867444aa6`）、floor 保持 v1.5.1 不动**。顺带修正哨兵报告生成器的
   硬编码版本标签漂移（`v1.7.0` 文案未随 pin 上移更新 —— pin tag 改为
   从 gitlink 实测派生）。

9. **旅程 j77（WP7）**：mock 档旅程钉住产品闭环：检查点定位 turn 分叉 →
   resumed 披露 → 族树 2 节点 → 跳转分叉会话；registry 末尾追加 1 行。

## Alternatives Considered

- **把逐 turn 检查点塞进 latest 载荷（载荷内嵌历史数组）**：拒绝 ——
  latest 载荷每次结算重写且按指纹封闭，内嵌历史会把 O(8) 的历史序列
  卷进每次指纹计算与泄漏面断言；独立 ref + 别名复用既有存储语义，零新
  持久化机制。
- **历史序列全量保留（无上限）**：拒绝 —— 检查点是增值投影，无界保留
  与存储的有界纪律（LRU/TTL/容量）冲突；8 个的窗口覆盖「近期误操作
  回溯」的真实产品区间，超出窗口的 turn 仍 typed absent 如实。
- **族树用第二张索引表（全族扁平账）**：拒绝 —— fork meta/index 已经
  是单一事实源（fork 侧 meta + source 侧 index），再建全族表就是第二
  事实源；BFS 上行 + 下行在 64 成员界内成本可忽略。
- **跳过路径只改接缝（桥接返回 {}，接缝猜）**：拒绝 —— 空字典无法区分
  三类跳过原因（issue 明确指出成功路径末尾也返回 `{}`）；显式 skipped
  标记是唯一不猜的口径。
- **_pending_end_turns 超限驱逐最旧挂起**：拒绝 —— 已挂起的 Future 是
  `complete_settlement` 的等待对象，驱逐等于把「结算必须等待 end_turn」
  的正确性保证静默降级；拒绝新挂起 + 如实收据是有界与正确的交点。

## Consequences

- **正向**：任意保留期内 turn 的分叉拿到真实恢复点（absent 仅剩「超出
  保留窗口 / 早于功能上线」两种诚实情形）；#2428/#2429 两个 issue 关闭
  （修复前失败/修复后通过的回归用例均在）；分叉族有了可读、可跳转的
  产品面；session_fork.py 的 dict_str_any 清零（ratchet 单调下降）。
- **代价**：每 turn 结算多一次逐 turn ref + 索引写入（载荷有界、生产
  后端同款持久资源）；LRU 压力下保留数可能小于 8（typed absent 如实）。
- **兼容**：latest 指针语义、恢复词表、拒绝词表、分叉响应形状全部不变；
  fork-tree 为纯加性端点；`revalidate_continuation` 的 `checkpoint` 参数
  为可选加性（既有调用方零改动）。前端 ContinuationPanel 的分叉入口在
  「检查点在场」的会话中首次对生产可见（此前宿主未接线）—— 分叉是
  mutating 动作但走既有 `POST /fork` 守卫链（owner + 登录）。
- **哨兵**：v1.8.0 → main（2919 commits）与 v1.8.0 → v1.10.0（1879
  commits）已消费协议四文档逐字节零 diff、隔离验证三步全 PASS；不升
  pin、不动 floor（升级前置 = 矩阵 §3 六步全绿 + 升级 PR）。
