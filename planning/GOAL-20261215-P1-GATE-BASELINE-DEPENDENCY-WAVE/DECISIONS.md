# DECISIONS — GOAL-20261215-P1-GATE-BASELINE-DEPENDENCY-WAVE

## DEC-1 派生文件刷新走本地镜像步骤（不用 derived-artifacts-refresh 工作流）

- 背景：任务书允许二选一。上一波（12-14 P1）实录 dispatch 后排队 >30 分钟（账号级执行器并发 ~1）；本波开工时头部还有 3 条 run 在 pending/queued（#2455 Pipeline/contract、#2453 contract）。
- 决策：按 `refresh_derived_artifacts.py` 自身打印的命令本地镜像执行（含 `gen_release_readiness.py`、`check_generated_staleness.py --update`）。
- 理由：可立即收敛且命令与工作流步骤逐字一致；`RELEASE_READINESS` 为「机器无关快照」，工作流与本地镜像在 lane 证据缺失时产出等价的 NOT-READY 快照。
- 记录：工作流若后续补跑出分支，内容应与本提交等价（同代码树再生成）。

## DEC-2 恢复 pandas<3.0 / python-dateutil<3 上界（推翻 #2449/#2451 的放宽，含 pyproject）

- 背景：Lockfile Freshness 从零重编译选中 pandas 3.1.2 / dateutil 4.0.0，celery 5.7.0（精确钉 dateutil==2.9.0.post0）被回退到 5.6.3；`requirements.txt` 内注释与 `check_dependency_bounds.py` 政策（#1512）均明示这是已知回归面（pandas 3 StringDtype ~60 例；tzfile AttributeError 实测复现）。
- 决策：requirements.txt 与 pyproject.toml 同步恢复 `<3.0` / `<3`，重编译 lock。
- 理由：#2449/#2451 是 dependabot 机械放宽，与仓内成文兼容性结论冲突；两个闸（bounds、freshness）都红是政策意图的信号。依赖大版本前移必须走显式升级评审（c6984df20 先例），不得经 freshness 闸的后门进入安装面。

## DEC-3 gen_frontend_behavior.py 扫描上限 800→1200

- 背景：前端测试文件已达 809 个，字典序靠后的 `frontend/tests/behavioral/` 被整体截断，再生成得 0 行为（等于销毁发布证据）；`--check` 因此对正确入库文件报假漂移。
- 决策：`_MAX_TEST_FILES` 800→1200，保留「不静默截断」告警语义。
- 理由：派生文件对齐（WP5）的前提是生成器能产出正确产物；一行常量修复、方向是恢复信息而非放宽闸。该脚本不在任何并行波占用面。下一次触顶仍是显式告警面。

## DEC-4 结构性能门基线补做显式刷新（review P3-1 更正：实际重写 6 键）

- 背景：#2446 新增 qa 视觉闭环工具带来 schema 增长，属新增能力；其 Pipeline 被取消，门禁协议要求的「显式抬基线并在 PR 说明」从未发生。
- 决策：`STRUCTURAL_UPDATE_BASELINES=1` 刷新（bless 工具按当前实测整体重写所列键）。
- **6 键实况（review 独立核实后的完整披露，更正初版「单键抬/两键降」口径）**：
  - 抬升 2 键，同一来源（#2446 的 +3 个 qa 工具）：`context_chars_multi_domain_turn` 39467→39940（+473 chars）、`schema_count_multi_domain_turn` 52→55（+3 工具，初版漏披露）。
  - 下调 4 键，同一来源（#2446 自身 `finalize_display` 描述收紧 bcdd7ff37）：`context_chars_network_turn` −1029、`context_chars_no_domain_first_turn` −1029、两处对应 count 各 −1。全部为棘轮收紧方向。
- 理由：`tool_catalog.py` 为 P5 占用面，本波不碰工具本体；基线文件不在任何占用面，按门禁自述协议补做漏掉的显式刷新；抬升对象均为已合入 master 的既成内容。

## DEC-5 Debt 棘轮清偿取向：修债不抬闸

- assertless ×8：补**真断言**（`next_cursor` 契约断言、全排除 bbox 空页探针、读序目录成员断言），不是 assert 噪音。
- frontend_explicit_any：摘除 vi.fn().mock.calls 回调的冗余 `: any[]` 注解 11 处（上下文类型不变）；L392 链式取值处改为结构类型 `{ id: string }`（typecheck 抓出隐式 any 后的诚实化）。
- dict_str_any −9：`dict[str, object]` 具名化 ×9（仓库既有 2889 处惯例），全部是「代码已 isinstance 收窄、注解仍写 Any」的诚实化，无行为变化。
- god_modules：颜色 primitive 簇（9 函数 154 行）拆至 `semantic_checks_color.py`，仿 ISSUE-044 `semantic_checks_representation` 先例 + re-export 保持调用方不变；唯一无剩余调用的 `_normalize_paint_spec` re-export 行加 `# noqa: F401` 注明兼容用途。
- Mypy / Debt 棘轮基线零上调（边界：只能下调）。

## DEC-6 429 结构化头只回显桶面别（cpu|data|general），不回显完整桶

- 背景：完整桶名含 client_ip（可能来自可信代理转发头），回显进响应头是把不可信输入反射进 HTTP 头。
- 决策：`X-RateLimit-Bucket: general` 等面别；完整桶（含 IP）只进服务端结构化日志 extra。
- 理由：SEC-F4/#1675 转发头不可信面的一贯纪律；诊断归因只需面别即可对应日志。
