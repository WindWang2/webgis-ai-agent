# REVIEW_R1 — GOAL-20261130-02（三向独立评审 + 主 Agent 逐条处置）

评审人：A（correctness/架构）、B（安全/并发/授权/资源）、C（UI/可达性/真实链路/测试盲区）。三者均未参与实现，只读评审冻结 diff。
总体结论：**无 P0，无越权/注入/穿越漏洞**；票据密码学构造、五类 resolver 归属断言、路径边界、日志纪律、cursor keyset 数学均核实成立。

## 处置矩阵（confirmed=修复 / disproved=证据驳回 / deferred=记录为跟进）

| # | 来源 | severity | 摘要 | 处置 |
|---|---|---|---|---|
| 1 | A-1 / B-F-6 | P1 | georef 票据通道断裂（mint 无 hint 通道；>32MiB GeoTIFF 前端铸票失败无兜底） | **confirmed**：DownloadTicketRequest+session_id；hint 随票 URL 携带；兑换端 u: 路径走真实属主链、s: 路径被票据会话覆写；前端 mint 失败回退 Blob。回归 `test_georef_kind_full_chain` |
| 2 | A-2 | P1 | gather 并发共用 AsyncSession（asyncpg 下静默丢 brief/潜在 500） | **confirmed**：db 系查询串行 await；aiosqlite 掩盖面已注释说明 |
| 3 | A-3 / B-F-4 | P1 | 批量包零清理（磁盘+注册表双泄漏） | **confirmed**：TTL 30min 扫描 + 容量帽 8（驱逐即删）+ 兑换后 BackgroundTask unlink；一次性语义文档化 |
| 4 | B-F-1 | P1 | 匿名 delivery 兑换死路（空 actor 四链先行 404） | **confirmed**：authorized_session 分支前置 —— 行+receipt 直接构视图（归属断言即授权）；download_url 不铸。回归 `test_j2_anonymous_delivery_ticket_end_to_end`（含 sha 对账） |
| 5 | A-4 / C-4 | P2 | brief 条目被 isProtectedPath 白名单断链 | **confirmed**：两 pattern 加入 |
| 6 | A-5 | P2 | evidence 缓存三盲区（同 mtime/size、EPS 未用、跨 expected 结论污染） | **confirmed**：只缓存 digest，键含 mtime_ns；EPS 删除。回归 `test_evidence_cache_detects_same_stat_replacement` |
| 7 | B-F-2 | P2 | u: 兑换 org 链收窄（伪身份无 org_id） | **confirmed**：兑换时 DB 回填 org_id（`_user_org_id`，_live_identity 同源） |
| 8 | B-F-3 / A-P3-10 | P2 | "-" 死票据（mint 成功、兑换必 404） | **confirmed**：无会话锚 delivery 匿名铸票 409。回归 `test_batch_refuses_sessionless_anonymous_delivery` |
| 9 | A-6 | P2 | 旧前端 SOURCE_ICONS undefined 崩溃（部署 lockstep 待核实） | **partially**：新面板回退 `?? File`（未来 kind 纵深）；旧已部署面板依赖 lockstep 部署（单镜像交付形态），PR 风险表明示 |
| 10 | A-7 | P2 | oversize 时 accepted ok=true 语义冲突 | **confirmed**：`archive_omitted` 显式标志 + 前端区分文案 |
| 11 | C-1/C-2 | P1(前端) | native 导航相对 URL 打到页面 origin（分域/dev 全命中）；异源静默 no-op | **confirmed**：`new URL(url, API_BASE||origin)` + `download` 属性兜底；异源 throw |
| 12 | C-3 | P2 | 批量 typed rejected 被前端丢弃 | **confirmed**：rejected 计数 InlineNotice + archive_omitted 文案 |
| 13 | C-4 | P2 | 幽灵选择（刷新后 selected 残留不可选项） | **confirmed**：files 变化剪枝 effect |
| 14 | C-5 | P2 | 401 归一"请重试"不可操作 | **confirmed**：ApiError 401 → 专用文案（下载+批量两路） |
| 15 | C-7 | P2 | journey 编号冲突且未注册 | **confirmed**：j31→j52 + registry 登记（modes: mock） |
| 16 | C-6/C-12/C-15 | P2/P3 | checkbox 16px 触达、单/批量不互斥、窄屏按钮挤压 | **confirmed**：44px 容器、双向 disabled、shrink-0+nowrap+aria-live |
| 17 | C-8 | P2 | 每行新建 Intl.NumberFormat（10k 渲染放大） | **confirmed**：模块级 per-(locale,digits) 缓存 |
| 18 | B-F-5 | P3 | 批量/工具拒绝理由泄漏存在性细分 | **confirmed**：统一 `not_available` 枚举（工具与 REST 同口径） |
| 19 | B-F-7 | P3 | reports 查询无 LIMIT；delivery 会话路径全量扫 | **partially**：reports 加 LIMIT（本线文件）；delivery service 属他线权威面只读消费，传参改造列为跟进（风险=属主自身放大，非跨租户） |
| 20 | B-F-8 / A-P3-11 | P3 | deep_verify 与逐文件 stat 阻塞事件循环 | **confirmed**：聚合移 to_thread；detail 证据校验 to_thread |
| 21 | A-P3-12~19 / B-F-9~12 | P3 | 杂项（时间过滤放行 None、fromisoformat 无防护、verified_at 缺失、死分支、georef symlink、递归深度、错误分类字符串嗅探、签名 pipe 歧义、死字段、`..` 中和） | **confirmed 全部修复**；C-9（chat 链接无稳定 file_id 不可铸票）记录为跟进（无 id 映射，回退 Blob 已是安全语义） |
| 22 | C-17 | P3 | stub cursor 与后端契约不一致 | **confirmed**：stub 重写为页尾 cursor + 含 pending |
| 23 | C-10/C-14/C-16/C-18 | P3 | native 零反馈、stale 文案弱化、progress 未消费、魔法等待 | **partial**：已发起下载播报 + stale 文案/tone + 魔法等待改 UI 条件；progress 展示列为跟进 |

## 测试盲区补齐（评审 Top5 → 全部落地）

georef/brief… kind 全链（`test_georef_kind_full_chain`）、匿名 delivery 铸兑（`test_j2_anonymous_delivery_ticket_end_to_end`）、死票据拒绝（sessionless 409）、evidence 缓存污染/失效（`test_evidence_cache_detects_same_stat_replacement`）、批量部分拒绝契约（既有 + 前端面板断言）；API_BASE 分域拓扑单测列为跟进（生产 Docker 强制同源，风险受限）。
