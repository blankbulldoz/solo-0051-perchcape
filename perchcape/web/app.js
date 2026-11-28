import { put, statusLabel, proofLabel, topology, candidateLines, rehearsal, proof } from './render.js';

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

function currentWaves() {
  return Array.from(el('waves').children).map(row => {
    const [nodes, wait] = row.querySelectorAll('input');
    return {nodes:words(nodes.value), wait:Number(wait.value)};
  });
}

function loadWaves(waves) {
  el('waves').replaceChildren();
  for (const wave of waves) addWave(wave.nodes.join(' '), wave.wait);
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
  el('proof-result').replaceChildren();
  el('proof-badge').textContent = '未证明';
  delete el('proof-badge').dataset.state;
  el('proof-scope').textContent = '按当前维护方案，在每个波次的撤离前与替身回暖期间逐区试算单区故障。';
  el('checks').hidden = true;
  topology(el('nodes'), state.nodes);
}

async function submit() {
  if (!base) throw new Error('请先导入快照');
  const active = base.id;
  const waves = currentWaves();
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
  const [rehearsals, proofs] = await Promise.all([http('rehearsals'), http('proofs')]);
  const entries = [...rehearsals.ids.map(id => ({id, route:'rehearsals', kind:'预演', bundle:true})),
                   ...proofs.ids.map(id => ({id, route:'proofs', kind:'证明', bundle:false}))];
  const target = el('evidence-list');
  target.replaceChildren();
  if (!entries.length) put(target,'p','暂未生成预演证据。','wave-meta');
  entries.sort((a,b) => a.id === latest ? -1 : b.id === latest ? 1 : a.id.localeCompare(b.id));
  for (const entry of entries) {
    const row = put(target,'div','','evidence-row');
    put(row,'code',entry.id.slice(0,16)).title = entry.id;
    put(row,'span',entry.kind,'evidence-kind');
    if (entry.bundle) {
      const bundle = put(row,'a','下载证据');
      bundle.href = `/api/perchcape/${entry.route}/${entry.id}/bundle`;
    }
    const button = put(row,'button','复算');
    handle(button,'click',async () => {
      const replay = await http(`${entry.route}/${entry.id}/replay`);
      el('replay-result').textContent = `${entry.id.slice(0,16)} · ${replay.matches ? '与历史结果一致' : '与历史结果存在差异'}`;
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
handle(el('proof-form'),'submit',async () => {
  if (!base) throw new Error('请先导入快照');
  const services = words(el('services').value);
  const report = await http('proofs', {snapshot:base.id, waves:currentWaves(), ...(services.length ? {services} : {})});
  const { result } = report;
  el('proof-badge').dataset.state = result.status;
  el('proof-badge').textContent = proofLabel[result.status];
  const scope = result.scope;
  const minutes = scope.minutes.map(m => `第 ${m} 分钟`).join('、');
  const gaps = scope.gaps.length ? `范围有限：${scope.gaps.join('；')}。` : '';
  el('proof-scope').textContent = `已证明范围：${scope.probed} 个时点（${minutes}）· ${scope.zones.length} 个区 · ${scope.services.length} 项服务。${gaps}${scope.note}。`;
  proof(el('proof-result'), result, item => {
    loadWaves(item.replay.waves);
    el('offline').value = item.replay.pressure.offline.join(' ');
    el('offline').closest('details').open = true;
    el('form').requestSubmit();
  });
  await archiveList(report.id);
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
