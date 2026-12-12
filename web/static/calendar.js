// Calendar: a copy of the primary Google Calendar (read-only). First the saved copy (GET /api/calendar/agenda),
// right after it an update from Google (POST): the page does not wait for the network. The view and week are in the browser, no requests
// while we page inside the downloaded window; beyond its edge a POST with start/end. The label "Company — stage", the event kind and
// the nearest call for Prep are computed by the server (gcal.with_companies, gcal.next_call).
(() => {
  const $ = id => document.getElementById(id);
  const two = n => String(n).padStart(2, '0');
  const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
    'November', 'December'];
  const OF_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct',
    'Nov', 'Dec'];
  const LIST_DAYS = 30;
  const HOURS = [9, 19];  // working hours of the week grid; an event outside them widens the range
  const MIN_MINUTES = 30;  // we draw nothing shorter in the grid: the label would not fit
  const SOON_COUNT = 6;
  const VIEW_KEY = 'jobhunter.calendar.view';

  let data = null;  // the API response: { connected, error, fetched, start, end, items }
  let view = 'week';
  try { view = localStorage.getItem(VIEW_KEY) || 'week'; } catch (e) { /* no storage: week */ }
  let anchor = startOfDay(new Date());
  let busy = false;
  let tried = '';  // the window already requested: on a Google error do not repeat the request on every redraw

  function startOfDay(d) { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; }
  function addDays(d, n) { const x = new Date(d); x.setDate(x.getDate() + n); return x; }
  function monday(d) { return addDays(startOfDay(d), -((d.getDay() + 6) % 7)); }
  function iso(d) { return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`; }
  function localDate(s) { const [y, m, d] = s.split('-').map(Number); return new Date(y, m - 1, d); }
  function hm(d) { return `${two(d.getHours())}:${two(d.getMinutes())}`; }
  function dm(d) { return `${two(d.getDate())}.${two(d.getMonth() + 1)}`; }

  // the start and end of an event as Date; for an all-day event the end is the day after the last one (as in Google)
  function span(it) {
    if (it.all_day) return [localDate(it.start), localDate(it.end || it.start)];
    const s = new Date(it.start), e = new Date(it.end || it.start);
    return [s, e > s ? e : new Date(s.getTime() + 1)];
  }
  function on(day) {
    const lo = day, hi = addDays(day, 1);
    return (data ? data.items : []).filter(it => { const [s, e] = span(it); return s < hi && e > lo; })
      .sort((a, b) => (b.all_day - a.all_day) || (span(a)[0] - span(b)[0]));
  }

  function range() {
    if (view === 'week') { const s = monday(anchor); return [s, addDays(s, 7)]; }
    if (view === 'month') {
      const first = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
      const s = monday(first);
      return [s, addDays(s, 42)];
    }
    return [anchor, addDays(anchor, LIST_DAYS)];
  }

  function el(tag, cls, text) {
    const x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined) x.textContent = text;
    return x;
  }
  function link(href, text, title) {
    const a = Object.assign(el('a', '', text), { href, title: title || '' });
    if (/^https?:/.test(href)) Object.assign(a, { target: '_blank', rel: 'noopener' });
    return a;
  }

  // "all day", "15:00–16:00"; for an event that began before this day, "…–16:00"
  function when(it, day) {
    if (it.all_day) return 'all day';
    const [s, e] = span(it);
    return day && s < day ? `…–${hm(e)}` : `${hm(s)}–${hm(e)}`;
  }

  // an event is a button with a short label; the full Google title is in the tooltip and in the click card
  function event(it, text) {
    const b = el('button', 'cal-ev' + (it.type ? ' cal-' + it.type : ''));
    b.type = 'button';
    b.title = it.title;
    if (text) b.append(el('span', 'cal-time', text), ' ');
    b.append(el('b', '', it.label));
    b.addEventListener('click', () => openCard(it));
    return b;
  }

  function openCard(it) {
    const [s, e] = span(it);
    const last = it.all_day ? addDays(e, -1) : e;
    const days = iso(last) > iso(s) ? `${dm(s)} – ${dm(last)}` : `${DAYS[s.getDay()]} ${dm(s)}`;
    $('cal-card-title').textContent = it.title;
    const body = $('cal-card-body');
    body.replaceChildren(el('p', 'muted', `${days} · ${when(it)}`));
    if (it.location) body.append(el('p', '', it.location));
    if (it.description) body.append(el('p', 'small muted', it.description.replace(/<[^>]+>/g, ' ').slice(0, 600)));
    const links = el('p', 'row');
    if (it.link) links.append(link(it.link, 'Google Calendar'));
    if (it.video) links.append(link(it.video, 'Video call', it.video));
    if (it.company) links.append(link('/applications?q=' + encodeURIComponent(it.company), `${it.company} in Applications`));
    if (it.type === 'stage') {
      const q = new URLSearchParams(it.company ? { company: it.company, stage: it.stage } : { stage: it.stage });
      links.append(link('/prep?' + q, 'Prep'));
    }
    body.append(links);
    $('cal-card').showModal();
  }

  function dayHead(d, cls) {
    const today = iso(d) === iso(new Date());
    return el('div', cls + (today ? ' cal-today' : ''), `${DAYS[d.getDay()]} ${dm(d)}`);
  }

  // the event's minutes within the day; a multi-day event is cut at the day edges
  function minutes(it, day) {
    const [s, e] = span(it);
    const next = addDays(day, 1);
    const from = s <= day ? 0 : s.getHours() * 60 + s.getMinutes();
    const to = e >= next ? 24 * 60 : e.getHours() * 60 + e.getMinutes();
    return [from, Math.min(24 * 60, Math.max(to, from + MIN_MINUTES))];
  }

  // overlapping ones sit side by side: each gets a lane, the width follows the number of lanes in an overlap group
  function lanes(list) {
    list.sort((a, b) => a.from - b.from || b.to - a.to);
    let group = [], ends = [], max = 0;
    const close = () => { for (const x of group) x.of = ends.length; group = []; ends = []; };
    for (const x of list) {
      if (x.from >= max) close();
      let i = ends.findIndex(end => end <= x.from);
      if (i < 0) i = ends.length;
      ends[i] = x.to;
      x.lane = i;
      group.push(x);
      max = Math.max(max, x.to);
    }
    close();
    return list;
  }

  function weekDays(s) {
    const all = [...Array(7).keys()].map(i => addDays(s, i));
    return all.filter((d, i) => i < 5 || on(d).length);  // Sat and Sun only with events
  }

  function renderWeek(body, s) {
    const days = weekDays(s);
    const timed = days.map(d => lanes(on(d).filter(it => !it.all_day).map(it => {
      const [from, to] = minutes(it, d);
      return { it, from, to };
    })));
    const flat = timed.flat();
    const h0 = Math.min(HOURS[0], ...flat.map(x => Math.floor(x.from / 60)));
    const h1 = Math.max(HOURS[1], ...flat.map(x => Math.ceil(x.to / 60)));
    const total = (h1 - h0) * 60;
    const pct = m => `${(m - h0 * 60) / total * 100}%`;

    const grid = el('div', 'cal-week');
    grid.style.setProperty('--days', days.length);
    grid.style.setProperty('--hours', h1 - h0);
    grid.append(el('div'));
    for (const d of days) grid.append(dayHead(d, 'cal-dayhead'));
    grid.append(el('div'));
    for (const d of days) {
      const cell = el('div', 'cal-allday');
      for (const it of on(d).filter(x => x.all_day)) cell.append(event(it));
      grid.append(cell);
    }
    const hours = el('div', 'cal-hours');
    for (let h = h0; h < h1; h++) {
      const mark = el('span', '', `${two(h)}:00`);
      mark.style.top = pct(h * 60);
      hours.append(mark);
    }
    grid.append(hours);
    days.forEach((d, i) => {
      const col = el('div', 'cal-day');
      col.dataset.day = iso(d);
      col.dataset.from = h0 * 60;
      col.dataset.total = total;
      for (const x of timed[i]) {
        const b = event(x.it);
        b.append(el('div', 'cal-time', when(x.it, d)));
        Object.assign(b.style, {
          top: pct(x.from), height: `${(x.to - x.from) / total * 100}%`,
          left: `${x.lane / x.of * 100}%`, width: `${100 / x.of}%`,
        });
        col.append(b);
      }
      grid.append(col);
    });
    body.append(grid);
    nowLine();
  }

  // the "now" line in today's column; outside the grid hours it is not drawn
  function nowLine() {
    document.querySelectorAll('.cal-now').forEach(x => x.remove());
    const now = new Date();
    const col = document.querySelector(`.cal-day[data-day="${iso(now)}"]`);
    if (!col) return;
    const at = (now.getHours() * 60 + now.getMinutes() - col.dataset.from) / col.dataset.total;
    if (at < 0 || at > 1) return;
    const line = el('div', 'cal-now');
    line.style.top = `${at * 100}%`;
    line.title = 'now ' + hm(now);
    col.append(line);
  }

  function renderMonth(body, s) {
    const grid = el('div', 'cal-month');
    for (let i = 0; i < 7; i++) grid.append(el('div', 'cal-dow small muted', DAYS[(i + 1) % 7]));
    for (let i = 0; i < 42; i++) {
      const d = addDays(s, i);
      const cell = el('div', 'cal-cell' + (d.getMonth() !== anchor.getMonth() ? ' cal-out' : ''));
      cell.append(el('div', 'cal-num' + (iso(d) === iso(new Date()) ? ' cal-today' : ''), String(d.getDate())));
      const evs = on(d);
      for (const it of evs.slice(0, 4)) cell.append(event(it, it.all_day ? '' : hm(span(it)[0])));
      if (evs.length > 4) {
        const more = el('button', 'ghost sm', `${evs.length - 4} more`);
        more.type = 'button';
        more.addEventListener('click', () => { anchor = d; setView('week'); });
        cell.append(more);
      }
      grid.append(cell);
    }
    body.append(grid);
  }

  function renderList(body, s, e) {
    let any = false;
    for (let d = s; d < e; d = addDays(d, 1)) {
      const evs = on(d);
      if (!evs.length) continue;
      any = true;
      const group = el('div', 'cal-group');
      group.append(dayHead(d, 'cal-dayhead'));
      for (const it of evs) group.append(event(it, when(it, d)));
      body.append(group);
    }
    if (!any) body.append(el('p', 'muted', `no events in ${LIST_DAYS} days`));
  }

  function title(s, e) {
    const now = new Date().getFullYear();
    if (view === 'month') return `${MONTHS[anchor.getMonth()]} ${anchor.getFullYear()}`;
    let last = addDays(e, -1);
    if (view === 'week') { const days = weekDays(s); last = days[days.length - 1]; }
    const year = last.getFullYear() !== now ? ` ${last.getFullYear()}` : '';
    const end = `${OF_MONTHS[last.getMonth()]} ${last.getDate()}${year}`;
    if (s.getMonth() === last.getMonth()) return `${OF_MONTHS[s.getMonth()]} ${s.getDate()}–${last.getDate()}${year}`;
    return `${OF_MONTHS[s.getMonth()]} ${s.getDate()} – ${end}`;
  }

  function renderSide() {
    const now = new Date();
    const soon = data.items.filter(it => span(it)[1] > now).sort((a, b) => span(a)[0] - span(b)[0]).slice(0, SOON_COUNT);
    const box = $('cal-soon');
    box.replaceChildren();
    if (!soon.length) box.append(el('p', 'muted small', 'no upcoming events'));
    for (const it of soon) {
      const row = el('button', 'li cal-soon');
      row.type = 'button';
      row.title = it.title;
      if (it.type === 'stage') row.append(el('span', 'pill s-active', it.stage));
      if (it.type === 'task') row.append(el('span', 'pill s-paused', 'task'));
      const name = it.type === 'stage' && it.company ? it.company : it.label;
      const at = it.all_day ? '' : ' ' + hm(span(it)[0]);
      row.append(el('span', 'name', name), el('span', 'm num', dm(span(it)[0]) + at));
      row.addEventListener('click', () => openCard(it));
      box.append(row);
    }

    const prep = $('cal-prep');
    prep.replaceChildren();
    const call = data.prep;
    if (!call) { prep.append(el('p', 'muted', 'No upcoming calls.')); return; }
    const at = new Date(call.start);
    const left = Math.round((startOfDay(at) - startOfDay(now)) / 86400000);
    const on_ = left <= 0 ? 'today' : left === 1 ? 'tomorrow' : dm(at);
    prep.append(el('p', '', `${on_} at ${hm(at)}: ${call.label}`),
      Object.assign(el('a', 'btn', 'Open prep'), { href: call.link }));
  }

  // not connected or the token was revoked, and there is no copy: an empty state instead of the grid
  function off() {
    const empty = !!data && !data.items.length && (!data.connected || !!data.error);
    $('cal-off').hidden = !empty;
    $('cal-page').hidden = empty;
    if (empty && data.connected) {
      $('cal-off').querySelector('b').textContent = 'The calendar cannot be read';
      $('cal-off').querySelector('.empty span').textContent = data.error;
    }
    return empty;
  }

  function covered(s, e) {
    return data && data.start && localDate(data.start) <= s && e <= localDate(data.end);
  }

  function render() {
    const [s, e] = range();
    $('cal-title').textContent = title(s, e);
    document.querySelectorAll('#cal-views button').forEach(b => b.classList.toggle('on', b.dataset.view === view));
    const body = $('cal-body');
    body.replaceChildren();
    if (!data) { body.append(el('p', 'muted', 'loading…')); return; }
    note();
    if (off()) return;
    renderSide();
    if (view === 'week') renderWeek(body, s);
    else if (view === 'month') renderMonth(body, s);
    else renderList(body, s, e);
    if (!covered(s, e) && data.connected && !busy && tried !== iso(s) + iso(e)) refresh(s, e);
  }

  function note() {
    const box = $('cal-note');
    // a revoked token: the file is there, connected = true, so the button depends on the error text
    $('cal-connect').hidden = !(data && /connect/i.test(data.error));
    box.className = 'status small ' + (data && data.error ? 'bad' : 'muted');
    if (busy) { box.textContent = 'updating…'; return; }
    if (!data) { box.textContent = ''; return; }
    const when = data.fetched ? `copy from ${dm(new Date(data.fetched))} ${hm(new Date(data.fetched))}` : 'no copy yet';
    box.textContent = data.error ? `⚠️ ${data.error} · ${when}` : when;
    box.title = box.textContent;
  }

  async function load(method, params) {
    const url = '/api/calendar/agenda' + (params ? '?' + new URLSearchParams(params) : '');
    const r = await fetch(url, { method });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.status);
    return r.json();
  }

  async function refresh(s, e) {
    tried = iso(s) + iso(e);
    busy = true;
    $('cal-refresh').disabled = true;
    note();
    try {
      data = await load('POST', s ? { start: iso(s), end: iso(e) } : null);
    } catch (err) {
      if (data) data.error = String(err.message || err);
    } finally {
      busy = false;
      $('cal-refresh').disabled = false;
    }
    render();
  }

  function setView(v) {
    view = v;
    try { localStorage.setItem(VIEW_KEY, v); } catch (e) { /* not remembered: no big deal */ }
    render();
  }
  function step(dir) {
    if (view === 'week') anchor = addDays(anchor, 7 * dir);
    else if (view === 'month') anchor = new Date(anchor.getFullYear(), anchor.getMonth() + dir, 1);
    else anchor = addDays(anchor, LIST_DAYS * dir);
    render();
  }

  document.querySelectorAll('#cal-views button').forEach(b => b.addEventListener('click', () => setView(b.dataset.view)));
  $('cal-prev').addEventListener('click', () => step(-1));
  $('cal-next').addEventListener('click', () => step(1));
  $('cal-today').addEventListener('click', () => { anchor = startOfDay(new Date()); render(); });
  $('cal-refresh').addEventListener('click', () => { const [s, e] = range(); refresh(s, e); });
  $('cal-connect').addEventListener('click', async e => {
    e.target.disabled = true;
    $('cal-note').textContent = 'waiting for the Google sign-in…';
    const r = await fetch('/api/calendar/connect', { method: 'POST' });
    e.target.disabled = false;
    if (r.ok) { const [s, end] = range(); refresh(s, end); return; }
    data.error = (await r.json().catch(() => ({}))).detail || String(r.status);
    render();
  });
  $('cal-card').addEventListener('click', e => { if (e.target === $('cal-card')) $('cal-card').close(); });
  setInterval(nowLine, 60000);

  (async () => {
    try { data = await load('GET'); } catch (e) { data = { connected: false, error: 'the copy cannot be read', items: [] }; }
    busy = true;  // the copy is on screen, the update from Google follows at once
    render();
    busy = false;
    const [s, e] = range();
    refresh(s, e);
  })();
})();
