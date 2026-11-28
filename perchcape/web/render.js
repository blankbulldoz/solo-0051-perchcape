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

const heatStatus = {ready:'窗口可达', at_risk:'窗口存疑', infeasible:'预热前已阻断'};
const skipCauses = {
  window_exceeded:'准备窗口不足', no_cross_throughput:'缺跨区吞吐', no_local_throughput:'缺区内吞吐',
};

export function preheat(root, result) {
  root.replaceChildren();
  const head = put(root, 'div', '', 'heat-head');
  put(head, 'strong', `预热安排 · ${heatStatus[result.status] || result.status}`);
  if (result.window_met === false) put(head, 'span', '原定窗口不达标', 'heat-warn');
  if (result.status === 'infeasible') {
    for (const rec of result.recommendations) put(root, 'p', rec.message, 'wave-meta');
    return;
  }
  const t = result.traffic;
  const meter = put(root, 'div', '', 'heat-meter');
  put(meter, 'p', `维护窗口内跨区拉取：${t.runtime_baseline_cross_mib} → ${t.runtime_preheat_cross_mib} MiB（规避 ${t.runtime_cross_avoided_mib}）`, 'wave-meta');
  put(meter, 'p', `维护窗口内区内拉取：${t.runtime_baseline_local_mib} → ${t.runtime_preheat_local_mib} MiB（规避 ${t.runtime_local_avoided_mib}）`, 'wave-meta');
  put(meter, 'p', `全周期跨区流量：${t.lifecycle_baseline_cross_mib} → ${t.lifecycle_preheat_cross_mib} MiB（净省 ${t.lifecycle_cross_saved_mib}）`, 'wave-meta');
  put(meter, 'p', `回暖结束：第 ${result.timing.baseline_end_minute} → ${result.timing.preheat_end_minute} 分钟`, 'wave-meta');

  const planList = put(root, 'ol', '', 'heat-jobs');
  for (const job of result.schedule) {
    const li = put(planList, 'li', '');
    const tag = job.reason === 'cached' ? '已在本节点缓存 · 近乎零成本' : '预拉';
    put(li, 'p', `${job.node}　${job.image}　·　${tag}`, 'move');
    if (job.reason === 'prepull') {
      put(li, 'p', `跨区 ${job.cross_bytes} MiB · 区内 ${job.local_bytes} MiB · 第 ${job.finish_minute} 分钟完成（窗口 ${job.deadline_minute}）`, 'wave-meta');
    }
  }
  for (const skip of result.skipped) {
    const li = put(planList, 'li', '', 'heat-skip');
    put(li, 'p', `${skip.node}　${skip.image}　·　${skipCauses[skip.reason] || skip.reason}`, 'move');
  }
  const base = put(root, 'details', '');
  put(base, 'summary', `不预热基线 · ${result.baseline.status}`);
  for (const w of result.baseline.waves) {
    put(base, 'p', `波 ${w.index} · ${statusLabel[w.status] || w.status}${w.blocker ? ' · ' + reason(w.blocker) : ''}`, 'wave-meta');
  }
  if (result.recommendations.length) {
    const rec = put(root, 'details', '');
    put(rec, 'summary', '最值得追加的准备');
    for (const item of result.recommendations) put(rec, 'p', item.message, 'wave-meta');
  }
}
