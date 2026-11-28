import { put, statusLabel, kindLabel, topology, candidateLines, rehearsal } from './render.js';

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

function addObservation(minute = 0, kind = 'unready') {
  const root = el('observations');
  const row = put(root, 'fieldset', '', 'wave-form');
  put(row, 'legend', `观察 ${root.children.length}`);
  const pod = put(put(row, 'label', 'Pod'), 'select', '');
  for (const option of el('pod').options) put(pod, 'option', option.value).value = option.value;
  const generation = put(put(row, 'label', '世代'), 'input', '');
  Object.assign(generation, {type:'number', min:0, max:10000, value:1, required:true});
  const at = put(put(row, 'label', '分钟'), 'input', '');
  Object.assign(at, {type:'number', min:0, max:10080, value:minute, required:true});
  const kindSelect = put(put(row, 'label', '类型'), 'select', '');
  for (const [value, label] of Object.entries(kindLabel)) {
    const option = put(kindSelect, 'option', label);
    option.value = value;
    option.selected = value === kind;
  }
  const remove = put(row, 'button', '移除', 'subtle');
  remove.type = 'button';
  remove.addEventListener('click', () => {
    row.remove();
    Array.from(root.children).forEach((entry,index) => { entry.querySelector('legend').textContent = `观察 ${index+1}`; });
  });
}

function pressure() {
  return {offline:words(el('offline').value), reserves:JSON.parse(el('reserve').value || '{}')};
}

function showResult(result) {
  el('result-badge').dataset.state = result.status;
  el('result-badge').textContent = statusLabel[result.status];
  el('summary').textContent = `第 ${result.end_minute} 分钟 · 已完成 ${result.drained.length} 个节点 · ${result.pending.length} 个替身待回暖`;
  rehearsal(el('result'), result);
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
  el('observations').replaceChildren();
  addObservation(4);
  el('parent').value = '';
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
  el('parent').value = record.id;
  showResult(record.result);
  topology(el('nodes'), census.nodes);
  await archiveList(record.id);
}

async function resume() {
  const parent = el('parent').value.trim();
  if (!parent) throw new Error('请先运行预演或选择父档案');
  const observations = Array.from(el('observations').children).map(row => {
    const [pod, generation, minute, kind] = row.querySelectorAll('select,input');
    return {pod:pod.value, generation:Number(generation.value), minute:Number(minute.value), kind:kind.value};
  });
  if (!observations.length) throw new Error('请至少添加一条观察');
  const record = await http(`rehearsals/${parent}/continue`, {from:Number(el('from').value), observations});
  el('parent').value = record.id;
  showResult(record.result);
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
    const pick = put(row,'button','接续');
    handle(pick,'click',() => { el('parent').value = id; });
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
handle(el('add-observation'),'click',() => addObservation());
handle(el('form'),'submit',submit);
handle(el('continue-form'),'submit',resume);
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
Promise.all([http('example').then(raw => load(raw,true)),archiveList()]).catch(err => {
  el('notice').textContent = err.message;
});
