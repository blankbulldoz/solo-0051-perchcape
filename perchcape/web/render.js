export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位'};
const decided = {slots:'复制槽', zone:'目标落区', budget:'可用性预算'};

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

export function preparation(root, result) {
  root.replaceChildren();
  const orderRow = put(root, 'li', '');
  put(orderRow, 'strong', '复制顺序');
  for (const task of result.existing) put(orderRow, 'p', `已有 ${task.volume} → ${task.zone} · 第 ${task.finish} 分钟完成 · 槽 ${task.slot}`, 'move');
  for (const task of result.order) put(orderRow, 'p', `${task.volume} → ${task.zone} · 第 ${task.start}–${task.finish} 分钟 · 槽 ${task.slot}`, 'move');
  if (!result.existing.length && !result.order.length) put(orderRow, 'p', '窗口内无需复制。', 'wave-meta');
  const podsRow = put(root, 'li', '');
  put(podsRow, 'strong', '放行时刻');
  if (!result.pods.length) put(podsRow, 'p', '没有依赖复制放行的 Pod。', 'wave-meta');
  for (const pod of result.pods) {
    const line = pod.status === 'ready' ? `${pod.pod} · ${pod.zone} · 第 ${pod.ready_at} 分钟放行`
      : pod.status === 'late' ? `${pod.pod} · ${pod.zone} · 受复制槽限制，最早第 ${pod.earliest} 分钟`
      : pod.decided_by === 'slots' ? `${pod.pod} · 窗口内备不妥 · 受复制槽限制，最早第 ${pod.earliest} 分钟`
      : `${pod.pod} · 无可用目标落区`;
    put(podsRow, 'p', line, 'wave-meta');
  }
  for (const wave of result.waves) {
    const row = put(root, 'li', '');
    put(row, 'strong', `波次 ${wave.index} · ${wave.nodes.join('、')} · ${statusLabel[wave.status]}`);
    if (wave.minute !== null) put(row, 'p', `第 ${wave.minute} 分钟 · 等待 ${wave.wait} 分钟`, 'wave-meta');
    for (const pod of wave.prepared) put(row, 'p', `已备 ${pod.pod} → ${pod.zone}（第 ${pod.ready_at} 分钟）`, 'wave-meta');
    for (const pod of wave.waiting) put(row, 'p', `待备 ${pod.pod} · ${decided[pod.decided_by]}${pod.earliest === null ? '' : ` · 最早第 ${pod.earliest} 分钟`}`, 'wave-meta');
    if (wave.blocker) {
      const tag = wave.decided_by ? ` · 受${decided[wave.decided_by]}限制${wave.earliest === null ? '' : `，最早第 ${wave.earliest} 分钟`}` : '';
      put(row, 'p', reason(wave.blocker) + tag, 'wave-meta');
    }
    for (const move of wave.moves || []) {
      put(row, 'p', `${move.pod}　${move.from_node} → ${move.to_node}　·　第 ${move.ready_at} 分钟就绪`, 'move');
    }
  }
}

export function rehearsal(root, result) {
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
