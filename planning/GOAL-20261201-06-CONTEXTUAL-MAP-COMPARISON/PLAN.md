# PLAN — 工作包与完成标准

每 WP：证据 → 红测 → 实现 → 绿测 → 小 commit。完成标准是「真实产品/测试/回执」，不是阅读量。

| WP | 标签 | 交付物 | 完成标准（可验证） |
|---|---|---|---|
| WP01 | 审计 | `COMPARISON_COVERAGE.md`、八件套、BASE 测试基线 | 已完成（BASE 93 vitest 绿） |
| WP02 | missing | `frontend/lib/map-comparison/binding.ts`（合同 + 守卫 + 指数）、`workbenchSlice` 加性字段/动作（bind/swap/sync/activePane/time）、场景复位 | 单测：交换后 view_id 不变；旧 layer-only 零变化；非法 binding 拒绝；会话切换复位 |
| WP03 | missing | `resolveSyncPairByDims` + `PaneSyncController`（回声门/代际/解绑）；UI 维度锁 | 单测：bearing/pitch 独立；无回环（事件计数）；旧代际事件丢弃；关闭后零监听 |
| WP05 | deepen | `resolve-pane-spec.ts`（linked/independent 时相、族过滤、来源解析）；右窗格默认 `temporal.compare.frame_id_b` | 红测钉 parity 缺陷 → 绿；不存在的帧 → `frame_unavailable` |
| WP06 | missing | 后端候选预览 + 受约束 ref 解析；前端候选 pane 渲染 + 状态徽标 | pytest：归属校验/外来候选拒绝/零父会话突变/stale 披露；vitest：候选 pane 挂载、不写 session-cursor |
| WP02b | missing | 历史锚点 / checkpoint 来源（相机 + 版本重验；checkpoint 只读投影） | pytest + vitest：不可读 → `unavailable`，不冒充 |
| WP04 | missing | 窗格点选/悬停 → selection-store + pane 归属观察；异源不联动 | vitest：同源同 id 高亮；异源同 id 不联动；迟到/交换后不污染 |
| WP07 | missing | `comparability.py` 证据 + 四态裁决；指标（同口径 count/sum + 差值） | pytest + **独立 oracle**（手算合成数据）；不同分母/单位/时相/范围如实降级；失败不填 0 |
| WP08 | missing | 场景同步服务、`analysis.comparison` 投影、4 工具、`set_comparison` 命令、Pi 真链旅程 | 工具注册/分类/目录漂移测试绿；真实 Pi RPC + 受控 stub 旅程（左图不动右图切时相）；过时版本写入被拒 |
| WP09 | missing | 控制条（标题/来源/时间/版本、交换、锁、重置、关闭、共同范围）、窄屏降级、命名现场保存/恢复 | vitest + Playwright mock 旅程；恢复逐项重验 |
| WP10 | deepen | 导出合成按 kind 真实几何、披露、候选导出阻断；2 帧产品提升 | 单测：side-by-side 像素 oracle；候选在窗格时导出不含候选像素并披露 |
| WP11 | deepen | 权限/并发/生命周期回归；真实浏览器压力（30+ 次开关/交换/resize） | 迟到/双标签/越权/恶意 binding 用例绿；资源计数前后有界 |
| WP12 | — | 门禁、文档、ADR、独立评审、PR | 见 `TESTS.md` / `REVIEW.md` |

## 执行顺序

WP01 → WP02 → WP03+WP05（同一宿主改造）→ WP06（后端→前端）→ WP02b → WP04 → WP07 → WP08 → WP09 → WP10 → WP11 → WP12。
