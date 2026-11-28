export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
export const solveLabel = {solved:'已找到并穷尽验证', infeasible:'确无可行方案', partial:'已达上限 · 有可用方案', unknown:'已达上限 · 暂无方案'};
const solveTone = {solved:'completed', infeasible:'blocked', partial:'partial', unknown:'unknown'};
const detailLabel = {selected:'已选入方案', blocked:'无法完成', possible:'可完成但未选', not_needed:'无需再选', swapped:'其他排法可完成', conflicts_required:'会挡掉必撤批次'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位', deadline:'超出最晚收尾', locked_first_wave:'锁定首波不可推进', required_unreachable:'必撤批次无法完成', no_plan:'搜索空间内无可行波次', search_limit:'求解上限'};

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

export function solveRoot(root, badge, summary, result, telemetry = {}, onWaves) {
  root.replaceChildren();
  badge.dataset.state = result.status;
  badge.textContent = solveLabel[result.status] || result.status;
  summary.replaceChildren();
  if (!result.feasible) {
    put(summary, 'span', result.status === 'infeasible'
      ? `在 ${result.deadline} 分钟窗口内确认没有可行波次。`
      : `搜索在 ${result.search.limits.ms} 毫秒 / ${result.search.limits.steps} 步上限内未找到可行波次，结论未定。`);
    for (const note of result.diagnosis) put(summary, 'span', diagnosisText(note), 'wave-meta');
    return;
  }
  const { plan } = result;
  put(summary, 'span', `第 ${plan.settle_minute} 分钟收尾 · 余量 ${plan.margin} 分钟 · 必撤 ${plan.required.completed}/${plan.required.total} · 可选 ${plan.optional.completed}/${plan.optional.requested}`);
  if (!plan.optional.met) put(summary, 'span', '可选目标未达量', 'wave-meta');
  if (result.status === 'partial') {
    put(summary, 'span', result.search.complete
      ? '上限前已锁定此方案，未证明最优'
      : '上限前已锁定此方案；可选目标尚未凑够，继续求解可能更多', 'wave-meta');
  }
  for (const note of result.diagnosis) put(summary, 'span', diagnosisText(note), 'wave-meta');

  const overview = put(root, 'li', '', 'solve-overview');
  put(overview, 'strong', '必撤完成');
  for (const batch of plan.required.batches) {
    put(overview, 'p', `批次 ${batch.batch} · ${batch.nodes.join('、')} · ${batch.completed ? '已完成' : '未完成'}`, 'wave-meta');
  }
  const optional = put(root, 'li', '', 'solve-overview');
  put(optional, 'strong', `可选完成 · ${plan.optional.completed}/${plan.optional.requested}`);
  for (const row of plan.optional.detail) {
    const parts = [detailLabel[row.status] || row.status, ...(row.blockers || []).map(code => causes[code] || code)];
    put(optional, 'p', `${row.node} · ${parts.join(' · ')}${row.detail ? ` · ${row.detail}` : ''}`, 'wave-meta');
  }
  const windowRow = put(root, 'li', '', 'solve-overview');
  put(windowRow, 'strong', '窗口余量');
  put(windowRow, 'p', `第 ${plan.window.start_minute}–${plan.window.finish_minute} 分钟收尾 · 最晚 ${plan.window.deadline} · 余 ${plan.window.margin} 分钟`, 'wave-meta');
  const measured = telemetry.steps !== undefined ? `${telemetry.steps} 步 · ${telemetry.elapsed_ms} 毫秒` : '步数未归档';
  put(windowRow, 'p', `搜索 ${result.status === 'solved' || result.status === 'infeasible' ? '已穷尽' : '受上限'} · ${measured}`, 'wave-meta');

  const waves = put(root, 'li', '', 'solve-overview');
  put(waves, 'strong', '生成的波次');
  for (const wave of plan.result.waves) {
    put(waves, 'p', `第 ${wave.minute} 分钟 · ${wave.nodes.join('、')} · 等待 ${wave.wait} 分钟 · ${statusLabel[wave.status]}`, 'wave-meta');
  }
  if (onWaves) onWaves(plan.waves);
}

export function diagnosisText(note) {
  if (note.code === 'required_unreachable') {
    const blockers = note.blockers.length ? `（${note.blockers.map(code => causes[code] || code).join(' / ')}）` : '';
    return `必撤批次 ${note.batch} · ${note.nodes.join('、')} 无法完成${blockers}`;
  }
  if (note.code === 'locked_first_wave') {
    const blocker = note.blocker || {};
    const detail = blocker.code === 'deadline' ? `第 ${blocker.minute} 分钟` : reason(blocker);
    return `锁定首波不可推进 · ${detail}`;
  }
  if (note.code === 'no_plan') return '搜索未找到同时满足必撤批次与最晚收尾的波次';
  if (note.code === 'search_limit') return `搜索达到${note.hit === 'time' ? '时间' : '步数'}上限，结论不完整`;
  return note.code;
}

export function solveToneOf(result) {
  return solveTone[result.status] || result.status;
}
