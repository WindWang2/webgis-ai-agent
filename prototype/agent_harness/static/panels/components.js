import { DEMO, el, pill, btn, section } from './shared.js';

export function mount(root, ctx) {
  let components = DEMO.components.map((c) => ({ ...c }));
  let selectedId = components[0]?.id || null;

  function render() {
    root.innerHTML = '';
    const enabled = components.filter((c) => c.enabled);
    const header = el('div', 'wb-toolbar');
    header.appendChild(el('div', 'wb-card-desc grow', `地图组件 ${components.length} 个 · 已启用 ${enabled.length} 个`));
    header.appendChild(btn('全部启用', () => {
      components.forEach((c) => { c.enabled = true; });
      ctx.toast('已启用全部地图组件');
      render();
    }, { small: true }));
    header.appendChild(btn('恢复默认', () => {
      components = DEMO.components.map((c) => ({ ...c }));
      ctx.toast('已恢复默认组件');
      render();
    }, { small: true }));
    root.appendChild(header);

    const preview = section('图面预览');
    const previewCard = el('div', 'wb-card');
    previewCard.style.cssText = 'background:linear-gradient(135deg,var(--surface-sunken),var(--surface-raised));min-height:96px;position:relative';
    previewCard.appendChild(el('div', 'wb-card-title', '成都小学 300m 缓冲区'));
    previewCard.appendChild(el('div', 'wb-card-desc', '成都市 · 教育设施可达性'));
    const chips = el('div', 'wb-inline-actions');
    for (const c of enabled) chips.appendChild(pill(c.name, 'accent'));
    if (!enabled.length) chips.appendChild(el('span', 'wb-muted wb-small', '尚未启用任何组件'));
    previewCard.appendChild(chips);
    preview.appendChild(previewCard);
    root.appendChild(preview);

    const sec = section('组件列表');
    for (const c of components) {
      const card = el('div', `wb-card clickable${c.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', c.name));
      row.appendChild(pill(c.enabled ? '已启用' : '未启用', c.enabled ? 'green' : ''));
      const toggle = btn(c.enabled ? '停用' : '启用', (e) => {
        e.stopPropagation();
        c.enabled = !c.enabled;
        render();
      }, { small: true, tone: c.enabled ? '' : 'primary' });
      toggle.addEventListener('click', (e) => e.stopPropagation());
      row.appendChild(toggle);
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-desc', c.desc));
      card.appendChild(el('div', 'wb-card-meta', `类型 ${c.type}`));
      card.addEventListener('click', () => { selectedId = c.id; render(); });
      sec.appendChild(card);
    }
    root.appendChild(sec);

    const selected = components.find((c) => c.id === selectedId);
    if (selected) {
      const detail = section('组件属性');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(el('div', 'wb-card-desc', selected.desc));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('在对话中调整图面', () => {
        const names = components.filter((c) => c.enabled).map((c) => c.name).join('、') || '无';
        ctx.runInChat(`帮我调整地图图面组件，当前启用：${names}`);
      }, { tone: 'primary', small: true }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
