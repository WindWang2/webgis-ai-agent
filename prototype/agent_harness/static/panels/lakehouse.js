import { DEMO, el, pill, btn, section, kv } from './shared.js';

export function mount(root, ctx) {
  let tab = 'tables';
  let sql = DEMO.lakehouse.query.sql;
  let result = { ...DEMO.lakehouse.query };

  function renderTable(columns, rows) {
    const table = el('table', 'wb-table');
    const thead = el('thead');
    const tr = el('tr');
    for (const c of columns) tr.appendChild(el('th', '', c));
    thead.appendChild(tr);
    table.appendChild(thead);
    const tbody = el('tbody');
    for (const row of rows) {
      const r = el('tr');
      for (const cell of row) r.appendChild(el('td', '', cell));
      tbody.appendChild(r);
    }
    table.appendChild(tbody);
    return table;
  }

  function render() {
    root.innerHTML = '';
    const tabs = el('div', 'wb-tabs');
    for (const [id, label] of [['tables', '数据表'], ['sql', 'SQL 查询'], ['stac', 'STAC 影像']]) {
      const b = btn(label, () => { tab = id; render(); }, { small: true });
      b.classList.add('wb-tab');
      if (tab === id) b.classList.add('active');
      tabs.appendChild(b);
    }
    root.appendChild(tabs);

    if (tab === 'tables') {
      const sec = section(`空间表 (${DEMO.lakehouse.cubes.length})`);
      for (const cube of DEMO.lakehouse.cubes) {
        const card = el('div', 'wb-card');
        const row = el('div', 'wb-card-row');
        row.appendChild(el('div', 'wb-card-title grow', cube.name));
        row.appendChild(pill(cube.kind, 'blue'));
        card.appendChild(row);
        card.appendChild(el('div', 'wb-card-meta', `${cube.rows.toLocaleString()} 行 · ${cube.cols} 列 · ${cube.updated}`));
        const actions = el('div', 'wb-inline-actions');
        actions.appendChild(btn('在对话中查询', () => ctx.runInChat(`查询数据湖表 ${cube.name} 的前 10 行`), { small: true }));
        actions.appendChild(btn('叠加到地图', () => ctx.runInChat(`把数据湖表 ${cube.name} 叠加到地图上`), { small: true }));
        card.appendChild(actions);
        sec.appendChild(card);
      }
      root.appendChild(sec);
      const note = el('div', 'wb-card');
      note.appendChild(el('div', 'wb-card-title', '数据湖目录'));
      note.appendChild(el('div', 'wb-card-desc', '统一管理 GeoParquet、DuckDB 与栅格目录，SQL 查询结果可直接作为地图图层或分析输入。'));
      root.appendChild(note);
    } else if (tab === 'sql') {
      const sec = section('SQL 编辑器');
      const card = el('div', 'wb-card');
      const area = el('textarea');
      area.className = 'wb-code';
      area.style.cssText = 'width:100%;min-height:112px;resize:vertical;outline:none;font-family:var(--mono);font-size:11px';
      area.value = sql;
      area.addEventListener('input', () => { sql = area.value; });
      card.appendChild(area);
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('▶ 运行查询', () => {
        const trimmed = sql.trim().toLowerCase();
        if (trimmed.startsWith('select')) {
          result = { columns: ['name', 'category', 'lon', 'lat'], rows: DEMO.lakehouse.query.rows, sql };
          ctx.toast('查询完成 · 3 行（演示）');
        } else {
          result = { columns: ['status', 'message'], rows: [['ok', '已执行（演示数据）']], sql };
          ctx.toast('语句已执行');
        }
        render();
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn('发送到对话', () => ctx.runInChat(`在数据湖执行查询：${sql.trim()}`), { small: true }));
      card.appendChild(actions);
      sec.appendChild(card);
      root.appendChild(sec);

      const resSec = section('查询结果');
      const resCard = el('div', 'wb-card');
      resCard.style.overflowX = 'auto';
      resCard.appendChild(renderTable(result.columns, result.rows));
      resCard.appendChild(el('div', 'wb-card-meta', `${result.rows.length} 行 · 演示结果`));
      resSec.appendChild(resCard);
      root.appendChild(resSec);
    } else {
      const sec = section(`STAC 影像 (${DEMO.lakehouse.stac.length})`);
      for (const item of DEMO.lakehouse.stac) {
        const card = el('div', 'wb-card');
        const row = el('div', 'wb-card-row');
        row.appendChild(el('div', 'wb-card-title grow', item.id));
        row.appendChild(pill(`云量 ${item.cloud}%`, item.cloud < 10 ? 'green' : 'amber'));
        card.appendChild(row);
        card.appendChild(el('div', 'wb-card-meta', `${item.datetime} · ${item.bbox}`));
        const actions = el('div', 'wb-inline-actions');
        actions.appendChild(btn('叠加到地图', () => ctx.runInChat(`把 Sentinel-2 影像 ${item.id} 叠加到地图上`), { tone: 'primary', small: true }));
        actions.appendChild(btn('查看元数据', () => ctx.toast(`${item.id} · ${item.datetime} · 云量 ${item.cloud}%`), { small: true }));
        card.appendChild(actions);
        sec.appendChild(card);
      }
      root.appendChild(sec);
      const kvCard = el('div', 'wb-card');
      kvCard.appendChild(kv('数据源', 'Sentinel-2 L2A'));
      kvCard.appendChild(kv('时间范围', '2026-11-01 ~ 2026-11-30'));
      kvCard.appendChild(kv('空间范围', '成都及周边'));
      root.appendChild(kvCard);
    }
  }

  render();
  return { refresh: render };
}
