const lines = document.getElementById('lines');
let previous = '';

function renderCaptions(view) {
  const key = JSON.stringify([view.names, view.lines, view.bindings, view.rowY]);
  if (key === previous) return;
  previous = key;
  const colors = colorsByRow(view.rowY);
  const rows = view.lines.map(item => {
    const row = document.createElement('div');
    row.className = 'line';
    row.style.setProperty('--id', colors[view.bindings?.[item.slot - 1] ?? item.slot]);
    const label = document.createElement('b');
    label.textContent = view.names[item.slot - 1] || '';
    const words = document.createElement('span');
    words.textContent = item.text;
    if (label.textContent) row.append(label);
    row.append(words);
    if (!item.final) row.classList.add('speaking');
    return row;
  });
  lines.replaceChildren(...rows);
  // Keep the newest words visible even when a long phrase wraps.
  for (const row of rows) {
    const words = row.lastChild;
    words.scrollTop = words.scrollHeight;
  }
  while (lines.children.length > 1 && lines.scrollHeight > lines.clientHeight + 1) {
    lines.firstChild.remove();
  }
}

async function readView(url) {
  const result = await fetch(url, {signal: AbortSignal.timeout(1500)});
  if (!result.ok) throw Error('连接中断');
  return result.json();
}

async function followCaptions() {
  try {
    renderCaptions(await readView('/captions'));
  } catch {
    renderCaptions({names: [], lines: []});
  }
  setTimeout(followCaptions, 100);
}

if (document.body.classList.contains('overlay')) followCaptions();
