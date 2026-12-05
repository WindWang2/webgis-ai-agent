# DECISIONS — GOAL-20261205-P3 图集网格分幅工作台

## D1 REST 键名 = `grid_sheeting`（snake_case），不设 camelCase 别名

白名单既有键全为 camelCase（layerId 等），但 grid 请求块采纳 snake_case：
`AtlasPolicy.grid_sheeting` 字段名与 agent 工具 `export_atlas` 参数名都是
snake_case——放行键与二者保持单一词表，避免「REST 收 camelCase、策略存
snake_case」的双词表翻译层。任务书原文即「放行 grid_sheeting」。

## D2 预览 = 专用只读端点 `POST /atlas/jobs/preview-grid`，不做前端投影镜像

任务书给两个选项（纯函数镜像 / 预览端点）。选端点，理由：
- 行列数临界判定依赖投影后 extent（UTM/aea）——浏览器零依赖复刻必然近似，
  临界请求（extent≈sheet×n）会与后端差 ±1 行列；叠加几何同理。
- `plan_grid_sheets` 是 <1ms 纯函数，端点零成本；预览与提交**天然同词表**
  （同一个 `GridSheetingRequest` 校验 + 同一组拒绝码），无第二真相。
- 端点放 `atlas_jobs.py` 内（不新文件），登记字段快照 + api-docs 目录
  （均纯加性）。无会话数据访问 → 不挂属主守卫（提交面守卫不变）。
- 前端保留 `grid-sheet-model.ts` 只镜像**无投影依赖**的纯规则（图幅 id、
  邻接、页码偏移、bbox 即时校验码），投影几何永远以服务端回执为权威。

## D3 提交响应 `grid_summary` 在 dry-run 后重放纯函数取摘要

`dry_run_plan` 返回摘要不含 grid 键（`app/services/atlas_batch/**` 本目标
只读，不改 submit.py 签名）。路由在 dry-run 成功后用同一请求块再跑一次
`plan_grid_sheets`——确定性纯函数，同参同果，拒绝码不可达（dry-run 已
typed 400）。响应为加性字段（`grid_summary: null|object`），快照纯加性。

## D4 UI 提交体：driver='frames'、includeCover=true、pageBudget=20、shared

- driver 在 grid 在场时被 `_grid_sheet_pages` 完全取代，`frames` 是词表内
  中性缺省（与 AtlasPolicy 默认一致）；
- `includeCover=true`：系列图幅产品的常规形态；`pageBudget=20`（= 上限帽，
  与 agent 工具默认一致）；
- `classification_scope='shared'`：网格 × local 是后端 typed 互斥，UI 直接
  给合法组合，不依赖 400 回 teaching。

## D5 结果面板链接任务中心，不伪造产物 URL

提交响应无产物 URL（渲染在 durable job 异步完成）。面板只展示提交期就有
的真相：rows/cols/图幅数/比例尺摘要 + 图幅列表（id/页码/邻接，本地由
rows×cols 确定性重建——同一纯规则）+ 任务中心入口（poll_url 与既有
setActiveLeftTab('tasks')）。页码偏移按 `page_count − cover − sheet_count`
余量推导索引页（REST 不放行 includeIndex → 正常无余量 → 无索引页偏移）。

## D6 messages.ts 注册 = 既有五点模式（zh/en import + 接口 + 双 catalog）

任务书「1 行注册」按代码库现实落为**一次命名空间注册**（supportTransform
同款五处物理行）——key-completeness 的 messages.ts 登记门与 TS 类型联合
要求五点齐备，少一处即红。净增 5 行，无其他改动。

## D7 j63 会话前置 = 历史抽屉选 s-j1（真实链路）

atlas 提交体需要 `session_id`；新 shell 无数据面会话（首条消息才建）。
旅程从历史记录抽屉选 stubs 恒有的「旅程会话 s-j1」走真实 selectSession
（同步置 sid，审计 F38）——不伪造 identity 模块状态。行按钮选择器用 `^`
前缀锚定避开「删除会话 ×」同前缀按钮（j22 同款，run2 实测踩坑）。

## D8 ruff 债务清偿 = 删 1 行未用 import（越界披露）

`tests/unit/workflow_runtime/test_workflow_compare_templates_routes.py` 的
F401（未用 `import os`）是 #2357 合入的 master 既有债务，验收门
`ruff check app/ tests/ main.py manage.py` 要求退出码 0。该文件无并行波次
认领；修复 = 删 1 行，改后该文件 12 passed。已记录于 LEDGER 与 PR body。

## D9 文案错误键走静态映射表，不用模板串拼接

`errors.<code>` 经 `ERROR_KEYS` 静态 Record 映射（页面尺寸枚举同理展开为
字面量 option）。i18n 静态扫描器对模板串/变量键不可判定（不计数也不验证）；
静态映射让 7 个原因码键可被人工核对，并由组件测试用真实 zh translator
断言文案（键缺失会回落键路径字符串，测试即红）。

## D10 本地 bbox 即时校验镜像后端拒绝码词表（仅码表，非投影）

`gridBboxIssue` 只做无投影依赖的四类判定（非有限值 / W≥E 与 S≥N / 极区
|lat|>85 / 经度跨度≥180° 与值域越界），码表与后端一一对应；其余约束
（比例尺/页面/边距/重叠率界）交服务端 typed 校验回显——避免双处维护数值
边界。W≥E 在码表上映射为 `grid_crosses_antimeridian`（与后端同码）。
