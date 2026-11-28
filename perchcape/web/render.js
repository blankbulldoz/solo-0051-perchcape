export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
export const emergencyLabel = {
  protected:'高优先级已保住', degraded:'降级运行 · 有未救回项',
  reflowed:'已分阶段回迁', reflow_blocked:'回迁受阻',
};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位', latency_budget:'跨区延迟超过预算', daemon_pod:'守护副本不参与切区', no_emergency_profile:'缺少应急画像', source_zone_still_lost:'故障区尚未恢复'};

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

function emergencyReason(data) {
  const numbers = Object.entries(data.missing || {}).map(([k, v]) => `${k} ${v}`);
  const specifics = data.volumes || data.budgets || data.pods || data.nodes || data.values || numbers;
  return `${causes[data.code] || data.code}${specifics && specifics.length ? ` · ${specifics.join(' / ')}` : ''}`;
}

export function emergency(root, result) {
  root.replaceChildren();
  const cut = result.cutover;
  const overview = put(root, 'div', '', 'emergency-head');
  put(overview, 'strong', `${emergencyLabel[result.status] || result.status}`);
  put(overview, 'span', `故障区 ${result.source_zone} · 受影响 ${result.summary.impacted} · 救回 ${result.summary.rescued} · 未救回 ${result.summary.stranded}`, 'wave-meta');

  const tierBox = put(root, 'details', '');
  put(tierBox, 'summary', '优先级救回次序');
  for (const tier of cut.tiers) {
    put(tierBox, 'p', `优先级 ${tier.priority} · 救回 ${tier.rescued.length}/${tier.pods.length}`
      + (tier.stranded.length ? ` · 未救回 ${tier.stranded.join('、')}` : ''), 'wave-meta');
  }

  for (const move of cut.moves) {
    const line = put(root, 'p', `${move.pod}　${move.from_node} → ${move.to_node}（${move.to_zone}）`
      + ` · 实测 ${move.latency}ms / 预算 ${move.latency_budget}ms · 第 ${move.ready_at} 分钟就绪`, 'move');
    for (const event of move.volume_events || []) {
      put(line, 'span', `　卷 ${event.volume} 临时迁至 ${event.zone}（卸 ${event.detach_minutes} + 挂 ${event.attach_minutes} 分钟）`, 'wave-meta');
    }
  }

  if (cut.abandoned.length) {
    const lost = put(root, 'details', '');
    put(lost, 'summary', `未救回项（${cut.abandoned.length}）`);
    for (const row of cut.abandoned) {
      const codes = (row.reason_codes || [row.reason.code]).map(code => causes[code] || code).join('、');
      put(lost, 'p', `${row.pod} · ${codes}`, 'wave-meta');
      if (row.candidates) {
        for (const cand of row.candidates) {
          put(lost, 'p', `　候选 ${cand.node}（${cand.zone}）：${cand.reasons.map(emergencyReason).join('；')}`, 'wave-meta');
        }
      }
    }
  }

  const reflow = result.reflow;
  const box = put(root, 'details', '');
  if (reflow.reason) {
    put(box, 'summary', `回迁评估 · ${causes[reflow.reason.code] || reflow.reason.code}`);
    put(box, 'p', '故障区未恢复前不生成回迁动作，应急状态不能结束。', 'wave-meta');
  } else {
    put(box, 'summary', `分阶段回迁（${reflow.stages.length} 批）· ${reflow.feasible ? '可完成' : '受阻'}`);
    for (const stage of reflow.stages) {
      const text = stage.moves.length
        ? `第 ${stage.index} 批 · 第 ${stage.minute} 分钟 · ${stage.moves.map(m => m.pod.split('/')[1]).join('、')} 回原区`
        : `第 ${stage.index} 批 · 未提交（${stage.blocked.map(b => emergencyReason(b.reason)).join('；')}）`;
      put(box, 'p', text, 'wave-meta');
    }
  }
  const closure = reflow.closure;
  const end = put(root, 'p', closure.earliest_minute === null
    ? '最早可结束应急：条件未满足（仍有在外副本、待回暖或未救回项）'
    : `最早可结束应急：第 ${closure.earliest_minute} 分钟，全部救回副本回原区并就绪`, 'wave-meta');
  put(end, 'span', '　条件：' + closure.conditions.join('；'), 'wave-meta');
}
