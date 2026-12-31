# 生成文件目录与交付运维（GOAL-20261130-02 / GOAL-20261201-04）

生成文件目录（`/api/v1/files/*`）是 #2289 会话文件面板的生产化延伸：
统一 File ID 投影、生命周期状态、短时下载票据、受控批量收取与安全预览。
本页记录运维语义与故障排查；不改变既有权威（artifact ledger / reports 表 /
data-delivery receipt / durable jobs / georef state / brief release /
atlas·temporal·batch 生产者权威）。

GOAL-20261201-04 增补：atlas / temporal / batch 三类 producer 接入、
票据字节身份锚（”旧票不出新字节”）、兑换时当前 owner 权威复核、
组展开收取与 manifest 预览（详见 ADR-0314）。

## 端点与语义速查

| 端点 | 语义 | 关键约束 |
|---|---|---|
| `GET /files/sessions/{sid}` | 会话目录 v2（分页/过滤） | keyset cursor 稳定排序；`limit≤500`；`meta.truncated_sources` 披露命中单源行帽的来源 |
| `GET /chat/sessions/{sid}/generated-files` | 旧目录（#2289） | 字节兼容，未改 |
| `GET /files/detail?file_id=` | 单文件权威详情 | 授权在各权威解析器内复核；统一 404 不泄漏存在性；成员/版本/证据投影 |
| `POST /files/download-ticket` | 铸造短时下载票据 | TTL 600s（≤3600s）；绑定 `u:{user}` / `s:{owner_digest}:{session}`；`version` 锚 = `{sha}@{size}` 或 `size:{n}` |
| `GET /files/download?...` | 票据兑换 → 流式交付 | FileResponse（Range/206/416/ETag）；签名含 `v`；字节身份不符 → 409；带真实身份的跨主体重放 404 |
| `POST /files/batch-collection` | 受控组包收取 | ≤50 输入（组 id 会展开，成员帽 50）/ 总字节 ≤2GiB / 单成员 ≤1GiB；同物理路径去重；ZIP_STORED；manifest 每成员带 id/version/sha/status |
| `GET /files/batch-download?...` | 整包一次性兑换 | 自包含 HMAC（不依赖进程内登记）+ `DATA_DIR/batch_collections` 共享 staging；严格安全 basename；原子 rename 认领；size 锚防占位替换 |
| `GET /files/preview?file_id=` | 安全预览 | image/pdf 预算内 inline；text 有界截断；geojson 画像；manifest 结构化摘要（schema/计数）；未知格式仅下载 |
| `GET /files/projects/{id}` | 项目范围目录 | 项目 membership + delivery 四链；叠加 `project_id` 关联的 atlas/batch 作业行（可见性，下载走各自授权链） |

## 生命周期状态（投影，非第二状态机）

`ready / pending / verifying / failed / cancelled / expired / superseded / stale /
corrupt / unavailable / unknown` —— 全部从权威推导：

- delivery：DurableJob.status（pending/queued/running/cancelling→pending；
  failed；cancelled；stale→expired；completed+receipt→成员 ready）。
- report：reports.status（pending/processing→pending；failed→failed；
  completed+path 校验→ready / 字节缺失→unavailable）。
- export：artifact ledger 状态（valid/stale/expired/superseded/failed）+
  字节存在性；owner sidecar fail-closed。
- georef：state.json（active_job→pending；latest_artifact+字节→ready）。
- brief：map_brief_releases.status。
- atlas：durable job `atlas_export` 状态；completed → PDF（既有台账行）+
  manifest 成员（`atlas:{job}` 组内 `alias_of` 声明同物理 PDF）。
  manifest（stem 含点号，如 `atlas_<job>_<stamp>.manifest.json`）不入
  `ref:export` 台账（`_EXPORT_NAME_RE` stem 字符族边界），其权威投影面 =
  `atlas:{job}:manifest` 成员行：目录行铸 legacy URL（owner sidecar 在场）、
  focused detail 供票据链（≤64MB 全量 sha256 证据）。#qa25 组 D 以全链
  契约测试闭合此边界（tests/test_generated_files_qa25_closure.py）。
- temporal：`temporal_media.store` state.json（pending/running→pending；
  cancelled/failed 原样；completed+artifacts→成员 ready；`preview_*` 排除）。
- batch：durable job `batch_production` 状态；completed → 组行，成员经
  detail 展开（succeeded child 的 `ref:raster/*`/`ref:export/*` 磁盘探测；
  失败 child 无成员、counts 如实披露）。

**下载资格 = ready 类状态 + 实际字节 + 授权**。取消/失败永不铸币；晚到
success 不复活（durable jobs 终态收敛既有纪律）。


## 9 权威覆盖矩阵（#qa25 组 D / ADR-0365）

| 权威 | File ID kind | 生命周期推导 | 证据等级 | 授权链 |
|---|---|---|---|---|
| export 台账（artifact ledger） | `ref:export/<file>` | ledger 状态 + 字节存在性 | stat + ledger sha | owner sidecar（session/user） |
| export 动作 ACK | `export-action:{id}` | 非成功终态投影 | none（无字节） | 会话归属 |
| delivery | `delivery:{job}` / `delivery:{job}:{member}` | DurableJob.status + receipt | producer sha（receipt） | 四链归属（job/session/user/token） |
| report | `report:{id}` | reports.status + path 校验 | stat / 字节缺失→unavailable | 会话/用户归属 |
| georef | `georef:{artifact}` / `georef:{plan}` | state.json | state checksum + 下载前 sha 复验 | 会话锚（verify_session_owner） |
| brief | `brief:{id}` / `brief:{id}:facts` | map_brief_releases.status | stat | 会话归属 |
| atlas | `atlas:{job}` / `atlas:{job}:{member}` | durable job 状态 + artifacts | stat + ≤64MB deep_verify | job 三链归属（creator/session/token） |
| temporal | `temporal:{job}` / `temporal:{job}:{key}` | store state.json + publish checksum | producer sha（checksum→match） | 会话锚 principal |
| batch | `batch:{job}` / `batch:{job}:{n}` | durable job + child refs 探测 | child stat / 失败 typed skip | 批次属主（合成会话 token） |

投影纪律：目录不做第二状态机；字节被清 → `unavailable`；过限时
`truncated_sources` 如实披露（atlas/batch=单源行帽；temporal=显式计数探针）。

## 物化证据（evidence）

- 列表：stat 级（大小/存在性）+ 权威自带 sha（delivery receipt 成员、
  georef state、temporal publish checksum）。**不做逐文件全量 hash**
  （10k 目录 × 大字节 = 阻塞面）。
- detail：≤64MB 预算内全量 sha256 复核，结果按 `(path, mtime, size)` 有界
  LRU（1024）缓存；超预算 → 显式 `verified_outcome=None`（诚实未知）。
  producers detail 同纪律（票据版本锚因此可锚到 sha）。
- 下载端（FileResponse 流式）与交付端（receipt 白名单 + sha 头）维持
  既有权威校验；corrupt 判定来自权威（如 georef 下载前 sha 复验 409）。

## 保留 / 清理语义（不新增 GC）

- 本线**不新增**删除/GC 通道。物理清理由既有权威执行：exports 目录策略
  （`.owner` sidecar）、artifact_registry GC（`ref:export/*` 永不 unlink）、
  delivery staged 清理、reports 生命周期、session_data TTL、temporal
  state store 的 frame 缓存上限。
- 目录投影如实反映权威结果：字节被 GC → `unavailable`（`download_url=null`）；
  ref 过期 → `expired`。历史消息链接指向已清理文件 → 下载端 404。
- 批量包（batch archive）为临时传输物：F-20 后写入 `DATA_DIR/batch_collections`
  （与 exports/delivery 同一共享数据卷），票据自包含，进程重启/冷副本不再
  使未兑换包结构性失效；兑换时目录内原子 rename 认领并在响应后删除。未兑换
  包按 mtime 有 30min TTL，后续收取时 opportunistic sweep，并以容量帽 8
  限制磁盘爆炸半径；未兑换包不进入任何目录投影。若进程在认领后、响应
  完成前崩溃，该包保持一次性语义不可重试，隐藏 claim 文件由同一 TTL 清扫。
  多副本部署仍须满足既有 `DATA_DIR` 共享卷前提（compose `webgis_data` /
  k8s RWX PVC）。
- batch child 产物位于合成会话（`bpx-*`）的会话存储/磁盘栅格目录：
  refs TTL 过期后成员探测失败 → 不投影（诚实缺席）；不会外推"仍在"。
  child 产物 owner 是合成会话（非当前会话/用户）→ 不铸 legacy URL，
  下载走票据通道（批次属主）。
- temporal 目录复用 store `list_jobs` 的 last-50 帽（先 glob 再切尾）；
  截断披露为**显式标志**：producer 层以 store 公开导出面（media_root/
  owner_key/read_json）精确计数全部可读 job 状态，`总数 > 50` 才
  truncated（恰好 50 不再假阳性；#qa25 组 D，ADR-0365）。探针失败退回
  窗口长度（不因探针故障谎报截断）。

## 故障排查

| 症状 | 检查 |
|---|---|
| 目录里文件 `unavailable` | 权威字节是否被 GC/移动；owner sidecar 是否可读（fail-closed） |
| 票据兑换 404 | sig/exp/binding/v 是否完整回传；是否跨主体携带身份重放；文件是否在铸票后被删除；owner 是否已 rotate / 会话转登录 |
| 票据兑换 409（内容已更新） | 生产者已再生同名产物（字节身份变化）→ 重新铸票取当前版；旧票不再有效 |
| 票据铸造/兑换 409/410（过期或锚漂移） | typed `VERSION_MISMATCH`/过期响应；前端面板给一键重铸（重新铸票，TTL/签名域不变）；重放旧票恒拒绝 |
| 批量 422/逐项 rejected | 单项授权失败（typed reason）；超 1GiB 单成员 → 建议单文件票据下载；组内失败成员带 skip 原因 |
| 预览仅下载（content=null） | 未知格式/超预算/pending —— 有意降级，非故障 |
| 匿名会话不可下载 | 铸票须带 X-Session-Token；兑换用原生导航（无 header）——确认前端走票据分支 |

## 安全语义备忘

- 票据签名：HMAC-SHA256 域分离 `webgis:download-ticket:v1`；签名覆盖
  长度前缀四段 `file_id|disposition|binding|version` + `exp`（version 恒
  参与 —— 字节身份变化即破坏签名/复核）。
- 兑换每次都做资源归属复核（签名只证明"发过"）；`s:` 绑定另复核**当前**
  会话 `owner_token` digest 与 `user_id IS NULL` —— owner rotate / 匿名
  转登录 / 会话删除后旧票据立即 404（#2311 披露残留在 ADR-0314 闭环）。
- TTL 内匿名票据可重放（断点续传语义，与既有 export 签名 URL 同级）；
  TTL 600s 窗口远小于旧的 3600s。
- 日志面不得记录完整票据 query（sig）；审计不含签名/文件内容/绝对路径。
