const el = id => document.getElementById(id);
const labels = ['我', '声纹 A', '声纹 B', '声纹 C'];
const yyProcess = 'yy-process';
let state;
let deviceKey = '';
let revision = 0;
let pending = 0;
let queue = Promise.resolve();
let error = '';
let closed = false;

const members = labels.map((label, i) => {
  const slot = i + 1;
  const row = el('member').content.firstElementChild.cloneNode(true);
  const name = row.querySelector('input');
  const position = row.querySelector('.position');
  const train = row.querySelector('.train');
  const forget = row.querySelector('.forget');
  row.querySelector('strong').textContent = label;
  name.setAttribute('aria-label', label + '昵称');
  position.setAttribute('aria-label', label + '字幕位置');
  train.setAttribute('aria-label', label + '录入');
  forget.setAttribute('aria-label', label + '清除');
  name.onchange = () => send('member', {slot, name:name.value});
  name.onkeydown = event => { if (event.key === 'Enter') name.blur(); };
  position.onchange = () => send('member', {slot, row:Number(position.value)});
  if (i === 0) {
    row.querySelector('.actions').textContent = '单行滚动';
  } else {
    train.onclick = () => {
      const cancel = state.enrolling === slot;
      if (!cancel && state.profiles.includes(String(slot)) && !confirm('重新录入将替换当前声纹，继续吗？')) return;
      send('enroll', {slot:cancel ? 0 : slot});
    };
    forget.onclick = () => {
      if (confirm('清除' + label + '的声纹、昵称和行位？')) send('forget', {slot});
    };
  }
  el('team').append(row);
  return {row, name, position, train, forget};
});

function displayMember({row, name, position, train, forget}, i, colors) {
  const slot = i + 1;
  const saved = state.profiles.includes(String(slot));
  const detected = state.discovered.includes(slot);
  const known = i === 0 || saved || detected;
  const recording = state.enrolling === slot;
  const recent = state.recent[slot];
  const line = state.bindings[i];
  row.className = 'member slot' + line;
  row.style.setProperty('--id', colors[line]);
  const badge = row.querySelector('small');
  let status = detected ? '已识别' : '等待声音';
  if (saved) status = '已保存';
  if (recording) status = '录入中';
  if (i === 0) status = '麦克风';
  badge.textContent = status;
  badge.classList.toggle('active', recording || detected);
  const preview = row.querySelector('.recent');
  preview.textContent = recent || (known ? '等待发言' : '暂无语音');
  preview.title = recent || '';
  if (document.activeElement !== name) name.value = state.names[i];
  name.disabled = !known;
  position.value = line;
  position.disabled = !known;
  train.textContent = recording ? '取消' : saved ? '重录' : '录入';
  const connected = state.selected.yy === yyProcess ? state.yyReady : !!state.selected.yy;
  train.disabled = state.phase !== 'live' || !connected || (!!state.enrolling && !recording);
  forget.hidden = !known;
  forget.disabled = !!state.enrolling;
}

function routeHint() {
  if (!el('yy').value) {
    el('route').textContent = '当前仅采集我的麦克风。';
  } else if (el('yy').value === yyProcess) {
    el('route').textContent = state?.yyStatus || '只采集 YY，游戏和 YY 可以共用耳机。';
  } else if (/YY AI Speaker/i.test(el('yy').value)) {
    el('route').textContent = '在 YY 里把扬声器设为同一个设备。';
  } else {
    el('route').textContent = '该设备的全部声音都会送入识别，请将游戏和 YY 分开输出。';
  }
}

function show(next) {
  const idle = next.phase === 'idle';
  const live = next.phase === 'live';
  const key = JSON.stringify(next.devices);
  if (key !== deviceKey || (live && state?.phase !== 'live')) {
    deviceKey = key;
    for (const source of ['mic', 'yy']) {
      const options = next.devices[source].map(name => {
        const label = name === yyProcess ? '仅 YY 进程' : name.replace(' [Loopback]', '');
        return new Option(label, name);
      });
      const empty = source === 'yy' ? '关闭 · 仅识别我的麦克风' : '请选择设备';
      el(source).replaceChildren(new Option(empty, ''), ...options);
      el(source).value = next.selected[source] || '';
    }
  }
  state = next;
  el('version').textContent = state.version ? 'v' + state.version : '旧版服务';
  routeHint();
  const playing = live && state.output && !state.enrolling;
  const phases = {idle:'待机', loading:'加载模型', stopping:'正在停止', live:playing ? '正在播放' : '输出已暂停'};
  el('status').textContent = phases[state.phase];
  el('status').classList.toggle('live', playing);
  el('play').textContent = live ? (state.output ? '暂停输出' : '恢复播放') : '开始播放';
  el('play').disabled = (!idle && !live) || !!state.enrolling;
  el('play').classList.toggle('pause', playing);
  el('deviceAction').textContent = live ? '停止识别' : '刷新设备';
  el('deviceAction').disabled = !idle && !live;
  for (const source of ['mic', 'yy']) {
    el(source).disabled = !idle;
    el(source + '-level').value = state.levels[source];
  }
  el('notice').textContent = error || state.message;
  el('notice').hidden = !el('notice').textContent;
  const colors = colorsByRow(state.rowY);
  members.forEach((member, i) => displayMember(member, i, colors));
  if (state.enrolling) {
    el('help').textContent = '输出已暂停。请让 ' + labels[state.enrolling - 1] + ' 单独说 3 到 5 秒，再停一下。20 秒后自动取消。';
  } else if (live && !state.selected.yy) {
    el('help').textContent = '要识别队友，先点「停止识别」，选择队友音频来源，再开始播放。';
  } else {
    el('help').textContent = '让队友依次说话，按最近一句认人。给新声纹选行或填昵称后会自动保存，也可以手动录入。';
  }
}

function send(action, values = {}) {
  pending++;
  revision++;
  error = '';
  if (['start','stop','output'].includes(action)) {
    el('play').disabled = el('deviceAction').disabled = true;
  }
  if (action === 'start') el('status').textContent = '加载模型';
  queue = queue.then(async () => {
    try {
      const result = await fetch('/control', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action, ...values})
      });
      const next = await result.json();
      if (!result.ok) throw Error(next.error);
      if (action === 'quit') {
        closed = true;
        offline('已退出服务');
        return;
      }
      if (action === 'refresh') deviceKey = '';
      if (pending === 1) show(next);
    } catch (e) {
      error = e.message;
      if (state && pending === 1) show(state);
    } finally {
      pending--;
    }
  });
}

function offline(message) {
  el('version').textContent = '';
  el('status').textContent = message;
  el('status').classList.remove('live');
  document.querySelectorAll('main button, main select, main input').forEach(node => { node.disabled = true; });
  document.querySelectorAll('.recent').forEach(node => { node.textContent = ''; });
  document.querySelectorAll('meter').forEach(node => { node.value = 0; });
  state = undefined;
  deviceKey = '';
}

async function poll() {
  if (closed) return;
  const version = revision;
  try {
    const result = await fetch('/state', {signal:AbortSignal.timeout(2000)});
    if (!result.ok) throw Error();
    const next = await result.json();
    if (!pending && revision === version && !closed) {
      el('quit').disabled = el('copy').disabled = false;
      show(next);
    }
  } catch {
    if (!pending && !closed && revision === version) offline('服务断开');
  }
  setTimeout(poll, state?.phase === 'live' ? 240 : 600);
}

el('yy').onchange = routeHint;
el('play').onclick = () => {
  if (state.phase === 'live') send('output', {enabled:!state.output});
  else send('start', {selected:{mic:el('mic').value, yy:el('yy').value}});
};
el('deviceAction').onclick = () => send(state.phase === 'live' ? 'stop' : 'refresh');
el('quit').onclick = () => {
  if (confirm('停止语音识别并退出字幕服务？')) send('quit');
};
el('url').textContent = location.origin + '/hud';
el('copy').onclick = async () => {
  try {
    await navigator.clipboard.writeText(el('url').textContent);
    el('copy').textContent = '已复制';
  } catch {
    el('copy').textContent = '请手动复制';
  }
  setTimeout(() => { el('copy').textContent = '复制'; }, 1800);
};
poll();
