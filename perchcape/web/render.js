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

export function stepLines(walk) {
  const lines = [`起始状态 ${walk.start ? `${walk.start.minute} 分钟 · ${walk.start.replicas.length} 个替身` : '快照原状'} · ${walk.matches ? '与历史结果一致' : '与历史结果存在差异'}`];
  for (const step of walk.steps) {
    const { trial, facts } = step;
    lines.push('', `波次 ${step.index} · ${facts.nodes.join('、')} · ${statusLabel[facts.status]}`);
    if (trial.minute === null) { lines.push('  未执行 · 起始状态保持不变'); continue; }
    lines.push(`  第 ${trial.minute} 分钟 · 阶段 ${trial.stage} · ${trial.committed ? '已提交' : '未提交'}`);
    for (const event of trial.recovered) lines.push(`  回暖 ${event.pod} · 第 ${event.minute} 分钟`);
    for (const reasonRow of trial.blocked ? [trial.blocked] : []) lines.push(`  阻断 ${reason(reasonRow)}`);
    for (const placement of trial.placements) {
      const target = placement.to_node ? `→ ${placement.to_node}` : '无可用落点';
      lines.push(`  第 ${placement.step} 步 ${placement.pod} ${placement.from_node} ${target}`);
      if (!placement.to_node) lines.push(`    ${candidateLines(placement.candidates)}`);
    }
    if (trial.proposed.length) lines.push(`  未提交动作 ${trial.proposed.map(move => `${move.pod} → ${move.to_node}`).join('；')}`);
    if (trial.committed) for (const move of trial.moves) lines.push(`  提交 ${move.pod} ${move.from_node} → ${move.to_node} · 第 ${move.ready_at} 分钟就绪`);
    lines.push(`  续接点 第 ${step.next.minute} 分钟 · 已撤离 ${step.next.drained.join('、') || '无'}`);
  }
  return lines.join('\n');
}
