/**
 * Journey registry (ADR-0146 journey registration pattern).
 *
 * The canonical index of user journeys this suite protects. Parallel lines
 * (D–J) extend the suite by:
 *   1. adding `frontend/e2e/journeys/<id>-<name>.journey.ts` (dual-mode where a
 *      backend can represent the surface, mock-only otherwise),
 *   2. registering it here (id, file, smoke flag, modes, owner line),
 *   3. if the journey should join the PR smoke gate, tagging it `@smoke`.
 *
 * CI consumes the smoke subset via `--grep @smoke`; `tools/changed-lanes.mjs`
 * narrows it further by diff. Keeping the table here (not in CI YAML) means
 * the gate surface is code-reviewed together with the journeys.
 */
export interface JourneyEntry {
  id: string;
  file: string;
  title: string;
  /** Joins the PR smoke gate (mock mode, ≤8 min budget shared with CI lane). */
  smoke: boolean;
  modes: Array<'mock' | 'real'>;
  /** Owning parallel line (this line = quality-e2e-v9). */
  owner: string;
}

export const JOURNEYS: JourneyEntry[] = [
  {
    id: 'j1',
    file: 'journeys/j1-upload-analyze-export.journey.ts',
    title: '上传→分析→出图→导出',
    smoke: true,
    modes: ['mock', 'real'],
    owner: 'quality-e2e-v9',
  },
  {
    id: 'j2',
    file: 'journeys/j2-task-cancel-retry.journey.ts',
    title: '任务取消/重试（真取消语义）',
    smoke: false,
    modes: ['mock', 'real'],
    owner: 'quality-e2e-v9',
  },
  {
    id: 'j3',
    file: 'journeys/j3-template-apply.journey.ts',
    title: '模板库浏览→应用→画布变化',
    smoke: false,
    modes: ['mock', 'real'],
    owner: 'quality-e2e-v9',
  },
  {
    id: 'j4',
    file: 'journeys/j4-storymap-share.journey.ts',
    title: 'StoryMap 播放→分享链接→回放',
    smoke: true,
    modes: ['mock', 'real'],
    owner: 'quality-e2e-v9',
  },
  {
    id: 'j5',
    file: 'journeys/j5-theme-persistence.journey.ts',
    title: '暗色主题+accent 切换→刷新不闪白',
    smoke: true,
    modes: ['mock', 'real'],
    owner: 'quality-e2e-v9',
  },
  {
    id: 'j6',
    file: 'journeys/j6-fabric-source-query.journey.ts',
    title: '数据源准入→probe→查询→上图',
    smoke: false,
    modes: ['mock', 'real'],
    owner: 'quality-e2e-v9',
  },
  {
    id: 'j7',
    file: 'journeys/j7-chat-stream-resume.journey.ts',
    title: 'Chat/SSE 断线重连续读 + 流式发送保护',
    smoke: false,
    modes: ['mock', 'real'],
    owner: 'quality-e2e-v9',
  },
  {
    id: 'j8',
    file: 'journeys/j8-mobile-workflow.journey.ts',
    title: '移动档（≤768px）chat→分析→出图',
    // mock-only：mobile 档布局契约由 mock 档完整覆盖（fixtures 即传输层），
    // real 档无额外断言面 —— modes 是档面声明，不是覆盖率自评。
    smoke: true,
    modes: ['mock'],
    owner: 'quality-e2e-v9',
  },
  {
    id: 'j9',
    file: 'journeys/j9-scene3d-assets.journey.ts',
    title: '三维场景资产（MapSpec v1.7 → custom layer → 拾取 IR）',
    smoke: true,
    modes: ['mock'],
    owner: 'quality-e2e-v9',
  },
  {
    id: 'j10',
    file: 'journeys/j10-situation-restore.journey.ts',
    title: '情境状态面：服务端投影恢复（刷新/重连）',
    smoke: true,
    modes: ['mock'],
    owner: 'situated-agent-workbench-vnext',
  },
  {
    id: 'j11',
    file: 'journeys/j11-situation-six-states.journey.ts',
    title: '情境状态面六态（范围/选中/结果/执行/验证/可重试）',
    smoke: true,
    modes: ['mock'],
    owner: 'situated-agent-workbench-vnext',
  },
  {
    id: 'j12',
    file: 'journeys/j12-situation-degradation.journey.ts',
    title: '情境面诚实降级（不可用/中性不编造）',
    smoke: false,
    modes: ['mock'],
    owner: 'situated-agent-workbench-vnext',
  },
  {
    id: 'j13',
    file: 'journeys/j13-brief-delivery.journey.ts',
    title: '证据化地图简报：草稿→编辑/证据→预检→冻结→私有交付→分享',
    smoke: true,
    modes: ['mock', 'real'],
    owner: 'goal-g11-evidence-map-briefs',
  },
  {
    id: 'j14',
    file: 'journeys/j14-project-data-refresh.journey.ts',
    title: '项目数据刷新：检查→预览→候选→采纳/回退（真实认证）',
    smoke: false,
    modes: ['real'],
    owner: 'g10-project-data-refresh',
  },
  {
    id: 'j15',
    file: 'journeys/j15-pi-mapspec-stub.journey.ts',
    title: 'Pi stub 对话提交 MapSpec：revision 递增→图层与图例可见',
    smoke: false,
    modes: ['mock', 'real'],
    owner: 'pi-only-engine',
  },
  {
    id: 'j16',
    file: 'journeys/j16-frame-product.journey.ts',
    title: '多画幅产品：恢复→标题 CAS 修改→激活画幅',
    smoke: false,
    modes: ['mock'],
    owner: 'g15-multiframe-cartography',
  },
  {
    id: 'j17',
    file: 'journeys/j17-goal-satisfaction.journey.ts',
    title: '任务完成语义卡：task_complete.goal_satisfaction 逐需求渲染',
    smoke: false,
    modes: ['mock'],
    owner: 'g28-evidence-task-acceptance',
  },
  {
    id: 'j18',
    file: 'journeys/j18-frame-interactive.journey.ts',
    title: '多画幅交互运行时：真实地图网格→激活CAS→键盘→预算→刷新恢复',
    smoke: false,
    modes: ['mock', 'real'],
    owner: 'g25-interactive-frame-runtime',
  },
  {
    id: 'j19',
    file: 'journeys/j19-acceptance.journey.ts',
    title: '成图验收：真实后端投影驱动 AcceptancePanel（分层四态/owner-only）',
    smoke: false,
    modes: ['real'],
    owner: 'goal-cartographic-acceptance-20261128',
  },
  {
    id: 'j20',
    file: 'journeys/j20-network-temporal.journey.ts',
    title: '时变交通网络面板：analysis tab 渲染/时间口径控制/未选层禁用（GOAL-20261129-03）',
    smoke: false,
    modes: ['mock', 'real'],
    owner: 'goal-temporal-network-accessibility-20261129',
  },
  {
    id: 'j21',
    file: 'journeys/j21-remediation.journey.ts',
    title: '修复事务：验收候选两步批准真实应用（plan→preview→confirm→recheck）',
    smoke: false,
    modes: ['real'],
    owner: 'goal-carto-actionable-acceptance-20261129',
  },
  {
    id: 'j22',
    file: 'journeys/j22-restore-continuity.journey.ts',
    title: '恢复连续性：刷新恢复保留约束→只改第二幅标题（隐藏层/手动标注不动）',
    smoke: false,
    modes: ['mock'],
    owner: 'g22-pi-state-continuity',
  },
  {
    id: 'j23',
    file: 'journeys/j23-g37-session-model.journey.ts',
    title: '会话模型运行配置：目录选择→实际生效→用量入账→预算拒绝',
    smoke: false,
    modes: ['real'],
    owner: 'g37-session-model-runtime',
  },
  {
    id: 'j25',
    file: 'journeys/j25-g45-coordinate-operations.journey.ts',
    title: '坐标操作与重投影：上传声明CRS→候选/锁定/预览→执行→刷新恢复→GPKG下载',
    smoke: false,
    modes: ['real'],
    owner: 'g45-coordinate-operations',
  },
  {
    id: 'j26',
    file: 'journeys/j26-design-series.journey.ts',
    title: '制图规范与系列工作台：面板打开→规范列表→选规范→系列成员→一致性→传播preview',
    smoke: false,
    modes: ['mock'],
    owner: 'carto-design-series',
  },
  {
    id: 'j24',
    file: 'journeys/j24-g44-field-contracts.journey.ts',
    title: '业务字段合同：作者激活→面板绑定→结构化表单→刷新持久',
    smoke: false,
    modes: ['real'],
    owner: 'g44-field-contracts',
  },
  {
    id: 'j42',
    file: 'journeys/j42-goal-repair-panel.journey.ts',
    title: '有界目标补全：预览→确认损失→启动→回执→终验对照',
    smoke: false,
    modes: ['mock'],
    owner: 'g42-goal-repair',
  },
  {
    id: 'g48',
    file: 'journeys/g48-georeferencing.journey.ts',
    title: '控制点影像配准：上传→求解→预览→COG→绑定/下载→刷新恢复',
    smoke: false,
    modes: ['real'],
    owner: 'g48-georeferencing',
  },
  {
    id: 'j50',
    file: 'journeys/j50-shared-topology-edit.journey.ts',
    title: '共享拓扑约束编辑：提案卡 impact→approve→applied / reject 负例',
    smoke: false,
    modes: ['mock'],
    owner: 'goal-gis-topology-authoring',
  },
  {
    id: 'j51',
    file: 'journeys/j51-batch-run.journey.ts',
    title: '批量生产工作台：分析模式 → rail batch → 模型/项目/清单 → plan 预览（counts/需求态/警告）→ 提交确认门',
    smoke: false,
    modes: ['mock'],
    owner: 'goal-20261130-05-batch-gis-production',
  },
  {
    id: 'j56',
    file: 'journeys/j56-pi-capability-epoch.journey.ts',
    title: 'Pi 能力代际运维卡：真实 /metrics/digest → 集群健康代际卡（real 档）',
    smoke: false,
    modes: ['real'],
    owner: 'goal-20261130-01-pi-native-composition',
  },
  {
    id: 'j30',
    file: 'journeys/j30-task-supply.journey.ts',
    title: '任务供给：覆盖评估 → 供给计划 → 执行 → 分析回流（mock 浏览器旅程）',
    smoke: false,
    modes: ['mock'],
    owner: 'goal-20261201-07-autonomous-geodata-supply',
  },
  {
    id: 'j61',
    file: 'journeys/j61-map-comparison.journey.ts',
    title: '地图对比 UI 压力：32 次开合 + swap/同步锁/滑动/并排/相机/暗色 390px（mock 档）',
    smoke: false,
    modes: ['mock'],
    owner: 'goal-20261201-06-contextual-map-comparison',
  },
  {
    id: 'j27',
    file: 'journeys/j27-view-history.journey.ts',
    title: '视图历史：拖拽上行 origin=user → 面板投影 → restore 命令链 → origin=restore 上报 → 锚点',
    smoke: true,
    modes: ['mock'],
    owner: 'goal-contextual-view-history',
  },
  {
    id: 'j28',
    file: 'journeys/j28-query-views.journey.ts',
    title: '空间查询视图：选源 → 条件 → 预览证据 → 保存 → diff → 物化上图',
    smoke: true,
    modes: ['mock'],
    owner: 'goal-spatial-query-views',
  },
  {
    id: 'j31',
    file: 'journeys/j31-cube-live-window.journey.ts',
    title: 'cube 活窗口：describe→视口开窗→帧画布→跨时相比较（mock 档；real 档见 Pi 旅程）',
    smoke: false,
    modes: ['mock'],
    owner: 'goal-raster-cube-live-window',
  },
  {
    id: 'j52',
    file: 'journeys/j52-generated-files.journey.ts',
    title: '生成文件目录：生命周期可见性 / 票据原生下载 / 批量收取',
    smoke: true,
    modes: ['mock'],
    owner: 'goal-20261130-02-generated-files',
  },
  {
    id: 'j54',
    file: 'journeys/j54-print-layout-direct.journey.ts',
    title: '纸面直接交互：拖动/键盘 nudge 最小 op CAS、Esc 取消、草稿预览、导出、暗色（mock 档；real 档见集成旅程）',
    smoke: true,
    modes: ['mock'],
    owner: 'goal-carto-direct-authoring',
  },
  {
    id: 'j55',
    file: 'journeys/j55-trace-to-model.journey.ts',
    title: '成功轨迹提炼：证据预览→显式保存草稿→动态验证→发布（mock 档；real 档见集成旅程）',
    smoke: true,
    modes: ['mock'],
    owner: 'goal-gis-task-to-model-evolution',
  },
];

export const smokeJourneys = (): JourneyEntry[] => JOURNEYS.filter((j) => j.smoke);
