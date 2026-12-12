// The Letter page: the "Build" tab is a form -> POST /api/cover -> the letter text, what is not covered, why the
// items were picked; the "Template" tab is the [cover] phrases and the "how I work" [[cover.soft]] -> PUT /api/cv-base/cover.
const form = document.getElementById('cover-form');
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const SOURCES = { text: 'text pasted by hand', page: 'read from the vacancy page' };

// ?url=…&date=…&style=full&auto=1 opens it with the form filled in (a button from a report)
const params = new URLSearchParams(location.search);
if (params.get('url')) form.url.value = params.get('url');
if (params.get('style') === 'full') form.style.value = 'full';

async function build() {
  const status = $('cover-status');
  const button = form.querySelector('button[type=submit]');
  button.disabled = true;
  status.textContent = 'Building the letter…';
  const body = {
    url: form.url.value.trim(), text: form.text.value, company: form.company.value.trim(),
    title: form.title.value.trim(), style: form.style.value, date: params.get('date') || '',
  };
  try {
    const r = await fetch('/api/cover', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || 'failed');
    show(d);
    status.textContent = '';
  } catch (err) {
    status.textContent = '⚠️ ' + err.message;
  } finally {
    button.disabled = false;
  }
}

form.addEventListener('submit', e => { e.preventDefault(); build(); });
// changing the style after the first build rebuilds at once
form.querySelectorAll('input[name=style]').forEach(r => r.addEventListener('change', () => {
  if (!$('cover-result').hidden) build();
}));

function show(d) {
  $('cover-result').hidden = false;
  $('r-title').textContent = `${d.company} — ${d.title}`;
  const source = SOURCES[d.source] || `from the report for ${d.source}`;
  $('r-meta').textContent = `Fit ${d.fit}% · ${d.style === 'full' ? 'full' : 'short'} · vacancy ${source}`;
  const vac = form.url.value.trim();
  if (vac) $('r-meta').insertAdjacentHTML('beforeend', ` · <a href="${esc(vac)}" target="_blank" rel="noopener">vacancy ↗</a>`);
  $('r-text').value = d.text;
  $('r-file').href = d.file;
  $('r-missing').innerHTML = d.missing.length
    ? `<div class="missing">Missing from your experience but in the vacancy: ${d.missing.map(m => `<span class="chip">${esc(m)}</span>`).join(' ')}</div>`
    : '<div class="muted small">All the vacancy\'s key skills are in your experience.</div>';
  $('r-picks').innerHTML = d.picks.map(p => {
    const why = [
      p.techs.length ? `technologies: ${p.techs.join(', ')}` : '',
      p.topics.length ? `topics: ${p.topics.join(', ')}` : '',
      p.similarity ? `text similarity ${Math.round(p.similarity * 100)}%` : '',
    ].filter(Boolean).join(' · ') || 'filled up to the minimum';
    return `<li><span class="pick-sec">${esc(p.section)}</span><span class="pick-score">${p.score}</span>
      <div><div>${esc(p.text)}</div><div class="muted small">${esc(why)}</div></div></li>`;
  }).join('');
}

$('r-copy').addEventListener('click', async e => {
  await navigator.clipboard.writeText($('r-text').value);
  e.currentTarget.textContent = 'Copied ✓';
  setTimeout(() => { $('r-copy').textContent = 'Copy'; }, 1500);
});

if (params.get('url') && params.get('auto')) form.requestSubmit();

// --- tabs ---------------------------------------------------------------------------------------------
function showTab(name) {
  document.querySelectorAll('[data-pane]').forEach(p => { p.hidden = p.dataset.pane !== name; });
  document.querySelectorAll('.pf-tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === name));
  document.querySelectorAll('.pf-save[data-for]').forEach(n => { n.hidden = n.dataset.for !== name; });
  history.replaceState(null, '', location.search + '#' + name);
}
document.querySelectorAll('.pf-tabs button').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));
showTab(location.hash === '#template' ? 'template' : 'build');

// --- template ----------------------------------------------------------------------------------------------
const tpl = JSON.parse($('tpl-data').textContent);
const tplForm = $('tpl-form');
let tplDirty = false;
const tplChanged = () => { tplDirty = true; $('tpl-status').textContent = '● not saved'; };
window.addEventListener('beforeunload', e => { if (tplDirty) e.preventDefault(); });
tplForm.addEventListener('input', e => { if (e.target.closest('.card') && !e.target.closest('#soft')) tplChanged(); });

const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(c => c !== null && c !== undefined));
  return node;
};
const csvField = (label, obj, key, placeholder) => {
  const input = el('input', { value: (obj[key] || []).join(', '), placeholder });
  input.addEventListener('input', () => { obj[key] = input.value.split(',').map(s => s.trim()).filter(Boolean); tplChanged(); });
  return el('label', { className: 'grow' }, label, input);
};

function renderSoft() {
  $('soft').replaceChildren(...tpl.soft.map((s, i) => {
    const text = el('textarea', { rows: 2, value: s.text, placeholder: 'I own features end to end, from design to production support.' });
    text.addEventListener('input', () => { s.text = text.value; tplChanged(); });
    const del = el('button', { type: 'button', className: 'pf-icon', textContent: '✕', title: 'delete the phrase' });
    del.addEventListener('click', () => { tpl.soft.splice(i, 1); tplChanged(); renderSoft(); });
    return el('section', { className: 'card pf-job' },
      el('div', { className: 'pf-job-head' }, el('div', { className: 'grow' }, text), del),
      el('div', { className: 'pf-row-fields' }, csvField('Topics', s, 'topics', 'architecture, quality'),
        csvField('Only if topics', s, 'requires', 'ai_tools, llm')));
  }));
}
$('add-soft').addEventListener('click', () => {
  tpl.soft.push({ text: '', topics: [], requires: [], extra: {} });
  tplChanged();
  renderSoft();
  $('soft').lastElementChild.querySelector('textarea').focus();
});
renderSoft();

tplForm.addEventListener('submit', async e => {
  e.preventDefault();
  const status = $('tpl-status');
  const fields = Object.fromEntries(Object.keys(tpl.fields).map(k => [k, tplForm.elements[k].value]));
  const soft = tpl.soft.filter(s => s.text.trim());  // empty ones (pressed "＋ Phrase" and left blank) are not sent
  status.textContent = 'Saving…';
  const r = await fetch('/api/cv-base/cover', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ fields, soft }) });
  const d = await r.json();
  if (!r.ok) {
    status.textContent = '⚠️ ' + (typeof d.detail === 'string' ? d.detail
      : 'check: ' + d.detail.map(x => x.loc.slice(1).join(' → ')).join('; '));
    return;
  }
  tpl.soft = d.soft;
  tplDirty = false;
  renderSoft();
  // the letter is already built: rebuild it with the new template to see the difference at once
  if (!$('cover-result').hidden) { await build(); status.textContent = '✔ saved, letter rebuilt'; }
  else status.textContent = '✔ saved';
});
