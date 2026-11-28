export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位', node_patching:'节点补丁中', image_arch:'镜像架构不符', component_version:'节点组件代次不符'};
const gateLabel = {image:'需先准备新镜像', component:'需先补齐节点组件', volume:'卷在目标池无可挂载区'};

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

function gateText(gate) {
  if (gate.code === 'image') return `${gateLabel.image} · 容器 ${gate.container} 镜像支持 ${gate.arches.join('/')}，目标池为 ${gate.pool_arch}`;
  if (gate.code === 'component') return `${gateLabel.component} · 容器 ${gate.container} 的 ${gate.component} 接受 ${gate.accepts.join('/')}，池内现有 ${gate.pool_has.join('/') || '无'}`;
  if (gate.code === 'volume') return `${gateLabel.volume} · ${gate.volume} 限 ${gate.zones.join('/')}`;
  return gate.code;
}

function genBlocker(blocker) {
  if (blocker.code === 'compat') return `兼容矩阵未通过 · ${blocker.held.map(h => `${h.workload}（${h.gates.map(gateText).join('；')}）`).join('、')}`;
  if (blocker.code === 'compat_break') return `补丁切断兼容路径 · ${blocker.node} · ${blocker.held.map(h => `${h.workload} 容器 ${h.container} 的 ${h.component} 将变为 ${h.provides}`).join('、')}`;
  if (blocker.code === 'retire_occupied') return `退役节点仍有托管 Pod · ${blocker.node} · ${blocker.pods.join('、')}`;
  if (blocker.code === 'rollback_floor') return `旧池退回余量不足 · 余 CPU ${blocker.margin.cpu} m / 内存 ${blocker.margin.memory} MiB / 槽位 ${blocker.margin.slots}，低于下限 CPU ${blocker.floor.cpu} m / 内存 ${blocker.floor.memory} MiB / 槽位 ${blocker.floor.slots}`;
  if (blocker.code === 'no_placement') return `未找到完整落位 · ${blocker.pod}`;
  return reason(blocker);
}

export function generation(root, result) {
  root.replaceChildren();
  const assess = put(root, 'li', '');
  put(assess, 'strong', '兼容评估 · 哪些可随首批迁走');
  for (const row of result.assessment) {
    for (const pool of row.pools) {
      const gates = pool.gates.map(gateText).join('；');
      const vols = pool.volumes.map(v => `卷 ${v.volume} ${v.ok ? '可挂载' : `不可挂载（限 ${v.zones.join('/')}）`}`).join('；');
      put(assess, 'p', `${row.workload} → ${pool.pool} · ${pool.status === 'ready' ? '可随迁' : '暂留等待'}${gates ? ` · ${gates}` : ''}${vols ? ` · ${vols}` : ''}`, 'wave-meta');
    }
  }
  for (const batch of result.batches) {
    const row = put(root, 'li', '');
    put(row, 'strong', `批次 ${batch.index} · ${statusLabel[batch.status]}`);
    if (batch.minute === null) continue;
    put(row, 'p', `第 ${batch.minute} 分钟 · 等待 ${batch.wait} 分钟`, 'wave-meta');
    if (batch.blocker) {
      put(row, 'p', genBlocker(batch.blocker), 'wave-meta');
      if (batch.blocker.candidates) {
        const details = put(row, 'details', '');
        put(details, 'summary', `已撤销本批试算 · ${batch.blocker.pod}`);
        put(details, 'pre', candidateLines(batch.blocker.candidates));
      }
    }
    for (const step of batch.steps || []) {
      for (const pod of step.pods) {
        put(row, 'p', `${pod.pod}　${pod.from_node} → ${pod.to_node}　·　第 ${pod.ready_at} 分钟就绪`, 'move');
      }
      const budgets = (step.pods || []).flatMap(pod => pod.budgets.map(b => ({...b, pod: pod.pod})));
      if (budgets.length) {
        const details = put(row, 'details', '');
        put(details, 'summary', `可用性预算证据 · ${step.workload}`);
        for (const b of budgets) put(details, 'p', `${b.pod} 滚动时 ${b.budget} · ${b.ready} → ${b.after} · 保底 ${b.minimum}`, 'wave-meta');
      }
    }
    for (const patch of batch.patched || []) {
      put(row, 'p', `补丁 ${patch.node} · ${Object.entries(patch.components).map(([k,v]) => `${k} → ${v}`).join('、')}（当批不可落位）`, 'wave-meta');
    }
    if ((batch.retired || []).length) {
      put(row, 'p', `退役 ${batch.retired.map(entry => entry.retained.length ? `${entry.node}（随退 ${entry.retained.join('、')}）` : entry.node).join('、')}`, 'wave-meta');
    }
    if (batch.margin) {
      put(row, 'p', `旧池余量 · CPU ${batch.margin.cpu} m · 内存 ${batch.margin.memory} MiB · 槽位 ${batch.margin.slots}`, 'wave-meta');
    }
  }
  const tail = put(root, 'li', '');
  put(tail, 'strong', '可退回的旧池余量与暂留');
  put(tail, 'p', `旧池余量 · CPU ${result.rollback_margin.cpu} m · 内存 ${result.rollback_margin.memory} MiB · 槽位 ${result.rollback_margin.slots} · 节点 ${result.rollback_nodes.join('、') || '无'}`, 'wave-meta');
  for (const held of result.held) {
    const gates = held.pools.flatMap(pool => pool.gates.map(gateText)).join('；');
    put(tail, 'p', `暂留 ${held.workload} · ${held.nodes.join('、')}${gates ? ` · ${gates}` : ''}`, 'wave-meta');
  }
}
