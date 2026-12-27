import { el, pill, btn, section, kv } from './shared.js';

const STORE_KEY = 'ah-demo-exports';
const BASE = [
  { id: 'exp-100', name: '成都小学缓冲区_20261225.png', format: 'PNG', size: '2.4 MB', status: 'ready', created: '10 分钟前', paper: '屏幕 16:9', dpi: 300 },
  { id: 'exp-099', name: '成都小学可达性_A3.pdf', format: 'PDF', size: '5.1 MB', status: 'ready', created: '昨天', paper: 'A3 横版', dpi: 300 },
  { id: 'exp-098', name: 'schools_buffer_300m.geojson', format: 'GeoJSON', size: '1.2 MB', status: 'ready', created: '昨天', paper: '—', dpi: 0 },
];

function loadExports() {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch (_) { return []; }
}

function saveExports(list) {
  try { localStorage.setItem(STORE_KEY, JSON.stringify(list)); } catch (_) { /* ignore */ }
}

export function mount(root, ctx) {
  let selectedId = null;

  function render() {
    root.innerHTML = '';
    const all = [...loadExports(), ...BASE];
    if (!all.some((e) => e.id === selectedId)) selectedId = all[0]?.id || null;
    const selected = all.find((e) => e.id === selectedId);

    const toolbar = el('div', 'wb-toolbar');
    toolbar.appendChild(el('div', 'wb-card-desc grow', `共 ${all.length} 个导出文件`));
    toolbar.appendChild(btn('＋ 新建导出', () => ctx.openTab('export_layout'), { tone: 'primary', small: true }));
    root.appendChild(toolbar);

    const sec = section(`导出记录 (${all.length})`);
    if (!all.length) sec.appendChild(el('div', 'wb-empty', '暂无导出记录'));
    for (const e of all) {
      const card = el('div', `wb-card clickable${e.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', e.name));
      row.appendChild(pill(e.format, 'blue'));
      row.appendChild(pill('就绪', 'green'));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-meta', `${e.size} · ${e.created}${e.paper && e.paper !== '—' ? ` · ${e.paper}` : ''}`));
      card.addEventListener('click', () => { selectedId = e.id; render(); });
      sec.appendChild(card);
    }
    root.appendChild(sec);

    if (selected) {
      const detail = section('文件详情');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(kv('格式', selected.format));
      card.appendChild(kv('大小', selected.size));
      card.appendChild(kv('纸张', selected.paper || '—'));
      card.appendChild(kv('DPI', selected.dpi ? String(selected.dpi) : '—'));
      card.appendChild(kv('创建时间', selected.created));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('下载', () => {
        const content = JSON.stringify(selected, null, 2);
        const blob = new Blob([content], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${selected.name}.meta.json`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        ctx.toast('已下载导出元数据（演示）');
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn('复制文件名', async () => {
        try { await navigator.clipboard.writeText(selected.name); ctx.toast('已复制文件名'); }
        catch (_) { ctx.toast(selected.name); }
      }, { small: true }));
      if (!BASE.some((b) => b.id === selected.id)) {
        actions.appendChild(btn('删除记录', () => {
          const list = loadExports().filter((e) => e.id !== selected.id);
          saveExports(list);
          selectedId = null;
          ctx.toast('已删除导出记录');
          render();
        }, { small: true, tone: 'danger' }));
      }
      card.appendChild(actions);
      detail.appendChild(card);
      root.appendChild(detail);
    }
  }

  render();
  return { refresh: render };
}
