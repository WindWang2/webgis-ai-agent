# Findings — 权威代码勘察（origin/master c8d27ebb2）

## 排重结论（Phase 0）

- Open PR 仅 #2295（GOAL-20261128-03 制图验收：cartography_acceptance 族
  文件，与本线零交集）。
- 近 60 merged PR：#2275（scenario harness：情境化交互/多方案/采纳）已
  处理「方案候选/采纳」；本线不复制其 alternatives/adopt。#2287/#2294 等
  制图/发布与本线无关。
- 远端分支无 `*contextual-view-history*`；本线分支/worktree 已新建。
- 工具版本：Python 3.14.10 / Node 24.21.0 / pnpm 10.34.9 / ripgrep 15.2.0。

## 已存在（复用，不重建）

| 能力 | 权威位置 | 证据 |
|---|---|---|
| IR 词表/摄入/ledger 环 ≤128 条 96KB | `app/services/gis_harness/interaction_ir/contracts.py:101-246`（viewport_settled replace_pending；`MAX_PAYLOAD_BYTES=512`；`MAX_LEDGER_EVENTS=128`） | contracts.py |
| viewport_settled 前端发射（100ms debounce、originalEvent 判别） | `frontend/components/map/map-panel.tsx:1790-1806`（FE-3：程序性相机不发射） | map-panel.tsx |
| 交互投影（viewport 只留最新） | `app/services/gis_harness/interaction_ir/projection.py:104-105` | projection.py |
| 选择史代/句柄（previous/<epoch_seq>，≤6 代） | `app/services/gis_situation/selection_history.py:155-198` | selection_history.py |
| claimed/validated scope 两段验证（五链，封闭 reason 词表） | `app/services/gis_situation/analysis_scope.py:305-516` | analysis_scope.py |
| 选择 scope 工具（selection_ref → 验证） | `app/tools/interaction_scope_tools.py:56-205` | interaction_scope_tools.py |
| 服务端不透明选择集句柄（bbox 跨反子午线拆箱、TTL/LRU、410 stale） | `app/services/selection_handles.py:56-120` | selection_handles.py |
| situation 只读视图端点（聚合 snapshot/选择史/scope） | `app/api/routes/situation_views.py:47-102` | situation_views.py |
| turn context 投影（compile→diff→有界文本，fail-open） | `app/services/gis_situation/turn_context.py:82-153` | turn_context.py |
| 地图操作事务（set_viewport effect → CAS；preview 零突变） | `app/tools/map_operations_tools.py`、`app/services/gis_harness/map_operations/`、`app/services/mapspec/mutation_handlers.py:726`（SetViewBody） | |
| mapspec checkpoint snapshot/rollback（内容冻结面） | `app/services/mapspec/checkpoint.py:256,396` | |
| scenario registry 模式（map_state 独立键 + 锁写 + 容量 + extra=forbid） | `app/services/scenario_harness/store.py:100-199` | store.py |
| MapSpec view 字段（center/zoom/bearing/pitch，framed 语义） | `app/services/mapspec/mutation_handlers.py:87-94` | |
| GISSituation 11 分区（geographic.viewport/framed_view/scope_name） | `app/services/gis_situation/contract.py:87-97` | contract.py |

## 缺失（= 本线真实缺口）

1. 视口史代：§2.3 明文「viewport_settled 只留最新；留待后续」→ 无 view
   epoch、无 opaque handle、无 provenance 三分、无命名锚点。
2. 历史视图指代解析（“上一张图/刚才那张”）：无 typed resolver；不可把
   view 指代塞 selection_ref（语义不同层）。
3. restore_view/restore_content 语义：无（checkpoint 仅 agent_undo 族用）。
4. 前端历史 UI：无（待前端勘察确认——Explore agent 进行中）。
5. situation/turn context 无 view history 事实面。

## 关键既有约束

- IR 摄入只放行 actor=user（`ingest.py:132`）——provenance 扩展必须在
  viewport_settled 载荷词表内做 additive 键（origin），不改 actor 通道。
- viewport_settled 载荷预算 512B（通用），新键 origin ≤8 字符安全。
- 旧事件无 origin 键 → 缺席=user（旧客户端只发 originalEvent 路径）。
- `_bbox4`（analysis_scope.py:121）bbox 校验；selection_handles 已有
  跨反子午线拆箱（`_normalise_bbox`）——历史 extent 复用同语义。
- manifest 双闸：contracts.py ↔ `frontend/lib/interaction/contract-manifest.ts`
  ↔ `tests/unit/gis_harness/interaction_ir/contract_manifest.json`，改词表
  三处同步。
- 回放金标纪律：新交互语义先加语料（`tests/unit/gis_harness/interaction_ir/
  replay_corpus/`）再动实现（ADR-0227）。
- 情境契约红线：确定性（无 wall-clock/随机/LLM）、显式 unknown、有界披露
  、绝不静默缩小。
