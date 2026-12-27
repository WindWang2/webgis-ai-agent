import { DEMO, el, pill, btn, section, kv, progress } from './shared.js';

export function mount(root, ctx) {
  const surveys = DEMO.survey.map((s) => ({ ...s }));
  let selectedId = surveys[0]?.id || null;

  function render() {
    root.innerHTML = '';
    if (!surveys.some((s) => s.id === selectedId)) selectedId = surveys[0]?.id || null;
    const selected = surveys.find((s) => s.id === selectedId);

    const toolbar = el('div', 'wb-toolbar');
    toolbar.appendChild(el('div', 'wb-card-desc grow', `核查任务 ${surveys.length} 个`));
    toolbar.appendChild(btn('＋ 新建核查', () => {
      const id = `survey-${Date.now()}`;
      surveys.unshift({ id, name: '新的精度核查任务', samples: 100, completed: 0, accuracy: '—', status: 'running' });
      selectedId = id;
      ctx.toast('已创建精度核查任务（演示）');
      render();
    }, { tone: 'primary', small: true }));
    root.appendChild(toolbar);

    const metrics = el('div', 'wb-grid two');
    const metric = (label, value, hint) => {
      const box = el('div', 'wb-metric');
      box.appendChild(el('div', 'label', label));
      box.appendChild(el('div', 'value', value));
      if (hint) box.appendChild(el('div', 'hint', hint));
      return box;
    };
    const totalSamples = surveys.reduce((n, s) => n + s.samples, 0);
    const doneSamples = surveys.reduce((n, s) => n + s.completed, 0);
    metrics.appendChild(metric('抽样总数', String(totalSamples), `已完成 ${doneSamples}`));
    metrics.appendChild(metric('平均精度', '90.3%', '按已完成任务估算'));
    root.appendChild(metrics);

    const sec = section(`核查任务 (${surveys.length})`);
    for (const s of surveys) {
      const card = el('div', `wb-card clickable${s.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', s.name));
      row.appendChild(pill(s.status === 'completed' ? '已完成' : '进行中', s.status === 'completed' ? 'green' : 'blue'));
      card.appendChild(row);
      card.appendChild(progress((s.completed / s.samples) * 100));
      card.appendChild(el('div', 'wb-card-meta', `${s.completed}/${s.samples} 样本 · 精度 ${s.accuracy}`));
      card.addEventListener('click', () => { selectedId = s.id; render(); });
      sec.appendChild(card);
    }
    root.appendChild(sec);

    if (selected) {
      const detail = section('核查详情');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(kv('进度', `${selected.completed} / ${selected.samples}`));
      card.appendChild(kv('精度', selected.accuracy));
      card.appendChild(kv('状态', selected.status === 'completed' ? '已完成' : '进行中'));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn(selected.status === 'completed' ? '重新核查' : '继续抽样', () => {
        if (selected.status === 'completed') {
          selected.completed = 0;
          selected.status = 'running';
          selected.accuracy = '—';
          ctx.toast('已重新开始核查（演示）');
        } else {
          selected.completed = Math.min(selected.samples, selected.completed + 8);
          const ratio = selected.completed / selected.samples;
          const acc = 88 + Math.round(ratio * 6 * 10) / 10;
          selected.accuracy = `${Math.min(98, acc).toFixed(1)}%`;
          if (selected.completed >= selected.samples) selected.status = 'completed';
          ctx.toast(`已核查 ${selected.completed}/${selected.samples} 个样本（演示）`);
        }
        render();
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn('在对话中复核', () => ctx.runInChat(`复核「${selected.name}」的抽样结果，找出误差较大的区域`), { small: true }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
