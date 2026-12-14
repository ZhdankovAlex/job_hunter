// Today: the nearest calls from /api/calendar/upcoming (the same as the row on Applications).
// A row is like "Upcoming" on Calendar: a "stage" / "task" pill, "Company — stage", the date on the right.
// view-start (a pure function — tests/test_today_calls.py runs it in node)
function callView(it) {
  const two = n => String(n).padStart(2, '0');
  const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const t = new Date(it.when);
  const when = `${DAYS[t.getDay()]} ${two(t.getDate())}.${two(t.getMonth() + 1)} ${two(t.getHours())}:${two(t.getMinutes())}`;
  const [pill, cls] = it.stage ? ['stage', 's-active'] : it.kind === 'other' ? ['task', 's-paused'] : ['', ''];
  // the company is unknown — the whole event title: a bare "screening" says nothing
  const what = it.company ? it.stage || it.title : it.title;
  const name = it.company && !what.includes(it.company) ? `${it.company} — ${what}` : what;
  return { pill, cls, name, when };
}
// view-end

(async () => {
  const list = document.getElementById('calls');
  const note = document.getElementById('calls-note');
  const el = (tag, cls, text) => Object.assign(document.createElement(tag), { className: cls, textContent: text });
  let d;
  try {
    const r = await fetch('/api/calendar/upcoming');
    if (!r.ok) throw new Error(r.status);
    d = await r.json();
  } catch (e) { list.replaceChildren(el('div', 'muted small', 'failed to load')); return; }
  list.replaceChildren();
  if (!d.items.length) list.append(el('div', 'muted small', `no calls in ${d.days} days`));
  for (const it of d.items) {
    const v = callView(it);
    const row = el('div', 'li', '');
    row.title = it.title;
    if (v.pill) row.append(el('span', 'pill ' + v.cls, v.pill));
    const what = it.link
      ? Object.assign(el('a', 'name', v.name), { href: it.link, target: '_blank', rel: 'noopener' })
      : el('span', 'name', v.name);
    row.append(what, el('span', 'm num', v.when));
    list.append(row);
  }
  note.textContent = d.error ? '⚠️ ' + d.error : d.connected ? '' : 'calendar not connected: only events from Applications';
})();
