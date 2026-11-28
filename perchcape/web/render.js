export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行', inherited:'已继承', dropped:'已放弃', held:'待处置'};
export const originLabel = {previous:'沿用上次方案', planned:'本次新算'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', target_absent:'新快照中没有维护目标', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位', node_absent:'节点已从快照消失', node_unknown:'旧预演未记录该节点', node_replaced:'同名节点已重建', managed_pods_present:'节点上仍有托管 Pod', pod_absent:'Pod 已不存在', still_on_source:'Pod 仍在原节点', wrong_node:'Pod 不在预测落点', mode_changed:'Pod 模式已变化', owner_changed:'Pod 归属已变化'};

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

export function rehearsal(root, result) {
  root.replaceChildren();
  for (const wave of result.waves) {
    const row = put(root, 'li', '');
    const origin = wave.origin && wave.origin !== 'planned' ? ` · ${originLabel[wave.origin]}` : '';
    put(row, 'strong', `${wave.nodes.join('、')} · ${statusLabel[wave.status]}${origin}`);
    if (wave.minute === null) {
      if (wave.status === 'inherited') put(row, 'p', '沿用上次已验证的撤离，不再重新计划。', 'wave-meta');
      continue;
    }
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
      if (move.inherited) {
        const drift = move.drift && move.drift.length ? ` · 实测差异 ${move.drift.join('/')}` : '';
        put(row, 'p', `${move.pod}　已在 ${move.to_node}${move.ready ? ' · 就绪' : ' · 未就绪'}${drift}`, 'move');
      } else {
        put(row, 'p', `${move.pod}　${move.from_node} → ${move.to_node}　·　第 ${move.ready_at} 分钟就绪`, 'move');
      }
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
