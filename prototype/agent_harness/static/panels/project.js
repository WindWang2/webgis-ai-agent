import { DEMO, el, pill, btn, section, kv } from './shared.js';

export function mount(root, ctx) {
  const projects = DEMO.projects.map((p) => ({ ...p }));
  let filter = 'all';
  let query = '';
  let selectedId = projects[0]?.id || null;

  function visible() {
    const q = query.trim().toLowerCase();
    return projects.filter((p) => {
      if (filter === 'active' && p.status !== 'active') return false;
      if (filter === 'archived' && p.status !== 'archived') return false;
      if (!q) return true;
      return `${p.name} ${p.desc}`.toLowerCase().includes(q);
    });
  }

  function render() {
    root.innerHTML = '';
    const list = visible();
    if (!list.some((p) => p.id === selectedId)) selectedId = list[0]?.id || null;
    const selected = projects.find((p) => p.id === selectedId);

    const toolbar = el('div', 'wb-toolbar');
    const search = el('input', 'wb-search');
    search.placeholder = '搜索项目…';
    search.value = query;
    search.addEventListener('input', () => { query = search.value; render(); });
    toolbar.appendChild(search);
    toolbar.appendChild(btn('＋ 新建项目', () => {
      const id = `proj-${Date.now()}`;
      projects.unshift({ id, name: '未命名项目', role: 'owner', datasets: 0, workflows: 0, updated: '刚刚', status: 'active', desc: '从对话或数据面板开始搭建新的空间分析项目。' });
      selectedId = id;
      filter = 'all';
      query = '';
      ctx.toast('已创建项目');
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
    metrics.appendChild(metric('项目', String(projects.length), `${projects.filter((p) => p.status === 'active').length} 个进行中`));
    metrics.appendChild(metric('数据集', String(projects.reduce((n, p) => n + p.datasets, 0)), '跨项目复用'));
    root.appendChild(metrics);

    const tabs = el('div', 'wb-tabs');
    for (const [id, label] of [['all', '全部'], ['active', '进行中'], ['archived', '已归档']]) {
      const tab = btn(label, () => { filter = id; render(); }, { tone: filter === id ? 'primary' : '', small: true });
      tab.classList.add('wb-tab');
      if (filter === id) tab.classList.add('active');
      tabs.appendChild(tab);
    }
    root.appendChild(tabs);

    const listSec = section(`项目列表 (${list.length})`);
    if (!list.length) listSec.appendChild(el('div', 'wb-empty', '没有匹配的项目'));
    for (const p of list) {
      const card = el('div', `wb-card clickable${p.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', p.name));
      row.appendChild(pill(p.role, p.role === 'owner' ? 'accent' : p.role === 'editor' ? 'blue' : ''));
      row.appendChild(pill(p.status === 'active' ? '进行中' : '已归档', p.status === 'active' ? 'green' : 'amber'));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-desc', p.desc));
      card.appendChild(el('div', 'wb-card-meta', `${p.datasets} 数据集 · ${p.workflows} 工作流 · 更新于 ${p.updated}`));
      card.addEventListener('click', () => { selectedId = p.id; render(); });
      listSec.appendChild(card);
    }
    root.appendChild(listSec);

    if (selected) {
      const detail = section('项目详情');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(el('div', 'wb-card-desc', selected.desc));
      card.appendChild(kv('角色', selected.role));
      card.appendChild(kv('状态', selected.status === 'active' ? '进行中' : '已归档'));
      card.appendChild(kv('数据集', String(selected.datasets)));
      card.appendChild(kv('工作流', String(selected.workflows)));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('在对话中继续', () => {
        ctx.runInChat(`继续「${selected.name}」项目，先看看当前数据情况`);
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn(selected.status === 'active' ? '归档' : '恢复', () => {
        selected.status = selected.status === 'active' ? 'archived' : 'active';
        selected.updated = '刚刚';
        ctx.toast(selected.status === 'active' ? '项目已恢复' : '项目已归档');
        render();
      }, { small: true }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
