export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
export const reconStatusLabel = {confirmed:'证据充分', partial:'部分可证', deviation_found:'发现偏离'};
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

const reconBuckets = [
  ['confirmed', '已证实一致', 'recon-confirmed'],
  ['deviations', '实际偏离', 'recon-deviation'],
  ['possible', '可能发生', 'recon-possible'],
  ['missing_evidence', '缺证据', 'recon-missing'],
];

function evidenceLine(entry) {
  const refs = entry.evidence.map(id => id.slice(0, 12)).join('、');
  return `${entry.claim}　[证据 ${refs}]`;
}

export function reconciliation(root, report) {
  root.replaceChildren();
  const head = put(root, 'div', '', 'recon-head');
  put(head, 'strong', `案例 ${report.case} · 版本 ${report.version} · ${reconStatusLabel[report.status] || report.status}`);
  const counts = report.counts;
  put(head, 'span', `证实 ${counts.confirmed} · 偏离 ${counts.deviations} · 可能 ${counts.possible} · 缺证 ${counts.missing_evidence}`, 'wave-meta');
  if (report.predecessor) put(root, 'p', `基于上一版 ${report.predecessor.slice(0, 12)} 补交，先前版本保留未改`, 'wave-meta');

  for (const [bucket, title, cls] of reconBuckets) {
    if (!report[bucket].length) continue;
    const section = put(root, 'div', '', `recon-bucket ${cls}`);
    put(section, 'h4', title);
    const list = put(section, 'ul', '');
    for (const entry of report[bucket]) put(list, 'li', evidenceLine(entry));
  }

  const samples = put(root, 'details', '');
  put(samples, 'summary', `采样时间线（${report.samples.length} 份实际快照）`);
  for (const point of report.timeline) {
    const block = put(samples, 'div', '', 'recon-time');
    const stamp = point.timestamp ? `${point.timestamp}（第 ${point.minute} 分钟）` : `第 ${point.minute} 分钟`;
    put(block, 'p', `${stamp} · 快照 ${point.snapshot.slice(0, 12)}${point.note ? ` · ${point.note}` : ''}`, 'wave-meta');
    const rows = put(block, 'ul', '');
    for (const pod of point.pods) {
      const mark = pod.relation === 'same_name_replaced' ? '同名替换'
        : pod.relation === 'moved' ? (pod.matches_plan ? '按计划迁移' : '位置变化')
        : pod.relation === 'unchanged' ? '未变化' : pod.relation;
      put(rows, 'li', `${pod.pod} · ${mark} · 节点 ${pod.node || '—'} · UID ${(pod.uid || '—').slice(0, 24)}`);
    }
  }

  const gaps = put(root, 'details', '');
  put(gaps, 'summary', `观测空档（${report.gaps.length} 段）`);
  for (const gap of report.gaps) {
    put(gaps, 'p', `第 ${gap.from_minute}–${gap.to_minute} 分钟无采样 · ${gap.span_minutes} 分钟 · ${gap.risk_window ? '覆盖预算风险窗口' : '窗口外'}`,
      gap.risk_window ? 'move' : 'wave-meta');
  }
}
