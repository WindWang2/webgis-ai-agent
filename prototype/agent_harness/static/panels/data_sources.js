import { DEMO, el, pill, btn, section, kv, statusTone } from './shared.js';

export function mount(root, ctx) {
  const sources = DEMO.sources.map((s) => ({ ...s }));
  let type = 'all';
  let query = '';
  let selectedId = sources[0]?.id || null;

  const schemaFor = (src) => {
    if (src.type === 'CSV') return [['name', 'string'], ['category', 'string'], ['lon', 'float'], ['lat', 'float']];
    if (src.type === 'PostGIS') return [['district', 'string'], ['population', 'int'], ['households', 'int'], ['geom', 'geometry']];
    if (src.type === 'COG') return [['band_1', 'float32'], ['crs', 'string'], ['resolution', '30m']];
    return [['name', 'string'], ['address', 'string'], ['district', 'string'], ['geometry', 'Point']];
  };

  function render() {
    root.innerHTML = '';
    const types = ['all', ...new Set(sources.map((s) => s.type))];
    const q = query.trim().toLowerCase();
    const list = sources.filter((s) => {
      if (type !== 'all' && s.type !== type) return false;
      if (!q) return true;
      return `${s.name} ${s.desc} ${s.tags.join(' ')}`.toLowerCase().includes(q);
    });
    if (!list.some((s) => s.id === selectedId)) selectedId = list[0]?.id || null;
    const selected = sources.find((s) => s.id === selectedId);

    const toolbar = el('div', 'wb-toolbar');
    const search = el('input', 'wb-search');
    search.placeholder = '搜索数据源 / 标签…';
    search.value = query;
    search.addEventListener('input', () => { query = search.value; render(); });
    toolbar.appendChild(search);
    toolbar.appendChild(btn('＋ 导入数据', () => {
      const id = `src-${Date.now()}`;
      sources.unshift({ id, name: `新数据源 ${sources.length + 1}`, type: 'GeoJSON', rows: 0, crs: 'EPSG:4326', status: 'ready', owner: '当前项目', updated: '刚刚', tags: ['导入'], desc: '通过对话或文件导入的数据源。' });
      selectedId = id;
      type = 'all';
      query = '';
      ctx.toast('已导入数据源');
      render();
    }, { tone: 'primary', small: true }));
    root.appendChild(toolbar);

    const tabs = el('div', 'wb-tabs');
    for (const t of types) {
      const tab = btn(t === 'all' ? '全部' : t, () => { type = t; render(); }, { small: true });
      tab.classList.add('wb-tab');
      if (type === t) tab.classList.add('active');
      tabs.appendChild(tab);
    }
    root.appendChild(tabs);

    const listSec = section(`数据源 (${list.length})`);
    if (!list.length) listSec.appendChild(el('div', 'wb-empty', '没有匹配的数据源'));
    for (const s of list) {
      const card = el('div', `wb-card clickable${s.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', s.name));
      row.appendChild(pill(s.type, 'blue'));
      row.appendChild(pill(s.status === 'ready' ? '就绪' : '索引中', statusTone(s.status)));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-desc', s.desc));
      card.appendChild(el('div', 'wb-card-meta', `${s.rows ? `${s.rows.toLocaleString()} 行 · ` : ''}${s.crs} · ${s.updated}`));
      card.addEventListener('click', () => { selectedId = s.id; render(); });
      listSec.appendChild(card);
    }
    root.appendChild(listSec);

    if (selected) {
      const detail = section('数据源详情');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(el('div', 'wb-card-desc', selected.desc));
      card.appendChild(kv('类型', selected.type));
      card.appendChild(kv('行数', selected.rows ? selected.rows.toLocaleString() : '—'));
      card.appendChild(kv('坐标系', selected.crs));
      card.appendChild(kv('归属', selected.owner));
      card.appendChild(kv('更新', selected.updated));
      const tags = el('div', 'wb-inline-actions');
      for (const t of selected.tags) tags.appendChild(pill(t));
      card.appendChild(tags);
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('叠加到地图', () => {
        ctx.runInChat(`把「${selected.name}」叠加到地图上`);
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn('数据预览', () => {
        ctx.toast(`预览「${selected.name}」：${selected.rows || 0} 行，${selected.crs}`);
      }, { small: true }));
      actions.appendChild(btn('移除', () => {
        const idx = sources.findIndex((s) => s.id === selected.id);
        if (idx >= 0) sources.splice(idx, 1);
        selectedId = sources[0]?.id || null;
        ctx.toast('已移除数据源');
        render();
      }, { small: true, tone: 'danger' }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);

      const schemaSec = section('字段结构');
      const schemaCard = el('div', 'wb-card');
      for (const [name, typ] of schemaFor(selected)) {
        const row = el('div', 'wb-card-row');
        row.appendChild(el('span', 'wb-mono grow', name));
        row.appendChild(pill(typ));
        schemaCard.appendChild(row);
      }
      schemaSec.appendChild(schemaCard);
      root.appendChild(schemaSec);
    }
  }

  render();
  return { refresh: render };
}
