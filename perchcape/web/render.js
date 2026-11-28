export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位', no_borrow_plan:'借用名单内无可行清退组合', impact_cap:'突破服务影响上限'};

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
      if (wave.blocker.attempts) {
        const details = put(row, 'details', '');
        put(details, 'summary', `清退尝试证据 · ${wave.blocker.attempts.length} 项`);
        for (const attempt of wave.blocker.attempts) {
          const targets = attempt.pods.length ? attempt.pods.join('、') : '不清退';
          const extra = attempt.caps ? ` · 上限 ${attempt.caps.join(' / ')}`
            : attempt.pod ? ` · 卡在 ${attempt.pod}` : '';
          put(details, 'p', `${targets}　${causes[attempt.code] || attempt.code}${extra}`, 'wave-meta');
        }
      }
    }
    for (const move of wave.moves) {
      put(row, 'p', `${move.pod}　${move.from_node} → ${move.to_node}　·　第 ${move.ready_at} 分钟就绪`, 'move');
    }
    if (wave.retained.length) put(row, 'p', `原机保留 ${wave.retained.join('、')}`, 'wave-meta');
    if (wave.borrowing && wave.borrowing.status === 'completed') borrowLines(row, wave.borrowing);
    if (wave.budgets.length || wave.recovered.length) {
      const details = put(row, 'details', '');
      put(details, 'summary', '可用性预算与回暖证据');
      for (const b of wave.budgets) put(details, 'p', `${b.budget} · ${b.ready} → ${b.after} · 保底 ${b.minimum}`, 'wave-meta');
      for (const event of wave.recovered) put(details, 'p', `${event.pod} 在第 ${event.minute} 分钟回暖`, 'wave-meta');
    }
  }
}

const impactLabel = {low:'低影响', medium:'中影响', high:'高影响'};

function borrowLines(row, borrow) {
  const details = put(row, 'details', '');
  put(details, 'summary', `紧急借用 · 清退 ${borrow.reclaimed.length} 个副本`);
  for (const item of borrow.reclaimed) {
    put(details, 'p', `${item.pod}　清退自 ${item.node}　·　${impactLabel[item.impact] || item.impact}`
      + `${item.ready ? '　·　暂时失去就绪副本' : ''}`, 'move');
  }
  const freed = borrow.freed.total;
  put(details, 'p', `合计释放 CPU ${freed.cpu} 毫核 · 内存 ${freed.memory} MiB · 槽位 ${freed.slots}`, 'wave-meta');
  for (const [node, amount] of Object.entries(borrow.freed.by_node)) {
    put(details, 'p', `${node} 释放 CPU ${amount.cpu} · 内存 ${amount.memory} · 槽位 ${amount.slots}`, 'wave-meta');
  }
  for (const cap of borrow.caps) {
    put(details, 'p', `${cap.cap} 影响上限 · 就绪 ${cap.ready} → ${cap.after} · 保底 ${cap.minimum}`, 'wave-meta');
  }
  for (const free of borrow.free_after) {
    put(details, 'p', `未占用余量 · ${free.node}　CPU ${free.cpu} · 内存 ${free.memory} · 槽位 ${free.slots}`, 'wave-meta');
  }
}
