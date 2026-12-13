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
| 3 | `095d2ff61` + `9d8a41803` | ACCEPT | 0 | 0 | 0 | 3 |
| 4 | `a28a7a3cf` | ACCEPT | 0 | 0 | 1 | 4 |
| 5 | `db12b2f58` + 文档增量 | ACCEPT-AFTER-FIXES（已清偿） | 1 | 3 | 2 | 4 |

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

---

# 第三轮（12-13；范围 = 第二轮之后的增量：`095d2ff61` + `9d8a41803`）

- Reviewer：只读 subagent，独立于实现者；被明确禁止运行任何测试或生成器（当时机器
  在跑终验 A）。只读手段：`git show / diff / log`、读文件、grep。
- **结论：ACCEPT。计数：P0 ×0 / P1 ×0 / P2 ×0 / P3 ×3。**

## 逐条清偿

| 条目 | 意见 | 处置 |
|---|---|---|
| P3-1 | `_RssGrowth` 的 50ms 采样间隙有理论盲区；「与 `test_scale` 同一量具」措辞略夸大（多一项高水位抬升） | 措辞采纳（改为「同族量具」；AST 除 docstring 外与已验提交逐字等价）。采样间隔不改：reviewer 自认现实不可达，且改间隔是行为改动 |
| P3-2 | `app/lib/cancellation.py` 不是认证表生成器的真实读取面 | 保留并记录（D27）：去掉要再动已进入终验的 app 文件，而它只让表多再生一次 |
| P3-3 | D28「见同文件」指代易误读 | 采纳：改为明确路径 |

## reviewer 核实为真的主张

- chaos 夹具是正确修复而非掩盖产品缺陷：`unregister_active_pi_turn` 按 turn_id 与
  对象身份双重校验、G22-P1 注释明示交接门语义；夹具在测试体失败时仍还原；还原成
  快照不可能复活本该注销的条目。
- RSS 量具替换不构成弱化：旧量具在分片里量的是同 worker 历史；新量具测量窗口与旧
  一致；找不到「旧能抓、新抓不到」的现实 2GiB 级场景；阈值未动。
- 认证表输入声明覆盖完整读取面（`HEAVY_SCAN_ROOTS` ×6、`json_size`、注册表及域包、
  内省代码自身）；新目录输入 25 / 67 / 10 / 4 个文件，远低于 400 上限。
- 工作流治理修复行为不变：job 级 permissions 整体替换，`refresh` job 恰好获得
  `contents: write`；仅 `workflow_dispatch` 触发，条件式恒为 false。
- 两条残余确系他波所有；上限 255 → 254 形式上是下调且与撤回误诊的立场自洽；
  `dict[str, Any]` +3 / −3 按 AST 双大小写口径精确成立；边界零触碰。

## reviewer 声明无法核实（只读约束）

逐生成器 `--check` 18/18（运行时声明）、未绑定工具的全量对冲扫描 —— 以本波实测为准。

---

# 第四轮（12-13；范围 = `a28a7a3cf` 的九处「并行波次合并后红」修复）

- Reviewer：只读 subagent；同样禁止运行测试（终验 B 进行中）。
- **结论：ACCEPT。计数：P0 ×0 / P1 ×0 / P2 ×1 / P3 ×4。**

## 逐条清偿

见 DECISIONS D49。要点：

- **P2-1 采纳**：D46 把「漏 import 会让 autogenerate 生成 drop_table（数据丢失）」
  的夸大陈述更正为「显式清单是静态测试强制的防御纵深契约」（`env.py` 另有
  `pkgutil.walk_packages` 兜底循环）。修复本身被确认正确且完整（41 / 41 表模块）。
- P3-1 / P3-3 / P3-4：保留并记录理由（与仓内既有写法一致；备选方案被规则挡死；
  wire 是 JSON，NaN 不可表达）。
- **P3-2 未在本 PR 落地**：tier-2 预算测试补 `assert relevant >= 2` 的加固建议成立，
  但本 PR 不再改动已进入终验的测试文件 —— 记为后续建议。

## reviewer 核实为真的主张

- 年鉴夹具：诊断成立（`submit.py` 导入期绑定、`worker.py` 惰性 import，单跑通过靠
  import 顺序巧合）；不是掩盖产品缺陷（生产两侧用同一个工厂）；与仓内既有打桩先例
  一致；同文件其余测试不依赖旧行为。
- 结构闸：剩余 +10 的归因成立（域枚举从活 registry 派生，#2421 的 `python` 域恰为
  10 字符；P5 钉基线的提交不是 #2421 的祖先）；「用描述精简抵消增长」是正当工程
  而非做账。
- 0119：单头、revision id 唯一；备选的「两波各登记一个 segment」被跨段位同号规则
  结构性挡死。
- 悬空基线删除的前提成立：脚本已被 git 跟踪，`.gitignore` 有白名单行。
- 三例残余没有能在不违反约束的前提下修掉的；边界零触碰（86 个文件对禁触清单零命中）。

## reviewer 声明无法核实（只读约束）

各闸与审计的绝对实测值、各项复验的 passed 计数 —— 以本波实测为准。

---

# 第五轮（12-13；范围 = `db12b2f58` 的测试侧竞态修复 + 未提交的文档增量）

- Reviewer：只读 subagent，独立于实现者；被明确禁止运行任何测试（同一棵树上正跑着
  最终验收命令块）。只读手段：`git diff / log / show / ls-files`、读文件、grep、
  `python3 -I` 解析 junitxml 与 JSON。
- **结论：ACCEPT-AFTER-FIXES。计数：P0 ×1 / P1 ×3 / P2 ×2 / P3 ×4。** 全部已清偿或记录。

## 逐条清偿

见 DECISIONS D52。要点：

- **P0-1 已改正**（复核进行期间已改，reviewer 读到的是旧稿）：PR 正文「`a28a7a3cf`
  之后的提交只含文档」是错误陈述 → 改掉，并加粗声明分片 2–6 的读数取自
  `a28a7a3cf`、没有在 `db12b2f58` 上整体重跑。
- P1-1 采纳：产品文件 `app/services/gis_harness/representation_binding/taxonomy.py`
  补进逐文件修复表。
- P1-2 采纳：文档门与 `refresh --check` 在含全部文档增量的最终内容上实跑并留日志；
  措辞改为「在包含这些改动的最终内容上」。这一条顺带暴露了另一处不实表述——此前
  各轮的「`refresh --check` 18/18」是剔除 `lockfile-freshness` 步之后的结果，完整脚本
  在收尾时为 18 PASS / 1 FAIL（联网步，网络不通），PR 正文已改为如实表述。
- P1-3 采纳：红灯清单头部与 D51 不再声称「由脚本生成、不成立即拒绝生成」，改为列出
  可独立复核的命令，并写明生成脚本是不入库的临时件。
- P2-1 采纳：D50 写明探针三部分与算术（16 个探针用例：4 failed / 12 passed；修后
  17 passed）。提交 `db12b2f58` 的说明不改——改写会换掉终验 D 取数提交的哈希。
- P2-2 采纳：逐文件修复表补「基线期既有测试随动（逐名）」14 个文件与「本波文档」
  一行，派生物一行由通配改为逐名。改后用脚本机械核对：88 个改动文件逐个按完整路径
  在正文中出现。
- P3-1 / P3-2 / P3-4 采纳：§五 注明口径不含 xfail；§二 multi_pod 行改为「产品侧格式
  变更 `6777ad508`；断言改钉在 `8dfa2f8df`，已随 #2417 入 master」并在引语里说明
  三处早期快照已入 master；「15 类红」改为「抓到 16 类、清偿 15 类」并按 §三 行数
  拆分（4 + 1 + 10 + 1）。
- **P3-3 保留**：PR 标题后缀是任务书逐字指定的，不改；正文首段写明「归零尚差 3 例」。

## reviewer 独立复算为真的主张

- 竞态诊断逐环成立（签名覆盖时间戳；重放绑定 `(hook_id, sig_sha256)` 的唯一索引与
  路由实现）；修复只动测试文件、断言删 0 / 增 3；新增契约用例与路由实现逐行对得上；
  全仓没有残留的「逐次重签却期望 409」写法（另一处签名辅助
  `test_p4_webhook_rotation.py` 的断言都基于签名有效性）。
- 终验表逐格与 18 个取数 junitxml 一致；四个 `driver.log` 的启动行对应各自提交；
  合计 113,286；失败并集恰为 3 例；A 轮对照表与 `final2` 一致；§五 202 条 skip 逐条
  一致、18 遍 607 趟次核算成立；基线列与 `baseline/` 的 12 个 XML 一致。
- 沿用论证的三条事实为真，并独立重算六份清单逐字节相同；间接依赖排查（conftest、
  插件、收集期导入、读 `tests/` 树的测试）未发现依赖。
- 88 个文件的计数、6 个新测试文件、30 个既有测试文件、「基线期 21 / 终验期 9」的
  拆分、P1 所有权文件零触碰。
- 13 处 `file:line` 引用全部命中。

## reviewer 声明无法核实（只读约束）

- 探针实测数、最终工作树上的文档门与 `refresh --check` 结果、各闸绝对实测值、
  新增测试的参数化展开数 —— 均以本波实测为准（D50 / D51 / D52）。其中展开数已用
  `pytest --collect-only` 补测：22 / 17 / 21 / 28 / 7 / 10。

# 第六轮（12-14 凌晨；范围 = D55 目录读竞态修复 `331d22e5d` 的 3 个回归测试）

**结论：ACCEPT-AFTER-FIXES**（P2 ×2 / P3 ×1，全部以仅测试提交 `1c0dabae2` 清偿）。
对 `tests/test_session_generated_files.py` 的两个单元回归与
`tests/test_generated_files_journeys.py` 的端到端回归逐例审查后的发现：

- **P2-1（读序用例挡不住并发的等价写法）**：`test_catalog_reads_pending_rows_before_completed_deliveries`
  的桩 `_pending` 原样没有让出点——「先入 gather、仍与已完成读并发」的错误写法也会记录出
  相同的调用序，断言对被审代码模式不敏感。清偿：桩在读的中间 `await asyncio.sleep(0)`
  让出一次事件循环，断言序 `pending:start → pending:end → completed` 从此能区分
  「顺序 await」与「先入 gather 仍并发」。
- **P2-2（去重用例未钉住真实类型）**：`test_catalog_drops_stale_pending_row_of_job_completed_between_reads`
  原来两侧都给字符串（`id="101"` / `job_id="101"`），删掉 `_drop_completed` 里的
  `str(row.id)` 也照样通过——测试对实现里的字符串化不敏感。清偿：按真实类型构造
  （作业行主键 `int` 101/202、视图 `job_id` 字符串 "101"/"202"），钉住两侧的字符串化对齐。
- **P3（端到端用例的夹具遗留与如实性）**：门控 writer 的端到端用例若断言提前失败，
  runner 仍卡在 `_execute_delivery_sync` 里、占着模块级 `_WRITER_SEMAPHORE`，泄漏给
  后续用例；docstring 也不该夸大该桩下未修复代码的失败形态。清偿：`finally` 里
  `release.set()` 放行并对 `_ACTIVE_RUNNERS` 有界等待（timeout=15）；docstring 改为
  如实描述（该桩下未修复代码只剩过期的未完成行）。

**清偿验证**（`1c0dabae2` 干净检出 `/tmp/wt-final-1c0dabae2`，00:41–00:52，日志
`verify-fix-chain2.out` / `final7/`）：三处改动逐条落实（接续会话在源码上复核）；
R ×3 各 73 passed + `ORDER-INDEPENDENCE OK`；复跑组 49 文件 ×2 各 3 failed（三例
残余，失败集逐遍一致）/ 623 passed / 1 skipped；文档门 7 ×2；鉴权 + 边界 59 ×2；
import boundaries OK；ruff 全过；preflight PASS；alloc OK（111）；`refresh --check`
18 PASS / 1 FAIL（仅 lockfile-freshness）；`diff --check` 干净。

**reviewer 声明无法核实（只读约束）**：探针 3/3 复现数（D55 留痕于
`evidence-probe-unfixed.log` / `evidence-probe-fixed.log`）；D55 的「未修复代码上
3 例全部失败」的第一轮作废记录（桩写错）——按本波实测为准。

---

# 第六轮补充（文档层面；范围 = 与上一节同一时段的未提交文档增量）

- 同一轮复核的另一段：审 `afb730091` / `331d22e5d` / `1c0dabae2` 与未提交文档增量
  （`SHARD_RED_LIST.md`、`PR_BODY.md`、`LEDGER.md`、`DECISIONS.md`）。产品修复本身被
  独立核实为无缺陷；问题集中在文档陈述与证据留痕。
- **结论：ACCEPT-AFTER-FIXES。计数：P0 ×4 / P1 ×2 / P2 ×1 / P3 ×10。** 全部已清偿或
  记录（D57）。

## 逐条清偿

要点（全文见 D57）：

- **P0-1**：红灯清单把修复涉及的两个测试文件写成了分片 1 的 webhook 文件 → 改为「分片 1
  与分片 4 的清单内各一个」。
- **P0-2**：R 的构成不实（点名入口实为 6 个文件；另 2 个是 cartography 标记、0 例）→
  如实描述 6 + 1 + 2，守卫逐项断言这三个例外。
- **P0-3**：逐文件表与 diff 成员不一致（`ALGORITHM_CATALOG.md` 已被 #2437 吸收；
  `tests/test_import_boundaries.py` 漏进表）→ 表内改正，计数仍 89。
- **P0-4**：LEDGER 完结行提交数多算 → 8 个非文档提交 + 2 个文档提交。
- **P1-1 / P1-2**：文档门留痕与复核命令 → 定稿内容与提交之后各跑两遍并留日志；D54 / D55
  补上可独立复核的命令。
- **P2-3**：兼容性一节补目录读序的可见变化。
- P3 ×10：措辞与计数（账本差两行、根因 7 条、回滚补第一个文档提交、D55 的「12 遍」
  标签）、中止运行披露（23:27 一次来源无法确认的运行）——逐处改正；另三条（去重判据
  注释、`_MAX_PENDING_DELIVERIES` 边角、既有授权不对称）保留并记录理由：产品修复已进入
  「取数树 → 最终提交」的等价论证，改产品文件会让该论证失效。

## reviewer 独立核实为真的主张

- 根因逐环成立；**找不到反例**（completed 只有两处写入口，都在 `atomic_publish` 之后；
  取消不落 completed；幂等复用不改状态）。
- 去重语义安全（两侧都是十进制整数字符串；主键无跨租户同 id；回执缺失时行保留）。
- 两条查询一字未改；工具 / chat session views 走同一函数；项目列表不受影响。
- 可达集合 6 个文件确实都在 R 里；仓内没有不点名入口的执行路径（注册表遍历类测试只读
  元数据；schemathesis 只对 allowlist 路径；conftest 无引用）。
- 复跑组两遍 3 failed / 623 passed / 1 skipped、失败集恰为三例残余；R ×3 各 73 passed、
  裁决 OK；六份清单三处副本 sha256 相同。
- 「约 100 次里 1 次」站得住（12 遍分片 + 验收组 4 遍 + 单跑 80 遍）。
- lockfile 差异只有 `filelock` / `soupsieve` 两处；本分支对 lock / requirements / pyproject
  零改动；「master 上同样红」是可靠推断。
- 「17 类红、清偿 16 类」与红灯清单 §三 的 17 行一致；P1 所有权文件零触碰。

## reviewer 声明无法核实（只读约束）

- 探针与未修复代码上的失败输出（现已留痕：`evidence-probe-unfixed.log` /
  `evidence-probe-fixed.log` / `evidence-mutation.log`）；定稿内容上的文档门与
  `refresh --check`（定稿后与提交后各实跑两遍，日志见 LEDGER 第 24 轮）。
