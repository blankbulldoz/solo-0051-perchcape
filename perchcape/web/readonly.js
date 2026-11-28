import { put, statusLabel, rehearsal } from './render.js';

const el = id => document.getElementById(id);

async function http(route) {
  const response = await fetch(`/api/perchcape/${route}`);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '请求失败');
  return result;
}

function nodes(root, list) {
  root.replaceChildren();
  const zones = new Map();
  for (const node of list) {
    if (!zones.has(node.zone)) {
      const zone = put(root, 'section', '', 'zone');
      put(zone, 'h3', node.zone);
      zones.set(node.zone, zone);
    }
    const row = put(zones.get(node.zone), 'div', '', 'node');
    put(row, 'strong', node.name);
    put(row, 'span', node.schedulable ? '可调度' : '停调度');
  }
}

function showCheck(text) {
  const panel = el('checks');
  panel.hidden = false;
  panel.open = true;
  el('check-result').textContent = text;
}

async function openEvidence(id) {
  const bundle = await http(`rehearsals/${id}/bundle`);
  if (bundle.evidence.id !== id) throw new Error('档案标识与下载内容不一致');
  if (bundle.evidence.inputs.snapshot !== bundle.snapshot.id) throw new Error('档案未绑定随附的原快照');
  const { result } = bundle.evidence;
  nodes(el('nodes'), bundle.snapshot.nodes);
  el('result-badge').dataset.state = result.status;
  el('result-badge').textContent = statusLabel[result.status];
  el('summary').textContent = `第 ${result.end_minute} 分钟 · 已完成 ${result.drained.length} 个节点 · ${result.pending.length} 个替身待回暖`;
  el('binding').textContent = `原快照 ${bundle.snapshot.label} · ${bundle.snapshot.id.slice(0,12)} · 发布 ${bundle.release.slice(0,12)}`;
  rehearsal(el('result'), result);
  el('release-label').textContent = `${bundle.snapshot.label} · ${bundle.release.slice(0,12)}`;
  showCheck(`档案 ${id}\n原快照 ${bundle.snapshot.id}\n状态 ${statusLabel[result.status]}`);
}

async function evidenceList() {
  const target = el('evidence-list');
  target.replaceChildren();
  const { ids, release } = await http('rehearsals');
  el('release-id').textContent = release;
  el('release-id').title = release;
  if (!ids.length) put(target, 'p', '当前发布不包含预演证据。', 'wave-meta');
  for (const id of ids) {
    const row = put(target, 'div', '', 'evidence-row');
    put(row, 'code', id.slice(0, 16)).title = id;
    const open = put(row, 'button', '查看');
    open.addEventListener('click', () => openEvidence(id).catch(err => { el('notice').textContent = err.message; }));
    const bundle = put(row, 'a', '下载原快照与结果');
    bundle.href = `/api/perchcape/rehearsals/${id}/bundle`;
    const evidence = put(row, 'a', '导出合规证据');
    evidence.href = `/api/perchcape/rehearsals/${id}/evidence`;
    const replay = put(row, 'button', '复算确认');
    replay.addEventListener('click', async () => {
      try {
        const result = await http(`rehearsals/${id}/replay`);
        el('replay-result').textContent = `${id.slice(0,16)} · ${result.matches ? '复算与已发布结果一致' : '复算与已发布结果存在差异'}`;
      } catch (err) { el('notice').textContent = err.message; }
    });
  }
}

async function snapshotList() {
  const target = el('snapshots');
  const { ids } = await http('snapshots');
  target.replaceChildren();
  for (const id of ids) {
    const row = put(target, 'div', '', 'evidence-row');
    put(row, 'code', id.slice(0, 16)).title = id;
    const view = put(row, 'button', '读取原快照');
    view.addEventListener('click', async () => {
      try {
        const snapshot = await http(`snapshots/${id}`);
        showCheck(`快照 ${snapshot.id}\n标记 ${snapshot.label} · 节点 ${snapshot.nodes.length} · Pod ${snapshot.pods.length}`);
        nodes(el('nodes'), snapshot.nodes);
      } catch (err) { el('notice').textContent = err.message; }
    });
  }
}

Promise.all([http('release'), evidenceList(), snapshotList()]).then(([status]) => {
  el('release-label').textContent = `已核对发布 ${status.release.slice(0,12)} · 只读`;
  el('release-label').title = status.release;
}).catch(err => {
  el('notice').textContent = err.message;
});
