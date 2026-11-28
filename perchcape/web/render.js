export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位', conflict:'同一时刻的观察冲突', failed:'行动报告失败', prerequisite:'缺少前置“创建替身”确认', node_drift:'实际落点与预演不同', time_drift:'实际时间与预演不同'};
export const runbookStatusLabel = {pending:'待填写', in_progress:'进行中', complete:'已全部确认'};
const stepStatusLabel = {pending:'待确认', done:'已确认', failed:'报告失败', conflict:'冲突'};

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

export function findingLines(row) {
  return row.findings.map(code => causes[code] || code).join('；');
}

export function stepLine(row) {
  const where = row.pod ? `${row.pod}　${row.from_node} → ${row.to_node}` : row.node;
  const plan = row.action === 'replacement_ready' ? `预演第 ${row.ready_at} 分钟就绪` : `预演第 ${row.minute} 分钟`;
  const actual = row.actual_node || row.actual_at
    ? `　实际 ${row.actual_node || '—'}${row.actual_at ? ` · ${row.actual_at}` : ''}` : '';
  return `${row.label} · ${where} · ${plan}　${stepStatusLabel[row.status] || row.status}${actual}`;
}

export function recheckLine(row) {
  const who = row.history[row.history.length - 1].reporter;
  return `${row.pod || row.node} · ${row.label} · ${findingLines(row)} · 最新观察 ${who} · ${row.observed_at}`;
}

export function runbookWaves(root, view) {
  root.replaceChildren();
  for (const wave of view.waves) {
    const row = put(root, 'li', '');
    const state = wave.complete ? '本波已确认' : wave.startable ? '可开始 · 待确认' : '等待前一波';
    put(row, 'strong', `第 ${wave.wave} 波 · ${wave.nodes.join('、') || '无目标'} · ${state}`);
    put(row, 'p', `已确认 ${wave.done} / ${wave.total} · 足以开工 ${wave.verified} / ${wave.total}`, 'wave-meta');
    if (wave.blocking.length) put(row, 'p', `阻断 ${wave.blocking.length} 项：${wave.blocking.join('、')}`, 'wave-meta');
    else if (wave.attention.length) put(row, 'p', `待复核 ${wave.attention.length} 项：${wave.attention.join('、')}`, 'wave-meta');
  }
}

export function runbookSteps(root, steps) {
  root.replaceChildren();
  for (const step of steps) {
    const row = put(root, 'p', '', 'wave-meta');
    const item = put(row, 'code', step.id);
    item.title = step.label;
    put(row, 'span', `　${stepLine(step)}`);
    if (step.findings.length) put(row, 'span', `　${findingLines(step)}`);
    if (step.superseded) put(row, 'span', `　已按最新观察覆盖 ${step.superseded} 条较早记录`);
  }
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
