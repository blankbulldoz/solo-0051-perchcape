export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位', window:'整个时间窗均不可行'};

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
  const named = [data.pod, data.batch].filter(Boolean);
  const specifics = data.volumes || data.budgets || data.pods || data.nodes || data.values || numbers || named;
  const detail = specifics.length ? specifics : named;
  return `${causes[data.code] || data.code}${detail.length ? ` · ${detail.join(' / ')}` : ''}`;
}

export function candidateLines(candidates) {
  return candidates.map(item => `${item.node}　${item.eligible ? '符合约束' : item.reasons.map(reason).join('；')}`).join('\n');
}

export function rehearsal(root, result) {
  root.replaceChildren();
  if (result.release) combinedNotes(root, result);
  for (const wave of result.waves || []) {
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

function combinedNotes(root, result) {
  const row = put(root, 'li', '', 'release-note');
  if (result.status === 'blocked') {
    put(row, 'strong', `合跑阻断 · ${result.blocker ? reason(result.blocker) : '无可执行起点'}`);
  } else {
    put(row, 'strong', `维护起点定在第 ${result.recommended} 分钟`);
    put(row, 'p', `已约定发布时刻 第 ${result.release.at} 分钟`, 'wave-meta');
  }
  if (result.attempts && result.attempts.length) {
    const details = put(row, 'details', '');
    put(details, 'summary', `起点候选 ${result.attempts.length} 个`);
    for (const attempt of result.attempts) {
      put(details, 'p', `第 ${attempt.minute} 分钟 · ${statusLabel[attempt.status]}${attempt.blocker ? ` · ${reason(attempt.blocker)}` : ''}`, 'wave-meta');
    }
  }
  if (result.conflicts && result.conflicts.length) {
    const details = put(row, 'details', '');
    put(details, 'summary', `同一 Pod 出现在发布与撤离名单 · ${result.conflicts.length} 个`);
    for (const c of result.conflicts) put(details, 'p', `${c.pod} · 批次 ${c.batch} · 发布先行`, 'wave-meta');
  }
  if (result.release_budgets && result.release_budgets.length) {
    const details = put(root, 'details', '');
    put(details, 'summary', '发布替身落位后的预算');
    for (const b of result.release_budgets) put(details, 'p', `${b.budget} · ${b.ready} → ${b.after} · 保底 ${b.minimum}`, 'wave-meta');
  }
}
