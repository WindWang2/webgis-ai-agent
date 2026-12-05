# REVIEW — GOAL-20261205-P2（独立对抗 review）

- Reviewer：独立只读对抗 subagent（general-purpose，非实现者；实际执行只读验证：vitest 42 passed / tsc exit 0 / eslint exit 0 / pytest 31+4+11+2 passed / grep 0 / YAML OK / gh merged 全量比对）
- 审查对象：本 worktree 全部工作树 diff（20 修改 + 2 新增源文件 + planning 文档 + 台账追加）
- 审查维度：正确性（逐 hunk）/ 回归风险（useDialogFocus 28 消费方、applySpecTerrain3D 对 HUD-toggle 与云部署影响、camera-bridge 消费方、settle 补帧事件泄漏、两态断言语义）/ 契约纪律（断言弱化、诊断柄只读与生产零暴露、j9 态 B 放行后 IR 链有效性、workflow YAML、台账 40 行 PR 号全量比对）/ 越界检查

## 结论

**ACCEPT** —— 无 P0 / 无 P1；P2 ×1（设计确认建议，不阻塞）；P3 ×5（防御性打磨）。

## Findings 与清偿记录

| 级别 | 位置 | 内容 | 处置 |
|---|---|---|---|
| P2 | terrain-governance.ts:44-53 | spec scene 未声明 terrain 时禁用兜底 DEM 在**所有部署形态**生效（cloud 用户 Agent 3D 会话不再免费获得兜底山影）；reviewer 独立核实 terrainRttPosMatrix32f 劫持机制真实存在（maplibre 6.18 dist 实证），技术裁决正确；建议登记永久性 follow-up | **已登记**：PR body「风险与回滚·残余风险」+ 此处。后续方向：上游修复 terrain RTT 劫持，或 Agent 侧按需自动声明 scene.terrain 后恢复 cloud 兜底 |
| P3 | asset-manager.ts:158-172 | 诊断柄单槽全局覆盖 + 闭包强引用（仅 dev/test；生产零暴露已核实——NODE_ENV 静态消除） | 未处理（dev-only 诊断面，多 map 页面指向最后创建者属可接受）；dispose 清理记后续打磨 |
| P3 | asset-manager.ts:317-324 | settle 补帧在生产路径生效（每次相机收敛多一帧，幂等无风暴） | 未处理；「lastCamera 一致则跳过」优化记后续 |
| P3 | j9 journey:282 | 态 B 判据靠 JSON 键序正则，保守方向（不会掩盖回归） | **已修**：改 JSON.parse 结构化判据（hit 对象必须带非空 assetId）；修后 j9 smoke **×2 复验 19 passed / 2 skipped** |
| P3 | map-panel.tsx:79 vs asset-manager.ts:167 | 两取证柄门控口径不一（development vs !production） | 未处理；下次触碰统一 |
| P3 | map-panel.tsx:1085 | sceneActive 谓词第三份内联拷贝（938/711/1087） | 未处理（既有模式延续）；helper 抽取记后续 |
| P3 | .goal-loop-ledger.md 补账节措辞 | 「与各目录 BASELINE/PR_BODY 交叉核对」——GOAL-20261128-02 实际两文件皆无，仅 gh merged 支撑（branch #2354 = zcode/goal-spatial-support-scale-20261128 已核实） | **已修**：措辞精确化（逐目录 branch↔PR 权威比对 + 无可交叉目录以 merged 记录为准） |

## Reviewer 重点核查通过项（证据摘要）

- 越界：diff 逐项比对禁区（app/api/migrations/CHANGELOG/atlas/messages.ts/registry/playwright.config/package.json/lockfile/eslint.config）零触碰。
- WP1：守卫语义正确；28 个消费方 + 17 个 initialFocusSelector 用点无一依赖「定时器覆盖容器内焦点」；参数化断言与逐键过滤语义吻合。
- WP5：settle attach/detach 与 moveHandler 生命周期对称；MapLibre d.ts 契约（easeTo/triggerRepaint）无误；camera 决策面与旧代码在部分声明时逐字段等价；HUD toggle 路径字节等价；态 B 不会掩盖应用层拾取回归（IR poll 硬 backstop）。
- 契约：全 diff 零删除断言；诊断柄只读面核实；retries 保持 0。
- 台账：40 行完结 PR 号经 gh merged **全量**逐一比对通过（含 5 个抽样 branch↔目录交叉）。
- workflow：24 jobs YAML OK；改动的 4 个 job 正是执行四个环境型套件的全部 lane，test-perf/real-services/runtime-validator 确无需这些二进制（未漏装、未错装）。
- WP3：svg_marginalia 12 处 import 实证；注册表 24/113 与 docs 逐字一致；G27 语料共享消费证实，排除集仅加一个文件名。
- role/SSRF：scopes.py editor ⊇ gis:write、matrix 生成器 174 行证实；allow_private schema 默认 False 未动，security 测试零改动。
