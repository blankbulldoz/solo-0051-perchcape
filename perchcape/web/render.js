export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位'};
const dispositionLabel = {wait_recovery:'先等回暖恢复', change_target:'仍须更换节点落点', no_risk:'本预演未受影响'};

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
    row.dataset.wave = wave.index;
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

function budgetLine(row) {
  const tag = row.shared ? '重叠预算' : '服务预算';
  const state = row.allowed ? '通过' : `拒绝 · ${row.ready} → ${row.after} · 保底 ${row.minimum}`;
  return `${row.budget}（${tag}）${state}`;
}

export function serviceView(root, view, onJump, onRetry) {
  root.replaceChildren();
  const intro = put(root, 'p', `按服务归集同一档案的动作与证据，共 ${view.services.length} 个服务。`, 'summary');
  intro.dataset.role = 'service-intro';
  for (const service of view.services) {
    const card = put(root, 'article', '', 'service-card');
    card.dataset.service = service.service;
    const head = put(card, 'div', '', 'service-head');
    put(head, 'h3', service.service);
    const badge = put(head, 'span', dispositionLabel[service.disposition], 'disposition');
    badge.dataset.disposition = service.disposition;
    put(card, 'p', `期望 ${service.workload.desired} 副本 · 暖机 ${service.workload.warmup} 分钟 · ${service.pods.length} 个托管副本`, 'wave-meta');
    if (service.first_risk) {
      const risk = put(card, 'p', '', 'risk-line');
      put(risk, 'strong', `首个真实风险 · 第 ${service.first_risk.wave} 波（第 ${service.first_risk.minute} 分钟）`);
      put(risk, 'span', ` · ${service.first_risk.budgets.join('、')}`);
      const jump = put(card, 'button', `回到第 ${service.first_risk.wave} 波与备选输入`, 'subtle jump');
      jump.type = 'button';
      jump.dataset.wave = service.first_risk.wave;
      jump.addEventListener('click', () => onJump(service.first_risk.wave, service));
    } else {
      put(card, 'p', '本预演中未出现就绪副本损失。', 'wave-meta');
    }
    const timeline = put(card, 'details', '');
    put(timeline, 'summary', '按波时间线与证据');
    for (const wave of service.waves) {
      const block = put(timeline, 'div', '', 'service-wave');
      block.dataset.wave = wave.index;
      put(block, 'strong', `第 ${wave.index} 波 · ${wave.nodes.join('、')} · ${statusLabel[wave.status]}`);
      for (const move of wave.moves) {
        put(block, 'p', `${move.pod}　${move.from_node} → ${move.to_node}　·　第 ${move.ready_at} 分钟就绪`, 'move');
      }
      for (const event of wave.recovered) {
        put(block, 'p', `${event.pod} 在第 ${event.minute} 分钟回暖`, 'wave-meta');
      }
      for (const row of wave.budgets) put(block, 'p', budgetLine(row), 'wave-meta');
      if (wave.blocker) put(block, 'p', reason(wave.blocker), 'wave-meta');
    }
    const alts = put(card, 'details', '');
    put(alts, 'summary', '备选落点输入（不沿用其他服务建议）');
    for (const choice of service.alternatives) {
      const line = put(alts, 'p', `${choice.pod}　现节点 ${choice.current_node}　可落 ${choice.eligible_nodes.join('、') || '无可用节点'}`, 'wave-meta');
      line.dataset.pod = choice.pod;
    }
    const retry = put(card, 'button', '基于本服务发起重试', 'subtle retry');
    retry.type = 'button';
    retry.addEventListener('click', () => onRetry(service));
  }
}

export function retryForm(root, waves, service) {
  root.replaceChildren();
  waves.forEach((wave, index) => {
    const row = put(root, 'fieldset', '', 'wave-form');
    put(row, 'legend', `波次 ${index + 1}`);
    const nodeInput = put(put(row, 'label', '维护节点'), 'input', '');
    nodeInput.value = wave.nodes.join(' ');
    nodeInput.dataset.field = 'nodes';
    nodeInput.required = true;
    const delay = put(put(row, 'label', '波次前等待 · 分钟'), 'input', '');
    Object.assign(delay, {type: 'number', min: 0, max: 10080, value: wave.wait, required: true});
    delay.dataset.field = 'wait';
    row.dataset.wave = index + 1;
    if (service) row.dataset.service = service.service;
  });
}
