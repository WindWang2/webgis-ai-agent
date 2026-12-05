# MAP_COMPARISON_CONTRACT — 情境化多地图对比合同 v1

对应 ADR：`docs/adr/0321-situated-map-comparison.md`。本契约描述 WebGIS 工作台、
Agent 工具与既有 MapSpec / scenario / view-history / frame-product 权威之间的边界。

## 1. 身份与来源

### PaneBinding v1

```json
{
  "schema_version": "map_comparison.pane_binding.v1",
  "view_id": "pv-1a2b3c4d",
  "role": "baseline",
  "source": { "kind": "candidate", "candidate_id": "scn-..." },
  "time": { "mode": "independent", "frame_id": "f-2025" }
}
```

- `view_id` 是稳定身份；左右交换只改变布局，不改变身份。
- `role`：`baseline | comparee`。
- `source.kind`：`current | candidate | history_anchor | checkpoint`。
- `time.mode`：`linked | independent`；独立时相帧必须存在于该来源的帧序列。
- 当前来源的独立时相窗格也使用独立 Map 宿主；主图不会被覆写成副图时相。
- 合同闭合：不接受 MapSpec、geometry、URL、分支会话 id 或未知字段。
- 图层族过滤仍在 `ComparisonState.primaryLayerId/secondaryLayerId`；`null` 表示该来源全部图层。

### 来源授权

| 来源 | 权威 | 审阅用途 | 正式导出 |
|---|---|---|---|
| `current` | 父会话 committed MapSpec | 是 | 经既有导出/出版链 |
| `candidate` | scenario 注册表 + 隔离分支 MapSpec | 是，只读 | **否**（未采纳） |
| `history_anchor` | `ViewAnchor` + 可读 checkpoint | 是 | **否**（历史审阅） |
| `checkpoint` | 有界 undo-point 指向的真实 bytes | 是 | **否**（历史审阅） |

候选分支会话 id 不接受客户端传入；服务端按注册表 `branch_id` 派生并核对。
候选 ref 仅允许被候选当前分支 spec 引用者；分支自有 ref 优先于父会话同名 ref。

## 2. 场景与 CAS

- 活动场景：`PUT /api/v1/chat/sessions/{sid}/map-comparison/scene`。
- 关闭：`DELETE` 同路径，幂等。
- 命名现场：`POST/GET .../map-comparison/scenes`。
- 恢复：`POST .../map-comparison/scenes/{scene_ref_id}/restore`。
- 所有端点 `Depends(require_owned_session)`。
- 写请求必须带 `base_version`；不符返回 409 `comparison_scene_changed` + 当前场景。
- 记录只含 refs/小型观测：≤2 panes、≤8 命名现场、≤16KB/条。
- 选择归属只存 `view_id + selection_revision`；渲染观测存 `applied_fingerprint/applied_frame`。
- 本地变更保留最近服务端版本供 CAS；同步按内容签名去重，在途旧响应不得覆盖新变更。

## 3. 同步维度

`pan / zoom / bearing / pitch / time` 各自独立。旧 `syncPan/syncZoom` 字段保持兼容；
新增字段缺席时 bearing/pitch 随 pan、time 默认联动。

- 中心相同不等于地理覆盖相同；跨面板宽高/DPR/投影差异必须披露。
- `fitCommonExtent` 只对两侧真实 bbox 求交；不相交不伪造共同范围。
- move 同步写期间的事件视为回声；重挂/关闭/会话切换解绑。
- 时间不可用（帧不存在、来源无 temporal）→ `frame_unavailable`，不用最近帧冒充。

## 4. 选择与观察

- 选择真相仍是 `selection-store`：≤50 ids、predicate、handle、matched_count。
- pane 归属记录 `view_id / layer_id / selection_revision / ref@revision / id_field`。
- 跨窗格联动要求同一真实 `ref + content_revision + layer + id_field`。
- revision 或 id 字段未知时不跨窗格联动；同窗格选择仍可显示。
- 异源同字符串 id、同名图层、地理接近都不构成实体同一性；显示“未验证对应关系”。
- hover 只改变临时光标，不写 ledger、不形成分析 scope。

## 5. 科学可比性

封闭状态：`comparable | visual_only | not_comparable | unknown`。

证据：空间范围、数据 ref/revision、时间窗、CRS/分辨率、分级摘要、单位、分母、
有效覆盖、候选 staleness、来源验证状态。

- 缺失/未知 → 至多 `visual_only/unknown`，不造数值。
- 不同单位/分母/CRS → `not_comparable`。
- 不同时间/分级/图层族 → `visual_only`（不可做定量结论）。
- 指标差值方向固定 `right - left`；缺侧/无效值 → `null`，绝不填 0。
- 不静默重投影、重采样、改分母或归一化；不可比不排名。

## 6. Agent 工具与命令

| 工具 | 语义 |
|---|---|
| `webgis_comparison_inspect` | 只读场景、命名现场、left/right/baseline/之前的对比指代 |
| `webgis_comparison_open` | CAS 创建/替换活动场景，返回 `set_comparison` |
| `webgis_comparison_configure` | bind/swap/sync/time/active_pane，必须带版本 |
| `webgis_comparison_close` | 幂等关闭，不删数据/候选 |

`set_comparison` 是既有 map-command 通道的新增命令；成功只表示状态已提交，
真实加载由 ComparisonView reconcile 观测确认。GISSituation 增加
`analysis.comparison` 加性事实（默认 unknown）。前端在 reconcile 落定与
`moveend` 后上报有界 render/viewport 观测；观测是客户端报告，不冒充服务端渲染证明。

## 7. 导出与发布

- swipe：按位置裁剪副图，保持旧几何。
- side-by-side：主图原始半宽画布重绘左半幅 + 副图重绘右半幅。
- 导出附两 pane 标题、来源、时相、revision/fingerprint。
- 任一 pane 为 candidate/checkpoint/history_anchor → 不合成该对比，发
  `comparison_review_only_not_exported`。
- SVG 不含副图时发 `comparison_second_view_not_exported`。
- 正式产品仍走既有 frame product / PublicationIR / artifact delivery；本线不重做排版。

## 8. 故障与恢复

- 旧请求由会话 epoch + AbortController + 缓存键身份守卫丢弃。
- 关闭只释放 runtime/listener/canvas 引用，不删除数据或候选。
- 命名现场恢复逐项重验来源、帧、族、MapSpec revision、数据 pin；失效拒绝并披露。
- 历史锚点保存时数据 pin 漂移/缺失 → `data_version_unavailable`，不显示历史画面。
- 历史 bytes 不可读时保留配置恢复能力，但明确 `checkpoint_unavailable`。
- 外部窗格单次最多解析 8 个 ref；候选 spec 最多 64 个 source。超限 typed 拒绝，
  不静默留下未解析源或把截断证据当作完整证据。
