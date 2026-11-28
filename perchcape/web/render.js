export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
export const verdictLabel = {kept:'可继承', review:'待复核', broken:'不可继承'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', volume_missing:'引用卷已删除', pod_removed:'Pod 已删除', node_removed:'目标节点已删除', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位'};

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

const amounts = data => Object.entries(data || {}).map(([k,v]) => `${k} ${v}`).join(' / ');

function inheritanceReason(item) {
  return item.shared ? `同期落点共同超出余量 · ${amounts(item.missing)}` : reason(item);
}

export function inheritanceLines(data) {
  const {kept, review, broken} = data.summary;
  const lines = [`落位证据 ${data.evidence.slice(0,16)}… · 整体判定：${verdictLabel[data.status]}（可继承 ${kept} · 待复核 ${review} · 不可继承 ${broken}）`];
  for (const note of data.notes) lines.push(`· ${note}`);
  for (const move of data.moves) {
    lines.push(`${verdictLabel[move.verdict]} · 第 ${move.wave} 波 ${move.pod}　${move.from_node} → ${move.to_node}`);
    for (const item of [...move.proof, ...move.concerns]) lines.push(`　${item}`);
    for (const item of move.reasons) lines.push(`　${inheritanceReason(item)}`);
  }
  for (const item of data.contention) {
    lines.push(`同时冲突 · ${item.node}：${item.moves.join('、')} 共同超出余量 ${amounts(item.missing)}`);
  }
  return lines;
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
