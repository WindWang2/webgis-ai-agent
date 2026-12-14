# PLAN — GOAL-20261214-P5-PI-FORK-FAMILY-V2

七个工作包（与任务书一致，实测后的关键挂点）：

- **WP1 逐 turn 检查点**：`continuation_checkpoint.py` 增 `CHECKPOINT_TURN_ALIAS_PREFIX` / `CHECKPOINT_INDEX_ALIAS` / `MAX_RETAINED_TURN_CHECKPOINTS=8` / `turn_checkpoint_alias()` / `save_turn_checkpoint_alias()`（独立 ref——latest 是原地覆写，共享 ref 会抹掉历史）+ 索引读写与最旧端清理（`delete_ref` 删 ref 连带删别名）；挂进 `save_continuation_checkpoint`（latest 写成功后增值面）；`load_continuation_checkpoint_at_turn` 先查逐 turn 别名再回落 latest 匹配（既有会话兼容）。
- **WP2 任意 turn 分叉**：`revalidate_continuation` 加性 `checkpoint` 参数（分叉核验分叉点时刻的检查点——修 latest 与分叉点漂移时的张冠李戴）；`_restore_block` 传入继承载荷。
- **WP3 fork-tree**：服务层 `fork_family_tree`（meta 链上行定族根 + fork index BFS 下行 + verify_session_owner 成员可见性 + truncated 披露，TypedDict）；新路由文件 `session_fork_views.py`（require_owned_session + get_current_user）；main.py 挂载 1 行；前端 fork-tree-panel.tsx + 测试 + i18n 键 + 穿线（page → StreamingChatHost → ContextPanel → ChatTab）+ ContinuationPanel `turn_id` 派生分叉入口 + `webgis:fork-tree-changed` 事件刷新缝。
- **WP4 #2428/#2429**：桥接三类跳过路径 `{"skipped": true, "reason_code": ...}`；接缝区分 skipped/非 skipped；settle `_PENDING_END_TURNS_MAX=256` 超限拒新挂起（取消本次任务 + `pending_end_turns_saturated` 收据），已挂起 Future 不驱逐。
- **WP5 类型化与文档**：session_fork.py 15 处 dict[str,Any] → TypedDict（对外 JSON 形状不变）；契约 §22；ADR-0344。
- **WP6 哨兵复跑**：`pi_upstream_sentinel.py --from v1.8.0 --to main|v1.10.0`（双跑全 PASS）；顺带修脚本硬编码 `v1.7.0` 标签漂移（gitlink 实测派生）；哨兵 §10 + 矩阵 §4.12；pin/floor 不动。
- **WP7 旅程 j77**：mock 档（runtime/fork/fork-tree 三面有状态路由）；registry 末尾 1 行。

验证顺序：WP1/2 → 测试 → WP4 → 测试（含修复前失败实证）→ WP5 类型化 → ratchet → WP3 后端+鉴权 → 前端 → j77 → 文档 → 收尾检查 → review → PR。
