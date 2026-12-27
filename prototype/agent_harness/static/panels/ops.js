import { DEMO, el, pill, btn, section, kv } from './shared.js';

export function mount(root, ctx) {
  const workers = DEMO.ops.workers.map((w) => ({ ...w }));
  const breakers = DEMO.ops.breakers.map((b) => ({ ...b }));
  let refreshedAt = '刚刚';

  function render() {
    root.innerHTML = '';

    const toolbar = el('div', 'wb-toolbar');
    toolbar.appendChild(el('div', 'wb-card-desc grow', `服务健康 · 刷新于 ${refreshedAt}`));
    toolbar.appendChild(btn('刷新状态', () => {
      refreshedAt = '刚刚';
      workers.forEach((w) => { w.heartbeat = w.status === 'busy' ? '1s 前' : '刚刚'; });
      ctx.toast('运维状态已刷新（演示）');
      render();
    }, { tone: 'primary', small: true }));
    root.appendChild(toolbar);

    const healthSec = section('服务健康');
    const grid = el('div', 'wb-grid two');
    for (const h of DEMO.ops.health) {
      const box = el('div', 'wb-metric');
      box.appendChild(el('div', 'label', h.label));
      box.appendChild(el('div', 'value', h.value));
      box.style.borderColor = h.tone === 'green' ? 'var(--accent-border)' : '';
      healthSec.appendChild(box);
    }
    healthSec.appendChild(grid);
    root.appendChild(healthSec);

    const workerSec = section(`Worker (${workers.length})`);
    for (const w of workers) {
      const card = el('div', 'wb-card');
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', w.id));
      row.appendChild(pill(w.status === 'busy' ? '忙碌' : '空闲', w.status === 'busy' ? 'blue' : 'green'));
      card.appendChild(row);
      card.appendChild(kv('当前任务', String(w.jobs)));
      card.appendChild(kv('心跳', w.heartbeat));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('重启 Worker', () => {
        w.status = 'idle';
        w.jobs = 0;
        w.heartbeat = '刚刚';
        ctx.toast(`${w.id} 已重启（演示）`);
        render();
      }, { small: true }));
      card.appendChild(actions);
      workerSec.appendChild(card);
    }
    root.appendChild(workerSec);

    const breakerSec = section('熔断器');
    for (const b of breakers) {
      const card = el('div', 'wb-card');
      const row = el('div', 'wb-card-row');
      row.appendChild(el('div', 'wb-card-title grow', b.name));
      row.appendChild(pill(b.state, b.state === 'closed' ? 'green' : 'amber'));
      card.appendChild(row);
      card.appendChild(kv('失败率', b.failures));
      const actions = el('div', 'wb-inline-actions');
      actions.appendChild(btn('重置熔断器', () => {
        b.state = 'closed';
        b.failures = '0%';
        ctx.toast(`${b.name} 熔断器已重置（演示）`);
        render();
      }, { small: true }));
      card.appendChild(actions);
      breakerSec.appendChild(card);
    }
    root.appendChild(breakerSec);
  }

  render();
  return { refresh: render };
}
