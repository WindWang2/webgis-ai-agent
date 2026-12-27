import { DEMO, el, pill, btn, section } from './shared.js';

export function mount(root, ctx) {
  const extensions = DEMO.market.map((e) => ({ ...e }));
  let category = 'all';
  let query = '';

  function render() {
    root.innerHTML = '';
    const categories = ['all', ...new Set(extensions.map((e) => e.category))];
    const q = query.trim().toLowerCase();
    const list = extensions.filter((e) => {
      if (category !== 'all' && e.category !== category) return false;
      if (!q) return true;
      return `${e.name} ${e.desc} ${e.category}`.toLowerCase().includes(q);
    });

    const toolbar = el('div', 'wb-toolbar');
    const search = el('input', 'wb-search');
    search.placeholder = '搜索扩展…';
    search.value = query;
    search.addEventListener('input', () => { query = search.value; render(); });
    toolbar.appendChild(search);
    toolbar.appendChild(el('div', 'grow'));
    toolbar.appendChild(btn('刷新市场', () => { ctx.toast('扩展市场已刷新（演示）'); render(); }, { small: true }));
    root.appendChild(toolbar);

    const tabs = el('div', 'wb-tabs');
    for (const c of categories) {
      const b = btn(c === 'all' ? '全部' : c, () => { category = c; render(); }, { small: true });
      b.classList.add('wb-tab');
      if (category === c) b.classList.add('active');
      tabs.appendChild(b);
    }
    root.appendChild(tabs);

    const sec = section(`扩展 (${list.length}) · 已安装 ${extensions.filter((e) => e.installed).length}`);
    if (!list.length) sec.appendChild(el('div', 'wb-empty', '没有匹配的扩展'));
    for (const e of list) {
      const card = el('div', 'wb-card');
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', e.name));
      row.appendChild(pill(`v${e.version}`));
      row.appendChild(pill(e.installed ? '已安装' : '未安装', e.installed ? 'green' : ''));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-desc', e.desc));
      card.appendChild(el('div', 'wb-card-meta', e.category));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn(e.installed ? '卸载' : '安装', () => {
        e.installed = !e.installed;
        ctx.toast(e.installed ? `已安装「${e.name}」（演示）` : `已卸载「${e.name}」（演示）`);
        render();
      }, { small: true, tone: e.installed ? '' : 'primary' }));
      actions.appendChild(btn('查看详情', () => ctx.toast(`${e.name} v${e.version} · ${e.desc}`), { small: true }));
      card.appendChild(actions);
      sec.appendChild(card);
    }
    root.appendChild(sec);
  }

  render();
  return { refresh: render };
}
