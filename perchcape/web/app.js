import { put, statusLabel, topology, candidateLines, rehearsal, reconciliation, reconStatusLabel } from './render.js';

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

// ---- maintenance reconciliation -------------------------------------------
function addSampleRow(minute = '', snapshot = '', note = '') {
  const root = el('recon-samples');
  const row = put(root, 'fieldset', '', 'wave-form recon-row');
  put(row, 'legend', `采样 ${root.children.length}`);
  const minuteInput = put(put(row, 'label', '采样分钟（维护起点为 0）'), 'input', '');
  Object.assign(minuteInput, {type:'number', min:0, max:10080, required:true, placeholder:'如 9'});
  minuteInput.value = minute;
  const snapInput = put(put(row, 'label', '采样快照摘要'), 'input', '');
  snapInput.value = snapshot;
  snapInput.required = true;
  snapInput.placeholder='已上传快照的 64 位摘要';
  const noteInput = put(put(row, 'label', '备注 · 可选'), 'input', '');
  noteInput.value = note;
  const remove = put(row, 'button', '移除此采样', 'subtle');
  remove.type = 'button';
  remove.addEventListener('click', () => {
    row.remove();
    Array.from(root.children).forEach((entry, index) => { entry.querySelector('legend').textContent = `采样 ${index + 1}`; });
  });
}

function reconPayload(predecessor) {
  const observations = Array.from(el('recon-samples').children).map(row => {
    const [minuteInput, snapInput, noteInput] = row.querySelectorAll('input');
    const item = {snapshot: snapInput.value.trim(), note: noteInput.value.trim()};
    if (minuteInput.value !== '') item.minute = Number(minuteInput.value);
    return item;
  });
  const payload = {rehearsal: el('recon-rehearsal').value.trim(), observations};
  const anchor = el('recon-anchor').value.trim();
  if (anchor) payload.anchor = anchor;
  if (predecessor) payload.predecessor = predecessor;
  return payload;
}

async function reconCases() {
  const { cases } = await http('reconciliations');
  const target = el('recon-cases');
  target.replaceChildren();
  if (!cases.length) return put(target, 'p', '暂无对账案例。', 'wave-meta');
  for (const group of cases) {
    const block = put(target, 'div', '', 'evidence-row recon-case');
    put(block, 'code', `案例 ${group.case}`);
    const select = put(block, 'select', '');
    for (const version of group.versions) {
      const option = put(select, 'option',
        `v${version.version} · ${reconStatusLabel[version.status] || version.status}`);
      option.value = version.id;
    }
    const open = put(block, 'button', '打开');
    handle(open, 'click', async () => {
      const report = await http(`reconciliations/${select.value}`);
      const panel = put(target, 'div', '', 'recon-report');
      reconciliation(panel, report);
    });
    const latest = group.versions[group.versions.length - 1];
    const append = put(block, 'button', '补交采样');
    handle(append, 'click', async () => {
      const report = await http('reconciliations/append', reconPayload(latest.id));
      el('recon-notice').textContent = `案例 ${report.case} 已生成版本 ${report.version}`;
      await reconCases();
      const panel = put(target, 'div', '', 'recon-report');
      reconciliation(panel, report);
    });
    const bundle = put(block, 'a', '下载证据包');
    bundle.href = `/api/perchcape/reconciliations/${latest.id}/bundle`;
  }
}

handle(el('recon-add'), 'click', () => addSampleRow());
handle(el('recon-form'), 'submit', async () => {
  const report = await http('reconciliations', reconPayload());
  el('recon-notice').textContent = `案例 ${report.case} · 版本 ${report.version} · ${reconStatusLabel[report.status] || report.status}`;
  await reconCases();
  const panel = put(el('recon-cases'), 'div', '', 'recon-report');
  reconciliation(panel, report);
});
addSampleRow();
reconCases().catch(err => { el('recon-notice').textContent = err.message; });

Promise.all([http('example').then(raw => load(raw,true)),archiveList()]).catch(err => {
  el('notice').textContent = err.message;
});
