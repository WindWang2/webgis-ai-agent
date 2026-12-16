# REVIEW — GOAL-20261215-P1-GATE-BASELINE-DEPENDENCY-WAVE

- Reviewer：独立只读对抗 review subagent（与实现者隔离；69 次工具调用，独立实测复跑全部闸门）
- 审查对象：`git diff origin/master...HEAD`（33 文件；实际 9 个提交——两处 F401 清偿合为单提交 `fa70a15a3`，口径注明）
- **终判：ACCEPT**　计数：**P0 ×0 / P1 ×0 / P2 ×0 / P3 ×3**

## 独立核实结论（a–i）

| 项 | 结论 |
|---|---|
| a. 占用面 | 33 文件逐一套 P2–P5 glob 零命中；`test_pi_continuation_restore.py` basename 以 `test_` 开头不落 `pi_*` 产品面 glob，删的 2 个导入经核实作用域内零引用，ruff 闸（本波职责）强制要求，且 BASELINE 事前已披露全部 4 处位置 → **不构成越界** |
| b. app/main.py | 严格限于 RateLimitMiddleware 429 分支；`split(":", 2)[1]` 在 cpu/data/general、IPv6（`2001:db8::1`/`::1`/`fe80::1%eth0`）、空 IP 下全部正确；日志 extra 三键均过 `JsonFormatter._DENIED_EXTRA_HINTS` 子串核对；测试为真断言（含反 IP 泄漏断言） |
| c. 拆分等价性 | 9 函数机械 diff：8 个逐字节一致，唯一差异为 `_paint_methods` 返回注解（LEDGER 轮 18 已声明）；外部调用方（quality_loop / grammar_solver）经 re-export 拿到**同一函数对象**；无循环依赖 |
| d. 补断言语义 | `next_cursor` 在五个适配器的 offset/limit=0 路径恒 None（构造点逐一核实），断言语义成立非恒真；bbox 探针为「可证零」非 0 占位；journeys helper 全仓唯一调用方已随改 |
| e. 依赖收口 | 两处声明一致；lock 7 项前移全为 patch/minor，无大版本越界；pandas 2.3.3 / dateutil 2.9.0.post0 / celery 5.7.0 保留 |
| f. 账目 | 0.1.15 = 9 条逐一对应 9 个合并提交；0.1.14 补记 6 条、全节口径 3+6=9 与 `029fc4c79..5459babcd` 相符；台账 0 删行 / 18 插行严格只追加 |
| g. 派生文件 | JSON 语义 diff 全部为合法再生成（无越轨字节）；frontend-behavior.json 与入库版逐字节一致；结构基线 6 键实况见 P3-1 |
| h. 实测复跑 | debt_ratchet / consistency / bounds / ruff 全部 exit 0；pytest 五组 10+13+30+8+52 passed；api_compatibility 15 passed（零漂移复证） |
| i. 分级 | P0 ×0 / P1 ×0 / P2 ×0 / P3 ×3 → ACCEPT |

## 逐条清偿

- **P3-1**（结构基线披露口径：初版写「单键抬/两键降」，实际 bless 重写 6 键，漏报 `schema_count_multi_domain_turn` 52→55 抬升）→ **已清偿**：DEC-4 改写为 6 键实况完整披露（抬升 2 键同源 = #2446 +3 qa 工具；下调 4 键同源 = #2446 finalize_display 描述收紧 bcdd7ff37），BASELINE 表 #15 同步更正。纯披露更正，无代码影响。
- **P3-2**（DEDUP_MATRIX 未覆盖后置 F401 提交的 2 个测试文件）→ **已清偿**：matrix 补一行（含 review 对 pi_* 面判定的独立结论引用）。
- **P3-3**（`X-RateLimit-Bucket` / `Retry-After` 不在 CORS `expose_headers`，浏览器 JS 不可读；后者系既有状态）→ **记录不清偿**：DEC-6 的目标诊断面是模糊/压测客户端（服务端/网关侧），不受影响；补 expose_headers 属 API 可见面变更，须走契约面（OpenAPI/快照），归属后续波次候选。

## 未清偿项

- P3-3 如上（记录性，归属后续波次；与残余风险清单一起进 PR_BODY）。
