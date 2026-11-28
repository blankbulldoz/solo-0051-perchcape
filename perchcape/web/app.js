import { put, statusLabel, topology, candidateLines, rehearsal } from './render.js';

const el = id => document.getElementById(id);
const words = value => value.trim().split(/[\s,，]+/).filter(Boolean);
let base;

async function http(route, body) {
  const options = body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)};
  const response = await fetch(`/api/perchcape/${route}`, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '请求失败');
  return result;
}

function handle(target, event, action) {
  target.addEventListener(event, async e => {
    e.preventDefault();
    el('notice').textContent = '';
    const button = e.submitter || (target instanceof HTMLButtonElement ? target : null);
    if (button) button.disabled = true;
    try { await action(e); }
    catch (err) { el('notice').textContent = err.message; }
    finally { if (button) button.disabled = false; }
  });
}

function addWave(nodes = '', wait = 0) {
  const root = el('waves');
  const row = put(root, 'fieldset', '', 'wave-form');
  put(row, 'legend', `波次 ${root.children.length}`);
  const nodeInput = put(put(row, 'label', '维护节点'), 'input', '');
  nodeInput.value = nodes;
  nodeInput.placeholder = '空格分隔多个节点名';
  nodeInput.required = true;
  const delay = put(put(row, 'label', '波次前等待 · 分钟'), 'input', '');
  Object.assign(delay, {type:'number', min:0, max:10080, value:wait, required:true});
  const remove = put(row, 'button', '移除此波', 'subtle');
  remove.type = 'button';
  remove.addEventListener('click', () => {
    row.remove();
    Array.from(root.children).forEach((entry,index) => { entry.querySelector('legend').textContent = `波次 ${index+1}`; });
  });
}

function pressure() {
  return {offline:words(el('offline').value), reserves:JSON.parse(el('reserve').value || '{}')};
}

async function load(raw, demo = false) {
  const imported = await http('snapshots', raw);
  const state = await http('inspect', {snapshot:imported.id});
  base = imported;
  el('active-snapshot').textContent = `${base.label} · ${base.id.slice(0,12)}`;
  el('active-snapshot').title = base.id;
  el('pod').replaceChildren();
  for (const pod of base.pods.filter(p => p.mode === 'managed')) {
    const key = `${pod.namespace}/${pod.name}`;
    put(el('pod'), 'option', key).value = key;
  }
  el('waves').replaceChildren();
  addWave(demo ? 'gull-ink' : '');
  if (demo) addWave('gull-sand', 4);
  el('offline').value = el('reserve').value = '';
  el('result').replaceChildren();
  el('result-badge').textContent = '待预演';
  delete el('result-badge').dataset.state;
  el('summary').textContent = '运行预演后查看落位、可用性预算和替身回暖时间。';
  el('checks').hidden = true;
  topology(el('nodes'), state.nodes);
  proposalList().catch(err => { el('approval-notice').textContent = err.message; });
  scheduleView().catch(() => {});
}

async function submit() {
  if (!base) throw new Error('请先导入快照');
  const active = base.id;
  const waves = Array.from(el('waves').children).map(row => {
    const [nodes, wait] = row.querySelectorAll('input');
    return {nodes:words(nodes.value), wait:Number(wait.value)};
  });
  const stress = pressure();
  const [record, census] = await Promise.all([
    http('rehearsals', {snapshot:active, waves, pressure:stress}),
    http('inspect', {snapshot:active, pressure:stress}),
  ]);
  if (active !== base.id) return;
  const { result } = record;
  el('result-badge').dataset.state = result.status;
  el('result-badge').textContent = statusLabel[result.status];
  el('summary').textContent = `第 ${result.end_minute} 分钟 · 已完成 ${result.drained.length} 个节点 · ${result.pending.length} 个替身待回暖`;
  topology(el('nodes'), census.nodes);
  rehearsal(el('result'), result);
  await archiveList(record.id);
}

async function archiveList(latest) {
  const { ids } = await http('rehearsals');
  const target = el('evidence-list');
  target.replaceChildren();
  if (!ids.length) put(target,'p','暂未生成预演证据。','wave-meta');
  ids.sort((a,b) => a === latest ? -1 : b === latest ? 1 : a.localeCompare(b));
  for (const id of ids) {
    const row = put(target,'div','','evidence-row');
    put(row,'code',id.slice(0,16)).title = id;
    const bundle = put(row,'a','下载证据');
    bundle.href = `/api/perchcape/rehearsals/${id}/bundle`;
    const button = put(row,'button','复算');
    handle(button,'click',async () => {
      const replay = await http(`rehearsals/${id}/replay`);
      el('replay-result').textContent = `${id.slice(0,16)} · ${replay.matches ? '与历史结果一致' : '与历史结果存在差异'}`;
    });
  }
}

function showCheck(text) {
  const panel = el('checks');
  panel.hidden = false;
  panel.open = true;
  el('check-result').textContent = text;
}

handle(el('seed'),'click',async () => load(await http('example'),true));
handle(el('file'),'change',async e => {
  const file = e.target.files[0];
  if (file) await load(JSON.parse(await file.text()));
  e.target.value = '';
});
handle(el('append'),'click',() => addWave());
handle(el('form'),'submit',submit);
handle(el('list'),'click',() => archiveList());
handle(el('inspect-form'),'submit',async () => {
  const view = await http('inspect',{snapshot:base.id,pod:el('pod').value,pressure:pressure()});
  topology(el('nodes'),view.nodes);
  showCheck(candidateLines(view.candidates));
});
handle(el('compare-form'),'submit',async () => {
  const diff = await http('compare',{left:base.id,right:el('other').value.trim()});
  showCheck(JSON.stringify(diff.changes,null,2));
});

const proposalStatus = {pending:'待审批', confirmed:'已确认', rejected:'已驳回',
  superseded:'已被取代', revoked:'已撤销'};
const conflictText = {
  maintenance_overlap: row => `同一时段承诺重叠 · 节点 ${row.node}（${(row.teams || []).join('、')}）`,
  merged_rehearsal_blocked: row => `合并预演第 ${row.wave} 波阻断 · ${row.blocker?.code || ''}`,
  snapshot_mismatch: () => '候选基于不同快照，不能进入同一时刻表',
};

function conflictLine(row) {
  return (conflictText[row.code] || (() => row.code))(row);
}

async function proposalList() {
  if (!base) return;
  const { proposals } = await http('proposals');
  const root = el('proposal-list');
  root.replaceChildren();
  for (const item of proposals) {
    const row = put(root, 'div', '', 'evidence-row proposal-row');
    const head = put(row, 'div', '', 'proposal-head');
    put(head, 'code', `${item.team} · ${item.proposal.slice(0,10)}`);
    const badge = put(head, 'span', proposalStatus[item.status] || item.status, 'badge');
    badge.dataset.state = item.status === 'confirmed' ? 'completed'
      : item.status === 'pending' ? 'blocked' : '';
    put(row, 'p', `${item.title} · 节点 ${item.waves.map(w => w.nodes.join('/')).join('，')}`, 'wave-meta');
    if (item.supersede) put(row, 'p', `已被候选 ${item.supersede.slice(0,10)} 取代，原档案保留为证据`, 'wave-meta');
    if (item.conflicts?.length) {
      for (const conflict of item.conflicts) put(row, 'p', `冲突：${conflictLine(conflict)}`, 'wave-meta');
    }
    if (item.status === 'pending') {
      const actions = put(row, 'div', '', 'proposal-actions');
      const confirmBtn = put(actions, 'button', item.confirmable ? '确认' : '确认（有冲突）');
      confirmBtn.disabled = !item.confirmable;
      handle(confirmBtn, 'click', async () => {
        await http('proposals/confirm', {proposal: item.proposal});
        await Promise.all([proposalList(), scheduleView()]);
      });
      const rejectBtn = put(actions, 'button', '驳回', 'subtle');
      handle(rejectBtn, 'click', async () => {
        await http('proposals/reject', {proposal: item.proposal});
        await proposalList();
      });
    }
    if (item.status === 'confirmed') {
      const revokeBtn = put(put(row, 'div', '', 'proposal-actions'), 'button', '撤销', 'subtle');
      handle(revokeBtn, 'click', async () => {
        await http('proposals/revoke', {proposal: item.proposal});
        await Promise.all([proposalList(), scheduleView()]);
      });
    }
  }
}

async function scheduleView() {
  const box = el('schedule-box');
  const view = el('schedule-view');
  const schedule = await http('schedule');
  if (!schedule.merged) { box.hidden = true; return; }
  box.hidden = false;
  view.replaceChildren();
  for (const conflict of schedule.conflicts) put(view, 'p', `冲突：${conflictLine(conflict)}`, 'wave-meta');
  for (const wave of schedule.merged.result.waves) {
    put(view, 'p', `第 ${wave.index} 波 · ${wave.team} · ${wave.nodes.join('、')} · ${statusLabel[wave.status]}`,
        'wave-meta');
  }
}

handle(el('approval-form'), 'submit', async e => {
  e.preventDefault();
  const notice = el('approval-notice');
  notice.textContent = '';
  try {
    const payload = {
      team: el('proposal-team').value.trim(),
      title: el('proposal-title').value.trim() || el('proposal-team').value.trim(),
      snapshot: base.id,
      waves: [{nodes: words(el('proposal-nodes').value), wait: Number(el('proposal-wait').value)}],
      pressure: {},
    };
    await http('proposals', payload);
    el('approval-form').reset();
    el('proposal-wait').value = 0;
    await Promise.all([proposalList(), scheduleView()]);
  } catch (err) {
    notice.textContent = err.message;
  }
});
handle(el('approval-refresh'), 'click', () => Promise.all([proposalList(), scheduleView()]));

Promise.all([http('example').then(raw => load(raw,true)),archiveList()]).catch(err => {
  el('notice').textContent = err.message;
});
