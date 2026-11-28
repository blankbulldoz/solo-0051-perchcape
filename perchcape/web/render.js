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

export function rehearsal(root, result) {  root.replaceChildren();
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

const holdReasons = {sole_ready:'服务仅存的就绪副本', budget:'回迁将跌破可用性预算', no_placement:'原节点暂无安全落位',
  node_unrecoverable:'原节点已确定无法恢复', node_still_closed:'原节点仍未开放'};
const instanceLabel = {original:'原实例', replacement:'替身留存', restored:'回迁新实例'};

export function recovery(root, result) {
  root.replaceChildren();
  for (const step of result.steps) {
    const row = put(root, 'li', '');
    put(row, 'strong', `${step.order}. ${step.pod}　${step.from_node} → ${step.node}`);
    const held = step.budgets.filter(b => b.affected.length);
    const floor = held.length ? `　·　${held.map(b => `${b.budget} ${b.ready} → ${b.after} · 保底 ${b.minimum}`).join('；')}` : '';
    put(row, 'p', `第 ${step.minute} 分钟发起 · 第 ${step.ready_at} 分钟回暖${floor}`, 'move');
  }
  for (const entry of result.retained) {
    put(root, 'li', `${entry.pod} 留在 ${entry.node}（原 ${entry.original_node}）· ${holdReasons[entry.code] || entry.code}`
      + (entry.sole_ready ? ' · 若一并拿掉将中断服务' : ''), 'wave-meta');
  }
}

export function recoverySummary(result) {
  const kept = result.retained.filter(entry => entry.code !== 'node_unrecoverable').length;
  const labels = result.reopened.length ? `已开放 ${result.reopened.join('、')}` : '未开放原节点';
  return `${labels} · 可回迁 ${result.steps.length} 个 · 保留 ${kept} 个替身 · ${result.status === 'completed' ? '全部可逆' : '仅部分可逆'}`;
}

export function recoveryTopology(topology) {
  const lines = topology.replicas.map(item => `${item.pod}　${item.node}　${instanceLabel[item.instance] || item.instance}`
    + `${item.sole_ready ? ' · 仅存就绪' : ''}${item.ready ? '' : ' · 回暖中'}`);
  const drained = topology.drained.length ? `仍关闭：${topology.drained.join('、')}` : '无节点仍关闭';
  return `${drained}\n${lines.join('\n')}`;
}
