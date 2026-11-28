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

function describeWait(advice) {
  if (advice.placement_only) {
    return '阻断来自落位容量：继续等待不会腾出容量，只有拆波或调整压力预留才可能推进。';
  }
  if (advice.options.length) {
    return advice.waiting_can_help
      ? '已有替身回暖可解锁后续预算；下列方案标注了每组等待与完成时刻。'
      : '无需额外等待，拆波本身即可满足预算与落位。';
  }
  if (advice.reason === 'hard_blocker') {
    return '阻断由故障目标或固定 Pod 引起，拆波无法绕过，需先处理集群状态。';
  }
  return advice.waiting_can_help
    ? '存在回暖解锁点，但在当前新增波次上限内没有形成完整可重试方案。'
    : '在当前新增波次上限内未找到可完整推进的拆法；可放宽上限或调整预算与预留。';
}

export function advicePanel(root, advice, handlers) {
  root.replaceChildren();
  root.hidden = false;
  const head = put(root, 'div', '', 'advice-head');
  const blocked = advice.blocked_wave;
  put(head, 'h3', blocked
    ? `第 ${blocked.index} 波阻断旁的拆波建议 · 上限 +${advice.max_extra_waves} 波`
    : '拆波建议');
  if (blocked) put(head, 'span', reason(blocked.blocker), 'badge');
  put(root, 'p', describeWait(advice), 'wave-meta');

  const meta = put(root, 'p', '', 'wave-meta');
  const facts = [`已冻结前 ${advice.frozen_prefix_size} 波`, `试算 ${advice.trials} 组`];
  if (advice.capped) facts.push('已达试算上限，结果可能不完整');
  if (Object.keys(advice.blocker_counts).length) {
    facts.push('阻断统计 ' + Object.entries(advice.blocker_counts)
      .map(([code, count]) => `${causes[code] || code}×${count}`).join(' / '));
  }
  meta.textContent = facts.join(' · ');

  if (!advice.options.length) {
    put(root, 'p', '没有可完整重试的方案。', 'advice-empty');
    return;
  }

  const list = put(root, 'ol', '', 'advice-list');
  advice.options.forEach((option, rank) => {
    const item = put(list, 'li', '', 'advice-option');
    const title = put(item, 'div', '', 'advice-title');
    put(title, 'strong', `方案 ${rank + 1}　新增 ${option.extra_waves} 波 · 第 ${option.end_minute} 分钟完成`);
    const tags = put(title, 'span', '', 'advice-tags');
    put(tags, 'span', option.node_order_preserved ? '保持节点顺序' : '节点顺序变化',
      option.node_order_preserved ? 'tag tag-ok' : 'tag tag-warn');
    if (option.uses_wait) put(tags, 'span', `新增等待 ${option.added_wait_minutes} 分钟`, 'tag');
    else put(tags, 'span', '无需额外等待', 'tag tag-ok');

    const steps = put(item, 'ol', '', 'advice-steps');
    option.split_into.forEach((group, i) => {
      put(steps, 'li', `新波 ${i + 1}：撤离 ${group.nodes.join('、')} · 波前等待 ${group.wait} 分钟`, 'wave-meta');
    });

    const actions = put(item, 'div', '', 'advice-actions');
    const retry = put(actions, 'button', '用此方案独立预演');
    retry.type = 'button';
    retry.addEventListener('click', () => handlers.retry(option.revised_plan));
    const original = put(actions, 'button', '预演原案对照', 'subtle');
    original.type = 'button';
    original.addEventListener('click', () => handlers.retry(advice.original_plan));
  });
}
