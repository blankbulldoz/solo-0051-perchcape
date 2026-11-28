import { put, statusLabel, topology, candidateLines, rehearsal, preparation } from './render.js';

const el = id => document.getElementById(id);
const words = value => value.trim().split(/[\s,，]+/).filter(Boolean);
let base;
let grants = null;
let grantsActive = false;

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

function waveInputs() {
  return Array.from(el('waves').children).map(row => {
    const [nodes, wait] = row.querySelectorAll('input');
    return {nodes:words(nodes.value), wait:Number(wait.value)};
  });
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
  grants = null;
  grantsActive = false;
  el('preparation-panel').hidden = true;
  el('grants-state').textContent = '';
  topology(el('nodes'), state.nodes);
}

async function submit() {
  if (!base) throw new Error('请先导入快照');
  const active = base.id;
  const waves = waveInputs();
  const stress = pressure();
  const [record, census] = await Promise.all([
    http('rehearsals', {snapshot:active, waves, pressure:stress, ...(grantsActive && grants ? {grants} : {})}),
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
  const [rehearsals, preparations] = await Promise.all([http('rehearsals'), http('preparations')]);
  const rows = [...rehearsals.ids.map(id => ({id, kind:'预演', api:'rehearsals'})),
                ...preparations.ids.map(id => ({id, kind:'准备', api:'preparations'}))];
  const target = el('evidence-list');
  target.replaceChildren();
  if (!rows.length) put(target,'p','暂未生成预演证据。','wave-meta');
  rows.sort((a,b) => a.id === latest ? -1 : b.id === latest ? 1 : a.id.localeCompare(b.id));
  for (const {id, kind, api} of rows) {
    const row = put(target,'div','','evidence-row');
    put(row,'code',`${kind} ${id.slice(0,12)}`).title = id;
    const bundle = put(row,'a','下载证据');
    bundle.href = `/api/perchcape/${api}/${id}/bundle`;
    const button = put(row,'button','复算');
    handle(button,'click',async () => {
      const replay = await http(`${api}/${id}/replay`);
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
handle(el('prepare'),'click',async () => {
  if (!base) throw new Error('请先导入快照');
  const replication = JSON.parse(el('replication').value || '{}');
  const record = await http('preparations', {snapshot:base.id, window:Number(el('window').value),
                                             waves:waveInputs(), pressure:pressure(), replication});
  const { result } = record;
  grants = result.grants;
  grantsActive = false;
  el('preparation-panel').hidden = false;
  el('preparation-badge').dataset.state = result.status;
  el('preparation-badge').textContent = statusLabel[result.status];
  el('preparation-summary').textContent =
    `窗口 ${result.window} 分钟 · ${result.order.length} 项新复制 · ${result.grants.length} 项许可 · 证据 ${record.id.slice(0,12)}`;
  el('apply-grants').textContent = `接入后续预演（${result.grants.length} 项许可）`;
  el('grants-state').textContent = '';
  preparation(el('preparation-result'), result);
  await archiveList(record.id);
});
handle(el('apply-grants'),'click',async () => {
  grantsActive = !grantsActive && !!grants;
  el('apply-grants').textContent = grantsActive ? '取消接入' : `接入后续预演（${grants ? grants.length : 0} 项许可）`;
  el('grants-state').textContent = grantsActive ? '已接入 · 后续预演携带卷许可' : '';
});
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
