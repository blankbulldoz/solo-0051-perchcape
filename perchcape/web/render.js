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
    const overlap = node.overlaps || [];
    const cases = (node.commitments || []).map(item => item.case);
    if (overlap.length) {
      const note = put(row, 'span', `承诺重叠 ${overlap.map(o => `${o.start}–${o.end} 分钟 · ${o.cases.join('、')}`).join('；')}`, 'commitment-note overlap-note');
      note.style.gridColumn = '1 / -1';
    } else if (cases.length) {
      const note = put(row, 'span', `维护承诺 ${cases.join('、')} · 第 ${node.minute} 分钟生效`, 'commitment-note');
      note.style.gridColumn = '1 / -1';
    }
  }
}

export function commitmentLines(nodes, moment) {
  const lines = [];
  for (const node of nodes) {
    if (!node.commitments && !node.withdrawn_commitments?.length) continue;
    const active = (node.commitments || []).map(item => `${item.case} [${item.start},${item.end}) cpu${item.reserve.cpu}/mem${item.reserve.memory}/槽${item.reserve.slots}`);
    if (active.length) lines.push(`${node.name}　第 ${moment} 分钟生效：${active.join('；')}`);
    for (const item of node.withdrawn_commitments || []) lines.push(`${node.name}　已撤回（不占余量）：${item.case} [${item.start},${item.end})`);
    for (const range of node.overlaps || []) lines.push(`${node.name}　重叠区间 [${range.start},${range.end}) · 案子 ${range.cases.join('、')}`);
  }
  return lines.length ? lines.join('\n') : '该时刻没有生效的维护承诺，余量按原静态预留遍历。';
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
      if (wave.blocker.commitment_overlaps) {
        const overlap = put(row, 'details', '');
        put(overlap, 'summary', '阻断时刻生效的维护承诺与重叠');
        for (const item of wave.blocker.commitment_overlaps) {
          const ranges = item.overlaps.length
            ? item.overlaps.map(o => `[${o.start},${o.end}) ${o.cases.join('、')}`).join('；')
            : '无区间重叠';
          put(overlap, 'p', `${item.node} · 案子 ${item.cases.join('、')} · ${ranges}`, 'wave-meta');
        }
      }
      if (wave.blocker.candidates) {
        const details = put(row, 'details', '');
        put(details, 'summary', `已撤销本波试算 · ${wave.blocker.pod}`);
        put(details, 'pre', candidateLines(wave.blocker.candidates));
      }
    }
    if (wave.commitments) {
      const panel = put(row, 'details', '');
      put(panel, 'summary', `维护承诺诊断 · 第 ${wave.minute} 分钟`);
      for (const item of wave.commitments) {
        const tag = item.target ? '撤离目标' : '承接节点';
        put(panel, 'p', `${item.node}（${tag}）· 生效案子 ${item.cases.join('、') || '无'}`, 'wave-meta');
        for (const range of item.overlaps) {
          put(panel, 'p', `重叠区间 [${range.start},${range.end}) · ${range.cases.join('、')}`, 'wave-meta');
        }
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
