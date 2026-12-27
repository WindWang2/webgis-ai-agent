import { DEMO, el, pill, btn, section, kv, progress } from './shared.js';

export function mount(root, ctx) {
  const jobs = DEMO.batch.map((b) => ({ ...b }));
  let selectedId = jobs[0]?.id || null;
  let newName = '';
  let newTotal = 5;

  function statusPill(job) {
    if (job.status === 'running') return pill('运行中', 'blue');
    if (job.status === 'paused') return pill('已暂停', 'amber');
    if (job.status === 'queued') return pill('排队中', 'amber');
    return pill('已完成', 'green');
  }

  function render() {
    root.innerHTML = '';
    if (!jobs.some((j) => j.id === selectedId)) selectedId = jobs[0]?.id || null;
    const selected = jobs.find((j) => j.id === selectedId);

    const createCard = el('div', 'wb-card');
    createCard.appendChild(el('div', 'wb-card-title', '新建批量任务'));
    const nameField = el('label', 'wb-field', '任务名称');
    const nameInput = el('input');
    nameInput.placeholder = '例如：各街道 300m/500m 缓冲区';
    nameInput.value = newName;
    nameInput.addEventListener('input', () => { newName = nameInput.value; });
    nameField.appendChild(nameInput);
    createCard.appendChild(nameField);
    const totalField = el('label', 'wb-field', '子任务数量');
    const totalInput = el('input');
    totalInput.type = 'number';
    totalInput.min = '1';
    totalInput.max = '100';
    totalInput.value = String(newTotal);
    totalInput.addEventListener('input', () => { newTotal = Math.max(1, Math.min(100, Number(totalInput.value) || 1)); });
    totalField.appendChild(totalInput);
    createCard.appendChild(totalField);
    const createActions = el('div', 'wb-inline-actions');
    createActions.appendChild(btn('创建并排队', () => {
      const id = `batch-${Date.now()}`;
      jobs.unshift({ id, name: newName.trim() || '未命名批量任务', status: 'queued', done: 0, total: newTotal, concurrency: 2 });
      selectedId = id;
      newName = '';
      ctx.toast('批量任务已创建（演示）');
      render();
    }, { tone: 'primary', small: true }));
    createCard.appendChild(createActions);
    root.appendChild(createCard);

    const sec = section(`批量任务 (${jobs.length})`);
    for (const j of jobs) {
      const card = el('div', `wb-card clickable${j.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', j.name));
      row.appendChild(statusPill(j));
      card.appendChild(row);
      card.appendChild(progress((j.done / j.total) * 100));
      card.appendChild(el('div', 'wb-card-meta', `${j.done}/${j.total} 完成 · 并发 ${j.concurrency}`));
      card.addEventListener('click', () => { selectedId = j.id; render(); });
      sec.appendChild(card);
    }
    root.appendChild(sec);

    if (selected) {
      const detail = section('任务详情');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(kv('进度', `${selected.done} / ${selected.total}`));
      card.appendChild(kv('并发', String(selected.concurrency)));
      card.appendChild(kv('状态', selected.status));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn(selected.status === 'running' ? '暂停' : '启动', () => {
        selected.status = selected.status === 'running' ? 'paused' : 'running';
        ctx.toast(selected.status === 'running' ? '批量任务已启动（演示）' : '批量任务已暂停（演示）');
        render();
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn('推进一个子任务', () => {
        selected.done = Math.min(selected.total, selected.done + 1);
        if (selected.done >= selected.total) selected.status = 'completed';
        render();
      }, { small: true }));
      actions.appendChild(btn('查看结果', () => ctx.openTab('results'), { small: true }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
