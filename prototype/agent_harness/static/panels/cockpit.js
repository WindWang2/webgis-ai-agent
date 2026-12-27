import { DEMO, el, pill, btn, section, kv, statusTone } from './shared.js';

export function mount(root, ctx) {
  const agents = DEMO.cockpit.map((a) => ({ ...a }));
  let filter = 'all';
  let selectedId = agents[0]?.id || null;
  const labels = { running: '运行中', succeeded: '已完成', failed: '失败' };

  function render() {
    root.innerHTML = '';
    const list = agents.filter((a) => filter === 'all' || a.status === filter);
    if (!list.some((a) => a.id === selectedId)) selectedId = list[0]?.id || null;
    const selected = agents.find((a) => a.id === selectedId);

    const metrics = el('div', 'wb-grid two');
    const metric = (label, value, hint) => {
      const box = el('div', 'wb-metric');
      box.appendChild(el('div', 'label', label));
      box.appendChild(el('div', 'value', value));
      if (hint) box.appendChild(el('div', 'hint', hint));
      return box;
    };
    metrics.appendChild(metric('Agent 运行', String(agents.length), `${agents.filter((a) => a.status === 'running').length} 个进行中`));
    metrics.appendChild(metric('Token 消耗', agents.reduce((n, a) => n + Number(String(a.tokens).replace(/,/g, '') || 0), 0).toLocaleString(), '最近任务合计'));
    root.appendChild(metrics);

    const toolbar = el('div', 'wb-toolbar');
    toolbar.appendChild(btn('＋ 新建 Agent 运行', () => {
      const id = `agent-${300 + agents.length + 1}`;
      agents.unshift({ id, name: '新的 Agent 分析', status: 'running', step: '准备数据 · 0/3', tokens: '0', duration: '00:00' });
      selectedId = id;
      filter = 'all';
      ctx.toast('已创建 Agent 运行（演示）');
      render();
    }, { tone: 'primary', small: true }));
    toolbar.appendChild(el('div', 'grow'));
    toolbar.appendChild(btn('刷新', () => { ctx.toast('控制台已刷新'); render(); }, { small: true }));
    root.appendChild(toolbar);

    const tabs = el('div', 'wb-tabs');
    for (const id of ['all', 'running', 'succeeded', 'failed']) {
      const b = btn(id === 'all' ? '全部' : labels[id], () => { filter = id; render(); }, { small: true });
      b.classList.add('wb-tab');
      if (filter === id) b.classList.add('active');
      tabs.appendChild(b);
    }
    root.appendChild(tabs);

    const sec = section(`Agent 运行 (${list.length})`);
    if (!list.length) sec.appendChild(el('div', 'wb-empty', '当前筛选下没有 Agent 运行'));
    for (const a of list) {
      const card = el('div', `wb-card clickable${a.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', a.name));
      row.appendChild(pill(labels[a.status] || a.status, statusTone(a.status)));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-meta', `${a.step} · ${a.duration} · ${a.tokens} tokens`));
      card.addEventListener('click', () => { selectedId = a.id; render(); });
      sec.appendChild(card);
    }
    root.appendChild(sec);

    if (selected) {
      const detail = section('运行详情');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(kv('运行 ID', selected.id));
      card.appendChild(kv('状态', labels[selected.status] || selected.status));
      card.appendChild(kv('当前步骤', selected.step));
      card.appendChild(kv('耗时', selected.duration));
      card.appendChild(kv('Token', selected.tokens));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('查看对话', () => {
        ctx.openTab('chat');
        ctx.toast('已打开当前对话');
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn(selected.status === 'running' ? '停止' : '重新运行', () => {
        selected.status = selected.status === 'running' ? 'failed' : 'running';
        selected.step = selected.status === 'running' ? '重新规划 · 1/5' : '已停止';
        ctx.toast(selected.status === 'running' ? '已重新运行（演示）' : '已停止运行（演示）');
        render();
      }, { small: true, tone: selected.status === 'running' ? 'danger' : '' }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
