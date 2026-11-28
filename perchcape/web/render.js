export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位', driver_unavailable:'节点未安装该卷驱动', mount_slots:'驱动挂载点已满', exclusive_detach:'等待独占卷从原节点解绑', no_mount_point:'永久无可用挂载点', window_exceeded:'预计完工超出维护窗口'};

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
    if (node.mount_limits) {
      const mounts = node.mounts || {};
      const text = Object.entries(node.mount_limits)
        .map(([driver, limit]) => `${driver} ${mounts[driver] || 0}/${limit}`).join(' · ');
      put(row, 'span', `挂载 ${text}`, 'mount-badge');
    }
  }
}

function reason(data) {
  const numbers = Object.entries(data.missing || {}).map(([k,v]) => `${k} ${v}`);
  const specifics = data.volumes || data.budgets || data.pods || data.nodes || data.values
    || (data.volume ? [data.volume] : null) || (data.driver ? [data.driver] : null) || numbers;
  const suffix = specifics.length ? ` · ${specifics.join(' / ')}` : '';
  const waiting = data.temporary ? '（等待后可解除）' : '';
  return `${causes[data.code] || data.code}${suffix}${waiting}`;
}

export function candidateLines(candidates) {
  return candidates.map(item => {
    if (item.eligible) return `${item.node}　符合约束`;
    const tag = item.temporary ? '　〔需等待〕' : '';
    return `${item.node}${tag}　${item.reasons.map(reason).join('；')}`;
  }).join('\n');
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
    for (const wait of wave.waits || []) {
      put(row, 'p', `挂载等待　第 ${wait.minute} → ${wait.until} 分钟 · ${wait.pod} · ${wait.reasons.map(code => causes[code] || code).join(' / ')}`, 'wave-meta');
    }
    for (const move of wave.moves) {
      put(row, 'p', `${move.pod}　${move.from_node} → ${move.to_node}　·　第 ${move.ready_at} 分钟就绪`, 'move');
    }
    if (wave.exclusive_waits && wave.exclusive_waits.length) {
      for (const item of wave.exclusive_waits) {
        put(row, 'p', `独占卷 ${item.volume}　${item.from_node} → ${item.to_node}${item.waiting ? ' · 解绑排队中' : ''}`, 'wave-meta');
      }
    }
    if (wave.retained.length) put(row, 'p', `原机保留 ${wave.retained.join('、')}`, 'wave-meta');
    if (wave.storage_events && wave.storage_events.length) {
      const details = put(row, 'details', '');
      put(details, 'summary', `CSI 挂载/解绑事件（${wave.storage_events.length}）`);
      for (const event of wave.storage_events) {
        const label = event.kind === 'detach' ? '解绑' : '挂载';
        put(details, 'p', `${event.volume} · ${event.driver} · ${event.node} · ${label}第 ${event.minute} 分钟完成`, 'wave-meta');
      }
    }
    if (wave.budgets.length || wave.recovered.length || (wave.storage_recovered || []).length) {
      const details = put(row, 'details', '');
      put(details, 'summary', '可用性预算与回暖证据');
      for (const b of wave.budgets) put(details, 'p', `${b.budget} · ${b.ready} → ${b.after} · 保底 ${b.minimum}`, 'wave-meta');
      for (const event of wave.recovered) put(details, 'p', `${event.pod} 在第 ${event.minute} 分钟回暖`, 'wave-meta');
      for (const event of wave.storage_recovered || []) {
        put(details, 'p', `${event.volume} 在第 ${event.minute} 分钟${event.kind === 'detach' ? '解绑' : '挂载'}完成`, 'wave-meta');
      }
    }
  }
}
