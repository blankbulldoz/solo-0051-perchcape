export const statusLabel = {completed:'可推进', blocked:'已阻断', skipped:'未执行'};
export const axisLabel = {cpu:'CPU', memory:'内存', slots:'槽位'};
const causes = {node_offline:'节点不可用', node_closed:'节点已关闭调度', node_selector:'节点标签不匹配', taints:'缺少污点容忍', volume_zone:'卷不可在该区挂载', resources:'资源余量不足', target_offline:'维护目标已不可用', pinned_pod:'目标含固定 Pod', budget:'可用性预算阻断', no_placement:'未找到完整落位'};
const unit = {cpu:'m', memory:'MiB', slots:''};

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

export function boundSummary(scan) {
  const { summary } = scan;
  return `${scan.scope === 'zone' ? '按区合并' : '逐节点'} · ${summary.targets} 个落点 · ${summary.guarantees} 条有保证范围`
    + ` · ${summary.counterexamples} 条反例`
    + (summary.truncated ? ' · 已达扫描上限，覆盖不完整' : '');
}

function bandNote(band, axis) {
  return `${axisLabel[axis] || axis} 扣除 ${band.from}–${band.to}：${statusLabel[band.status]}`
    + (band.certified ? '（整段由边界试算确认）' : '（抽样点，未整段确认）');
}

function track(row, axis, evidence) {
  const extent = Math.max(1, evidence.extent);
  const rail = put(row, 'div', '', 'bound-track');
  for (const band of evidence.bands) {
    const piece = put(rail, 'span', `${band.from}–${band.to}`, `bound-band ${band.status}${band.certified ? ' certified' : ''}`);
    piece.title = bandNote(band, axis);
    piece.style.left = `${band.from / extent * 100}%`;
    piece.style.width = `${Math.max(0.8, (band.to - band.from + 1) / extent * 100)}%`;
  }
  return rail;
}

function axisRow(parent, axis, evidence, onRehearse) {
  const row = put(parent, 'div', '', 'bound-axis');
  const head = put(row, 'div', '', 'bound-head');
  put(head, 'strong', `${axisLabel[axis]} 余量 ${evidence.extent}${unit[axis] || ''}`);
  if (evidence.guaranteed) {
    const assured = put(head, 'span', `保证 0–${evidence.guaranteed.to}`, 'bound-safe');
    assured.title = `占余量 ${evidence.guaranteed.to} / ${evidence.extent}`;
  } else {
    put(head, 'span', '余量内无保证段', 'bound-unsafe');
  }
  track(row, axis, evidence);
  const clue = evidence.first_counterexample;
  if (clue) {
    const line = put(row, 'p', '', 'bound-clue');
    put(line, 'span', `第一条反例 · ${clue.value} · ${statusLabel[clue.status]} · ${reason(clue.blocker || {code:'—'})}`, 'clue');
    if (clue.budgets.length) {
      put(line, 'span', clue.budgets.map(b => `${b.budget} ${b.ready}→${b.after} 保底 ${b.minimum}`).join('；'), 'wave-meta');
    }
    const again = put(line, 'button', '带回原压力试算', 'subtle');
    again.type = 'button';
    again.title = '以该反例的扣减组合重新运行一次试算';
    again.addEventListener('click', () => onRehearse(clue.pressure, clue.value));
  }
  if (evidence.safe_again.length) {
    put(row, 'p', `更大扣除反而安全：${evidence.safe_again.map(band => `${band.from}–${band.to}`).join('、')}（落点偏好改变）`, 'wave-meta');
  }
  if (!evidence.coverage.complete) {
    put(row, 'p', `已扫描 ${evidence.coverage.to} / ${evidence.extent}，`
      + (evidence.coverage.truncated ? '因达到扫描上限而截断，' : '') + '其余为抽样点。', 'wave-meta');
  }
}

export function bounds(root, scan, onRehearse) {
  root.replaceChildren();
  for (const target of scan.targets) {
    const card = put(root, 'article', '', 'bound-target');
    const head = put(card, 'div', '', 'section-head');
    put(head, 'h3', `${target.name}${target.kind === 'zone' ? ' · 整区' : ''} · ${target.zone}`);
    if (target.sensitive_axis) {
      const sensitive = target.sensitive_axis;
      const text = sensitive.axis === null ? '余量内三轴均未阻断'
        : `最敏感 ${axisLabel[sensitive.axis]} · 至 ${sensitive.value}`;
      put(head, 'span', text, 'badge');
    }
    if (target.skipped) {
      put(card, 'p', `跳过：${causes[target.skipped.code] || target.skipped.code}`, 'wave-meta');
      continue;
    }
    if (target.kind === 'zone') put(card, 'p', `合并扣除 ${target.nodes.join('、')}`, 'wave-meta');
    for (const axis of Object.keys(target.axes)) {
      axisRow(card, axis, target.axes[axis], onRehearse);
    }
  }
}
