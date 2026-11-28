export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
export const proofLabel = {proven:'可证明', refuted:'已证伪'};
const phaseLabel = {before_eviction:'撤离前', warmup:'替身回暖期间'};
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

export function proof(root, result, replay) {
  root.replaceChildren();
  const list = put(root, 'div', '', 'proof-ces');
  if (!result.counterexamples.length) {
    put(list, 'p', '全部探测时点均保持关心服务的最低可用数，且替身均可接管。', 'wave-meta');
  }
  for (const item of result.counterexamples) {
    const card = put(list, 'div', '', 'proof-ce');
    const link = put(card, 'a', `反例 · 第 ${item.minute} 分钟 · 第 ${item.wave} 波${phaseLabel[item.phase]} · ${item.zone} 失效`);
    link.href = `#proof-w${item.wave}-${item.phase}-${item.zone}`;
    put(card, 'p', `受影响服务：${item.services.join('、')}`, 'wave-meta');
    if (item.stranded.length) put(card, 'p', `无法接管：${item.stranded.join('、')}`, 'wave-meta');
    const again = put(card, 'button', '手动压力复现', 'subtle');
    again.type = 'button';
    again.addEventListener('click', () => replay(item));
  }
  for (const probe of result.probes) {
    const section = put(root, 'section', '', 'proof-probe');
    section.id = `proof-w${probe.wave}-${probe.phase}`;
    put(section, 'h3', `第 ${probe.wave} 波 · ${phaseLabel[probe.phase]} · 第 ${probe.minute} 分钟`);
    for (const zone of probe.zones) {
      const row = put(section, 'div', '', 'proof-zone');
      row.id = `proof-w${probe.wave}-${probe.phase}-${zone.zone}`;
      put(row, 'strong', `${zone.zone} · ${zone.holds ? '保持' : '反例'}`);
      const lines = zone.budgets.map(b => `${b.budget} 就绪 ${b.ready} / 保底 ${b.minimum}`);
      if (zone.lost.length) lines.push(`失效副本 ${zone.lost.join('、')}`);
      if (zone.pending_lost.length) lines.push(`回暖中损失 ${zone.pending_lost.join('、')}`);
      if (zone.stranded.length) lines.push(`无法接管 ${zone.stranded.join('、')}`);
      if (zone.recover_at !== null) lines.push(`第 ${zone.recover_at} 分钟完成接管回暖`);
      put(row, 'p', lines.join('；'), 'wave-meta');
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
