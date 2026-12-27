import { DEMO, el, pill, btn, section, kv } from './shared.js';

export function mount(root, ctx) {
  const models = DEMO.models.map((m) => ({ ...m, nodes: [...m.nodes] }));
  let selectedId = models[0]?.id || null;
  let newNode = '';

  function render() {
    root.innerHTML = '';
    if (!models.some((m) => m.id === selectedId)) selectedId = models[0]?.id || null;
    const selected = models.find((m) => m.id === selectedId);

    const toolbar = el('div', 'wb-toolbar');
    toolbar.appendChild(el('div', 'wb-card-desc grow', `模型 ${models.length} 个`));
    toolbar.appendChild(btn('＋ 新建模型', () => {
      const id = `model-${Date.now()}`;
      models.unshift({ id, name: '未命名模型', nodes: ['数据输入'], status: 'draft' });
      selectedId = id;
      ctx.toast('已创建模型（演示）');
      render();
    }, { tone: 'primary', small: true }));
    root.appendChild(toolbar);

    const listSec = section('模型列表');
    for (const m of models) {
      const card = el('div', `wb-card clickable${m.id === selectedId ? ' active' : ''}`);
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', m.name));
      row.appendChild(pill(m.status === 'published' ? '已发布' : '草稿', m.status === 'published' ? 'green' : 'amber'));
      card.appendChild(row);
      card.appendChild(el('div', 'wb-card-meta', `${m.nodes.length} 个节点`));
      card.addEventListener('click', () => { selectedId = m.id; render(); });
      listSec.appendChild(card);
    }
    root.appendChild(listSec);

    if (selected) {
      const detail = section('模型编排');
      const card = el('div', 'wb-card');
      card.appendChild(el('div', 'wb-card-title', selected.name));
      card.appendChild(kv('状态', selected.status === 'published' ? '已发布' : '草稿'));
      card.appendChild(kv('节点数', String(selected.nodes.length)));
      const pipeline = el('div', 'wb-inline-actions');
      selected.nodes.forEach((node, idx) => {
        const chip = el('span', 'wb-pill blue', `${idx + 1}. ${node}`);
        chip.style.cssText = 'padding:3px 8px;gap:6px';
        const up = el('button', '', '↑');
        up.title = '前移';
        up.style.cssText = 'border:none;background:none;color:inherit;padding:0;cursor:pointer';
        up.addEventListener('click', (e) => {
          e.stopPropagation();
          if (idx === 0) return;
          [selected.nodes[idx - 1], selected.nodes[idx]] = [selected.nodes[idx], selected.nodes[idx - 1]];
          render();
        });
        const del = el('button', '', '×');
        del.title = '删除节点';
        del.style.cssText = 'border:none;background:none;color:inherit;padding:0;cursor:pointer';
        del.addEventListener('click', (e) => {
          e.stopPropagation();
          selected.nodes.splice(idx, 1);
          render();
        });
        chip.appendChild(up);
        chip.appendChild(del);
        pipeline.appendChild(chip);
        if (idx < selected.nodes.length - 1) pipeline.appendChild(el('span', 'wb-muted', '→'));
      });
      card.appendChild(pipeline);
      card.appendChild(el('div', 'wb-card-desc', '节点按从左到右顺序执行，可在对话中让助手调整模型结构。'));

      const addRow = el('div', 'wb-toolbar');
      const input = el('input', 'wb-search');
      input.placeholder = '添加节点，例如：空间连接';
      input.value = newNode;
      input.addEventListener('input', () => { newNode = input.value; });
      addRow.appendChild(input);
      addRow.appendChild(btn('添加', () => {
        const name = (newNode || input.value).trim();
        if (!name) return;
        selected.nodes.push(name);
        newNode = '';
        render();
      }, { small: true }));
      card.appendChild(addRow);

      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('在对话中运行', () => {
        ctx.runInChat(`运行模型「${selected.name}」，节点：${selected.nodes.join(' → ')}`);
      }, { tone: 'primary', small: true }));
      actions.appendChild(btn(selected.status === 'published' ? '转为草稿' : '发布模型', () => {
        selected.status = selected.status === 'published' ? 'draft' : 'published';
        ctx.toast(selected.status === 'published' ? '模型已发布（演示）' : '模型已转为草稿');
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
