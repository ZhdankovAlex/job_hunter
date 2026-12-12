// Today: the nearest calls from /api/calendar/upcoming (the same as the row on Applications).
(async () => {
  const list = document.getElementById('calls');
  const note = document.getElementById('calls-note');
  const two = n => String(n).padStart(2, '0');
  const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  let d;
  try {
    const r = await fetch('/api/calendar/upcoming');
    if (!r.ok) throw new Error(r.status);
    d = await r.json();
  } catch (e) { list.innerHTML = '<li class="muted">failed to load</li>'; return; }
  list.replaceChildren();
  if (!d.items.length) list.append(Object.assign(document.createElement('li'), { className: 'muted', textContent: `no calls in ${d.days} days` }));
  for (const it of d.items) {
    const t = new Date(it.when);
    const li = document.createElement('li');
    const when = Object.assign(document.createElement('time'),
      { textContent: `${DAYS[t.getDay()]} ${two(t.getDate())}.${two(t.getMonth() + 1)} ${two(t.getHours())}:${two(t.getMinutes())}` });
    const what = it.link
      ? Object.assign(document.createElement('a'), { href: it.link, target: '_blank', rel: 'noopener', title: 'open in Google Calendar' })
      : document.createElement('span');
    what.textContent = (it.company && !it.title.includes(it.company) ? it.company + ': ' : '') + it.title;
    li.append(when, ' ', what);
    list.append(li);
  }
  note.textContent = d.error ? '⚠️ ' + d.error : d.connected ? '' : 'calendar not connected: only events from Applications';
})();
