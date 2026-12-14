/**
 * Slice 拆分回归测试 (M3)：
 *
 * 切完后逐 slice 验证：
 *   - 每个 slice 自身的 action 走通
 *   - 多个 slice 的 action 在同一 store 内不串台
 *   - DEMO 常量从 useHudStore 仍可 re-export（向后兼容）
 */
import { beforeEach, describe, expect, it } from 'vitest';
import {
  useHudStore,
  DEMO_LAYERS,
  DEMO_MESSAGES,
  DEMO_OPS_LOG,
} from './useHudStore';

beforeEach(() => {
  const s = useHudStore.getState();
  // 每个 case 跑前把会受影响的字段重置
  s.clearLayers();
  s.clearProcessLayers();
  s.clearOpsLog();
  s.clearCausalChain();
  s.clearAnnotations();
});


describe('layers slice', () => {
  it('addLayer/removeLayer/toggle/update 都生效', () => {
    const s = useHudStore.getState();
    s.addLayer({ id: 'L1', name: 'A', type: 'vector', visible: true, opacity: 1, group: 'analysis', source: { type: 'FeatureCollection', features: [] } as any });
    expect(useHudStore.getState().layers).toHaveLength(1);
    const addGeneration = useHudStore.getState().layers[0]._intentGeneration!;
    s.toggleLayer('L1');
    expect(useHudStore.getState().layers[0].visible).toBe(false);
    expect(useHudStore.getState().layers[0]._intentGeneration).toBeGreaterThan(addGeneration);
    const toggleGeneration = useHudStore.getState().layers[0]._intentGeneration!;
    s.updateLayer('L1', { opacity: 0.5 });
    expect(useHudStore.getState().layers[0].opacity).toBe(0.5);
    expect(useHudStore.getState().layers[0]._intentGeneration).toBeGreaterThan(toggleGeneration);
    s.removeLayer('L1');
    expect(useHudStore.getState().layers).toHaveLength(0);
  });

  it('updateLayer for a missing id is a no-op (no generation bump, no new array)', () => {
    const s = useHudStore.getState();
    s.addLayer({ id: 'L1', name: 'A', type: 'vector', visible: true, opacity: 1, group: 'analysis', source: { type: 'FeatureCollection', features: [] } as any });
    const generation = useHudStore.getState().layerIntentGeneration;
    const layers = useHudStore.getState().layers;
    s.updateLayer('missing-layer', { opacity: 0.2 });
    expect(useHudStore.getState().layerIntentGeneration).toBe(generation);
    expect(useHudStore.getState().layers).toBe(layers);
  });

  it('process layers 不影响主 layers', () => {
    const s = useHudStore.getState();
    s.addProcessLayer('step-1', { type: 'FeatureCollection', features: [] } as any);
    expect(useHudStore.getState().processLayers['step-1']).toBeDefined();
    expect(useHudStore.getState().layers).toHaveLength(0);
    s.removeProcessLayer('step-1');
    expect(useHudStore.getState().processLayers['step-1']).toBeUndefined();
  });

  it('annotations state updates correctly', () => {
    const s = useHudStore.getState();
    s.addAnnotation({ id: 'A1', type: 'Feature' });
    expect(useHudStore.getState().annotations).toHaveLength(1);
    s.clearAnnotations();
    expect(useHudStore.getState().annotations).toHaveLength(0);
  });
});


describe('task slice', () => {
  it('explorer task add/update/remove', () => {
    const s = useHudStore.getState();
    s.addExplorerTask({ taskId: 'EX1', status: 'planning' as any, stage: 'plan' as any, progress: 0 } as any);
    expect(useHudStore.getState().explorerTasks).toHaveLength(1);
    s.updateExplorerTask('EX1', { progress: 50 });
    expect(useHudStore.getState().explorerTasks[0].progress).toBe(50);
    s.removeExplorerTask('EX1');
    expect(useHudStore.getState().explorerTasks).toHaveLength(0);
  });

  it('#548: caps explorer tasks at MAX_EXPLORER_TASKS, evicting the oldest terminal card first', () => {
    const s = useHudStore.getState();
    // 前 10 条是已完成（terminal），其余保持 in-flight —— 驱逐必须优先丢终态，
    // 让活跃任务在超限后仍全部可见。
    for (let i = 0; i < 10; i++) {
      s.addExplorerTask({ taskId: `done-${i}`, status: 'completed', stage: 'validate', progress: 100, query: `done-${i}`, startedAt: i, updatedAt: i });
    }
    for (let i = 10; i < 60; i++) {
      s.addExplorerTask({ taskId: `run-${i}`, status: 'fetching', stage: 'fetch', progress: 10, query: `run-${i}`, startedAt: i, updatedAt: i });
    }
    const tasks = useHudStore.getState().explorerTasks;
    expect(tasks.length).toBe(50);
    // 全部 10 条终态被逐出，50 条 in-flight 完整保留
    expect(tasks.some((t) => t.status === 'completed')).toBe(false);
    expect(tasks.every((t) => t.status === 'fetching')).toBe(true);
    expect(tasks[0].taskId).toBe('run-10');
  });

  it('#548: evicts the oldest entry when the list is all in-flight', () => {
    const s = useHudStore.getState();
    for (let i = 0; i < 51; i++) {
      s.addExplorerTask({ taskId: `t-${i}`, status: 'discovering', stage: 'discover', progress: 1, query: `t-${i}`, startedAt: i, updatedAt: i });
    }
    const tasks = useHudStore.getState().explorerTasks;
    expect(tasks.length).toBe(50);
    expect(tasks[0].taskId).toBe('t-1'); // 最旧的 t-0 被逐出
    expect(tasks[tasks.length - 1].taskId).toBe('t-50');
  });

  it('#548: clearExplorerTasks empties the list (session-switch reset)', () => {
    const s = useHudStore.getState();
    s.addExplorerTask({ taskId: 'EX1', status: 'completed', stage: 'validate', progress: 100, query: 'q', startedAt: 1, updatedAt: 1 });
    s.clearExplorerTasks();
    expect(useHudStore.getState().explorerTasks).toHaveLength(0);
  });

  it('#548 polish: dismissing a task removes the card and keeps it dismissed while its events continue', () => {
    const s = useHudStore.getState();
    s.addExplorerTask({ taskId: 'EX-LIVE', status: 'fetching', stage: 'fetch', progress: 10, query: 'q', startedAt: 1, updatedAt: 1 });
    expect(useHudStore.getState().explorerTasks).toHaveLength(1);

    s.dismissExplorerTask('EX-LIVE');
    expect(useHudStore.getState().explorerTasks).toHaveLength(0);
    expect(useHudStore.getState().dismissedExplorerTaskIds).toEqual(['EX-LIVE']);

    // 同一任务的后续进度事件（applyExplorerProgressToStore → addExplorerTask）
    // 不得把卡片复活；其它任务不受影响。
    s.addExplorerTask({ taskId: 'EX-LIVE', status: 'fetching', stage: 'fetch', progress: 50, query: 'q', startedAt: 2, updatedAt: 2 });
    expect(useHudStore.getState().explorerTasks).toHaveLength(0);
    s.addExplorerTask({ taskId: 'EX-OTHER', status: 'fetching', stage: 'fetch', progress: 10, query: 'q2', startedAt: 3, updatedAt: 3 });
    expect(useHudStore.getState().explorerTasks).toHaveLength(1);
    expect(useHudStore.getState().explorerTasks[0].taskId).toBe('EX-OTHER');
  });

  it('#548 polish: dismissal memory is bounded and reset with the session', () => {
    const s = useHudStore.getState();
    for (let i = 0; i < 60; i++) {
      s.dismissExplorerTask(`ex-${i}`);
    }
    expect(useHudStore.getState().dismissedExplorerTaskIds.length).toBe(50);
    expect(useHudStore.getState().dismissedExplorerTaskIds[0]).toBe('ex-10');

    // 会话切换：记忆随 clearExplorerTasks 清空，任务可再次插入。
    s.clearExplorerTasks();
    expect(useHudStore.getState().dismissedExplorerTaskIds).toHaveLength(0);
    s.addExplorerTask({ taskId: 'ex-10', status: 'fetching', stage: 'fetch', progress: 1, query: 'q', startedAt: 1, updatedAt: 1 });
    expect(useHudStore.getState().explorerTasks).toHaveLength(1);
  });
});


describe('settings slice', () => {
  it('setSkills 整表替换（toggleSkill 已随 #551 移除 —— enabled 无消费方）', () => {
    const s = useHudStore.getState();
    s.setSkills([{ id: 'poi', name: 'POI 查询', desc: 'desc', category: '数据获取' }]);
    expect(useHudStore.getState().skills).toHaveLength(1);
    expect(useHudStore.getState().skills[0].name).toBe('POI 查询');
  });

  it('llmConfigFull 合并不丢字段', () => {
    const s = useHudStore.getState();
    s.setLlmConfigFull({ model: 'gpt-4o-mini' });
    expect(useHudStore.getState().llmConfigFull.model).toBe('gpt-4o-mini');
    // baseUrl / caching 等其它字段被保留
    expect(useHudStore.getState().llmConfigFull.baseUrl).toBeDefined();
  });

  it('ragConfig 部分更新合并', () => {
    const s = useHudStore.getState();
    s.setRagConfig({ vectorDb: 'http://localhost:19530' });
    expect(useHudStore.getState().ragConfig.vectorDb).toBe('http://localhost:19530');
    expect(useHudStore.getState().ragConfig.collection).toBe('geoagent'); // 未传仍是默认
  });
});


describe('ui slice', () => {
  it('viewport set 完整 round-trip', () => {
    const s = useHudStore.getState();
    s.setViewport([120, 30], 11, 0, 45);
    expect(useHudStore.getState().viewport.zoom).toBe(11);
    expect(useHudStore.getState().viewport.pitch).toBe(45);
  });

  it('perception 队列 push + drain 是 FIFO（审计 PR 4 已废弃）', () => {
    // useWebSocket hook 被删除（从未挂载，整条 perception 通道一直是死代码）。
    // _perceptionQueue / pushPerception / drainPerception 同步移除。
    // 测试改为 sanity-check 字段不存在，防止未来误恢复。
    const s = useHudStore.getState() as any;
    expect(s._perceptionQueue).toBeUndefined();
    expect(typeof s.pushPerception).toBe('undefined');
    expect(typeof s.drainPerception).toBe('undefined');
  });

  it('opsLog 新条目在前', () => {
    const s = useHudStore.getState();
    s.pushOpLog({ id: '1', type: 'add', label: 'L1', time: 't', detail: 'd' });
    s.pushOpLog({ id: '2', type: 'add', label: 'L2', time: 't', detail: 'd' });
    expect(useHudStore.getState().opsLog[0].id).toBe('2');
  });

  it('#558: activeProjectId round-trips (project tab mirror for chat context)', () => {
    const s = useHudStore.getState();
    expect(s.activeProjectId).toBeNull();
    s.setActiveProjectId('proj-1');
    expect(useHudStore.getState().activeProjectId).toBe('proj-1');
    s.setActiveProjectId(null);
    expect(useHudStore.getState().activeProjectId).toBeNull();
  });
});


describe('DEMO re-exports', () => {
  it('demo 常量从 useHudStore 仍可访问', () => {
    expect(DEMO_LAYERS.length).toBeGreaterThan(0);
    expect(DEMO_MESSAGES.length).toBeGreaterThan(0);
    expect(DEMO_OPS_LOG.length).toBeGreaterThan(0);
  });
});


describe('cartography slice', () => {
  beforeEach(() => {
    useHudStore.setState({ cartographyTitle: null, focusLayerId: null, focusLayerOrigin: null });
  });

  it('setCartographyTitle updates title', () => {
    useHudStore.getState().setCartographyTitle('成都人口分布');
    expect(useHudStore.getState().cartographyTitle).toBe('成都人口分布');
  });

  it('focusLayer sets focusLayerId', () => {
    useHudStore.getState().focusLayer('layer-1');
    expect(useHudStore.getState().focusLayerId).toBe('layer-1');
  });

  // 不带来源的调用（图层面板/工具卡片的点击）是用户意图 —— 地图面板据此把
  // 视口作为 set_view 提交；Agent 图层挂载后的自动取景显式标 source='agent'。
  it('focusLayer defaults the origin to user and records an explicit agent source', () => {
    useHudStore.getState().focusLayer('layer-1');
    expect(useHudStore.getState().focusLayerOrigin).toBe('user');
    useHudStore.getState().focusLayer('ref:geojson-abc', { source: 'agent' });
    expect(useHudStore.getState().focusLayerId).toBe('ref:geojson-abc');
    expect(useHudStore.getState().focusLayerOrigin).toBe('agent');
  });

  it('focusLayer(null) clears focusLayerId and its origin', () => {
    useHudStore.getState().focusLayer('layer-1', { source: 'agent' });
    useHudStore.getState().focusLayer(null);
    expect(useHudStore.getState().focusLayerId).toBeNull();
    expect(useHudStore.getState().focusLayerOrigin).toBeNull();
  });
});
