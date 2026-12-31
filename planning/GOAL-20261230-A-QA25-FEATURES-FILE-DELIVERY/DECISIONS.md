# DECISIONS — GOAL-20261230-A

1. **eps_m/min_pts「参数名铁律」与真实契约相反（关键纠正）**
   - 事实：`spatial_cluster` 真实签名=`eps/min_samples`（app/tools/spatial_stats.py:159-161，单位米）；全仓无 `min_pts` 参数；qa-deep5 分支同签名、rerun 路由无别名层。QA 战役文档第 4 节 3 的表述（eps_m/min_pts 为原生名）与基线代码相反。
   - 处置：C3/A5 按**工具 schema 真名通用交叉校验**实现（参数键 ∉ registry schema → typed 422 + 可操作提示），不硬编码任何名字；测试用真实契约名。验收清单「eps_m/min_pts 正常绑定」按功能意图（真实契约名正常绑定无回归）交付。
   - 触发条件（若后续要改回）：平台层为 spatial_cluster 增加语义化别名映射（eps_m→eps）属产品决策，本波不做。

2. **temporal 截断标志在 producers 层实现（不触 store.py）**
   - 事实：D3 要求 store 输出显式标志，但 `app/services/temporal_media/**` 不在本波文件所有权内；ops 文档 :83 亦注「store 显式标志属 temporal 线」。
   - 处置：producers.py（所有权内）用 store 公开导出（media_root/owner_key/read_json ∈ `__all__`）精确计数全部可读 job 状态，`truncated = count > 50`；语义比 len>=50 更准（恰好 50 不再假阳性）。

3. **零新增 HTTP 端点 → ownership.json 无需新登记**
   - F4 只加 Agent 工具面（refs-only 查询）；PR body 明示。

4. **B6 像素验收的诚实降级**
   - 无头浏览器像素断言不在本波本地命令预算内（Playwright 需浏览器与长时长）。像素判据以三层替代并如实披露：单元级实测事实（materialization_incomplete typed 错误）、端到端 fetch 调度断言（B2 vitest）、journey mock 档（j98）。真实像素证据留待 Phase 2 全量视觉回归（QA 文档遗留事项，非本波承诺）。

5. **planner.py / template_selector.py / tool_map_product.py / layer_manager.py / tool_map_design_select.py 的所有权解释**
   - 文件所有权列表按任务域近似圈定；#2570 四条产品决策的实现必然落在 recipe→planner→selector→converter→product→finalize 全链。本波以「同波模拟合并 + shared 锚点表」仲裁碰撞：simulate_merge 对 B 两条分支各跑一次，BLOCKED 则消除。layer_manager.py 仅 finalize 处 +4 行集成（闭合 helper 在 ownership 内的 design_candidates.py）。

6. **gis_harness 全量 20 failed 的甄别协议**
   - 已证 master 既有：test_chain2_raster（stash 对照）、scene3d viewshed（stash 对照）、test_runtime_state_machine_v7（stash 对照）、test_cartography_acceptance（stash 对照）。
   - 已证本波回归并修复：test_plan_graph（密度 opt-in 门后锚点 query 改为密度语义，测试意图不变）。
   - 全量失败清单双程对照收集中（/tmp/gh-with-changes.txt vs 基线精准对照），结果贴 PR body。

7. **C1 物化对账零调用方改动**
   - observation 新增 `materialization` 块（期望 vs map.getLayer 逐层 typed 缺层原因：add_failed/style_not_ready/source_missing/unknown），原因从既有 reconcileError 字符串 + styleLoaded + getSource 派生——collectRenderObservation/map-panel 无需改动（map-panel 不在所有权内），经 `...base` 展开自动进入观察载荷。

8. **R6 审查文档不在基线仓（BASELINE 已记）**
   - `docs/reviews/FULL_PROJECT_REVIEW_2026-12-27.md` 不存在；仓内最新为 2026-12-25（第五轮 F209+）。R6 发现已转 issue #2511–#2538 并由 #2540–#2548 清偿。相关纪律（F355「不静默吞错」）按提示词口径推广，不重复修单点。

9. **过期票据保持 404 fail-closed（不引入 410）**
   - 既有 J3 对抗矩阵与 #2311 血统钉死「typed 404 不泄漏票据状态」的安全姿态；引入 410 会泄漏「票据存在且已过期」。E2 的功能意图（用户总能一键恢复）由 409 typed + 面板一键重铸（409/410 双码处理 + 404 走既有重试路径）交付，安全边界零放宽。
