import { put, statusLabel, topology, candidateLines, rehearsal, serviceView, retryForm } from './render.js';

const el = id => document.getElementById(id);
const words = value => value.trim().split(/[\s,，]+/).filter(Boolean);
let base;
let currentRecord = null;
let currentServiceView = null;
let activeView = 'wave';
let retryService = null;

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
  currentRecord = null;
  currentServiceView = null;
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
  el('service-view').replaceChildren();
  el('result-badge').textContent = '待预演';
  delete el('result-badge').dataset.state;
  el('summary').textContent = '运行预演后查看落位、可用性预算和替身回暖时间。';
  el('checks').hidden = true;
  el('retry-panel').hidden = true;
  setView('wave');
  topology(el('nodes'), state.nodes);
}

function setView(mode) {
  activeView = mode;
  const waveOn = mode === 'wave';
  el('view-wave').classList.toggle('active', waveOn);
  el('view-service').classList.toggle('active', !waveOn);
  el('view-wave').setAttribute('aria-pressed', String(waveOn));
  el('view-service').setAttribute('aria-pressed', String(!waveOn));
  el('result').hidden = !waveOn;
  el('service-view').hidden = waveOn;
  el('service-order').hidden = waveOn;
}

function renderServiceView() {
  if (!currentServiceView) return;
  const order = el('service-order').value;
  const services = [...currentServiceView.services];
  if (order === 'risk') {
    services.sort((a, b) => {
      const ra = a.first_risk ? a.first_risk.wave : Number.MAX_SAFE_INTEGER;
      const rb = b.first_risk ? b.first_risk.wave : Number.MAX_SAFE_INTEGER;
      return ra - rb || a.service.localeCompare(b.service);
    });
  } else {
    services.sort((a, b) => a.service.localeCompare(b.service));
  }
  const ordered = {...currentServiceView, services};
  serviceView(el('service-view'), ordered,
              (waveIndex) => jumpToWave(waveIndex),
              (service) => openRetry(service));
}

function jumpToWave(waveIndex) {
  setView('wave');
  const target = el('result').querySelector(`li[data-wave="${waveIndex}"]`);
  if (target) {
    target.scrollIntoView({behavior:'smooth', block:'center'});
    target.classList.add('flash');
    setTimeout(() => target.classList.remove('flash'), 1600);
  }
}

function openRetry(service) {
  if (!currentRecord) return;
  retryService = service;
  const panel = el('retry-panel');
  panel.hidden = false;
  el('retry-title').textContent = service
    ? `发起重试 · ${service.service}（${service.disposition === 'wait_recovery' ? '先等回暖恢复' : '仍须更换节点落点'}）`
    : '发起重试';
  el('retry-context').textContent = service
    ? `压力条件与快照沿用原档案 ${currentRecord.id.slice(0,16)}，只调整波次；本服务的处置建议不代表其他服务。`
    : `基于档案 ${currentRecord.id.slice(0,16)} 调整波次后重新试算。`;
  retryForm(el('retry-waves'), currentRecord.inputs.waves, service);
  panel.scrollIntoView({behavior:'smooth', block:'nearest'});
}

function readRetryWaves() {
  return Array.from(el('retry-waves').children).map(row => {
    const inputs = Object.fromEntries(Array.from(row.querySelectorAll('input'))
      .map(input => [input.dataset.field, input]));
    return {nodes: words(inputs.nodes.value), wait: Number(inputs.wait.value)};
  });
}

async function submitRetry() {
  if (!currentRecord) throw new Error('请先运行预演');
  const waves = readRetryWaves();
  if (waves.some(wave => !wave.nodes.length)) throw new Error('每波至少需要一个维护节点');
  el('retry-notice').textContent = '';
  const outcome = await http(`rehearsals/${currentRecord.id}/retry`, {waves});
  const same = outcome.id === currentRecord.id;
  el('retry-notice').textContent = `重试类别：${outcome.label} · ${same ? '输入未变，沿用同一档案摘要' : `生成新档案 ${outcome.id.slice(0,16)}`} · 结果 ${statusLabel[outcome.record.result.status]}`;
  await renderRecord(outcome.record);
  await archiveList(outcome.id);
  if (!same) openRetry(retryService);
}

async function renderRecord(record) {
  currentRecord = record;
  const { result } = record;
  el('result-badge').dataset.state = result.status;
  el('result-badge').textContent = statusLabel[result.status];
  el('summary').textContent = `第 ${result.end_minute} 分钟 · 已完成 ${result.drained.length} 个节点 · ${result.pending.length} 个替身待回暖`;
  rehearsal(el('result'), result);
  currentServiceView = await http(`rehearsals/${record.id}/services`);
  renderServiceView();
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
  topology(el('nodes'), census.nodes);
  await renderRecord(record);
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
el('view-wave').addEventListener('click', () => setView('wave'));
el('view-service').addEventListener('click', () => {
  if (!currentRecord) { el('notice').textContent = '请先运行预演再切换服务视角。'; return; }
  setView('service');
});
el('service-order').addEventListener('change', () => renderServiceView());
el('retry-close').addEventListener('click', () => { el('retry-panel').hidden = true; });
handle(el('retry-submit'),'click',submitRetry);
Promise.all([http('example').then(raw => load(raw,true)),archiveList()]).catch(err => {
  el('notice').textContent = err.message;
});
