import { put, statusLabel, topology, candidateLines, rehearsal, solveRoot } from './render.js';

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

function mode(name) {
  for (const [key, tab] of [['waves','tab-waves'],['ticket','tab-ticket']]) {
    const active = key === name;
    el(tab).setAttribute('aria-selected', String(active));
    el(tab).classList.toggle('active', active);
  }
  el('form').hidden = name !== 'waves';
  el('ticket-form').hidden = name !== 'ticket';
  el('append').hidden = name !== 'waves';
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

async function load(raw, demo = false, form = null) {
  const generation = (load.generation = (load.generation || 0) + 1);
  const imported = await http('snapshots', raw);
  const state = await http('inspect', {snapshot:imported.id});
  if (generation !== load.generation) return;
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
  if (form) fillTicket(form);
  else clearTicket();
  mode(demo ? 'waves' : 'ticket');
  topology(el('nodes'), state.nodes);
}

function fillTicket(order = {}) {
  el('ticket-label').value = order.label || '';
  el('deadline').value = order.deadline ?? '';
  el('required').value = (order.required || []).map(batch => batch.nodes.join(' ')).join('\n');
  el('optional-nodes').value = (order.optional?.candidates || []).join(' ');
  el('optional-count').value = order.optional?.count ?? 0;
  el('first-nodes').value = (order.first_wave?.nodes || []).join(' ');
  el('first-wait').value = order.first_wave?.wait ?? 0;
}

function clearTicket() {
  fillTicket();
  el('limit-ms').value = 2000;
  el('limit-steps').value = 500000;
}

function ticketPayload() {
  const required = el('required').value.split('\n').map(line => words(line)).filter(nodes => nodes.length)
    .map(nodes => ({nodes}));
  const order = {label: el('ticket-label').value.trim() || '停机工单',
                 deadline: Number(el('deadline').value), required};
  if (el('optional-nodes').value.trim()) {
    order.optional = {candidates: words(el('optional-nodes').value),
                      count: Number(el('optional-count').value)};
  }
  if (el('first-nodes').value.trim()) {
    order.first_wave = {nodes: words(el('first-nodes').value), wait: Number(el('first-wait').value)};
  }
  return {ticket: order,
          limits: {ms: Number(el('limit-ms').value), steps: Number(el('limit-steps').value)}};
}

async function submitTicket() {
  if (!base) throw new Error('请先导入快照');
  const active = base.id;
  const stress = pressure();
  const { ticket, limits } = ticketPayload();
  const [record, census] = await Promise.all([
    http('solves', {snapshot:active, ticket, limits, pressure:stress}),
    http('inspect', {snapshot:active, pressure:stress}),
  ]);
  if (active !== base.id) return;
  solveRoot(el('result'), el('result-badge'), el('summary'), record.result, record.telemetry, waves => {
    el('waves').replaceChildren();
    waves.forEach(wave => addWave(wave.nodes.join(' '), wave.wait));
    if (!waves.length) addWave();
    mode('waves');
  });
  topology(el('nodes'), census.nodes);
  await solveList(record.id);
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

async function solveList(latest) {
  const { ids } = await http('solves');
  const target = el('solve-list');
  target.replaceChildren();
  if (!ids.length) put(target,'p','暂未生成工单求解证据。','wave-meta');
  ids.sort((a,b) => a === latest ? -1 : b === latest ? 1 : a.localeCompare(b));
  for (const id of ids) {
    const row = put(target,'div','','evidence-row');
    put(row,'code',id.slice(0,16)).title = id;
    const bundle = put(row,'a','下载证据');
    bundle.href = `/api/perchcape/solves/${id}/bundle`;
    const button = put(row,'button','复算');
    handle(button,'click',async () => {
      const replay = await http(`solves/${id}/replay`);
      const verdict = replay.matches ? '与历史结果一致' : '与历史结果存在差异';
      el('solve-replay').textContent = `${id.slice(0,16)} · ${verdict}${replay.replay_exhausted ? '' : ' · 复算也触发上限，仅供对照'}`;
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
handle(el('seed-ticket'),'click',async () => {
  const demo = await http('example-ticket');
  await load(demo.snapshot, false, demo.ticket);
});
handle(el('tab-waves'),'click',() => mode('waves'));
handle(el('tab-ticket'),'click',() => mode('ticket'));
handle(el('file'),'change',async e => {
  const file = e.target.files[0];
  if (file) await load(JSON.parse(await file.text()));
  e.target.value = '';
});
handle(el('append'),'click',() => addWave());
handle(el('form'),'submit',submit);
handle(el('ticket-form'),'submit',submitTicket);
handle(el('list'),'click',() => Promise.all([archiveList(), solveList()]));
handle(el('inspect-form'),'submit',async () => {
  const view = await http('inspect',{snapshot:base.id,pod:el('pod').value,pressure:pressure()});
  topology(el('nodes'),view.nodes);
  showCheck(candidateLines(view.candidates));
});
handle(el('compare-form'),'submit',async () => {
  const diff = await http('compare',{left:base.id,right:el('other').value.trim()});
  showCheck(JSON.stringify(diff.changes,null,2));
});
Promise.all([http('example').then(raw => load(raw,true)),archiveList(),solveList()]).catch(err => {
  el('notice').textContent = err.message;
});
