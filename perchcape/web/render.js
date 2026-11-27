export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
export const rescueLabel = {
  feasible:'可行 · 在上限内', over_quota:'需超出本次报价上限', catalog_infeasible:'目录无法满足',
  not_applicable:'非容量阻断', not_blocked:'原方案未阻断',
};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位', not_feasible:'整机落不下本波全部 Pod', no_sku_capacity:'没有规格的单机能装下汇总缺口', delivery_too_late:'交付晚于阻断波'};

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

function quoteLines(quote) {
  return quote.machines.map(m => `${m.count} × ${m.sku}（${m.zone}）· 单价 ${m.unit_price} · 小计 ${m.subtotal}`).join('\n');
}

export function rescue(root, result) {
  root.replaceChildren();
  const head = put(root, 'div', '', 'rescue-head');
  const badge = put(head, 'span', rescueLabel[result.status] || result.status, 'badge');
  badge.dataset.state = result.status === 'feasible' ? 'completed' : 'blocked';
  if (result.reason) put(root, 'p', result.reason, 'wave-meta');
  if (result.blocker) put(root, 'p', reason(result.blocker), 'wave-meta');

  if (result.deficit_quote) {
    const dq = result.deficit_quote;
    const box = put(root, 'details', '');
    put(box, 'summary', `缺口相加的申请 · ${dq.sku ? `规格 ${dq.sku} · 报价 ${dq.cost}` : '无可用规格'}`);
    const need = `汇总需求 CPU ${dq.demand.cpu} m / 内存 ${dq.demand.memory} MiB / 槽位 ${dq.demand.slots}`;
    put(box, 'p', need, 'wave-meta');
    if (dq.sku) {
      if (dq.feasible) {
        put(box, 'p', '该整机恰好可执行', 'wave-meta');
      } else {
        put(box, 'p', '不可执行 · 缺口相加忽略了卷区与槽位约束', 'wave-meta');
        for (const fail of dq.blockers) {
          put(box, 'p', `${fail.zone} · ${fail.pod} · ${fail.reasons.map(reason).join('；')}`, 'wave-meta');
        }
      }
    }
  }

  if (result.recommendation) {
    const box = put(root, 'details', '');
    box.open = true;
    put(box, 'summary', `最低可行报价 · ${result.recommendation.cost} · ${result.recommendation.machine_count} 台`);
    put(box, 'pre', quoteLines(result.recommendation));
    if (result.budget) {
      const b = result.budget;
      put(box, 'p', b.exceeded > 0 ? `上限 ${b.cap} · 超出 ${b.exceeded}（需超额申请）` : `上限 ${b.cap} · 余量 ${b.remaining}`, 'wave-meta');
    }
    for (const alt of result.alternatives) {
      const more = put(box, 'details', '');
      put(more, 'summary', `备选 · ${alt.cost} · 价差 +${alt.price_delta}`);
      put(more, 'pre', quoteLines(alt));
    }
    const v = result.verification;
    put(box, 'p', `并入试算：${v.status === 'completed' ? `原定波次可走完（第 ${v.end_minute} 分钟）` : '仍未走完'} · ${v.rescue_moves.length} 个替身落到临时节点`, 'wave-meta');
  }

  if (result.diagnosis) {
    const box = put(root, 'details', '');
    box.open = true;
    put(box, 'summary', '目录无法满足的硬缺口');
    const diag = result.diagnosis;
    if (diag.code) put(box, 'p', reason(diag), 'wave-meta');
    for (const lock of diag.volume_locked || []) {
      put(box, 'p', `${lock.pod} 的卷只能落在 ${lock.zones.join('、')}`, 'wave-meta');
    }
    for (const row of diag.zones || []) {
      const miss = Object.entries(row.missing).map(([k, val]) => `${k} 缺 ${val}`).join(' / ');
      if (miss) put(box, 'p', `${row.zone} · 目录上限内仍 ${miss}`, 'wave-meta');
    }
  }
}
