export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位'};
const pathLabel = {available:'路径可用', degraded:'部分区可用', broken:'链路中断'};
const pathReason = {zone_blocked:'就绪副本跨区不可达', no_ready:'没有就绪副本'};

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

export function pathSummary(root, paths) {
  root.replaceChildren();
  if (!paths || !paths.summary.length) return;
  const heading = put(root, 'h3', '服务路径 · 断链与回暖证据');
  for (const entry of paths.summary) {
    const line = put(root, 'div', '', 'path-line');
    put(line, 'strong', `${entry.path}　${pathLabel[entry.status]}`);
    const breaks = [];
    if (entry.first_break && entry.first_break.wave === 0) breaks.push(`基线即断 · ${entry.first_break.failed_zones.join('、')}`);
    if (entry.wave_break) breaks.push(`第 ${entry.wave_break.wave} 波首断（第 ${entry.wave_break.minute} 分钟）· ${entry.wave_break.failed_zones.join('、')}`);
    else if (entry.first_break && entry.first_break.wave) breaks.push(`第 ${entry.first_break.wave} 波首断（第 ${entry.first_break.minute} 分钟）· ${entry.first_break.failed_zones.join('、')}`);
    if (entry.healed_at !== null) breaks.push(`第 ${entry.healed_at} 分钟回暖愈合`);
    if (!breaks.length) breaks.push('维护窗口内全程可用');
    put(line, 'span', breaks.join('　·　'), 'wave-meta');
  }
  const details = put(root, 'details', '');
  put(details, 'summary', '逐分钟路径时间线');
  for (const point of paths.trace) {
    const scope = point.wave === 0 ? '基线' : `第 ${point.wave} 波`;
    const text = point.paths.map(row => `${row.path.replace(/^[^/]+\//, '')} ${pathLabel[row.status]}${row.failed_zones.length ? `（${row.failed_zones.join('、')} 断）` : ''}`).join('；');
    put(details, 'p', `第 ${point.minute} 分钟 · ${scope}　${text}`, 'wave-meta');
  }
}

function dependencyLines(row) {
  const lines = [];
  for (const zone of row.zones) {
    lines.push(`${zone.zone}　${zone.status === 'available' ? '可访问' : `断链${zone.caller_ready ? '' : ' · 调用方未就绪'}`}`);
    for (const dep of zone.dependencies) {
      if (dep.satisfied) continue;
      const blocked = dep.workloads.filter(item => item.unreachable.length)
        .map(item => `${item.workload.replace(/^[^/]+\//, '')}: ${item.unreachable.map(pod => pod.replace(/^[^/]+\//, '')).join('、')}`);
      const cold = dep.workloads.filter(item => !item.ready.length).map(item => item.workload.replace(/^[^/]+\//, ''));
      const why = blocked.length ? `${pathReason.zone_blocked}（${blocked.join('；')}）` : `${pathReason.no_ready}（${cold.join('、')}）`;
      lines.push(`　${dep.mode === 'any' ? '备用依赖' : '全在线依赖'} · ${why}`);
    }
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
    if (wave.paths && wave.paths.length) {
      const pathDetails = put(row, 'details', '');
      put(pathDetails, 'summary', `服务路径 · ${wave.paths.filter(item => item.status !== 'available').length} 条受损`);
      for (const path of wave.paths) {
        put(pathDetails, 'p', `${path.path}　${pathLabel[path.status]}`, 'wave-meta');
        for (const line of dependencyLines(path)) put(pathDetails, 'p', line, 'wave-meta');
      }
    }
    if (wave.budgets.length || wave.recovered.length) {
      const details = put(row, 'details', '');
      put(details, 'summary', '可用性预算与回暖证据');
      for (const b of wave.budgets) put(details, 'p', `${b.budget} · ${b.ready} → ${b.after} · 保底 ${b.minimum}`, 'wave-meta');
      for (const event of wave.recovered) put(details, 'p', `${event.pod} 在第 ${event.minute} 分钟回暖`, 'wave-meta');
    }
  }
}
