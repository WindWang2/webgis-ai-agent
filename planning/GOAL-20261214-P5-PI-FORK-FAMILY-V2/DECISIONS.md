# DECISIONS — GOAL-20261214-P5-PI-FORK-FAMILY-V2

- **D1 逐 turn 检查点用独立 ref 而非共享 latest ref**：latest 写入是原地覆写（overwrite），共享 ref 会让覆写抹掉历史序列——独立 ref 是保留语义的物理前提；代价是每 turn 多一次有界 store（接受）。
- **D2 保留上限 8 + 最旧端清理**：写第 9 个时 pop 最旧并 `delete_ref`（生产协议方法，删 ref 连带删别名）；索引读失败按 [] 处理、下轮写入重建——清理面是增值投影，绝不阻断结算（never-raise 与模块既有纪律一致）。
- **D3 别名保留字守卫（latest/index）**：turn_id 命中别名空间保留字不落逐 turn 别名——生产 turn_id（turn-<hex12>）永不命中，守卫只对异常输入生效；空 turn_id 同样跳过（legacy 无 turn 结算兼容面在测试中钉住）。
- **D4 分叉 revalidate 改核验分叉点检查点（`checkpoint` 参数）**：修复正确性而非仅仅恢复点可得性——source 在分叉 turn 后继续演进时，按 latest 核验会把别人的漂移算到分叉头上；参数为可选加性，既有调用方零改动。
- **D5 fork-tree 服务层自下而上复用 fork meta/index，不建第二事实源**：meta 链上行定族根（环防护 32）+ index BFS 下行；成员恢复结果是创建时快照披露（fork meta 单一事实源），不重算 revalidate。
- **D6 成员可见性 = verify_session_owner 同谓词**：缺席/越权成员如实跳过、存在性不泄漏（与 owner 守卫同方向）；触界 64 truncated=true 不静默丢。
- **D7 fork-tree 独立路由文件（session_fork_views.py）**：任务书边界要求（P2 正在把 session_model_views.py 共享形状下沉 app/contracts，不在其中追加端点）；main.py 挂载 1 行（+ 1 行 import，沿用仓内 `from … import …  # noqa: E402` 紧邻挂载的既有模式）。
- **D8 前端跳转走宿主注入回调（onOpenSession）**：会话切换的所有权/地图状态恢复都在 page 的 selectSession 链路，面板不发明导航；穿线 page → StreamingChatHost → ContextPanel（双挂载点）→ ChatTab，全部加性可选 prop。挂载点选择 chat-tab.tsx 的只读面板栈（SessionPlanPanel/RecoveryBanner/ContinuationPanel 同列）——该文件未被任何兄弟波占用。
- **D9 分叉入口派生（ContinuationPanel view.turn_id）**：宿主未传 forkTurnId 时用同一 runtime 投影的 turn_id（服务器事实，非面板发明）；这使 ADR-0342 建好的分叉按钮首次在生产可见（此前 chat-tab 未接线）。分叉成功广播 `webgis:fork-tree-changed` 自定义事件驱动族树重拉——兄弟面板间无 props 依赖的最小刷新缝。
- **D10 #2428 口径**：桥接只有「真正发出 abort RPC」才返回非 skipped 结果；vendor 静默（collect→None）的成功路径仍报 aborted=True（RPC 已发出 + 本地取消效果已应用）——与跳过路径的区分锚点；原因码闭合词表 abort_skip_wrong_session / abort_skip_gate_timeout / abort_skip_turn_handed_over。
- **D11 #2429 超限语义**：拒绝新挂起（取消本次 end_turn 任务）而非驱逐已挂起——后者把 complete_settlement 的等待保证静默降级；同键重试不触发拒绝（覆盖自身条目是既有语义）。
- **D12 agent_pi_bridge 行数贴边**：master 已骑在 god_modules slack 边缘（5164+49/50），本目标 +5 行即超限 → 注释压缩至 4 行内（理由完整保留在接缝与 ADR-0344）；终态 5214 = slack 上界内。
- **D13 哨兵脚本标签修正**：报告硬编码 `v1.7.0` 未随 pin 上移漂移——pin tag 改为 gitlink 实测派生（_describe_rev）；SHA 为准、tag 为披露。
- **D14 debt ratchet 红灯归属**：pristine master 对照跑实证 except_silent（batch.py）/assertless（test_generated_files_journeys.py）/unannotated（local_yearbook.py）/dict_str_any(+76) 均为 master 既有；本分支 dict_str_any 9591（净 −15），session_fork.py 清零——残余归属 P1（重锚）/P3（红灯修复），不改基线。
- **D15 lockfile-freshness 记录**：uv==0.13.1 对照复编译 diff = filelock 4.5.3→4.6.0 / platformdirs 4.14.10→4.15.0 / redis 8.2.0→8.2.1 / uvicorn 0.56.0→0.57.0——上游 PyPI 发版时间耦合（P1 GOAL-20261210 D5 在案）；锁文件属 P1 占用面，本波不动、如实记录。
