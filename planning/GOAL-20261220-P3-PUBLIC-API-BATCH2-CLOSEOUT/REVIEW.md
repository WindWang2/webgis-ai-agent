# REVIEW — GOAL-20261220-P3-PUBLIC-API-BATCH2-CLOSEOUT

独立对抗评审（只读 subagent，与实现者分离；审 `git diff origin/master...HEAD`
全量 36 文件 +2521/−71，对照 planning/DECISIONS.md 设计决策）。

## 结论

**ACCEPT — P0 ×0 / P1 ×0 / P2 ×9**

总评：核心实现（白名单门/重定向门/字节帽/scope 标注/字体栈/recharts 修复）
均有真实测试钉住；规划文档与代码逐项一致；边界越界为零；测试计数逐一数过
与文档一致（后端 27/14/7/5/5 + 前端 17）。

## 逐面核查摘要（评审者原文要点）

1. **取数边界安全性**：未发现可绕过路径——大小写归一、userinfo 切分、
   IDN fail-closed、fragment 无关、通配点锚定正确、hop_cap 无 off-by-one
   （测试断言 6 次调用与实现逐位一致）、max_bytes 在 chunked/无 CL 下真
   有界且约束解压后字节（gzip 炸弹被拦）、redirect query 语义符合
   RFC 3986 与 aiohttp 既有行为。
2. **兼容性**：显式 `allow_redirects=True` 与 aiohttp 缺省逐字节一致；
   boundary 参数仅非 None 透传；八个既有消费方逐一 grep 核对不触新参数。
3. **scope 标注**：viewer/editor/admin 默认集均含 `session:read`；匿名
   哨兵先行放行再由归属守卫收口；endpoint-scope-matrix.csv 早已声明该
   契约——本次是运行时追平已声明契约。
4. **页题空格**：fallback 链闭合；Noto CJK 三面 URO 全覆盖无缺字风险；
   既有测试一致性逐文件核实（页号 SC-first 未改、embellish/label 测试
   不断言字体）。
5. **recharts v3 修复**：`/^\d+$/` 只放 ASCII 纯数字串，超宽/负数/小数/
   空串全拒；mouseleave 语义未触碰。
6. **测试质量**：三套测试均驱动真实链（fake session 逐跳记录、真实
   router+sqlite+真实守卫对象、真实 reg.dispatch 覆盖语义）。
7. **边界越界**：零越界；三处非清单文件触碰（chart-core 等）均已
   DECISIONS D5/D8 显式披露，属披露后越权而非隐藏越界。
8. **文档一致性**：16910/1522 与 master 存量记录（PI_UPSTREAM_SENTINEL.md）
   逐位吻合；683→686 实证；双环境实验结论四处一致；openapi 快照仅一行
   description 级变化。

## P2 逐条处置

| # | 发现 | 处置 |
|---|---|---|
| 1 | `*.amazonaws.com` 通配作为取数放行面偏宽（较 master 是收窄；测试钉住） | **记录跟进**：后续可换显式桶端点清单（env 通道已可承接）；本波默认清单不扩大 |
| 2 | RedirectLoop 停止路径未记健康事件 | **本波已修**：`ht.record_error(provider)` 补齐（boundary 27 例复跑全绿） |
| 3 | 白名单主机任意端口可达（收口前既有行为，非回归） | **记录跟进**：如需最小化可在白名单门加 443 缺省限制 |
| 4 | 手动重定向不做 POST→GET 方法改写（当前无 POST 组合调用方） | **本波已注释声明**（provider_health gate 注释块） |
| 5 | max_bytes 路径绕过 json_content_type 声明校验（fetch 缝本就传 None） | **本波已注释声明**（互斥语义写入注释块） |
| 6 | 显式窄 scopes claim 的存量 token 将 403（矩阵 CSV 早已声明，属追平） | **披露**：见 PR body 风险节；发布说明提及 |
| 7 | GET spec 每请求多一次 token ver 校验（匿名路径不受影响） | **接受**：已知代价，可接受 |
| 8 | BASELINE.md 笔误「25 主机」应为 23 | **本波已修**（用户面文档 CONTEXT.md 本就正确） |
| 9 | RedirectBlocked 回显 redirect_target[:512]（上游自知的值，泄露面极小） | **接受**：如要更保守可只回显 host，记录跟进 |

清偿后复验：`pytest tests/unit/test_public_fetch_boundary.py` → 27 passed；
`ruff check app/services/provider_health.py` → All checks passed。
