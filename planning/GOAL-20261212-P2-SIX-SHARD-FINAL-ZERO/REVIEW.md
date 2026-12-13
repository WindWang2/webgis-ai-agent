# REVIEW — GOAL-20261212-P2-SIX-SHARD-FINAL-ZERO

> 独立对抗 review：只读 subagent（独立于实现者；不改任何文件、不跑重负载）。
> 两轮：第一轮针对 `96e2b4aba`（终验树 V1）；第二轮针对清偿内容与 V1 终验新发现的
> 泄漏修复（`git diff HEAD` 增量）。reviewer 的任务书含 9 个攻击面（断言弱化 /
> 棘轮上限 / 鉴权与所有权 / 产品修复正确性 / 新测试质量 / conftest 复位副作用 /
> 派生物一致性 / 越界 / 其它）。

## 结论

| 轮 | 对象 | 结论 | P0 | P1 | P2 | P3 |
|---|---|---|---|---|---|---|
| 1 | `96e2b4aba` vs `55aff956c` | ACCEPT-AFTER-FIXES | 0 | 0 | 1 | 6 |
| 2 | 清偿增量（未提交工作树） | **ACCEPT** | **0** | **0** | **0** | 2（均 PR 正文文字） |

**未清偿的 P0 / P1：无。**

## 逐条意见与清偿

| 编号 | 意见（reviewer 原意） | 清偿 | 复核 |
|---|---|---|---|
| P2-1 | 「42 例全部修复」言过其实：`test_debt_ratchet` 1 例在 HEAD 仍红；合并顺序依赖须进 PR 正文 | 提交说明与 PR 正文改为「41/42 清偿 + 1 例 P1 所有权残余」，写明需 #2416 先合入后 rebase | VERIFIED-OK（措辞如实、不误导） |
| P3-1 | `terrain.py` 注释声称 `= ResourceEnvelope.hard_max_cells`，该描述符未声明此字段 | 注释改为「硬顶只在实现常量上」 | VERIFIED-FIXED |
| P3-2 | `expected_revision` 注释机理不准（pydantic 不校验缺省值） | 改为线上 schema 层面的准确表述 | VERIFIED-FIXED |
| P3-3 | 改写了 12-06 波（已合并）的历史文档以过文档门 | **保留原处置**并披露：门对 `planning/**` fail-closed，不为历史文档给门开豁免；改述就地注明 | CONCERN RESOLVED（keep 优于豁免；要求披露显眼） |
| P3-4 | `test_skill_api` 夹具向全局库写入且不清理 | 改 yield 夹具，只删自己建的行（org 1 仅在本夹具所建且已无用户挂靠时回收） | VERIFIED-FIXED（外键安全） |
| P3-5 | gpu 派发断言由相位改为「事件 + 离开 queued」 | 认定合理，无动作（记录） | — |
| P3-6 | `findings-baseline.json` note4 只列 4/5 处工具面缺陷 | 补齐 | VERIFIED-FIXED |
| R2-P3-a | PR 正文占位符未回填；`RESIDUAL_RISK` 处应写 #2416 合并顺序依赖 | 终验后回填 | 见 PR_BODY |
| R2-P3-b | 改动表的 harness 行未提新增的 `_reset_tool_execution_context` 与 `test_api_g31` 复位器 | 已补 | 见 PR_BODY |

## 第二轮对「执行上下文泄漏」修复的独立验证（reviewer 探针实证）

- 配置事实：pytest-asyncio 1.5.0、`asyncio_mode = auto`、
  `asyncio_default_fixture_loop_scope = function`。
- ① 同步测试里的 `set_tool_execution_context(...)` 落在主线程上下文，并被后续
  `asyncio.run` / pytest-asyncio 任务继承（泄漏复现）。
- ② **同步** autouse 夹具 setup 里的复位先于 pytest-asyncio 拷贝任务上下文执行
  → 异步受害者被清干净。
- ③ 异步测试体内的写入被任务限定，不会回流线程上下文 → teardown 复位纯防御性。
- ④ `None` 即 ContextVar 的注册缺省；geocompute 会话门对「无上下文」按放行处理，
  夹具恢复的正是泄漏前的正常态。
- 无合法用法被破坏：两个函数级 `caller` yield 夹具在同 scope 的 autouse 之后实例化，
  其绑定不被清；测试体内的绑定均自带复位；全仓无 module/session 级夹具绑定该上下文。

## 第一轮核实为真的主张（reviewer 列举，摘要）

边界零触碰；`portable_session.py` 仅注释 + 行内标记且 h01 负向 fixture 仍吃重；
`local_stats` 装饰器归位 + AST 守卫能抓 #2410；5 处工具面修复的新测试对修前代码
会失败；SSE 三个事件类型确有发射点；工作流 concurrency 合规；4 个规模窗口与实现
活守卫逐一吻合；两个 `side_effect` 分类安全（inspect 三模式零写路径；plan 持久化
提案）；findings 上限只降；派生清单与代码一致；`_caller_project_id` 只读服务端
绑定源、失败经 `best_effort` fail-closed 为空串；无 `dict[str, Any]` 计数增加。

## reviewer 声明无法验证的项（由终验补齐）

- 六分片纯净基线执行本身（reviewer 看不到执行机日志）：BASELINE 表内部自洽
  （4+3+12+13+4+6=42）且每例都映射到 diff 中的具体修复。
- `binding_unbacked ≤ 254` 的修后实测：本波用 `audit_registry_conformance` 探针实测
  修前 255 → 修后 254（上限 254 未动）。
- `min_behavioral_dispatch=347` 的独立重数：由再生成后的清单（闸的输入）佐证。
