export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位'};

export function put(parent, tag, message, className) {
  const item = document.createElement(tag);
  item.textContent = message;
  if (className) item.className = className;
  parent.append(item);
  return item;
}

export function topology(root, nodes) {
  root.replaceChildren();
  const zones = new Map();
  for (const node of nodes) {
    if (!zones.has(node.zone)) {
      const zone = put(root, 'section', '', 'zone');
      put(zone, 'h3', node.zone);
      zones.set(node.zone, zone);
    }
    const row = put(zones.get(node.zone), 'div', '', 'node');
    put(row, 'strong', node.name);
    put(row, 'span', node.offline ? '不可用' : node.schedulable ? `${node.free.cpu} m` : '停调度');
  }
}

function reason(data) {
  const numbers = Object.entries(data.missing || {}).map(([k,v]) => `${k} ${v}`);
  const specifics = data.volumes || data.budgets || data.pods || data.nodes || data.values || numbers;
  return `${causes[data.code] || data.code}${specifics.length ? ` · ${specifics.join(' / ')}` : ''}`;
}

export function candidateLines(candidates) {
  return candidates.map(item => `${item.node}　${item.eligible ? '符合约束' : item.reasons.map(reason).join('；')}`).join('\n');
}

const dimLabel = {cpu:'CPU 毫核', memory:'内存 MiB', slots:'槽位'};

function topupLine(topup) {
  const parts = Object.entries(topup).map(([node, amounts]) =>
    `${node} ${Object.entries(amounts).map(([k,v]) => `${dimLabel[k] || k} +${v}`).join(' · ')}`);
  return parts.join('　') || '无需补量';
}

function topups(row, data, importSnapshot) {
  const box = put(row, 'div', '', 'topups');
  if (data.budget_blocked.length) put(box, 'p', `窗口内仍受预算卡住：${data.budget_blocked.join('、')}`, 'wave-meta');
  if (data.status === 'hard_zone') {
    put(box, 'p', '硬落区卡住：以下 Pod 增加容量也无法落位', 'wave-meta');
    for (const item of data.stuck) {
      const details = put(box, 'details', '');
      put(details, 'summary', item.pod);
      put(details, 'pre', candidateLines(item.candidates.map(c => ({...c, eligible:false}))));
    }
  } else if (data.status === 'insufficient') {
    put(box, 'p', '给定补量上限内没有可实施的方案，需提高上限或放宽硬约束。', 'wave-meta');
  }
  data.plans.forEach((plan, index) => {
    const details = put(box, 'details', '');
    put(details, 'summary', `方案 ${index + 1} · ${topupLine(plan.topup)}`);
    for (const move of plan.moves) put(details, 'p', `${move.pod}　${move.from_node} → ${move.to_node}　·　第 ${move.ready_at} 分钟就绪`, 'move');
    if (importSnapshot) {
      const button = put(details, 'button', '导入补量快照复跑', 'subtle');
      button.type = 'button';
      button.addEventListener('click', () => importSnapshot(plan.snapshot));
    }
  });
  if (data.truncated) put(box, 'p', '组合过多，仅列出部分方案。', 'wave-meta');
}

export function rehearsal(root, result, importSnapshot) {
  root.replaceChildren();
  for (const wave of result.waves) {
    const row = put(root, 'li', '');
    put(row, 'strong', `${wave.nodes.join('、')} · ${statusLabel[wave.status]}`);
    if (wave.minute === null) continue;
    put(row, 'p', `第 ${wave.minute} 分钟 · 等待 ${wave.wait} 分钟`, 'wave-meta');
    if (wave.blocker) {
      put(row, 'p', reason(wave.blocker), 'wave-meta');
      if (wave.blocker.candidates) {
        const details = put(row, 'details', '');
        put(details, 'summary', `已撤销本波试算 · ${wave.blocker.pod}`);
        put(details, 'pre', candidateLines(wave.blocker.candidates));
      }
      if (wave.blocker.topups) topups(row, wave.blocker.topups, importSnapshot);
    }
    for (const move of wave.moves) {
      put(row, 'p', `${move.pod}　${move.from_node} → ${move.to_node}　·　第 ${move.ready_at} 分钟就绪`, 'move');
    }
    if (wave.retained.length) put(row, 'p', `原机保留 ${wave.retained.join('、')}`, 'wave-meta');
    if (wave.budgets.length || wave.recovered.length) {
      const details = put(row, 'details', '');
      put(details, 'summary', '可用性预算与回暖证据');
      for (const b of wave.budgets) put(details, 'p', `${b.budget} · ${b.ready} → ${b.after} · 保底 ${b.minimum}`, 'wave-meta');
      for (const event of wave.recovered) put(details, 'p', `${event.pod} 在第 ${event.minute} 分钟回暖`, 'wave-meta');
    }
  }
}
