import { DEMO, el, pill, btn, section, kv } from './shared.js';

export function mount(root, ctx) {
  const base = DEMO.results.map((r) => ({ ...r }));
  let query = '';
  let kind = 'all';
  let selectedId = base[0]?.id || null;
  let selectedRow = null;

  function allResults() {
    const artifacts = (ctx.projection?.artifacts || []).map((a) => ({
      id: a.id,
      name: a.name,
      kind: a.kind || 'file',
      rows: a.size || 0,
      metric: a.description || a.ref || '',
      created: '当前会话',
      session: '当前会话',
      artifact: true,
    }));
    const seen = new Set(base.map((r) => r.name));
    return [...base, ...artifacts.filter((a) => !seen.has(a.name))];
  }

  function render() {
    root.innerHTML = '';
    const all = allResults();
    const kinds = ['all', ...new Set(all.map((r) => r.kind))];
    const q = query.trim().toLowerCase();
    const list = all.filter((r) => {
      if (kind !== 'all' && r.kind !== kind) return false;
      if (!q) return true;
      return `${r.name} ${r.metric} ${r.kind}`.toLowerCase().includes(q);
    });
    if (!list.some((r) => r.id === selectedId)) selectedId = list[0]?.id || null;

    const toolbar = el('div', 'wb-toolbar');
    const search = el('input', 'wb-search');
    search.placeholder = '搜索结果…';
    search.value = query;
    search.addEventListener('input', () => { query = search.value; render(); });
    toolbar.appendChild(search);
    toolbar.appendChild(btn('刷新', () => { ctx.toast('结果已刷新'); render(); }, { small: true }));
    root.appendChild(toolbar);

    const tabs = el('div', 'wb-tabs');
    for (const k of kinds) {
      const b = btn(k === 'all' ? '全部' : k, () => { kind = k; render(); }, { small: true });
      b.classList.add('wb-tab');
      if (kind === k) b.classList.add('active');
      tabs.appendChild(b);
    }
    root.appendChild(tabs);

    const sec = section(`分析结果 (${list.length})`);
    if (!list.length) sec.appendChild(el('div', 'wb-empty', '暂无结果'));
    for (const r of list) {
      const card = el('div', `wb-card clickable${r.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', r.name));
      row.appendChild(pill(r.kind, 'blue'));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-desc', r.metric || '—'));
      card.appendChild(el('div', 'wb-card-meta', `${r.created} · ${r.session}`));
      card.addEventListener('click', () => { selectedId = r.id; selectedRow = r; render(); });
      sec.appendChild(card);
    }
    root.appendChild(sec);

    const selected = list.find((r) => r.id === selectedId);
    if (selected) {
      const detail = section('结果详情');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(kv('类型', selected.kind));
      card.appendChild(kv('规模', selected.rows ? `${selected.rows.toLocaleString()} 行 / 要素` : '—'));
      card.appendChild(kv('说明', selected.metric || '—'));
      card.appendChild(kv('来源', selected.session));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('在地图中查看', () => {
        if (selected.id.includes('buffer') || selected.name.includes('缓冲')) ctx.revealMapLayer('buffer_300m');
        else ctx.runInChat(`在地图中查看结果「${selected.name}」`);
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn('在对话中打开', () => ctx.runInChat(`打开分析结果「${selected.name}」并说明它的字段`), { small: true }));
      actions.appendChild(btn('导出 JSON', () => {
        const blob = new Blob([JSON.stringify(selected, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${selected.id.replace(/[^a-z0-9_-]/gi, '_')}.json`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        ctx.toast('已导出结果元数据');
      }, { small: true }));
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
