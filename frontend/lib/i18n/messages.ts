/**
 * 消息 catalog 聚合（ADR-0144）。
 *
 * 静态 import 全部 locale × namespace（catalog 是小体积 JSON，静态打包换取：
 * 同步可读 —— pre-paint / 命令式 t() / SSR 都不依赖异步加载；TS 可校验）。
 * 新增 namespace：在 messages/<locale>/ 下建 <ns>.json 并在此登记一次。
 *
 * 键结构：messages['zh-CN'].common.close —— translator 以 'common.close' 点路径取值。
 */

import zhCommon from '@/messages/zh-CN/common.json'
import zhSettings from '@/messages/zh-CN/settings.json'
import zhErrors from '@/messages/zh-CN/errors.json'
import zhLayout from '@/messages/zh-CN/layout.json'
import zhChat from '@/messages/zh-CN/chat.json'
import zhTweaks from '@/messages/zh-CN/tweaks.json'
import zhSidebar from '@/messages/zh-CN/sidebar.json'
import zhMap from '@/messages/zh-CN/map.json'
import zhMapTable from '@/messages/zh-CN/mapTable.json'
import zhMapChart from '@/messages/zh-CN/mapChart.json'
import zhDrawers from '@/messages/zh-CN/drawers.json'
import zhStory from '@/messages/zh-CN/story.json'
import zhGeoai from '@/messages/zh-CN/geoai.json'
import zhCommands from '@/messages/zh-CN/commands.json'
import zhCopilot from '@/messages/zh-CN/copilot.json'
import zhCockpit from '@/messages/zh-CN/cockpit.json'
import zhReview from '@/messages/zh-CN/review.json'
import zhFeatureProposals from '@/messages/zh-CN/featureProposals.json'
import zhConsole from '@/messages/zh-CN/console.json'
import zhExplorer from '@/messages/zh-CN/explorer.json'
import zhWorkbench from '@/messages/zh-CN/workbench.json'
import zhProject from '@/messages/zh-CN/project.json'
import zhLakehouse from '@/messages/zh-CN/lakehouse.json'
import zhOps from '@/messages/zh-CN/ops.json'
import zhKnowledge from '@/messages/zh-CN/knowledge.json'
import zhAgent from '@/messages/zh-CN/agent.json'
import zhOnboarding from '@/messages/zh-CN/onboarding.json'
import zhHud from '@/messages/zh-CN/hud.json'
import zhTable from '@/messages/zh-CN/table.json'
import zhModelops from '@/messages/zh-CN/modelops.json'
import zhCompositionAssets from '@/messages/zh-CN/compositionAssets.json'
import zhDataPreparation from '@/messages/zh-CN/dataPreparation.json'
import zhDataImport from '@/messages/zh-CN/dataImport.json'
import zhFieldCompute from '@/messages/zh-CN/fieldCompute.json'
import zhRasterSampling from '@/messages/zh-CN/rasterSampling.json'
import zhGeoreferencing from '@/messages/zh-CN/georeferencing.json'
import zhTopology from '@/messages/zh-CN/topology.json'
import zhTopologyEditing from '@/messages/zh-CN/topologyEditing.json'
import zhMarket from '@/messages/zh-CN/market.json'
import zhFlow from '@/messages/zh-CN/flow.json'
import zhMovingObject from '@/messages/zh-CN/movingObject.json'
import zhPublication from '@/messages/zh-CN/publication.json'
import zhDataDelivery from '@/messages/zh-CN/dataDelivery.json'
import zhDataJoin from '@/messages/zh-CN/dataJoin.json'
import zhDataFusion from '@/messages/zh-CN/dataFusion.json'
import zhLinkedExploration from '@/messages/zh-CN/linkedExploration.json'
import zhCoordinateOperations from '@/messages/zh-CN/coordinateOperations.json'
import zhTemporalNetwork from '@/messages/zh-CN/temporalNetwork.json'
import zhMethodExperiment from '@/messages/zh-CN/methodExperiment.json'
import zhSupportTransform from '@/messages/zh-CN/supportTransform.json'
import zhTaskSupply from '@/messages/zh-CN/taskSupply.json'
import enCoordinateOperations from '@/messages/en-US/coordinateOperations.json'
import enTemporalNetwork from '@/messages/en-US/temporalNetwork.json'
import enMethodExperiment from '@/messages/en-US/methodExperiment.json'
import enSupportTransform from '@/messages/en-US/supportTransform.json'
import enTaskSupply from '@/messages/en-US/taskSupply.json'
import zhAtlasGrid from '@/messages/zh-CN/atlasGrid.json'
import zhRampEditor from '@/messages/zh-CN/rampEditor.json'
import enAtlasGrid from '@/messages/en-US/atlasGrid.json'
import enRampEditor from '@/messages/en-US/rampEditor.json'
import zhFieldContracts from '@/messages/zh-CN/fieldContracts.json'
import zhCartogram from '@/messages/zh-CN/cartogram.json'
import zhModelBuilder from '@/messages/zh-CN/modelBuilder.json'
import zhDesignSeries from '@/messages/zh-CN/designSeries.json'
import zhViewHistory from '@/messages/zh-CN/viewHistory.json'
import zhQueryViews from '@/messages/zh-CN/queryViews.json'
import zhSamplingAccuracy from '@/messages/zh-CN/samplingAccuracy.json'
import zhAcceptance from '@/messages/zh-CN/acceptance.json'
import zhEvalEvidence from '@/messages/zh-CN/evalEvidence.json'
import zhProjectExchange from '@/messages/zh-CN/projectExchange.json'
import zhBatchRuns from '@/messages/zh-CN/batchRuns.json'
import zhDataReadiness from '@/messages/zh-CN/dataReadiness.json'
import zhMapComparison from '@/messages/zh-CN/mapComparison.json'
import zhWorkflowEditor from '@/messages/zh-CN/workflowEditor.json'
import zhWorkflowSchedule from '@/messages/zh-CN/workflowSchedule.json'
import enCommon from '@/messages/en-US/common.json'
import enSettings from '@/messages/en-US/settings.json'
import enErrors from '@/messages/en-US/errors.json'
import enLayout from '@/messages/en-US/layout.json'
import enChat from '@/messages/en-US/chat.json'
import enTweaks from '@/messages/en-US/tweaks.json'
import enSidebar from '@/messages/en-US/sidebar.json'
import enMap from '@/messages/en-US/map.json'
import enMapTable from '@/messages/en-US/mapTable.json'
import enMapChart from '@/messages/en-US/mapChart.json'
import enDrawers from '@/messages/en-US/drawers.json'
import enStory from '@/messages/en-US/story.json'
import enGeoai from '@/messages/en-US/geoai.json'
import enCommands from '@/messages/en-US/commands.json'
import enCopilot from '@/messages/en-US/copilot.json'
import enCockpit from '@/messages/en-US/cockpit.json'
import enReview from '@/messages/en-US/review.json'
import enFeatureProposals from '@/messages/en-US/featureProposals.json'
import enConsole from '@/messages/en-US/console.json'
import enExplorer from '@/messages/en-US/explorer.json'
import enWorkbench from '@/messages/en-US/workbench.json'
import enProject from '@/messages/en-US/project.json'
import enLakehouse from '@/messages/en-US/lakehouse.json'
import enOps from '@/messages/en-US/ops.json'
import enKnowledge from '@/messages/en-US/knowledge.json'
import enAgent from '@/messages/en-US/agent.json'
import enOnboarding from '@/messages/en-US/onboarding.json'
import enHud from '@/messages/en-US/hud.json'
import enTable from '@/messages/en-US/table.json'
import enModelops from '@/messages/en-US/modelops.json'
import enCompositionAssets from '@/messages/en-US/compositionAssets.json'
import enDataPreparation from '@/messages/en-US/dataPreparation.json'
import enDataImport from '@/messages/en-US/dataImport.json'
import enFieldCompute from '@/messages/en-US/fieldCompute.json'
import enRasterSampling from '@/messages/en-US/rasterSampling.json'
import enGeoreferencing from '@/messages/en-US/georeferencing.json'
import enTopology from '@/messages/en-US/topology.json'
import enTopologyEditing from '@/messages/en-US/topologyEditing.json'
import enMarket from '@/messages/en-US/market.json'
import enFlow from '@/messages/en-US/flow.json'
import enMovingObject from '@/messages/en-US/movingObject.json'
import enPublication from '@/messages/en-US/publication.json'
import enDataDelivery from '@/messages/en-US/dataDelivery.json'
import enDataJoin from '@/messages/en-US/dataJoin.json'
import enDataFusion from '@/messages/en-US/dataFusion.json'
import enLinkedExploration from '@/messages/en-US/linkedExploration.json'
import enFieldContracts from '@/messages/en-US/fieldContracts.json'
import enCartogram from '@/messages/en-US/cartogram.json'
import enModelBuilder from '@/messages/en-US/modelBuilder.json'
import enDesignSeries from '@/messages/en-US/designSeries.json'
import enViewHistory from '@/messages/en-US/viewHistory.json'
import enQueryViews from '@/messages/en-US/queryViews.json'
import enSamplingAccuracy from '@/messages/en-US/samplingAccuracy.json'
import enAcceptance from '@/messages/en-US/acceptance.json'
import enEvalEvidence from '@/messages/en-US/evalEvidence.json'
import enProjectExchange from '@/messages/en-US/projectExchange.json'
import enBatchRuns from '@/messages/en-US/batchRuns.json'
import enDataReadiness from '@/messages/en-US/dataReadiness.json'
import enMapComparison from '@/messages/en-US/mapComparison.json'
import enWorkflowEditor from '@/messages/en-US/workflowEditor.json'
import enWorkflowSchedule from '@/messages/en-US/workflowSchedule.json'
import zhYearbook from '@/messages/zh-CN/yearbook.json'
import enYearbook from '@/messages/en-US/yearbook.json'
import zhPythonWorkbench from '@/messages/zh-CN/pythonWorkbench.json'  // GOAL-20261215-P3 Python 执行工作台（ADR-0345）
import enPythonWorkbench from '@/messages/en-US/pythonWorkbench.json'
import type { AppLocale } from './config'

export interface AppMessages {
  common: typeof zhCommon
  settings: typeof zhSettings
  errors: typeof zhErrors
  layout: typeof zhLayout
  chat: typeof zhChat
  tweaks: typeof zhTweaks
  sidebar: typeof zhSidebar
  temporalNetwork: typeof zhTemporalNetwork
  map: typeof zhMap
  mapTable: typeof zhMapTable
  mapChart: typeof zhMapChart
  drawers: typeof zhDrawers
  story: typeof zhStory
  geoai: typeof zhGeoai
  commands: typeof zhCommands
  copilot: typeof zhCopilot
  cockpit: typeof zhCockpit
  review: typeof zhReview
  featureProposals: typeof zhFeatureProposals
  console: typeof zhConsole
  explorer: typeof zhExplorer
  workbench: typeof zhWorkbench
  project: typeof zhProject
  lakehouse: typeof zhLakehouse
  ops: typeof zhOps
  knowledge: typeof zhKnowledge
  agent: typeof zhAgent
  onboarding: typeof zhOnboarding
  hud: typeof zhHud
  table: typeof zhTable
  modelops: typeof zhModelops
  market: typeof zhMarket
  compositionAssets: typeof zhCompositionAssets
  dataPreparation: typeof zhDataPreparation
  flow: typeof zhFlow
  movingObject: typeof zhMovingObject
  publication: typeof zhPublication
  dataDelivery: typeof zhDataDelivery
  dataJoin: typeof zhDataJoin
  dataFusion: typeof zhDataFusion
  linkedExploration: typeof zhLinkedExploration
  coordinateOperations: typeof zhCoordinateOperations
  methodExperiment: typeof zhMethodExperiment
  supportTransform: typeof zhSupportTransform
  taskSupply: typeof zhTaskSupply
  atlasGrid: typeof zhAtlasGrid
  rampEditor: typeof zhRampEditor
  fieldContracts: typeof zhFieldContracts
  dataImport: typeof zhDataImport
  fieldCompute: typeof zhFieldCompute
  rasterSampling: typeof zhRasterSampling
  georeferencing: typeof zhGeoreferencing
  topology: typeof zhTopology
  topologyEditing: typeof zhTopologyEditing
  cartogram: typeof zhCartogram
  modelBuilder: typeof zhModelBuilder
  designSeries: typeof zhDesignSeries
  viewHistory: typeof zhViewHistory
  queryViews: typeof zhQueryViews
  samplingAccuracy: typeof zhSamplingAccuracy
  acceptance: typeof zhAcceptance
  evalEvidence: typeof zhEvalEvidence
  projectExchange: typeof zhProjectExchange
  batchRuns: typeof zhBatchRuns
  dataReadiness: typeof zhDataReadiness
  mapComparison: typeof zhMapComparison
  workflowEditor: typeof zhWorkflowEditor
  workflowSchedule: typeof zhWorkflowSchedule
  yearbook: typeof zhYearbook
  pythonWorkbench: typeof zhPythonWorkbench
}

export const messages: Record<AppLocale, AppMessages> = {
  'zh-CN': {
    common: zhCommon,
    settings: zhSettings,
    errors: zhErrors,
    layout: zhLayout,
    chat: zhChat,
    tweaks: zhTweaks,
    sidebar: zhSidebar,
    temporalNetwork: zhTemporalNetwork,
    map: zhMap,
    mapTable: zhMapTable,
    mapChart: zhMapChart,
    drawers: zhDrawers,
    compositionAssets: zhCompositionAssets,
    dataPreparation: zhDataPreparation,
    dataDelivery: zhDataDelivery,
    dataJoin: zhDataJoin,
    dataFusion: zhDataFusion,
    linkedExploration: zhLinkedExploration,
    coordinateOperations: zhCoordinateOperations,
    methodExperiment: zhMethodExperiment,
    supportTransform: zhSupportTransform,
    taskSupply: zhTaskSupply,
    atlasGrid: zhAtlasGrid,
    rampEditor: zhRampEditor,
    fieldContracts: zhFieldContracts,
    cartogram: zhCartogram,
    designSeries: zhDesignSeries,
    viewHistory: zhViewHistory,
    queryViews: zhQueryViews,
    projectExchange: zhProjectExchange,
    dataImport: zhDataImport,
    fieldCompute: zhFieldCompute,
    rasterSampling: zhRasterSampling,
    georeferencing: zhGeoreferencing,
    topology: zhTopology,
    topologyEditing: zhTopologyEditing,
    story: zhStory,
    geoai: zhGeoai,
    commands: zhCommands,
    copilot: zhCopilot,
    cockpit: zhCockpit,
    review: zhReview,
    featureProposals: zhFeatureProposals,
    console: zhConsole,
    explorer: zhExplorer,
    workbench: zhWorkbench,
    project: zhProject,
    lakehouse: zhLakehouse,
    ops: zhOps,
    knowledge: zhKnowledge,
    agent: zhAgent,
    onboarding: zhOnboarding,
    hud: zhHud,
    table: zhTable,
    modelops: zhModelops,
    market: zhMarket,
    flow: zhFlow,
    movingObject: zhMovingObject,
    publication: zhPublication,
    modelBuilder: zhModelBuilder,
    samplingAccuracy: zhSamplingAccuracy,
    acceptance: zhAcceptance,
    evalEvidence: zhEvalEvidence,
    batchRuns: zhBatchRuns,
    dataReadiness: zhDataReadiness,
    mapComparison: zhMapComparison,
    workflowEditor: zhWorkflowEditor,
    workflowSchedule: zhWorkflowSchedule,
    yearbook: zhYearbook,
    pythonWorkbench: zhPythonWorkbench,
  },
  'en-US': {
    // en 与 zh 的 catalog 结构由 test/i18n/key-completeness.test.ts 强制一致。
    common: enCommon as unknown as AppMessages['common'],
    settings: enSettings as unknown as AppMessages['settings'],
    errors: enErrors as unknown as AppMessages['errors'],
    layout: enLayout as unknown as AppMessages['layout'],
    chat: enChat as unknown as AppMessages['chat'],
    tweaks: enTweaks as unknown as AppMessages['tweaks'],
    sidebar: enSidebar as unknown as AppMessages['sidebar'],
    temporalNetwork: enTemporalNetwork as unknown as AppMessages['temporalNetwork'],
    map: enMap as unknown as AppMessages['map'],
    mapTable: enMapTable as unknown as AppMessages['mapTable'],
    mapChart: enMapChart as unknown as AppMessages['mapChart'],
    drawers: enDrawers as unknown as AppMessages['drawers'],
    compositionAssets: enCompositionAssets as unknown as AppMessages['compositionAssets'],
    dataPreparation: enDataPreparation as unknown as AppMessages['dataPreparation'],
    dataDelivery: enDataDelivery as unknown as AppMessages['dataDelivery'],
    dataJoin: enDataJoin as unknown as AppMessages['dataJoin'],
    dataFusion: enDataFusion as unknown as AppMessages['dataFusion'],
    linkedExploration: enLinkedExploration as unknown as AppMessages['linkedExploration'],
    coordinateOperations: enCoordinateOperations as unknown as AppMessages['coordinateOperations'],
    methodExperiment: enMethodExperiment as unknown as AppMessages['methodExperiment'],
    supportTransform: enSupportTransform as unknown as AppMessages['supportTransform'],
    taskSupply: enTaskSupply as unknown as AppMessages['taskSupply'],
    atlasGrid: enAtlasGrid as unknown as AppMessages['atlasGrid'],
    rampEditor: enRampEditor as unknown as AppMessages['rampEditor'],
    fieldContracts: enFieldContracts as unknown as AppMessages['fieldContracts'],
    cartogram: enCartogram as unknown as AppMessages['cartogram'],
    designSeries: enDesignSeries as unknown as AppMessages['designSeries'],
    viewHistory: enViewHistory as unknown as AppMessages['viewHistory'],
    queryViews: enQueryViews as unknown as AppMessages['queryViews'],
    projectExchange: enProjectExchange as unknown as AppMessages['projectExchange'],
    dataImport: enDataImport as unknown as AppMessages['dataImport'],
    fieldCompute: enFieldCompute as unknown as AppMessages['fieldCompute'],
    rasterSampling: enRasterSampling as unknown as AppMessages['rasterSampling'],
    georeferencing: enGeoreferencing as unknown as AppMessages['georeferencing'],
    topology: enTopology as unknown as AppMessages['topology'],
    topologyEditing: enTopologyEditing as unknown as AppMessages['topologyEditing'],
    story: enStory as unknown as AppMessages['story'],
    geoai: enGeoai as unknown as AppMessages['geoai'],
    commands: enCommands as unknown as AppMessages['commands'],
    copilot: enCopilot as unknown as AppMessages['copilot'],
    cockpit: enCockpit as unknown as AppMessages['cockpit'],
    review: enReview as unknown as AppMessages['review'],
    featureProposals: enFeatureProposals as unknown as AppMessages['featureProposals'],
    console: enConsole as unknown as AppMessages['console'],
    explorer: enExplorer as unknown as AppMessages['explorer'],
    workbench: enWorkbench as unknown as AppMessages['workbench'],
    project: enProject as unknown as AppMessages['project'],
    lakehouse: enLakehouse as unknown as AppMessages['lakehouse'],
    ops: enOps as unknown as AppMessages['ops'],
    knowledge: enKnowledge as unknown as AppMessages['knowledge'],
    agent: enAgent as unknown as AppMessages['agent'],
    onboarding: enOnboarding as unknown as AppMessages['onboarding'],
    hud: enHud as unknown as AppMessages['hud'],
    table: enTable as unknown as AppMessages['table'],
    modelops: enModelops as unknown as AppMessages['modelops'],
    market: enMarket as unknown as AppMessages['market'],
    flow: enFlow as unknown as AppMessages['flow'],
    movingObject: enMovingObject as unknown as AppMessages['movingObject'],
    publication: enPublication as unknown as AppMessages['publication'],
    modelBuilder: enModelBuilder as unknown as AppMessages['modelBuilder'],
    samplingAccuracy: enSamplingAccuracy as unknown as AppMessages['samplingAccuracy'],
    acceptance: enAcceptance as unknown as AppMessages['acceptance'],
    evalEvidence: enEvalEvidence as unknown as AppMessages['evalEvidence'],
    batchRuns: enBatchRuns as unknown as AppMessages['batchRuns'],
    dataReadiness: enDataReadiness as unknown as AppMessages['dataReadiness'],
    mapComparison: enMapComparison as unknown as AppMessages['mapComparison'],
    workflowEditor: enWorkflowEditor as unknown as AppMessages['workflowEditor'],
    workflowSchedule: enWorkflowSchedule as unknown as AppMessages['workflowSchedule'],
    yearbook: enYearbook as unknown as AppMessages['yearbook'],
    pythonWorkbench: enPythonWorkbench as unknown as AppMessages['pythonWorkbench'],
  },
}
