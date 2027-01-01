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

function nicknameEditor(input, slot) {
  const menu = input.nextElementSibling;
  menu.id = 'names-' + slot;
  input.setAttribute('aria-controls', menu.id);
  let composing = false;
  let dirty = false;
  let timer;
  let active = -1;
  let filter = '';

  function close() {
    menu.hidden = true;
    active = -1;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }

  function suggest(query = '') {
    close();
    filter = query.trim().toLowerCase();
    if (!state) return;
    const occupied = state.profiles.includes(String(slot)) || state.discovered.includes(slot);
    const names = state.nameHistory.filter(n => n.toLowerCase().includes(filter) &&
      (!occupied || !state.reserve.includes(n)));
    if (!names.length || composing || document.activeElement !== input) return;
    menu.replaceChildren(...names.map((name, i) => {
      const option = document.createElement('div');
      option.id = menu.id + '-' + i;
      option.setAttribute('role', 'option');
      if (slot > 1 && state.reserve.includes(name)) option.className = 'stored';
      option.textContent = name;
      option.onclick = () => choose(name);
      return option;
    }));
    const rect = input.getBoundingClientRect();
    menu.classList.toggle('above', innerHeight - rect.bottom < 190 && rect.top > 190);
    menu.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  }

  function save(draft = false) {
    clearTimeout(timer);
    if (!dirty || composing) return;
    const name = input.value.trim();
    send('member', {slot, name, draft}).then(ok => {
      if (ok && !draft && input.value.trim() === name) dirty = false;
    });
  }

  function choose(name) {
    input.value = name;
    dirty = true;
    input.blur();
  }

  function edited() {
    dirty = true;
    clearTimeout(timer);
    suggest(input.value);
    if (document.activeElement === input) timer = setTimeout(() => save(true), 750);
    else save();
  }

  menu.onmousedown = e => e.preventDefault();
  input.onfocus = input.onclick = () => suggest();
  input.onblur = () => {
    close();
    save();
  };
  input.oncompositionstart = () => {
    composing = true;
    clearTimeout(timer);
    close();
  };
  input.oncompositionend = () => {
    composing = false;
    edited();
  };
  input.oninput = e => {
    if (!composing && !e.isComposing) edited();
  };
  input.onkeydown = e => {
    if (composing || e.isComposing || e.keyCode === 229) return;
    if (e.key === 'Escape') close();
    if (e.key === 'Enter') {
      e.preventDefault();
      if (active >= 0) choose(menu.children[active].textContent);
      else input.blur();
    }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    if (menu.hidden) suggest();
    if (menu.hidden) return;
    e.preventDefault();
    const options = menu.children;
    options[active]?.setAttribute('aria-selected', 'false');
    if (e.key === 'ArrowDown') active = (active + 1) % options.length;
    else active = active <= 0 ? options.length - 1 : active - 1;
    options[active].setAttribute('aria-selected', 'true');
    input.setAttribute('aria-activedescendant', options[active].id);
    options[active].scrollIntoView({block:'nearest'});
  };
  window.addEventListener('pagehide', () => save());
  return historyChanged => {
    input.disabled = false;
    if (document.activeElement !== input && !dirty) input.value = state.names[slot - 1];
    if (historyChanged && document.activeElement === input && !composing) suggest(filter);
  };
}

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
  const displayName = nicknameEditor(name, slot);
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
      const keep = name.value.trim() && state.profiles.includes(String(slot));
      if (keep) send('leave', {slot});
      else if (confirm('清除' + label + '的声纹、昵称和行位？填写昵称后可用「换人」保留声纹。')) {
        send('forget', {slot});
      }
    };
  }
  el('team').append(row);
  return {row, displayName, position, train, forget};
});

function displayMember({row, displayName, position, train, forget}, i, colors, historyChanged) {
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
  if (saved) status = recent ? '已认出' : state.names[i] ? '已绑定' : '已保存';
  if (recording) status = '录入中';
  if (i === 0) status = '麦克风';
  badge.textContent = status;
  badge.classList.toggle('active', recording || detected || (saved && !!recent));
  const preview = row.querySelector('.recent');
  preview.textContent = recent || (known ? '等待发言' : '暂无语音');
  preview.title = recent || '';
  displayName(historyChanged);
  position.value = line;
  position.disabled = !known;
  train.textContent = recording ? '取消' : saved ? '重录' : '录入';
  const connected = state.selected.yy === yyProcess ? state.yyReady : !!state.selected.yy;
  train.disabled = state.phase !== 'live' || !connected || (!!state.enrolling && !recording);
  forget.hidden = !known;
  forget.textContent = saved && state.names[i] ? '换人' : '清除';
  forget.title = saved && state.names[i] ? '保留声纹和备注，腾出本局位置' : '清除本局声纹和行位';
  forget.setAttribute('aria-label', labels[i] + forget.textContent);
  forget.disabled = !!state.enrolling;
}

function showReserve() {
  el('library').hidden = !state.reserve.length;
  el('library').querySelector('summary').textContent = '候补声纹 · ' + state.reserve.length + ' 人';
  el('reserve').replaceChildren(...state.reserve.map(name => {
    const item = document.createElement('div');
    const remove = document.createElement('button');
    remove.className = 'text';
    remove.textContent = '删除声纹';
    remove.disabled = !!state.enrolling;
    remove.onclick = () => {
      if (confirm('永久删除「' + name + '」的声纹？昵称仍保留在历史中。')) {
        send('deleteVoice', {name});
      }
    };
    item.append(name, remove);
    return item;
  }));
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
  const reserveChanged = JSON.stringify(next.reserve) !== JSON.stringify(state?.reserve);
  const historyChanged = reserveChanged || JSON.stringify(next.nameHistory) !== JSON.stringify(state?.nameHistory);
  const updateReserve = reserveChanged || next.enrolling !== state?.enrolling;
  const key = JSON.stringify([next.devices, next.selected]);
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
  if (updateReserve) showReserve();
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
  members.forEach((member, i) => displayMember(member, i, colors, historyChanged));
  if (state.enrolling) {
    el('help').textContent = '输出已暂停。请让 ' + labels[state.enrolling - 1] + ' 单独说 3 到 5 秒，再停一下。20 秒后自动取消。';
  } else if (live && !state.selected.yy) {
    el('help').textContent = '要识别队友，先点「停止识别」，选择队友音频来源，再开始播放。';
  } else {
    el('help').textContent = '让队友依次说话，按最近一句认人。填昵称绑定声纹，点「换人」保留声纹并腾出空位。';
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
        method:'POST', keepalive:true, headers:{'Content-Type':'application/json'},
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
      return true;
    } catch (e) {
      error = e.message;
      if (action === 'devices') deviceKey = '';
      if (action === 'member' && 'name' in values) error = '昵称保存失败，请修改后重试 · ' + error;
      if (state && pending === 1) show(state);
      return false;
    } finally {
      pending--;
    }
  });
  return queue;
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

function selectedDevices() {
  return {mic:el('mic').value, yy:el('yy').value};
}
el('mic').onchange = el('yy').onchange = () => {
  routeHint();
  send('devices', {selected:selectedDevices()});
};
el('play').onclick = () => {
  if (state.phase === 'live') send('output', {enabled:!state.output});
  else send('start', {selected:selectedDevices()});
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
