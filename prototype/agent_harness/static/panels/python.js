import { DEMO, el, pill, btn, section } from './shared.js';

export function mount(root, ctx) {
  let cells = DEMO.pythonCells.map((c) => ({ ...c }));
  let kernel = 'idle';
  let running = null;

  function fakeOutput(code) {
    if (code.includes('buffer')) return '982 rows · buffer_300 created\n泡桐树小学 ...\n成都市实验小学 ...\n龙江路小学 ...';
    if (code.includes('read_file')) return '982 EPSG:4326';
    if (code.includes('plot') || code.includes('map')) return '<Figure size 640x360>';
    return `执行完成 · ${new Date().toLocaleTimeString('zh-CN', { hour12: false })}`;
  }

  function render() {
    root.innerHTML = '';
    const toolbar = el('div', 'wb-toolbar');
    toolbar.appendChild(pill(`Kernel: ${kernel}`, kernel === 'busy' ? 'blue' : 'green'));
    toolbar.appendChild(el('div', 'grow'));
    toolbar.appendChild(btn('▶ 运行全部', () => {
      kernel = 'busy';
      running = setTimeout(() => {
        cells.forEach((c) => { c.output = fakeOutput(c.code); });
        kernel = 'idle';
        running = null;
        ctx.toast('全部单元已执行（演示）');
        render();
      }, 350);
      render();
    }, { small: true, tone: 'primary' }));
    toolbar.appendChild(btn('↻ 重启 Kernel', () => {
      if (running) clearTimeout(running);
      running = null;
      kernel = 'idle';
      cells.forEach((c) => { c.output = ''; });
      ctx.toast('Kernel 已重启（演示）');
      render();
    }, { small: true }));
    toolbar.appendChild(btn('＋ 添加单元', () => {
      cells.push({ id: `cell-${Date.now()}`, code: '# 新的 Python 单元\nprint("hello gis")', output: '' });
      render();
    }, { small: true }));
    root.appendChild(toolbar);

    const sec = section(`Notebook (${cells.length} 个单元)`);
    cells.forEach((cell, idx) => {
      const card = el('div', 'wb-card');
      const row = el('div', 'wb-card-row');
      row.appendChild(el('span', 'wb-mono', `In [${idx + 1}]`));
      row.appendChild(el('div', 'grow'));
      row.appendChild(btn('运行', () => {
        kernel = 'busy';
        running = setTimeout(() => {
          cell.output = fakeOutput(cell.code);
          kernel = 'idle';
          running = null;
          ctx.toast(`单元 ${idx + 1} 执行完成`);
          render();
        }, 240);
        render();
      }, { small: true, tone: 'primary' }));
      row.appendChild(btn('×', () => {
        cells.splice(idx, 1);
        render();
      }, { small: true, tone: 'danger' }));
      card.appendChild(row);

      const area = el('textarea');
      area.className = 'wb-code';
      area.style.cssText = 'width:100%;min-height:74px;resize:vertical;outline:none;font-family:var(--mono);font-size:11px';
      area.value = cell.code;
      area.spellcheck = false;
      area.addEventListener('input', () => { cell.code = area.value; });
      card.appendChild(area);

      if (cell.output) {
        const out = el('pre', 'wb-code', cell.output);
        out.style.margin = '0';
        card.appendChild(out);
      }
      sec.appendChild(card);
    });
    root.appendChild(sec);

    const actions = el('div', 'wb-inline-actions');
    actions.appendChild(btn('把当前代码发给对话助手', () => {
      const code = cells.map((c) => c.code).join('\n\n');
      ctx.runInChat(`帮我看一下这段 Python 代码并解释它的 GIS 处理结果：\n${code.slice(0, 500)}`);
    }, { small: true }));
    root.appendChild(actions);
  }

  render();
  return { refresh: render };
}
