const stage = document.querySelector('main');
const hint = document.getElementById('hint');
const edit = new URLSearchParams(location.search).get('edit') === '1';
const clamp = (v, lo, hi) => Math.max(lo, Math.min(v, hi));
document.body.classList.toggle('edit', edit);
document.querySelector('header').hidden = !edit;
let view;
let active;
let dirty = false;
let last = '';
let timer;
let saving = false;
let revision = 0;

const widths = edit ? rowPalette.map((_, index) => {
  const label = document.createElement('label');
  label.textContent = '第 ' + (index + 1) + ' 行';
  const input = document.createElement('input');
  Object.assign(input, {type:'number', min:160, max:1920, required:true, disabled:true});
  input.oninput = () => {
    if (!input.validity.valid) return;
    view.layout[index].width = input.valueAsNumber;
    change(index);
  };
  input.onblur = () => {
    if (!input.validity.valid) {
      input.value = view.layout[index].width;
      hint.textContent = '行宽范围为 160～1920 px，已还原';
    }
    if (dirty) scheduleSave();
  };
  input.onkeydown = e => {
    if (e.key === 'Enter' && input.reportValidity()) input.blur();
    if (e.key === 'Escape') {
      input.value = view.layout[index].width;
      input.blur();
    }
  };
  label.append(input);
  document.getElementById('widths').append(label);
  return input;
}) : [];

const rows = rowPalette.map((_, index) => {
  const row = document.createElement('div');
  row.className = 'row';
  row.innerHTML = '<b></b><span class="words"></span>';
  if (edit) {
    row.tabIndex = 0;
    const handle = document.createElement('span');
    handle.className = 'resize';
    handle.textContent = '◢';
    const edge = document.createElement('span');
    edge.className = 'edge';
    edge.title = '左右拖动调整行宽';
    handle.title = '拖动调整字号';
    row.append(edge, handle);
    row.onpointerdown = e => {
      if (e.button !== 0 || !view) return;
      row.setPointerCapture(e.pointerId);
      active = {index, startX:e.clientX, startY:e.clientY,
                resize:e.target === handle, width:e.target === edge, initial:{...view.layout[index]}};
    };
    row.onlostpointercapture = () => {
      active = null;
      if (dirty) scheduleSave();
    };
    row.onpointermove = e => {
      if (active?.index !== index || !row.hasPointerCapture(e.pointerId)) return;
      const dx = (e.clientX - active.startX) * 1920 / stage.clientWidth;
      const dy = (e.clientY - active.startY) * 1080 / stage.clientHeight;
      const first = active.initial;
      const pos = view.layout[index];
      if (active.width) {
        const available = Math.floor(1920 - first.x);
        pos.width = clamp(Math.round(Math.min(first.width, available) + dx), 160, available);
        widths[index].value = pos.width;
      } else if (active.resize) pos.scale = clamp(first.scale + (dx + dy) / 260, .6, 2.5);
      else {
        pos.x = first.x + dx;
        pos.y = first.y + dy;
      }
      change(index);
    };
    row.onwheel = e => {
      e.preventDefault();
      const pos = view.layout[index];
      pos.scale = clamp(pos.scale - Math.sign(e.deltaY) * .05, .6, 2.5);
      change(index);
    };
    row.onkeydown = e => {
      const pos = view.layout[index];
      const amount = e.shiftKey ? 10 : 1;
      if (e.key === 'ArrowLeft') pos.x -= amount;
      else if (e.key === 'ArrowRight') pos.x += amount;
      else if (e.key === 'ArrowUp') pos.y -= amount;
      else if (e.key === 'ArrowDown') pos.y += amount;
      else return;
      e.preventDefault();
      change(index);
    };
  }
  row.hidden = true;
  stage.append(row);
  return row;
});

function scheduleSave() {
  dirty = true;
  clearTimeout(timer);
  if (!active) timer = setTimeout(() => saveLayout(), 450);
}

function change(index) {
  scheduleSave();
  render(index);
  syncColors();
  const pos = view.layout[index];
  const width = Math.min(pos.width, Math.floor(1920 - pos.x));
  const clipped = width < pos.width ? '（已到画面右边缘）' : '';
  hint.textContent = '第 ' + (index + 1) + ' 行 · ' + width + ' px' + clipped +
    ' · 字号 ' + Math.round(pos.scale * 100) + '% · 待保存';
}

function render(i) {
  const pos = view.layout[i];
  const row = rows[i];
  const message = edit ? view.examples[i] : view.texts[i];
  row.hidden = !message;
  if (!message) return;
  const sx = stage.clientWidth / 1920;
  const sy = stage.clientHeight / 1080;
  row.style.fontSize = 19 * pos.scale * sy + 'px';
  row.querySelector('b').textContent = view.names[i];
  const words = row.querySelector('.words');
  const changed = words.textContent !== message;
  if (changed) words.textContent = message;
  const x = clamp(pos.x, 0, 1920 - 160);
  const y = clamp(pos.y, 0, 1080 - 30.4 * pos.scale);
  if (edit) Object.assign(pos, {x, y});
  row.style.left = x * sx + 'px';
  row.style.top = y * sy + 'px';
  const width = Math.min(pos.width, 1920 - x) * sx + 'px';
  row.style.maxWidth = width;
  if (edit) row.style.width = width;
  if (!changed && words.scrollLeft + words.clientWidth >= words.scrollWidth - 1) return;
  words.scrollTo({left:words.scrollWidth, behavior:edit ? 'instant' : 'smooth'});
}

function syncColors() {
  const colors = colorsByRow(edit ? view.layout.map(pos => pos.y) : view.rowY);
  rows.forEach((row, i) => {
    const color = colors[edit ? i + 1 : view.bindings[i]];
    row.style.setProperty('--color', color);
    if (edit) widths[i].parentElement.style.color = color;
  });
}

function draw() {
  if (!view) return;
  rows.forEach((row, i) => render(i));
  syncColors();
}
function syncWidths() {
  widths.forEach((input, i) => {
    input.disabled = false;
    input.value = view.layout[i].width;
  });
}
new ResizeObserver(draw).observe(stage);

async function update() {
  const before = revision;
  try {
    const response = await fetch(edit ? '/hud/state?edit=1' : '/hud/state', {signal:AbortSignal.timeout(1800)});
    if (!response.ok) throw Error();
    const next = await response.json();
    const key = JSON.stringify(next);
    if (before === revision && key !== last && !dirty && !active && !widths.includes(document.activeElement)) {
      view = next;
      last = key;
      syncWidths();
      draw();
    }
  } catch {
    last = '';
    if (!edit) rows.forEach(row => { row.hidden = true; });
    else hint.textContent = '服务已断开，正在重连';
  }
  setTimeout(update, edit ? 800 : 100);
}
document.getElementById('reset').onclick = () => {
  if (!view || !confirm('恢复并保存四行字幕的默认布局？')) return;
  view.layout = view.defaults.map(pos => ({...pos}));
  syncWidths();
  scheduleSave();
  hint.textContent = '已恢复默认 · 待保存';
  draw();
};
async function saveLayout(manual = false) {
  if (!view || saving || active || (!manual && !dirty)) return;
  if (!widths.every(input => manual ? input.reportValidity() : input.validity.valid)) return;
  clearTimeout(timer);
  const save = document.getElementById('save');
  saving = true;
  save.disabled = true;
  hint.textContent = '正在保存…';
  const body = JSON.stringify(view.layout);
  try {
    const response = await fetch('/hud/layout',{
      method:'POST', keepalive:true, headers:{'Content-Type':'application/json'}, body
    });
    if (!response.ok) throw Error();
    revision++;
    if (body === JSON.stringify(view.layout)) {
      dirty = false;
      last = '';
      hint.textContent = manual ? '布局已保存' : '布局已自动保存';
    }
  } catch {
    hint.textContent = '保存失败，请重试';
  } finally {
    saving = false;
    save.disabled = false;
    if (body !== JSON.stringify(view.layout)) scheduleSave();
  }
}
document.getElementById('save').onclick = () => saveLayout(true);
if (edit) window.addEventListener('pagehide', () => saveLayout());
update();
