import { DEMO, el, pill, btn, section } from './shared.js';

export function mount(root, ctx) {
  let query = '';
  let selectedId = DEMO.analysis[0]?.id || null;
  let distance = 300;

  function render() {
    root.innerHTML = '';
    const q = query.trim().toLowerCase();
    const tools = DEMO.analysis.filter((t) => !q || `${t.name} ${t.desc} ${t.params}`.toLowerCase().includes(q));
    if (!tools.some((t) => t.id === selectedId)) selectedId = tools[0]?.id || null;
    const selected = DEMO.analysis.find((t) => t.id === selectedId);

    const toolbar = el('div', 'wb-toolbar');
    const search = el('input', 'wb-search');
    search.placeholder = '搜索空间分析工具…';
    search.value = query;
    search.addEventListener('input', () => { query = search.value; render(); });
    toolbar.appendChild(search);
    root.appendChild(toolbar);

    const sec = section(`空间分析工具 (${tools.length})`);
    if (!tools.length) sec.appendChild(el('div', 'wb-empty', '没有匹配的分析工具'));
    for (const t of tools) {
      const card = el('div', `wb-card clickable${t.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      const iconBox = el('span', '', t.icon);
      iconBox.style.cssText = 'width:26px;height:26px;border-radius:6px;background:var(--accent-soft);color:var(--accent);display:grid;place-items:center;flex:none;font-size:14px';
      row.appendChild(iconBox);
      row.appendChild(el('div', 'wb-card-title grow', t.name));
      row.appendChild(pill(t.params));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-desc', t.desc));
      card.addEventListener('click', () => { selectedId = t.id; render(); });
      sec.appendChild(card);
    }
    root.appendChild(sec);

    if (selected) {
      const detail = section('工具参数');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(el('div', 'wb-card-desc', selected.desc));
      const field = el('label', 'wb-field', '主要参数');
      const input = el('input');
      input.value = selected.id === 'buffer' ? `${distance}m` : selected.params;
      input.addEventListener('input', () => {
        if (selected.id === 'buffer') {
          const m = input.value.match(/\d+/);
          if (m) distance = Number(m[0]);
        }
      });
      field.appendChild(input);
      card.appendChild(field);
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('在对话中运行', () => {
        let prompt = selected.prompt;
        if (selected.id === 'buffer') prompt = `把成都小学 POI 做 ${distance}m 缓冲区`;
        ctx.runInChat(prompt);
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn('查看示例', () => ctx.toast(`示例：${selected.prompt}`), { small: true }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
