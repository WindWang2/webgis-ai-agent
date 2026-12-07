# DECISIONS — GOAL-20261207-P5（ADR-0335）

D1 **vendor 通道回落决策延迟到 message_end**（审计 B 事实）：`after_provider_response`
只有 `{status, headers}`（sdk.ts 只转发两字段），但 400 body 经
`formatProviderError` 拼进 `AssistantMessage.errorMessage`、`message_end`
扩展事件可达 → 分类 + 按工具归因在扩展侧可行，零 vendor 改动、零新协议面。
原「整剥是唯一单次可靠语义」的论证在其前提（无 body）内成立；前提被新事
实推翻后按工具粒度成为可行且更优（误伤面从「全部活跃 strict 工具、进程级
保持」缩到「被点名工具、可重启恢复」）。

D2 **收敛规则**：已剥除工具再被拒 → 整剥剩余活跃 strict 集（review P2-6：一般上界 = ≤ 活跃 strict 工具数 turn、单调无环；升级捷径生产近不可达——已剥除工具不再上送 strict——纯防御）。
理由：per-tool 在多 strict 工具请求上可能逐 turn 点名（direct 通道 P1-1
级联裁定同款）；升级保持「绝不重挂 strict、绝不二次回落」。提取不到工具
名（无名字的 index 形态）→ 整剥回退闸（向后兼容旧行为）。被拒工具不在
strict 上送集 → 不剥除，typed 观测 `non_strict_tool_rejected`（direct 通道
`flags.get(offending) is not True → raise` 同款裁定）。

D3 **任务书示例「补充 items: {}」不可行，改走单元素 type 数组**：vendor
谓词对 `{}`（无 type/anyOf/enum）抛 "schemas without a type are
unsupported"（constrained-sampling.ts 源码核实）→ `items:{}` 会让工具掉
出 strict_clean，与目标相反。等价投影走 `{"type":["object"]}`：JSON Schema
2020-12 §6.1.1 单元素数组与单值 type 语义全等（**不删不widening 任何约
束**——校验语义逐项相同）、vendor 对象闸是 `=== "object"` 字面量全等不命
中 → 透传；本仓 37 个 eligible 工具已带含 "object" 的 type 数组（同风险
类先例 + ADR-0328 回落兜底）。任务书两示例路径（收窄为具体类型）经审计
不可行：127 个的数组元素运行时真被约束为 object 且键开放（GeoJSONArg 93
个 + DictList 系 34 个）——删 items 或给封闭 properties 都是删真约束（C20
红线）。剩余 52 个根位 DictArg 可后续波次以同款投影清零（本波范围外）。

D4 **扩展所有权扩展声明**：任务书所有权行列了 `strict-tool-manifest.json`
但 WP1 的 400 闸住在 `app/extensions/webgis-tools/index.mjs`（不改无法实
现）；边界清单未禁该文件，diff 守卫亦不含它 → 本波持有 index.mjs 改动
（回落闸 + 上报行）。同理 `execution_engine.py`（WP4 legacy 主循环入账执
行点）与 `pi_rpc_client.py`（已列）。P2 的 `agent_pi_bridge.py` 零触碰。

D5 **流式主循环轮不带 model 估价**：done 帧无 wire model/id；二次
`resolve_routed_config` 被否（避免第二路由决策漂移）→ 流式轮 token 分项
入账、目录价如实 unknown（非流式轮带 `response.model` 可估价）。

D6 **migrations 禁改 → 窗口归一方案**：`created_at` 列为 naive DateTime
（默认写 utcnow → PG 落库即 UTC 墙钟）。aware cutoff 直绑 naive 列时
psycopg2 按会话时区折算 → TZ≠UTC 部署窗口漂移。修法 = cutoff 归一
naive-UTC（`_window_cutoff_utc`），与列存储语义确定性对齐；升列类型为
timestamptz 需迁移（禁）。

D7 **stderr 上限同键两侧**：`PI_STRICT_FALLBACK_LINE_CAP` 扩展截断与宿主
正则同键同界（默认 600；128–200000 有界，非法回落默认）——运维调一处即
两侧生效，P2-8 的「12 名单 × 600 字符」耦合解除。

D8 **tree_restore_unsupported 是事实披露**：RPC 协议有 fork/get_tree 命
令面但 worker `--no-session` spawn（`VENDOR_RPC_BASE_FLAGS` 单一事实源）
→ vendor 无可恢复会话态。探针函数判定（不写死 false）——spawn 旗标变更
自动翻转；不新增伪造路由（宿主无 fork/tree 恢复入口，伪造路由 = 伪造恢
复）。target 不继承 source alias（`refresh_after_settle` sequence=1 重建，
recovery_ledger「恢复不重获完整预算」同款先例）。

D9 **WP5 真实缺口 = fixture 实证**：解析链路（mapper 两路提取 + 台账
provider 桶 + cost_source 合流）12-06 波已建（任务书「解析器与 fixture
尚无」记快已过时，实测基线即有）；本波补 fixture 闸 F4——真实 rpc-entry
+ 探针扩展 appendUsage（携带/未携带），钉死 vendor 序列化按引用保留标志
（session-manager.ts:1292）的 wire 端到端。

D10 **master 既有红测试清偿**：`test_pi_native_surface.py::
test_strict_hygiene_longtail_disclosure` 在基线 `4a73b6787` 即红（「活体
面仍有 #12049 裸节点」的自证前提被前波合法清零推翻）。守卫意图（扫描器
活性）改为合成裸 schema 直接钉（`strict_reject_nodes({"properties":
{"x": {}}})["bare"]`），不再依赖表面内容恰好含某类违规。

D11 **generated-artifacts.json 外科手术**：`check_generated_staleness.py
--update` 顺带刷新了 13 个非本波条目的指纹（master 既有漂移 = P1「派生
文件清零」占用面）→ 只保留本波 manifest 条目变更，其余恢复 HEAD（避免
越 P1 占用面）。
