import { DEMO, el, pill, btn, section, kv } from './shared.js';

const STORE_KEY = 'ah-demo-exports';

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
  const formats = DEMO.exportLayout.formats.map((f) => ({ ...f }));
  const papers = DEMO.exportLayout.papers;
  const components = DEMO.components.map((c) => ({ ...c, enabled: c.id === 'title' || c.id === 'legend' || c.id === 'scalebar' }));
  let format = 'png';
  let paper = 'screen';
  let dpi = 300;
  let title = '成都小学 300m 缓冲区';
  let subtitle = '成都市 · 教育设施可达性';

  function render() {
    root.innerHTML = '';
    const fmt = formats.find((f) => f.id === format) || formats[0];

    const secLayout = section('导出格式');
    for (const f of formats) {
      const card = el('div', `wb-card clickable${f.id === format ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', f.name));
      row.appendChild(pill(f.id.toUpperCase(), f.id === format ? 'accent' : ''));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-desc', f.desc));
      card.addEventListener('click', () => { format = f.id; render(); });
      secLayout.appendChild(card);
    }
    root.appendChild(secLayout);

    const secPage = section('版面设置');
    const form = el('div', 'wb-card');
    const titleField = el('label', 'wb-field', '地图标题');
    const titleInput = el('input');
    titleInput.value = title;
    titleInput.addEventListener('input', () => { title = titleInput.value; });
    titleField.appendChild(titleInput);
    form.appendChild(titleField);
    const subField = el('label', 'wb-field', '副标题');
    const subInput = el('input');
    subInput.value = subtitle;
    subInput.addEventListener('input', () => { subtitle = subInput.value; });
    subField.appendChild(subInput);
    form.appendChild(subField);

    const paperField = el('label', 'wb-field', '纸张');
    const paperSelect = el('select');
    for (const p of papers) {
      const opt = el('option', '', p.name);
      opt.value = p.id;
      if (p.id === paper) opt.selected = true;
      paperSelect.appendChild(opt);
    }
    paperSelect.addEventListener('change', () => { paper = paperSelect.value; render(); });
    paperField.appendChild(paperSelect);
    form.appendChild(paperField);

    const dpiField = el('label', 'wb-field', '分辨率（DPI）');
    const dpiInput = el('input');
    dpiInput.type = 'number';
    dpiInput.min = '72';
    dpiInput.max = '600';
    dpiInput.value = String(dpi);
    dpiInput.addEventListener('input', () => { dpi = Number(dpiInput.value) || 300; });
    dpiField.appendChild(dpiInput);
    form.appendChild(dpiField);
    root.appendChild(secPage);
    root.appendChild(form);

    const secComp = section('图面组件');
    const compCard = el('div', 'wb-card');
    for (const c of components) {
      const row = el('label', 'wb-card-row');
      row.style.cursor = 'pointer';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = c.enabled;
      cb.addEventListener('change', () => { c.enabled = cb.checked; render(); });
      row.appendChild(cb);
      row.appendChild(el('span', 'wb-card-title grow', c.name));
      compCard.appendChild(row);
    }
    secComp.appendChild(compCard);
    root.appendChild(secComp);

    const secPreview = section('版面预览');
    const preview = el('div', 'wb-card');
    preview.style.cssText = 'min-height:150px;background:linear-gradient(160deg,var(--surface-sunken),var(--surface-raised));border:1px dashed var(--border-default);align-items:center;justify-content:center;text-align:center;padding:16px';
    preview.appendChild(el('div', 'wb-card-title', title || '未命名地图'));
    preview.appendChild(el('div', 'wb-card-desc', subtitle || '—'));
    const activeNames = components.filter((c) => c.enabled).map((c) => c.name);
    preview.appendChild(el('div', 'wb-card-meta', `${fmt.name} · ${papers.find((p) => p.id === paper)?.name || paper} · ${dpi} DPI`));
    preview.appendChild(el('div', 'wb-card-meta', `组件：${activeNames.join(' / ') || '无'}`));
    secPreview.appendChild(preview);
    root.appendChild(secPreview);

    const actions = el('div', 'wb-inline-actions');
    actions.appendChild(btn('生成导出', () => {
      const ext = format === 'png' ? 'png' : format === 'geojson' ? 'geojson' : format;
      const name = `${(title || 'map').replace(/\s+/g, '_')}.${ext}`;
      const record = {
        id: `exp-${Date.now()}`,
        name,
        format: format.toUpperCase(),
        size: format === 'png' ? `${(dpi / 100 * 1.8).toFixed(1)} MB` : '1.2 MB',
        status: 'ready',
        created: '刚刚',
        paper: papers.find((p) => p.id === paper)?.name || paper,
        dpi,
      };
      const list = loadExports();
      list.unshift(record);
      saveExports(list);
      ctx.toast(`已生成 ${name}（演示）`);
      ctx.openTab('exports');
    }, { tone: 'primary' }));
    actions.appendChild(btn('在对话中排版', () => ctx.runInChat(`把当前地图按 ${fmt.name} 导出，标题是「${title}」`), { small: true }));
    root.appendChild(actions);
  }

  render();
  return { refresh: render };
}
