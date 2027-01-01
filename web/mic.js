const byId = id => document.getElementById(id);
const device = byId('device');
const toggle = byId('toggle');
const refresh = byId('refresh');
const statusText = byId('status');
const words = byId('words');
const done = byId('done');
const draft = byId('draft');
const clear = byId('clear');
const canvas = byId('wave');
const ctx = canvas.getContext('2d');
const historySize = 300; // Six seconds at one RMS measurement per 20 ms.
const levels = new Float32Array(historySize);
let socket;
let stopping = false;
let failure = '';
let lastMeter = 0;
let paintPending = false;
let discardPhrase = false;

function paint() {
  paintPending = false;
  const width = canvas.width;
  const height = canvas.height;
  const step = width / (historySize - 1);
  const center = height / 2;
  const accent = '#68ebc3';
  const scale = window.devicePixelRatio || 1;
  ctx.clearRect(0, 0, width, height);
  ctx.strokeStyle = '#222c36';
  ctx.lineWidth = scale;
  ctx.beginPath();
  for (let i = 0; i <= 12; i++) {
    const x = width * i / 12;
    ctx.moveTo(x, 0);
    ctx.lineTo(x, height);
  }
  for (let i = 0; i <= 4; i++) {
    const y = height * i / 4;
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
  }
  ctx.stroke();

  const fill = ctx.createLinearGradient(0, 0, 0, height);
  fill.addColorStop(0, '#68ebc385');
  fill.addColorStop(.5, '#68ebc318');
  fill.addColorStop(1, '#68ebc385');
  ctx.beginPath();
  for (let i = 0; i < historySize; i++) {
    ctx.lineTo(i * step, center * (1 - levels[i]));
  }
  for (let i = historySize - 1; i >= 0; i--) {
    ctx.lineTo(i * step, center * (1 + levels[i]));
  }
  ctx.closePath();
  ctx.fillStyle = fill;
  ctx.fill();
  ctx.strokeStyle = accent;
  ctx.lineJoin = 'round';
  ctx.lineWidth = 2 * scale;
  ctx.stroke();
}

new ResizeObserver(() => {
  const rect = canvas.getBoundingClientRect();
  canvas.width = Math.round(rect.width * devicePixelRatio);
  canvas.height = Math.round(rect.height * devicePixelRatio);
  paint();
}).observe(canvas);

function meter(rms) {
  const db = 20 * Math.log10(rms);
  levels.copyWithin(0, 1);
  levels[historySize - 1] = Math.min(1, Math.max(0, 1 + db / 65));
  if (!paintPending) {
    requestAnimationFrame(paint);
    paintPending = true;
  }
  if (performance.now() - lastMeter > 100) {
    byId('level').textContent = Number.isFinite(db) ? db.toFixed(1) : '−∞';
    lastMeter = performance.now();
  }
}

function status(text, error = false) {
  statusText.textContent = text;
  statusText.classList.toggle('error', error);
}

async function loadDevices() {
  refresh.disabled = device.disabled = toggle.disabled = true;
  const preferred = device.value || localStorage.getItem('mic');
  try {
    const result = await fetch('/devices', {signal: AbortSignal.timeout(5000)});
    if (!result.ok) throw Error();
    const {devices} = await result.json();
    device.replaceChildren(...devices.map(name => new Option(name, name)));
    if (devices.includes(preferred)) device.value = preferred;
    if (devices.length) {
      status('等待开始');
      device.disabled = toggle.disabled = false;
    } else {
      status('请接入麦克风后刷新', true);
    }
  } catch {
    status('读取失败，请检查测试服务后刷新', true);
  } finally {
    refresh.disabled = false;
  }
}

function caption(message) {
  if (discardPhrase) {
    if (message.final) discardPhrase = false;
    return;
  }
  const text = message.text;
  const separator = done.textContent && text ? '　' : '';
  if (message.final) {
    if (text) done.textContent = (done.textContent + separator + text).slice(-1800);
    draft.textContent = '';
  } else {
    draft.textContent = separator + text;
  }
  clear.disabled = !words.textContent;
  words.scrollTop = words.scrollHeight;
}

function start() {
  localStorage.setItem('mic', device.value);
  levels.fill(0);
  paint();
  stopping = discardPhrase = false;
  failure = '';
  status('正在打开麦克风');
  refresh.disabled = device.disabled = toggle.disabled = true;
  socket = new WebSocket('ws://' + location.host + '/listen?device=' + encodeURIComponent(device.value));
  socket.onmessage = event => {
    const message = JSON.parse(event.data);
    if (message.ready) {
      document.body.classList.add('live');
      toggle.disabled = false;
      toggle.textContent = '停止测试';
      status('正在聆听');
    } else if ('rms' in message) meter(message.rms);
    else if ('text' in message) caption(message);
    else if (message.error) failure = message.error;
    else if (message.notice) status(message.notice, true);
  };
  socket.onclose = () => {
    if (draft.textContent) {
      done.textContent += draft.textContent;
      draft.textContent = '';
    }
    document.body.classList.remove('live');
    refresh.disabled = device.disabled = toggle.disabled = false;
    toggle.textContent = '开始测试';
    byId('level').textContent = '−∞';
    if (failure) status(failure, true);
    else if (stopping) status('已停止');
    else status('连接中断，请重新开始', true);
    socket = null;
  };
}

toggle.onclick = () => {
  if (!socket) return start();
  if (socket.readyState !== WebSocket.OPEN) return;
  stopping = true;
  toggle.disabled = true;
  status('正在停止');
  socket.send('stop');
};
clear.onclick = () => {
  if (draft.textContent) discardPhrase = true;
  draft.textContent = done.textContent = '';
  clear.disabled = true;
};
refresh.onclick = loadDevices;
window.addEventListener('pagehide', () => socket?.close());
loadDevices();
