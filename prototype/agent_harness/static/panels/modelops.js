import { DEMO, el, pill, btn, section, kv, statusTone } from './shared.js';

export function mount(root, ctx) {
  const runs = DEMO.modelops.map((r) => ({ ...r }));
  let filter = 'all';
  let selectedId = runs[0]?.id || null;
  const labels = { running: '运行中', succeeded: '成功', failed: '失败' };

  function render() {
    root.innerHTML = '';
    const list = runs.filter((r) => filter === 'all' || r.status === filter);
    if (!list.some((r) => r.id === selectedId)) selectedId = list[0]?.id || null;
    const selected = runs.find((r) => r.id === selectedId);

    const metrics = el('div', 'wb-grid two');
    const metric = (label, value, hint) => {
      const box = el('div', 'wb-metric');
      box.appendChild(el('div', 'label', label));
      box.appendChild(el('div', 'value', value));
      if (hint) box.appendChild(el('div', 'hint', hint));
      return box;
    };
    metrics.appendChild(metric('模型运行', String(runs.length), `${runs.filter((r) => r.status === 'running').length} 个运行中`));
    metrics.appendChild(metric('成功率', `${Math.round((runs.filter((r) => r.status === 'succeeded').length / runs.length) * 100)}%`, '最近 24 小时'));
    root.appendChild(metrics);

    const tabs = el('div', 'wb-tabs');
    for (const id of ['all', 'running', 'succeeded', 'failed']) {
      const b = btn(id === 'all' ? '全部' : labels[id], () => { filter = id; render(); }, { small: true });
      b.classList.add('wb-tab');
      if (filter === id) b.classList.add('active');
      tabs.appendChild(b);
    }
    root.appendChild(tabs);

    const sec = section(`模型运行记录 (${list.length})`);
    if (!list.length) sec.appendChild(el('div', 'wb-empty', '当前筛选下没有运行记录'));
    for (const r of list) {
      const card = el('div', `wb-card clickable${r.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', r.model));
      row.appendChild(pill(labels[r.status] || r.status, statusTone(r.status)));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-meta', `${r.metric} · ${r.started} · ${r.id}`));
      card.addEventListener('click', () => { selectedId = r.id; render(); });
      sec.appendChild(card);
    }
    root.appendChild(sec);

    if (selected) {
      const detail = section('运行详情');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.model));
      card.appendChild(kv('运行 ID', selected.id));
      card.appendChild(kv('状态', labels[selected.status] || selected.status));
      card.appendChild(kv('指标', selected.metric));
      card.appendChild(kv('开始时间', selected.started));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn(selected.status === 'running' ? '停止运行' : '重新运行', () => {
        selected.status = selected.status === 'running' ? 'failed' : 'running';
        selected.started = '刚刚';
        selected.metric = selected.status === 'running' ? '—' : selected.metric;
        ctx.toast(selected.status === 'running' ? '已重新提交运行（演示）' : '已停止运行（演示）');
        render();
      }, { small: true, tone: selected.status === 'running' ? 'danger' : 'primary' }));
      actions.appendChild(btn('查看日志', () => ctx.toast(`${selected.id} 日志：开始加载模型 ${selected.model}…`), { small: true }));
      actions.appendChild(btn('在对话中分析', () => ctx.runInChat(`分析模型 ${selected.model} 的运行结果`), { small: true }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
