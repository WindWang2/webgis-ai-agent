# 02｜AI 生成文件管理、成果目录生命周期与可靠下载 Harness（GOAL-20261130-02）

> `CI: not_waited` — 本地门禁已跑（见测试矩阵），未等待线上 CI。
> 基线 `origin/master=316d8d1590` · Pi pin `fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0，未改动）· 分支 `zcode/goal-generated-files-lifecycle-20261130-20261130T154936Z`

## 用户旅程与真实结果（真实服务链，非 fixture-oracle）

- **J1/J2 交付全链**（`tests/test_generated_files_journeys.py`，真实 FastAPI + SQLite + 进程内 delivery runner + 真实 session 存储；HTTP 身份边界 stub，授权链全真实）：
  提交真实 CSV 交付作业 → 目录**即时可见**（pending 投影）→ 完成后成员 ready（大小/媒体类型/sha）→ 票据铸造 → **无 header 原生兑换** → 下载字节独立 `hashlib.sha256` 与权威回执**对账一致** → stdlib CSV 独立反读（≥3 要素+表头）→ `Range: bytes=0-3` → **206** + 精确字节。
- **J2 取消/过期**：真实 `request_cancel` → 目录条目保持可见、状态 cancelled、`download_url=None`（无假 ready）；过期票据 404 → 重新铸造成功。
- **J3 对抗矩阵**：错 owner token 铸造 404；跨用户 detail/铸造 404；7 种穿越/畸形 file_id 全 404；批量含越权文件 → 逐成员 typed 拒绝且无放宽；铸票后删除字节 → 兑换 404；匿名签名链与登录链互斥重放全拒。
- **J4 浏览器旅程**（`frontend/e2e/journeys/j31-generated-files.journey.ts`，真实 chromium + mock API）：面板渲染（ready 大小/生命周期 chip）→ pending 条目不可下载 → 48MB 文件走票据+原生导航（无 Blob 进内存）→ 多选 → 整包票据原生下载。
- **规模**：10/1k/10k 条目聚合+排序+keyset 分页 1.5s 预算内实测通过；20 页全量遍历无重无漏。

## 目标范围 / 非目标

**做了**：统一 File ID 投影层（五类 producer：export/report/delivery/georef/brief）、生命周期状态投影、物化证据分级与预算校验、短时下载票据（大文件流式）、受控批量收取（ZIP_STORED+manifest+逐成员授权）、安全预览（有界 text/geojson 画像/inline 白名单）、项目范围目录、Agent 工具族（refs-only）、归档漏点修复（白名单扩展 + geojson lineage）、v2 目录端点（cursor 分页/过滤）。

**没做（明确非目标）**：不建第二 registry/状态机/Job runtime/GC 通道；不做 print-layout（04）、批量父层（05）、Pi host（01）、属性表（03）；工程包/制图验收不重做（只消费 #2293/#2295/#2302 证据）；未接血缘的 producer（atlas manifest 因 stem 含点号、时序动画沿用任务中心分发）如实记录。

## 设计决策（ADR-0320）

投影而非第二权威（权威图谱见 `planning/GOAL-20261130-02-GENERATED-FILES/RECON.md` 矩阵）；下载资格 = 状态+实际字节+授权；HMAC 票据域分离 `webgis:download-ticket:v1`、TTL 600s、绑定 `u:{uid}`/`s:{digest}:{session}`、兑换每次复检资源归属；批量 = 传输组包（非 #2293 工程包）；Agent 面 refs-only。

## 去重与所有权

基线无重叠 open PR/issue；本批次其他线（01/03/04/05）无远端分支、无 open PR（终验前复 fetch 确认）。五线共享文件接线全部 additive：`app/main.py`（router include）、`app/tools/__init__.py`（注册表项）、`chat_schema.py`（4 个可选字段）、OpenAPI/字段契约快照（再生，零 breaking/零删除）、i18n（双语 key 集合一致，key-completeness 15 passed）、`docs/api-docs.md`（生成器再生）、migration **无**（纯投影设计，无新表）、ADR-0320（分配时为 0313）+ watermark 307→313。

## 兼容性 / 迁移 / 回滚

- 旧端点 `GET /chat/sessions/{id}/generated-files` 字节兼容（4 个可选字段 additive；旧客户端忽略）；`authenticated-download` 保留 Blob 路径（阈值分支，未知大小保守走 Blob）。
- 无 DB migration；回滚 = revert 分支（无数据形态变更；票据端点独立可关）。
- 已知语义残留（文档明示）：匿名票据 TTL 内可重放（与既有 export 签名 URL 同级、窗口更短）；owner rotate 后未过期票据仍可兑换。

## 测试矩阵（真实命令/数量/退出码）

| 面 | 结果 |
|---|---|
| `pytest tests/test_session_generated_files.py tests/test_generated_files_journeys.py tests/test_generated_files_tools.py tests/test_generated_files_scale.py -q --no-cov` | **29 passed**（14+10+2+3） |
| 邻接面（delivery 全量/导出下载鉴权/存储边界/契约快照/字段契约） | **120 passed**（冻结终验 HEAD=9738ee055） |
| 契约与所有权（api_compatibility/api_contract/ownership/sec08） | 102 passed +1 failed（**基线遗留**，见下）+1 skipped |
| OpenAPI+字段契约快照 | 再生后 **16 passed**（零 breaking） |
| frontend 目标 vitest（panel/generated-files/authenticated-download 三文件） | **43 passed**（28+5+10）；panel+lib+i18n 合并跑 90 passed |
| frontend lib+components 全量 vitest | 476 passed |
| i18n（key-completeness/no-raw-cjk/pseudo-locale） | 15 passed |
| `pnpm exec playwright test --grep journey-52` | **1 passed**（真实 chromium；冻结终验连续 2 次绿） |
| ruff（本线文件） | clean；eslint（改动文件）clean |
| 性能 | 10k 目录分页 <1.5s 断言实测（scale 测试内固定预算） |

**基线失败区分**（同环境同命令）：`test_response_model_coverage` 基线即红（20 个端点为 #2291/#2293/#2294/#2304 已合并未刷新豁免表；本线 2 个二进制端点已按既有 EXCLUSIONS 纪律登记，**零新增违规**）；`pnpm test` 全量另有 51 个失败集中于 map-panel 竞态/geoai/carto-ir —— 与本线改动**零 import 耦合**（grep 验证）；`tsc --noEmit` 3 错误在 j28 journey（#2303 遗留）。

**未验证（如实）**：真实 PostGIS/Redis/Celery 多进程链（本机无 docker/redis/pg；SQLite+内存 broker 覆盖语义层）；512MB+ 稀疏文件实测（磁盘配额；流式依赖 starlette FileResponse fd 语义，未做 JS heap 采样）；真实 Pi RPC（01 线未合并）；`/files/projects/{id}` REST 级测试（授权链复用既有 ProjectService + delivery 四链）。

## Review 发现与修复（R1/R2）

**R1（三向独立评审：correctness/安全并发/UI-e2e，均未参与实现）**：无 P0、无越权/注入/穿越。4×P1（georef 票据通道断裂、AsyncSession 并发、批量包双泄漏、匿名 delivery 兑换死路）+ 12×P2 + 全部 P3 已逐条 confirmed 修复并附盲区回归（georef 全链 / 匿名 delivery sha 对账 / sessionless 409 / evidence 缓存污染）；2 项 partia（旧面板 lockstep 部署假设、delivery service LIMIT 改造属他线只读面）与 3 项 deferred（chat 链接无稳定 id、progress 展示、API_BASE 分域单测）如实记录于 `REVIEW_R1.md` 处置矩阵。**R2**：独立复审人对 R1 修复 diff 复审 + 核心测试交叉复跑 + 跨线冲突检查，结论见 `REVIEW_R2.md`。

## 风险与后续依赖

- 票据私钥派生自 JWT_SECRET_KEY（与静态 URL 签名同源不同域）——密钥轮换同步失效票据（可接受）。
- `_BATCH_ARCHIVE_S` 进程内登记：多 worker 部署下铸造与兑换需同 worker（与既有进程内 LRU owner cache 同级限制；后续可迁移 shared store）。
- 后续：目录跨设备置顶（owner-scoped 持久偏好）、pending 作业的轻量轮询接入面板刷新、atlas manifest 命名规则调整后接血缘。

## 附：规划证据

`planning/GOAL-20261130-02-GENERATED-FILES/`：BASELINE / RECON（producer×权威×下载矩阵+10 项漏点实证）/ DEDUP_MATRIX / OWNERSHIP / PLAN / TESTS / LEDGER / REVIEW_R1 / REVIEW_R2 / PR_BODY。
