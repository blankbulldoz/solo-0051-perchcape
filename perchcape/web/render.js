export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位'};
const volume = name => name.includes('/') ? name.split('/')[1] : name;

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

export function changeLines(changes) {
  return changes.map(item => `${volume(item.volume)} 允许在 ${item.zone}${item.pods && item.pods.length ? `（解锁 ${item.pods.join('、')}）` : ''}`);
}

function suggestion(parent, storage, onVerify) {
  const { recommended, alternatives, minimal_changes: width, unreachable, policy } = storage;
  if (!recommended) {
    const skip = policy && (policy.truncated || !policy.complete)
      ? '试算上限内未找到能让整波落位的存储授权。'
      : `放宽存储授权也无法让该波落位${unreachable.pods.length ? `：${unreachable.pods.join('、')}` : ''}。`;
    put(parent, 'p', skip, 'wave-meta');
  } else {
    const head = put(parent, 'div', '', 'advice');
    const current = recommended.authorizations.length - recommended.changes.length;
    const scope = current ? `${width} 项新增存储变更（另含已生效 ${current} 项）` : `${width} 项存储变更可解锁本波`;
    put(head, 'strong', scope);
    for (const line of changeLines(recommended.changes)) put(head, 'p', line, 'wave-meta');
    put(head, 'p', `试算落点 ${recommended.targets.join('、')} · ${recommended.unlocked.join('、')}`, 'wave-meta');
    if (onVerify) {
      const verify = put(head, 'button', '按此授权复算本波');
      verify.type = 'button';
      verify.addEventListener('click', () => onVerify(recommended.authorizations, verify));
    }
    for (const [index, option] of alternatives.entries()) {
      const more = put(parent, 'details', '');
      put(more, 'summary', `等价备选 ${index + 1} · ${option.targets.join('、')}`);
      for (const line of changeLines(option.changes)) put(more, 'p', line, 'wave-meta');
    }
    if (policy && (policy.capped || policy.truncated)) {
      put(parent, 'p', policy.truncated ? '组合空间超出试算上限，建议可能不是全局最少。' : '等价备选未全部列出。', 'wave-meta');
    }
  }
  if (unreachable.nodes.length) {
    const details = put(parent, 'details', '');
    put(details, 'summary', `放宽卷也无法使用的目标 · ${unreachable.total_nodes} 个节点`);
    for (const row of unreachable.nodes) {
      const why = row.reasons.map(reason).join('；');
      put(details, 'p', `${row.node}（${row.zone}）· ${row.pods.join('、')} · ${why}`, 'wave-meta');
    }
  }
}

export function rehearsal(root, result, onVerify) {
  root.replaceChildren();
  for (const wave of result.waves) {
    const row = put(root, 'li', '');
    put(row, 'strong', `${wave.nodes.join('、')} · ${statusLabel[wave.status]}`);
    if (wave.minute === null) continue;
    put(row, 'p', `第 ${wave.minute} 分钟 · 等待 ${wave.wait} 分钟`, 'wave-meta');
    if (wave.blocker) {
      put(row, 'p', reason(wave.blocker), 'wave-meta');
      if (wave.blocker.applied) {
        put(row, 'p', `已按授权 ${changeLines(wave.blocker.applied).join('；')} 试算`, 'wave-meta');
      }
      if (wave.blocker.storage) {
        const details = put(row, 'details', '');
        details.open = true;
        put(details, 'summary', '能解锁本波的最少存储变更');
        suggestion(details, wave.blocker.storage, onVerify);
      }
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
