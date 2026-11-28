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

const reasonText = {
  incomplete_coverage: '同时性证据不完整',
  open_ended_evidence: '右端开放、不可外推',
  rebuild_gap: '落在复建间隙',
  reference_gap: '引用未闭合',
};

function rangeText(range) {
  const end = range.open_ended ? '开放（无失效证据）' : `第 ${range.end} 分钟`;
  return `第 ${range.start} 分钟 → ${end}`;
}

export function timeSlices(root, report) {
  root.replaceChildren();
  const head = put(root, 'p', `观测集合 ${report.label} · ${report.fragment_count} 个片段 · `
    + `${report.summary.reliable_count} 个可靠切片 / ${report.summary.candidate_count} 个候选切片`, 'wave-meta');
  if (report.rebuilds.length) {
    const rebuild = put(root, 'details', '');
    put(rebuild, 'summary', `识别到 ${report.rebuilds.length} 处同名复建`);
    for (const item of report.rebuilds) {
      put(rebuild, 'p', `${item.kind}/${item.key}：${item.before} → ${item.after}`
        + `（间隙 第 ${item.gap_start ?? '?'} → 第 ${item.gap_end} 分钟）${item.proven_gap ? ' · 无证据间隙' : ''}`, 'wave-meta');
    }
  }
  for (const slice of report.slices) {
    const card = put(root, 'article', '', `slice-card slice-${slice.status}`);
    const title = put(card, 'div', '', 'slice-head');
    put(title, 'strong', slice.status === 'reliable' ? '可靠切片 · 可复核' : '候选切片 · 暂不可批准维护');
    put(title, 'span', rangeText(slice.range), 'wave-meta');
    put(card, 'p', slice.decision, 'wave-meta');
    if (slice.snapshot) put(card, 'code', `快照摘要 ${slice.snapshot.id.slice(0, 16)}…`, 'slice-id');
    const why = put(card, 'details', '');
    put(why, 'summary', `证据与缺口（${slice.reasons.length ? slice.reasons.map(r => reasonText[r.code] || r.code).join('、') : '无保留'}）`);
    for (const reason of slice.reasons) put(why, 'p', reason.detail, 'wave-meta');
    const versions = put(card, 'details', '');
    put(versions, 'summary', `采用的对象版本（${slice.versions.length}）`);
    for (const version of slice.versions) {
      const until = version.observed_until === null ? '开放' : `至第 ${version.observed_until} 分钟`;
      put(versions, 'p', `${version.kind}/${version.key} · ${version.version.slice(0, 18)}`
        + ` · 生效第 ${version.effective_from} 分钟 · ${until}`, 'wave-meta');
    }
    if (slice.status === 'reliable') {
      const button = put(card, 'button', '冻结为预演输入', 'subtle');
      button.dataset.minute = slice.range.start;
      button.dataset.action = 'freeze-slice';
    }
  }
}
