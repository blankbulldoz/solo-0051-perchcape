import { put, statusLabel, topology, candidateLines, rehearsal,
         runbookStatusLabel, runbookWaves, runbookSteps, recheckLine } from './render.js';

const el = id => document.getElementById(id);
const words = value => value.trim().split(/[\s,，]+/).filter(Boolean);
let base;
let runbook;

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
  el('runbook').hidden = true;
  runbook = undefined;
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
  el('runbook').hidden = result.status !== 'completed';
  if (result.status === 'completed') await openRunbook(record.id);
  else runbook = undefined;
}

async function openRunbook(rehearsalId) {
  const record = await http(`rehearsals/${rehearsalId}/runbook`);
  runbook = record.id;
  el('runbook').hidden = false;
  el('sheet-download').href = `/api/perchcape/runbooks/${runbook}/sheet`;
  el('bundle-download').href = `/api/perchcape/runbooks/${runbook}/bundle`;
  await refreshRunbook();
}

async function refreshRunbook() {
  if (!runbook) return;
  const view = await http(`runbooks/${runbook}/view`);
  const badge = el('runbook-badge');
  badge.dataset.state = view.status === 'complete' ? 'completed' : '';
  badge.textContent = runbookStatusLabel[view.status] || view.status;
  const lineage = view.lineage;
  el('runbook-lineage').textContent =
    `执行单 ${lineage.runbook.slice(0,12)} · 预演 ${lineage.rehearsal.slice(0,12)} · 快照 ${lineage.snapshot.slice(0,12)} · 规约 ${lineage.ruleset} · ${lineage.backfills.length} 份回填`;
  el('runbook-lineage').title = `runbook ${lineage.runbook}\nrehearsal ${lineage.rehearsal}\nsnapshot ${lineage.snapshot}`;
  const next = view.next.map(row => `${row.label} ${row.pod || row.node}`);
  el('runbook-next').textContent = view.next_wave === null
    ? '所有波次均已按最新观察确认。'
    : `下一步：第 ${view.next_wave} 波 · ${next.join('、') || '等待复核'}`;
  const panel = el('runbook-recheck');
  panel.hidden = !view.recheck.length;
  el('recheck-list').replaceChildren();
  for (const row of view.recheck) put(el('recheck-list'), 'li', recheckLine(row), 'wave-meta');
  runbookWaves(el('runbook-waves'), view);
  runbookSteps(el('step-list'), view.steps);
}

async function importBackfill(file) {
  if (!runbook) throw new Error('请先运行一份已通过的预演');
  const raw = JSON.parse(await file.text());
  const result = await http(`runbooks/${runbook}/backfills`, raw);
  el('runbook-notice').textContent =
    `已导入 ${result.backfill.reporter} · ${result.backfill.observations.length} 条观察 · 回填 ${result.backfill.id.slice(0,12)}`;
  await refreshRunbook();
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
    const sheet = put(row,'button','执行单');
    handle(sheet,'click',async () => {
      await openRunbook(id);
      el('runbook').scrollIntoView({block:'start'});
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
handle(el('backfill-file'),'change',async e => {
  const file = e.target.files[0];
  if (file) await importBackfill(file);
  e.target.value = '';
});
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
