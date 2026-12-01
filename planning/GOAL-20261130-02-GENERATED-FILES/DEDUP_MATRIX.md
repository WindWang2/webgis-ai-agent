# DEDUP_MATRIX — GOAL-20261130-02-GENERATED-FILES

需求 × 现有能力 × 相关 PR × 残余缺口 × 裁决（2026-11-30 基线 316d8d1590）

| # | 需求点 | 现有能力 | 相关 PR | 残余缺口 | 裁决 |
|---|---|---|---|---|---|
| 1 | 会话文件面板（列表/搜索/筛选/置顶） | #2289 已交付：`generated-files-panel.tsx` + `/chat/sessions/{id}/generated-files` | #2289 | 面板已存在 | 不重复造面板；仅增强（状态/队列/批量） |
| 2 | 鉴权下载 | `authenticated-download.ts` apiFetchBlob 全 Blob | #2289 | 大文件全量 Blob 内存风险；无 Range/断点续传 | WP3 主攻：流式/Range/票据 |
| 3 | 文件稳定 ID | 临时拼接 id：`delivery:{job}:{member}` / export ref / `report:{id}` | #2289 | 无统一 GeneratedFile 投影、无 lifecycle 状态、无 checksum/evidence | WP1 主攻 |
| 4 | 生命周期状态 | 仅"能下载/不能下载"二值（download_url null） | #2289 | queued/running/failed/cancelled/expired/superseded 未投影 | WP2 主攻 |
| 5 | 匿名签名下载 | `export_download_url` session: principal + sign_path ttl 3600 | 已有 | 仅 export；delivery/report 匿名语义未覆盖；无重新授权流 | WP3 补齐 |
| 6 | 项目成果中心 | ProjectArtifact（#2294 工作台等消费） | #2294 等 | 会话文件与项目成果无统一目录视图 | WP4：项目范围聚合（复用 ProjectArtifact 权限） |
| 7 | 工程包/交换 | #2293 project exchange（manifest、ZIP 导入、标准格式反读） | #2293 | 交换包已注册进下载链？待查 | 只消费，不重做 |
| 8 | 导出验收/lineage | #2295/#2302 | #2295 #2302 | 已有 | 只读消费 acceptance 状态 |
| 9 | 批量收取 | 无（面板一次一个下载） | — | 批量下载/组包 | WP4 主攻（受控组下载，ZIP 安全策略） |
| 10 | Agent 文件工具 | 无专门文件目录工具 | — | 列表/详情/批量收取工具缺失 | WP4 主攻（ToolRegistry refs-only） |
| 11 | 预览 | 无（除 inline png/jpg disposition） | — | PNG/JPEG/PDF/CSV/JSON/SVG 安全预览 | WP4 主攻 |
| 12 | 状态推送 | SSE 已有 chat 流；job 事件订阅待查 | — | 文件状态到达面板的推送/轮询 | WP2 主攻（复用既有机制，不开新 bus） |
| 13 | 大文件流式 | FileResponse（Starlette，需验证 Range 支持） | — | 明确 HEAD/Range/206/416 语义与内存对照 | WP3 主攻 |
| 14 | 客户端本地导出 | map-kit/exporter Blob 下载 | — | local-only 标注/授权保存入目录 | WP5 J4 |
| 15 | 跨设备置顶/别名 | localStorage pin（单设备） | #2289 | owner-scoped 持久偏好 | WP2（低优先级，若 DB 偏好机制存在则接入） |

## 漏点普查（待 Explore 结果补充）

- [ ] georeferencing artifacts 下载链
- [ ] atlas / map series 下载链
- [ ] analysis 工具附属文件
- [ ] 仅消息链接未注册文件
- [ ] 浏览器 Blob-only 生成物清单
