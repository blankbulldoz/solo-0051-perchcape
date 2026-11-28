export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位'};
const sideNames = {left:'更正甲', right:'更正乙'};
const outcomeNames = {base:'父版', left:'更正甲', right:'更正乙', merged:'自动合并'};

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

function valueText(value) {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function changeLine(change) {
  const who = {left:'甲', right:'乙', both:'双方'}[change.side];
  if (change.field === null) {
    const what = change.before === null ? '新增' : change.after === null ? '移除' : '更新';
    return `［${who}］${change.kind} ${change.key} · 整对象${what}`;
  }
  return `［${who}］${change.kind} ${change.key} · ${change.field}：${valueText(change.before)} → ${valueText(change.after)}`;
}

function outcomeLine(outcome) {
  if (outcome.status === 'invalid') return `快照不合法 · ${outcome.error}`;
  if (outcome.status === 'unusable') return `计划不可用 · ${outcome.error}`;
  const head = `${statusLabel[outcome.status]} · 第 ${outcome.end_minute} 分钟`;
  if (!outcome.changed) return head;
  if (!outcome.changed.length) return `${head} · 与记录一致`;
  const shifts = outcome.changed.map(wave =>
    `波${wave.index} ${statusLabel[wave.before] || '—'}→${statusLabel[wave.after]}${wave.blocker ? `（${causes[wave.blocker] || wave.blocker}）` : ''}`
  ).join('，');
  return `${head} · ${shifts}`;
}

function impactLine(impact) {
  if (!impact.valid) return `采用后不可行：${impact.problems.join('；')}`;
  const plans = Object.entries(impact.plans || {});
  if (!plans.length) return '采用后对既有计划：无既有计划';
  return `采用后对既有计划：${plans.map(([id, outcome]) => `${id.slice(0,8)} ${outcomeLine(outcome)}`).join('；')}`;
}

export function mergeView(root, preview) {
  root.replaceChildren();
  if (!preview.merged.valid) put(root, 'p', `自动合并候选不合法：${preview.merged.problems.join('；')}`, 'wave-meta');
  const auto = put(root, 'details', '');
  put(auto, 'summary', `自动合并 ${preview.auto.length} 处改动`);
  for (const change of preview.auto) put(auto, 'p', changeLine(change), 'wave-meta');
  for (const plan of preview.plans) {
    const box = put(root, 'details', '');
    put(box, 'summary', `既有计划 ${plan.id.slice(0,12)} · 对各版本波次的影响`);
    for (const [name, outcome] of Object.entries(plan.outcomes)) {
      put(box, 'p', `${outcomeNames[name]} · ${outcomeLine(outcome)}`, 'wave-meta');
    }
  }
  if (!preview.conflicts.length) put(root, 'p', '没有需要取舍的冲突，可直接确认冻结。', 'wave-meta');
  for (const conflict of preview.conflicts) {
    const box = put(root, 'fieldset', '', 'conflict');
    put(box, 'legend', conflict.summary || conflict.id);
    for (const side of ['left', 'right']) {
      const label = put(box, 'label', '', 'side-choice');
      const radio = put(label, 'input', '');
      Object.assign(radio, {type:'radio', name:`merge-${conflict.id}`, value:side});
      radio.dataset.cid = conflict.id;
      label.append(` 采用${sideNames[side]}`);
      put(box, 'p', impactLine(conflict.impact[side]), 'wave-meta');
    }
  }
}
