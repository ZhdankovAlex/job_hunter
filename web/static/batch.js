// Package: build a CV and a letter for a vacancy (one by one or all in a row) and mark it "sent".
// The template draws the rows; after an API response only the documents and actions cells change.
const table = document.getElementById('batch');
const status = document.getElementById('batch-status');
const day = table ? table.dataset.day : '';
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

async function call(path, url) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url, day }) });
  const d = await r.json();
  if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'failed');
  return d;
}

function update(row, item) {
  row.querySelector('.docs').innerHTML = item.cv
    ? `<a href="${esc(item.cv)}" target="_blank">PDF</a> · <a href="${esc(item.cover)}" target="_blank">letter</a> · <a href="${esc(item.md)}" target="_blank">md</a>`
    : '<span class="muted">not built</span>';
  row.querySelector('[data-act=build]').textContent = item.cv ? 'Rebuild' : 'Build';
  const sent = row.querySelector('[data-act=sent]');
  if (item.sent) { row.dataset.sent = 'yes'; applyFilters(); }
  if (item.sent && sent) sent.outerHTML = `<span class="tag ok">sent ${item.sent.slice(8, 10)}.${item.sent.slice(5, 7)}</span>`;
  summary();
}

async function act(row, kind) {
  const button = row.querySelector(`[data-act=${kind}]`);
  button.disabled = true;
  try {
    update(row, await call(kind === 'build' ? '/api/batch/build' : '/api/batch/sent', row.dataset.url));
    return true;
  } catch (err) {
    status.textContent = '⚠️ ' + err.message;
    return false;
  } finally {
    button.disabled = false;
  }
}

if (table) {
  table.addEventListener('click', e => {
    const button = e.target.closest('button[data-act]');
    if (button) act(button.closest('tr'), button.dataset.act);
  });
}

// Filters: industry (data-ind: codes separated by spaces) and "not applied yet" (data-sent: "Sent" here,
// an application for the vacancy in the journal, or the company's status).
// The browser remembers the choice in localStorage; without it the page works as usual.
const FILTERS_KEY = 'batch-filters';
const filters = { ind: '*', sent: '*' };
try { Object.assign(filters, JSON.parse(localStorage.getItem(FILTERS_KEY) || '{}')); } catch { /* private window */ }

const all = document.getElementById('build-all');
const pickAll = document.getElementById('pick-all');
const rows = () => [...table.querySelectorAll('tbody tr')];
const visible = () => rows().filter(r => !r.hidden);
const picked = () => visible().filter(r => r.querySelector('.pick').checked);
const plural = (n, one, many) => (n === 1 ? one : many);

function matches(row) {
  const { ind, sent } = filters;
  if (ind !== '*' && !row.dataset.ind.includes(` ${ind} `)) return false;
  return !(sent === 'todo' && row.dataset.sent);
}

// the total on the right ("N vacancies · M built", over the visible rows), "select all" and the main button's label
function summary() {
  const shown = visible();
  const built = shown.filter(r => r.querySelector('.docs a')).length;
  document.getElementById('batch-count').textContent =
    `${shown.length} ${plural(shown.length, 'vacancy', 'vacancies')} · ${built} built`;
  const n = picked().length;
  pickAll.checked = n > 0 && n === shown.length;
  pickAll.indeterminate = n > 0 && n < shown.length;
  all.textContent = n ? `Build selected (${n})` : 'Build all';
}

function applyFilters() {
  for (const group of document.querySelectorAll('[data-filter]')) {  // no saved value for this date: "all"
    const key = group.dataset.filter;
    const options = [...group.querySelectorAll('button, option')].map(o => o.dataset.value ?? o.value);
    if (!options.includes(filters[key])) filters[key] = '*';
    if (group.tagName === 'SELECT') group.value = filters[key];
    for (const b of group.querySelectorAll('button')) b.classList.toggle('on', b.dataset.value === filters[key]);
  }
  for (const row of rows()) row.hidden = !matches(row);
  document.getElementById('batch-none').hidden = visible().length > 0;
  summary();
  try { localStorage.setItem(FILTERS_KEY, JSON.stringify(filters)); } catch { /* private window */ }
}

if (table) {
  for (const group of document.querySelectorAll('[data-filter]')) {
    group.addEventListener(group.tagName === 'SELECT' ? 'change' : 'click', e => {
      const value = group.tagName === 'SELECT' ? group.value : e.target.closest('button')?.dataset.value;
      if (!value) return;
      filters[group.dataset.filter] = value;
      applyFilters();
    });
  }
  pickAll.addEventListener('change', () => {
    for (const row of visible()) row.querySelector('.pick').checked = pickAll.checked;
    summary();
  });
  table.addEventListener('change', e => { if (e.target.classList.contains('pick')) summary(); });
  applyFilters();
}

// "Build all": the ticked rows, or with none ticked all visible by filters, one by one (Chrome builds the PDF, ~1–2 s per CV); already built ones are
// skipped; it first asks how many and how long
if (all) {
  all.addEventListener('click', async () => {
    const chosen = picked();
    const rows = (chosen.length ? chosen : visible()).filter(r => !r.querySelector('.docs a'));
    if (!rows.length) { status.textContent = chosen.length ? 'Everything chosen is already built' : 'Everything visible is already built'; return; }
    const minutes = Math.max(1, Math.round(rows.length * 2 / 60));
    if (!confirm(`Build CVs and letters: ${rows.length}, about ${minutes} min? Do not close the tab; the status is in its title.`)) return;
    all.disabled = true;
    let done = 0;
    // the tab must not be closed: the loop lives in the page, the browser will ask again; the status is visible in the tab too (pill.js)
    const guard = e => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', guard);
    const tab = window.jobhunterTab || { set() { } };
    for (const row of rows) {
      const text = `Building ${done + 1} of ${rows.length}…`;
      status.textContent = text;
      tab.set({ state: 'running', prefix: `● ${done + 1}/${rows.length} Build — ` });
      if (await act(row, 'build')) done++;
    }
    window.removeEventListener('beforeunload', guard);
    const ok = done === rows.length;
    status.textContent = `Built ${done} of ${rows.length}`;
    tab.set(ok ? { state: 'done', prefix: '✓ Done: Build — ' } : { state: 'failed', prefix: `✕ Built ${done} of ${rows.length} — ` });
    all.disabled = false;
  });
}
