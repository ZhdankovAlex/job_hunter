// Applications: the event form above the report, a new event or editing one recorded by hand. The report in a frame
// (reports/applications.html) calls window.jobhunterEvent: a click on an event in History edits it. Mail letters are not editable: their source is the mail.
const $ = id => document.getElementById(id);
const form = $('event-form');
const status = $('event-status');
let editing = null;  // the address of the event being edited: { company, date, kind }, as in the file

function reloadReport() {
  const viewer = $('viewer');
  if (viewer) viewer.src = viewer.src.split('?')[0] + '?t=' + Date.now(); else location.reload();
}
const problem = d => '⚠️ ' + (typeof d.detail === 'string' ? d.detail : 'check the fields');

function setMode(ref) {
  editing = ref;
  $('event-mode').hidden = !ref;
  $('event-delete').hidden = !ref;
  status.textContent = '';
}

function clearForm() {
  form.note.value = ''; form.url.value = ''; form.title.value = ''; form.date.value = '';
  setMode(null);
}

// the form opens with the top button and from the table (a click on an event); it closes three ways:
// "Cancel" in the form itself, Esc, and the same top button (while the form is open it reads "Hide form")
function showForm(open) {
  form.hidden = !open;
  $('toggle-form').textContent = open ? 'Hide form' : '＋ Event';
  if (!open) clearForm();
}
showForm(!form.hidden);

$('toggle-form').addEventListener('click', () => showForm(form.hidden));
// "＋ Add application": the same form, kind "Applied", date now; the user types the company
$('add-applied').addEventListener('click', () => { window.jobhunterEvent.add({ company: '', kind: 'applied' }); form.company.focus(); });
$('event-cancel').addEventListener('click', () => showForm(false));
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !form.hidden) showForm(false); });

window.jobhunterEvent = {
  // a click on an event in History: open it in the form
  async edit(ref) {
    const r = await fetch('/api/applications/events?' + new URLSearchParams(ref));
    const d = await r.json();
    showForm(true);
    if (!r.ok) { status.textContent = problem(d); return; }
    for (const key of ['company', 'kind', 'title', 'note', 'url', 'source']) form[key].value = d[key];
    form.date.value = d.date.slice(0, 16);  // datetime-local has no seconds or zone
    setMode(ref);
    form.note.focus();
  },
  // a kanban card was dropped into a column or "Note / Stage / Remind" was pressed in the card: a new event of that
  // kind, date now ("Remind" — in days days), position — the row's role; the user saves it
  add({ company, kind, title = '', days = 0, note = '' }) {
    clearForm();
    showForm(true);
    form.company.value = company;
    form.kind.value = kind;
    form.title.value = title;
    form.note.value = note;
    const at = new Date(Date.now() + days * 86400000);
    form.date.value = new Date(at - at.getTimezoneOffset() * 60000).toISOString().slice(0, 16);  // local, no seconds
    form.note.focus();
  },
  close() { if (!form.hidden) showForm(false); },
};

form.addEventListener('submit', async e => {
  e.preventDefault();
  const event = { company: form.company.value.trim(), kind: form.kind.value, note: form.note.value,
    title: form.title.value.trim(), url: form.url.value.trim(), source: form.source.value.trim(),
    date: form.date.value ? form.date.value + (form.date.value.length === 16 ? ':00' : '') : null };
  const r = editing
    ? await fetch('/api/applications/events', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ref: editing, event }) })
    : await fetch('/api/applications/events', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(event) });
  const d = await r.json();
  if (!r.ok) { status.textContent = problem(d); return; }
  const kind = form.kind.selectedOptions[0].text.toLowerCase();
  const was = editing;
  clearForm();
  status.textContent = was ? `✔ changed: ${d.company}, ${kind}` : `✔ recorded: ${d.company}, ${kind}`;
  reloadReport();
});

$('event-delete').addEventListener('click', async () => {
  if (!editing || !confirm(`Delete the event “${form.kind.selectedOptions[0].text}” — ${editing.company}?`)) return;
  const r = await fetch('/api/applications/events?' + new URLSearchParams(editing), { method: 'DELETE' });
  if (!r.ok) { status.textContent = problem(await r.json()); return; }
  const company = editing.company;
  clearForm();
  showForm(false);
  status.textContent = `✔ deleted: ${company}`;
  reloadReport();
});

document.querySelector('[data-run]').addEventListener('click', async e => {
  const b = e.currentTarget;
  b.disabled = true;
  b.textContent = 'Reading mail…';
  const r = await fetch('/api/runs', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind: 'applications' }) });
  if (!r.ok) { alert((await r.json()).detail); b.disabled = false; b.textContent = '↻ Refresh mail'; return; }
  const timer = setInterval(async () => {
    const d = await (await fetch('/api/progress')).json();
    if (d && !d.busy) { clearInterval(timer); location.reload(); }
  }, 2000);
});

// --- Google Calendar: "📅" in History -> preview -> "Create in calendar"; the nearest calls above the report.
// Without the button no event is created; there are no guests (Google sends no invitations). If the calendar is not connected,
// use "Connect calendar" (the Google sign-in window) or "open template": save to Google Calendar yourself.
const calForm = $('cal-form');
const calStatus = $('cal-status');
let calRef = null;  // which file event is being scheduled: { company, date, kind }
const two = n => String(n).padStart(2, '0');
const gtime = d => `${d.getUTCFullYear()}${two(d.getUTCMonth() + 1)}${two(d.getUTCDate())}T${two(d.getUTCHours())}${two(d.getUTCMinutes())}00Z`;

function calTemplate(d) {
  const p = new URLSearchParams({ action: 'TEMPLATE', text: calForm.summary.value, details: d.description,
    dates: `${gtime(new Date(d.start))}/${gtime(new Date(d.end))}` });
  return 'https://calendar.google.com/calendar/render?' + p;
}

async function calStatusLoad() {
  try { return await (await fetch('/api/calendar')).json(); } catch (e) { return { connected: false, can_login: false }; }
}

async function calPreview(keepSummary) {
  const body = { ...calRef, minutes: +calForm.minutes.value, summary: keepSummary ? calForm.summary.value : '' };
  const r = await fetch('/api/calendar/preview', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body) });
  const d = await r.json();
  if (!r.ok) { calStatus.textContent = problem(d); return; }
  calForm.summary.value = d.summary;
  $('cal-when').textContent = `Local ${d.local} · UTC ${d.utc}` + (d.past ? ' — already past' : '');
  $('cal-desc').textContent = d.description;
  $('cal-template').href = calTemplate(d);
  const st = await calStatusLoad();
  $('cal-connect').hidden = st.connected || !st.can_login;
  $('cal-create').disabled = !st.connected || !!d.existing;
  calStatus.innerHTML = '';
  if (d.existing) {
    calStatus.append('✔ already in the calendar: ');
    const a = Object.assign(document.createElement('a'), { href: d.existing, target: '_blank', rel: 'noopener', textContent: 'open' });
    calStatus.append(a);
  } else if (d.error) calStatus.textContent = '⚠️ ' + d.error;
  else if (!st.connected) calStatus.textContent = st.can_login ? 'calendar not connected' : 'no gmail_client.json: template only';
}

function calShow(open) {
  calForm.hidden = !open;
  if (!open) { calRef = null; calStatus.textContent = ''; }
}

window.jobhunterEvent.calendar = async ref => {
  calRef = ref;
  showForm(false);
  calForm.minutes.value = '60';
  calShow(true);
  calStatus.textContent = 'preparing the preview…';
  await calPreview(false);
  calForm.summary.focus();
};
calForm.minutes.addEventListener('change', () => calPreview(true));
$('cal-cancel').addEventListener('click', () => calShow(false));
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !calForm.hidden) calShow(false); });

$('cal-connect').addEventListener('click', async e => {
  const b = e.currentTarget;
  b.disabled = true;
  calStatus.textContent = 'sign in to Google in the browser window that opened…';
  const r = await fetch('/api/calendar/connect', { method: 'POST' });
  b.disabled = false;
  if (!r.ok) { calStatus.textContent = problem(await r.json()); return; }
  await calPreview(true);
  loadUpcoming();
});

calForm.addEventListener('submit', async e => {
  e.preventDefault();
  const b = $('cal-create');
  b.disabled = true;
  calStatus.textContent = 'creating…';
  const r = await fetch('/api/calendar/events', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...calRef, minutes: +calForm.minutes.value, summary: calForm.summary.value }) });
  const d = await r.json();
  if (!r.ok) { calStatus.textContent = problem(d); b.disabled = false; return; }
  calStatus.innerHTML = '✔ created: ';
  calStatus.append(Object.assign(document.createElement('a'), { href: d.link, target: '_blank', rel: 'noopener', textContent: 'open in the calendar' }));
  loadUpcoming();
});

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const LABEL_MAX = 48;  // a chip is short: "Company — stage"; the full title is in the tooltip

async function loadUpcoming() {
  const box = $('upcoming');
  let d;
  try {
    const r = await fetch('/api/calendar/upcoming');
    if (!r.ok) return;
    d = await r.json();
  } catch (e) { return; }
  box.replaceChildren();
  const head = document.createElement('b');
  head.textContent = 'Upcoming calls:';
  head.title = `in ${d.days} days` + (d.connected ? '' : ' · calendar not connected: only your own events from Applications');
  box.append(head);
  if (!d.items.length) box.append(Object.assign(document.createElement('span'), { className: 'muted', textContent: 'none' }));
  for (const it of d.items) {
    const t = new Date(it.when);
    const what = it.company ? `${it.company} — ${it.stage || it.title.replace(it.company, '').replace(/^[\s:—-]+/, '')}` : it.title;
    const short = what.length > LABEL_MAX ? what.slice(0, LABEL_MAX - 1) + '…' : what;
    const label = `${WEEKDAYS[t.getDay()]} ${two(t.getDate())}.${two(t.getMonth() + 1)} ${two(t.getHours())}:${two(t.getMinutes())} · ${short}`;
    let chip;
    if (it.link) {
      chip = Object.assign(document.createElement('a'), { className: 'chip', href: it.link, target: '_blank', rel: 'noopener',
        title: `${it.title} — open in Google Calendar` });
      chip.textContent = label;
    } else {
      chip = Object.assign(document.createElement('button'), { type: 'button', className: 'chip',
        title: `${it.title} — recorded in Applications, not in the calendar: add it` });
      chip.textContent = label + ' ＋';
      chip.addEventListener('click', () => window.jobhunterEvent.calendar({ company: it.company, date: it.date, kind: it.kind }));
    }
    box.append(chip);
  }
  if (d.error) box.append(Object.assign(document.createElement('span'), { className: 'bad', textContent: '⚠️ ' + d.error }));
  box.hidden = false;
}
loadUpcoming();

// The search in the page header searches the report in the frame (its own #q field is hidden there); the header count is the companies found.
// /applications?q=Acme (a link from the Calendar page) does the same right on open
(() => {
  const viewer = $('viewer'), input = $('apps-q');
  const counter = document.querySelector('.page-head .count');
  if (!viewer || !input) return;
  const doc = () => viewer.contentDocument;
  const rows = () => [...(doc() ? doc().querySelectorAll('#main tbody tr') : [])];
  const plural = n => {
    const n10 = n % 10, n100 = n % 100;
    return `${n} ${n === 1 ? 'company' : 'companies'}`;
  };
  function search() {
    const box = doc() && doc().getElementById('q');
    if (!box) return;
    box.value = input.value;
    box.dispatchEvent(new Event('input'));
    if (counter) counter.textContent = plural(rows().filter(r => !r.hidden).length);
  }
  input.addEventListener('input', search);
  const q = new URLSearchParams(location.search).get('q');
  function load() {
    if (q && !input.value) {
      const hit = v => rows().some(r => r.textContent.toLowerCase().includes(v.toLowerCase()));
      // a company from mail is sometimes recorded by its domain ("Globexcorp" instead of "Globex Corp"): then without spaces
      const glued = q.replace(/[\s.-]+/g, '');
      input.value = hit(q) || !hit(glued) ? q : glued;
    }
    search();
  }
  viewer.addEventListener('load', load);
  if (doc() && doc().readyState === 'complete') load();
})();
