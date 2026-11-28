export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
export const verdictLabel = {
  guaranteed_safe:'保证安全', all_blocked:'所有情形受阻', inconclusive:'证据仍不足',
};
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

const effectText = effect => {
  if (effect.kind === 'node_offline') return `节点不可用 · ${effect.target}`;
  if (effect.kind === 'pod_unready') return `副本失就绪 · ${effect.target}`;
  return `卷落区收窄 · ${effect.target} → ${effect.zones.join(' / ')}`;
};

export function uncertainty(root, result) {
  root.replaceChildren();
  const head = put(root, 'li', '');
  const badge = put(head, 'strong', `关联故障结论 · ${verdictLabel[result.verdict] || result.verdict}`);
  badge.dataset.verdict = result.verdict;
  const enum_ = result.enumeration;
  const bounds = enum_.feasible_worlds;
  const range = enum_.exact ? `${bounds.lower} / ${enum_.total_worlds} 个情形可行`
    : `可行情形 ${bounds.lower}–${bounds.upper} / ${enum_.total_worlds}（仅上下界）`;
  put(head, 'p', `${enum_.exact ? '精确枚举' : '关联场景过大，仅采代表情形'} · 采样 ${enum_.sampled_worlds} 个 · ${range}`, 'wave-meta');

  const faultBox = put(root, 'li', '');
  put(faultBox, 'strong', `关联故障（${result.faults.length}）· 同起同落`);
  for (const fault of result.faults) {
    put(faultBox, 'p', `${fault.name}：${fault.effects.map(effectText).join('；')}`, 'wave-meta');
  }

  const waveBox = put(root, 'li', '');
  put(waveBox, 'strong', '逐波结论');
  for (const wave of result.waves) {
    put(waveBox, 'p', `第 ${wave.index} 波 · ${wave.label} · 状态分布 ${JSON.stringify(wave.outcomes)}`, 'wave-meta');
  }

  const detail = put(root, 'li', '');
  const folded = put(detail, 'details', '');
  put(folded, 'summary', `全部 ${result.worlds.length} 个情形与阻断原因`);
  for (const world of result.worlds) {
    const blockers = world.summary.waves.map(w => w.blocker).filter(Boolean).join(' / ') || '无阻断';
    const active = world.active_faults.length ? world.active_faults.join('、') : '无故障基线';
    put(folded, 'p', `${active} · ${statusLabel[world.summary.status] || world.summary.status} · ${blockers}`, 'wave-meta');
  }
  const gap = put(root, 'li', '');
  put(gap, 'strong', '最值得补采的证据');
  put(gap, 'p', result.evidence_gap, 'wave-meta');
}
