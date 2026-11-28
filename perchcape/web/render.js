export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
export const operationLabel = {withdraw:'撤回', assert:'补订', added:'新增', removed:'删除', changed:'改字段', replaced:'同名复建'};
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

export function correction(root, record) {
  root.replaceChildren();
  const head = put(root, 'p', '');
  head.append(document.createTextNode('父快照 '));
  put(head, 'code', record.parent.slice(0, 12)).title = record.parent;
  head.append(document.createTextNode(' → 更正子快照 '));
  put(head, 'code', record.snapshot_id.slice(0, 12)).title = record.snapshot_id;
  for (const row of record.impact.objects) {
    const item = put(root, 'p', `${row.kind} · ${row.key} · ${operationLabel[row.operation] || row.operation}`, 'wave-meta');
    if (row.fields && row.fields.length) item.append(document.createTextNode(` · ${row.fields.join('、')}`));
  }
  for (const row of record.impact.capacity) {
    if (!row.free_delta) continue;
    const shift = Object.entries(row.free_delta).filter(([,v]) => v).map(([k,v]) => `${k} ${v > 0 ? '+' : ''}${v}`);
    if (shift.length) put(root, 'p', `容量依据 ${row.node} · 余量 ${shift.join(' / ')}`, 'wave-meta');
  }
  for (const row of record.impact.budgets) {
    put(root, 'p', `预算依据 ${row.budget} · 就绪 ${row.before.ready} → ${row.after.ready} · 保底 ${row.after.minimum}`, 'wave-meta');
  }
  for (const row of record.impact.candidates) {
    if (row.before.join() === row.after.join()) continue;
    put(root, 'p', `${row.pod} 候选 · ${row.before.join('、') || '无'} → ${row.after.join('、') || '无'}`, 'wave-meta');
  }
  for (const row of record.affected) {
    put(root, 'p', `需重新核对 ${row.rehearsal.slice(0, 12)} · ${statusLabel[row.status]} · ${row.relation === 'parent' ? '父快照输入' : '更正后输入'}`, 'wave-meta');
  }
}
