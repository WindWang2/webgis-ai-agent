# PLAN — GOAL-20261203-P5-PI-DECISION-STRICT（2026-12-04 定稿，基于实测基线）

> 基线偏移见 BASELINE.md：分支基于 `ca20baee6`；#2344/#2343/#2345 已合入，open 仅 #2347(P1)/#2348(P3)，与本文目标零文件交集。

## WP1 决策辅助生产接线（宿主侧传输）

**方案裁定（审计 B 结论 + 本人复核）**：
- provider 无 `response_format`（`llm_client.py:136-152`）→ 结构化走「prompt 内嵌 JSON + 平衡大括号截取（prescriptive_advisor 范式）+ 严格形状校验」。
- 角色 `ModelRole.SPATIAL`（语义「内嵌 LLM 调用 + 结构化 JSON」，max_tokens=4096）；传输内收紧 `max_tokens≈512`、`timeout_s=10s`（每次请求级，`llm_client.py:493`），外层 `asyncio.wait_for` 硬截止（仓内先例 `pi_rpc_client.py:1492`）。
- egress：走 `call_llm` 池化 client → allowlist hook 全覆盖，零新增出口登记。
- `model_ref`（`PI_DECISION_CLASSIFIER`，形状 `provider/model`）：取最后一段覆盖 `cfg.model`（同一端点上配小分类器）；provider 段仅日志。
- **装配点裁定：`pi_decision_wiring.get_decision_assist()` 单例创建处**（非 main.py lifespan）——它是 wiring 自己的启动装配点，覆盖一切调用路径、无 lifespan 时序竞态；`PI_DECISION_ASSIST` 未设（默认）时 transport=None，与现状逐字节同行为。kill-switch `PI_DECISION_ASSIST_TRANSPORT=none` 在工厂内短路。
- 新文件 `app/services/chat/pi_decision_assist_transport.py`：`HostDecisionTransport`（实现 `pd.DecisionTransport` Protocol）+ `build_host_transport()` 工厂 + 可注入 `call_fn/config_fn`（测试用）。输出不合规（解析失败/形状错/答案键错位）→ `DecisionTransportOutputInvalid(ValueError)`；超时/端点不可达 → `DecisionTransportUnavailable`（→ meta status=unavailable）。
- wiring meta 披露（additive，逐条避开既有精确 dict 断言）：
  - 尝试失败（rejected/unavailable 且 reason ∉ {not_applicable}）→ entry 增 `"decision_assist_unavailable": <reason_code>`（含原因码披露）；
  - accepted 但闸未采纳且 `classify_choice != 确定性任务`（冲突）→ entry 增 `"gate": {"classify_choice", "deterministic_task", "resolved_by": "deterministic_rule"}`（双记两路信号，规则优先）；choice==确定性任务（一致）不加字段。
  - `decision_log.py` 的 `ToolDecisionRecord` 是工具选择专用语义，不强接（避免伪造工具选择记录）；双记落 meta + 既有结构化 `logger.info` 扩展字段。理由记 DECISIONS.md。

**测试**：新建 `tests/unit/chat/test_pi_decision_assist_transport.py`（+`__init__.py`，6 用例）：
1. 门控开 + stub provider → classify 计数 ≥1 且决策取自 classify；
2. 超时（stub 慢调用 + 短超时）→ 回落 + `decision_assist_unavailable` 披露；
3. 门控关（默认 env）→ classify 计数 0、决策与基线相同；
4. 输出不合规（stub 回非 JSON/缺答案）→ 回落 + 披露；
5. 冲突 → 规则优先 + entry 双记（gate 字段）；
6. kill-switch `PI_DECISION_ASSIST_TRANSPORT=none` → 工厂返回 None、classify 计数 0。

**文档**：`PI_RUNTIME_CONTRACT.md` 决策辅助段新增（传输形态/门控/kill-switch/回落语义）。

## WP2 schema strict 注解收尾（Python 侧）

**关键裁定（vendor v1.7.0 源码核实 + 实测）**：
- 上游谓词 `constrained-sampling.ts`：anyOf 含结构化变体（type 含 object/array 或带 properties/items）→ 拒绝；但**单节点 `type` 数组**（如 `{"type": ["string","array"], "items": {...}}`）完全合法（`isObjectSchema` 对 type 数组为 false，跳过对象闸）。
- 因此同构 union（`Union[str, List[X]]`）可用 pydantic `WithJsonSchema` 做**等价投影**（`type` 数组 + items），运行时校验语义逐一实测等价（已验证 bbox=[1,[2]] 等对抗用例）。混合深度 union（`polygon` 的 5 路嵌套数组）**不可**等价投影（items 逐元素独立校验会放宽接受面）→ 归 `typed_non_strict`。
- `query_local_poi`：bbox/subtype 投影后 strict-clean；polygon 保持 typed_non_strict（真实语义）。
- `webgis_component_update`：5 个开放字典参数保持 typed_non_strict（组件样式合并语义必需）。
- **前门 xfail 重构**（本目标独占 `test_pi_native_surface.py`）：摘除 xfail(strict)，改为「全净工具硬闸 + typed_non_strict 白名单精确定位（路径 ⊆ 文档化集合，类 ⊆ {structured_union, additional_properties_not_false}，bare/keyword 恒空）」——比整刀 xfail 更强的门禁，测试不依赖扩展侧开关即通过。
- 长尾披露测试同步：`query_local_poi` 仍在违规清单（polygon）→ 既有断言保持；bare 断言视注解后实测调整。

**分桶与注解**（等 subagent A 数据）：668 工具按定义文件分桶；排除 `model_authoring_tools.py`/`task_data_supply_tools.py`；选 ≥2 族（合计 ≥80 工具）注解：裸节点补类型（沿用 query_local_poi 先例：合法输入面不变，无意义形状校验期响错并披露）、同构 union 用 WithJsonSchema 等价投影、开放字典标 typed_non_strict 写原因。逐桶 fallout 记 DECISIONS.md。

**pi_doctor**：surface 域增 `strict_ratio`（strict 谓词全净工具数/已注册数）+ `constrained_sampling_enabled`（本波恒 false：`registerTool` 未设 constrainedSampling，grep 验证）。

## WP3 文档
- 矩阵仅 C20 段更新（:46 行 + §6 决策能力/schema 卫生小节）。
- ADR-0318：宿主侧决策传输决策 + strict 注解收尾范围 + 后续（扩展侧 constrainedSampling opt-in PR）。
- PR_BODY 按 `docs/dev/pr-body-template.md`，含 CHANGELOG 条目草稿（不改 CHANGELOG.md）。

## 验证命令集（Oracle 对应）
```bash
P=../webgis-ai-agent/.venv/bin/python
$P scripts/pi_doctor.py                                # 六域 PASS + strict_ratio
$P -m pytest tests/unit/chat/test_pi_decision_assist_transport.py -q --no-cov   # 6 用例
$P -m pytest tests/unit/test_pi_decision_wiring.py tests/unit/test_pi_decision.py -q --no-cov  # 既有不破
$P -m pytest tests/unit/test_pi_native_surface.py -q --no-cov          # 前门无 xfail
$P -m pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py -q --no-cov
ruff check app/ tests/ main.py manage.py               # 退出 0
```
