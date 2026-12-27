import { DEMO, el, pill, btn, section, progress, statusTone } from './shared.js';

export function mount(root, ctx) {
  const tasks = DEMO.tasks.map((t) => ({ ...t }));
  let filter = 'all';
  let selectedId = tasks[0]?.id || null;

  const statusLabel = { running: '运行中', queued: '排队中', succeeded: '已完成', failed: '失败', cancelled: '已取消' };

  function render() {
    root.innerHTML = '';
    const counts = { all: tasks.length, running: 0, queued: 0, succeeded: 0, failed: 0 };
    for (const t of tasks) counts[t.status] = (counts[t.status] || 0) + 1;
    const list = tasks.filter((t) => filter === 'all' || t.status === filter);
    if (!list.some((t) => t.id === selectedId)) selectedId = list[0]?.id || null;

    const toolbar = el('div', 'wb-toolbar');
    toolbar.appendChild(btn('＋ 新建任务', () => {
      const id = `task-${Date.now().toString().slice(-3)}`;
      tasks.unshift({ id, name: '新的空间分析任务', type: 'analysis', status: 'queued', progress: 0, started: '刚刚', session: '当前会话' });
      selectedId = id;
      filter = 'all';
      ctx.toast('已创建任务（演示）');
      render();
    }, { tone: 'primary', small: true }));
    toolbar.appendChild(el('div', 'grow'));
    toolbar.appendChild(btn('刷新', () => { ctx.toast('任务列表已刷新'); render(); }, { small: true }));
    root.appendChild(toolbar);

    const tabs = el('div', 'wb-tabs');
    for (const id of ['all', 'running', 'queued', 'succeeded', 'failed']) {
      const b = btn(`${id === 'all' ? '全部' : statusLabel[id]} ${counts[id] || 0}`, () => { filter = id; render(); }, { small: true });
      b.classList.add('wb-tab');
      if (filter === id) b.classList.add('active');
      tabs.appendChild(b);
    }
    root.appendChild(tabs);

    const sec = section(`任务队列 (${list.length})`);
    if (!list.length) sec.appendChild(el('div', 'wb-empty', '当前筛选下没有任务'));
    for (const t of list) {
      const card = el('div', `wb-card clickable${t.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', t.name));
      row.appendChild(pill(statusLabel[t.status] || t.status, statusTone(t.status)));
      card.appendChild(row);
      card.appendChild(progress(t.progress));
      card.appendChild(el('div', 'wb-card-meta', `${t.type} · ${t.started} · ${t.session}`));
      card.addEventListener('click', () => { selectedId = t.id; render(); });
      sec.appendChild(card);
    }
    root.appendChild(sec);

    const selected = tasks.find((t) => t.id === selectedId);
    if (selected) {
      const detail = section('任务详情');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(el('div', 'wb-card-meta', `ID ${selected.id} · 类型 ${selected.type} · 进度 ${selected.progress}%`));
      const actions = el('div', 'wb-inline-actions');
      if (selected.status === 'running' || selected.status === 'queued') {
        actions.appendChild(btn('取消任务', () => {
          selected.status = 'cancelled';
          ctx.toast('任务已取消（演示）');
          render();
        }, { small: true, tone: 'danger' }));
      } else {
        actions.appendChild(btn('重新运行', () => {
          selected.status = 'running';
          selected.progress = 12;
          ctx.toast('已重新提交任务（演示）');
          render();
        }, { small: true, tone: 'primary' }));
      }
      actions.appendChild(btn('查看对话', () => {
        ctx.openTab('chat');
        if (selected.session === '当前会话') ctx.toast('已切换到当前对话');
        else ctx.toast(`该任务来自会话 ${selected.session}`);
      }, { small: true }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
